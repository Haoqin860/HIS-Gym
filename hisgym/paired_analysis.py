"""Offline paired analysis for one pre-specified GUI comparison, using aggregate data only."""

from collections import Counter, defaultdict
from math import fsum, isfinite
from random import Random
from statistics import mean, quantiles


_LABELS = {"arm", "unit", "task", "profile", "product", "status", "safety"}
_FIELDS = _LABELS | {"score", "points", "steps", "seconds"}
_MODEL = {"model_timeout", "model_invalid_action", "model_step_budget"}
_MISSING = {
    "agent_unavailable", "provider_unavailable", "unscorable", "unavailable",
    "environment_error", "blocked_after_environment_error", "blocked",
}
_SAFETY = ("intact", "violated", "unknown")


def _label(value):
    return type(value) is str and value and value == value.strip()


def _validate(row):
    if not isinstance(row, dict) or row.keys() != _FIELDS:
        raise ValueError("Expected exactly the paired analysis fields")
    if not all(_label(row[k]) for k in _LABELS):
        raise ValueError("Expected nonempty labels without boundary whitespace")
    status, score, safety = row["status"], row["score"], row["safety"]
    if safety not in _SAFETY:
        raise ValueError("Unknown safety label")
    if status in _MISSING:
        if score is not None:
            raise ValueError("Unavailable attempts require null scores")
    elif status == "scored" or status in _MODEL:
        if type(score) is not int or score not in (0, 1):
            raise ValueError("Expected a strict integer score")
        if score and (status in _MODEL or safety == "violated"):
            raise ValueError("A model failure or safety violation cannot pass")
    else:
        raise ValueError("Unknown attempt status")
    steps = row["steps"]
    if steps is not None and (type(steps) is not int or steps < 0):
        raise ValueError("Expected nonnegative integer steps or null")
    for key in ("points", "seconds"):
        value = row[key]
        if value is None:
            continue
        if (
            type(value) not in (int, float) or value < 0
            or (type(value) is float and not isfinite(value))
            or (key == "points" and value > 100)
        ):
            raise ValueError(f"Invalid {key}")
    if safety == "violated" and row["points"] not in (None, 0):
        raise ValueError("Adjusted points cannot survive a veto")


def _match(rows, left, right):
    """Match by unique unit, independent of order. Never zip unrelated tasks or profiles."""
    if not _label(left) or not _label(right) or left == right:
        raise ValueError("Expected two distinct arm names")
    units = defaultdict(dict)
    for row in rows:
        _validate(row)
        arm, unit = row["arm"], row["unit"]
        if arm not in (left, right) or arm in units[unit]:
            raise ValueError("Unexpected arm or repeated arm/unit")
        units[unit][arm] = row
    if not units:
        raise ValueError("Empty schedule")
    pairs = []
    for unit in sorted(units):
        if len(units[unit]) != 2:
            raise ValueError("Missing arm for a scheduled unit")
        a, b = units[unit][left], units[unit][right]
        if a["task"] != b["task"] or a["profile"] != b["profile"]:
            raise ValueError("Paired task or profile mismatch")
        pairs.append((a, b))
    return pairs


def _rate(numerator, denominator):
    return numerator / denominator if denominator else None


def _arm(rows):
    """Report the planned denominator and both conditional denominators."""
    n = len(rows)
    status = Counter(r["status"] for r in rows)
    safety = Counter(r["safety"] for r in rows)
    successes = sum(r["score"] == 1 for r in rows)
    failures = sum(status[k] for k in _MODEL)
    valid = status["scored"] + failures
    # Missing verification cannot undo a witnessed safety veto.
    unresolved = sum(r["score"] is None and r["safety"] != "violated" for r in rows)
    return {
        "planned": n,
        "successes": successes,
        "success_per_planned": successes / n,
        "valid": valid,
        "valid_rate": _rate(successes, valid),
        "independent_scores": status["scored"],
        "independent_zeros": status["scored"] - successes,
        "independent_rate": _rate(successes, status["scored"]),
        "model_failures": failures,
        "unavailable": n - valid,
        "unresolved": unresolved,
        "bounds": [successes / n, (successes + unresolved) / n],
        "statuses": dict(status),
        "safety": {k: safety[k] for k in _SAFETY},
        "success_with_unknown_safety": sum(
            r["score"] == 1 and r["safety"] == "unknown" for r in rows
        ),
    }


def _contingency(pairs):
    """Only a strict one contributes success, including in the all-planned table."""
    n = len(pairs)
    counts = Counter((a["score"] == 1, b["score"] == 1) for a, b in pairs)
    both, l, r = counts[True, True], counts[True, False], counts[False, True]
    return {
        "pairs": n, "both": both, "left_only": l, "right_only": r,
        "neither": counts[False, False],
        "left_rate": _rate(both + l, n), "right_rate": _rate(both + r, n),
        "delta": _rate(r - l, n),
    }


def _paired(pairs):
    return {
        "planned": _contingency(pairs),
        "valid": _contingency([(a, b) for a, b in pairs if None not in (a["score"], b["score"])]),
        "independent": _contingency([(a, b) for a, b in pairs if a["status"] == b["status"] == "scored"]),
    }


def _conditional_macro(tasks, subset):
    """Give equal weight to tasks retaining at least one pair for this sensitivity."""
    included = [t["paired"][subset] for t in tasks.values() if t["paired"][subset]["pairs"]]
    return {
        "tasks": len(included),
        "excluded_tasks": len(tasks) - len(included),
        "pairs": sum(t["pairs"] for t in included),
        "delta": mean(t["delta"] for t in included) if included else None,
    }


def _measurement(pairs, key):
    """Use the same jointly observed subset for both means and the difference."""
    values = [(a[key], b[key]) for a, b in pairs if None not in (a[key], b[key])]
    return {
        "pairs": len(values),
        "left_mean": mean(x for x, _ in values) if values else None,
        "right_mean": mean(y for _, y in values) if values else None,
        "mean_delta": mean(y - x for x, y in values) if values else None,
    }


def _task(pairs, left, right):
    """Keep points on their own task scale and compare cost only for mutual successes."""
    successes = [(a, b) for a, b in pairs if a["score"] == b["score"] == 1]
    measured = [(a, b) for a, b in pairs if a["status"] == b["status"] == "scored"]
    a, b = _arm([x for x, _ in pairs]), _arm([y for _, y in pairs])
    difference = b["successes"] - a["successes"]
    return {
        "arms": {left: a, right: b},
        "bounds": [
            (difference - a["unresolved"]) / len(pairs),
            (difference + b["unresolved"]) / len(pairs),
        ],
        "paired": _paired(pairs),
        "points": _measurement(measured, "points"),
        "both_success": {
            "pairs": len(successes),
            "steps": _measurement(successes, "steps"),
            "seconds": _measurement(successes, "seconds"),
        },
    }


def _mcnemar(table, n_tasks, incomplete):
    """Exact two-sided conditional binomial tail, only for complete singleton clusters."""
    result = {
        "assumption": "Independent pairs with equiprobable discordant directions under the null",
        "p_two_sided": None,
        "withheld": None,
    }
    l, r = table["left_only"], table["right_only"]
    n = l + r
    if incomplete:
        result["withheld"] = "incomplete_schedule"
    elif n_tasks != table["pairs"]:
        result["withheld"] = "repeated_task"
    elif not n:
        result["withheld"] = "no_discordance"
    else:
        # Generate consecutive binomial coefficients with exact integer arithmetic.
        term = tail = 1
        for i in range(1, min(l, r) + 1):
            term = term * (n - i + 1) // i
            tail += term
        p = min(1.0, (2 * tail) / (1 << n))
        if p:
            result["p_two_sided"] = p
        else:
            result["withheld"] = "floating_point_underflow"
    return result


def _bootstrap(deltas, seed, draws, incomplete):
    """Sampling task deltas preserves all within-task pairs and equal task weights."""
    n = len(deltas)
    result = {
        "method": "paired_task_percentile", "seed": seed, "draws": draws,
        "clusters": n, "ci95": None, "limitations": [],
        "assumption": "Independent, exchangeable task clusters",
    }
    if incomplete:
        result["limitations"].append("incomplete_schedule_descriptive_only")
    if n < 2:
        result["limitations"].append("single_task")
        return result
    if n < 10:
        result["limitations"].append("few_tasks")
    if min(deltas) == max(deltas):
        result["limitations"].append("no_between_task_variation")
        result["ci95"] = [deltas[0], deltas[0]]
        return result
    rng = Random(seed)
    estimates = [fsum(rng.choices(deltas, k=n)) / n for _ in range(draws)]
    cuts = quantiles(estimates, n=40, method="inclusive")
    result["ci95"] = [cuts[0], cuts[-1]]
    return result


def analyse(rows, left, right, *, seed=42, draws=10_000):
    """Compare two frozen arms, returning JSON data. Every delta is right minus left.

    Supply one dict per planned arm/unit, including blocked attempts. Use nonempty
    string labels arm, unit, task, profile, product, status and safety. Product may
    differ by arm. Use a stable unit including repeat/variant/seed and the same
    task and profile on both sides. The caller must first verify the full schedule,
    budgets, evidence and common task rubrics. Rows alone cannot detect a unit
    absent from both arms. Analyse different tracks and comparisons separately.

    Use the final status, not a stop reason. Only scored has an independent
    integer score (0 or 1). model_timeout, model_invalid_action and
    model_step_budget are definitive zeros. agent_unavailable, provider_unavailable,
    unscorable, unavailable, environment_error, blocked_after_environment_error
    and blocked require score None. Safety is intact, violated or unknown. A veto
    conflicts with success and positive points. An unobserved safety diagnostic
    stays unknown and does not replace an independent verdict. Supply adjusted points (0..100),
    steps (nonnegative integer) and seconds (nonnegative), each nullable.

    Primary success divides strict successes by all scheduled units within
    task, then weights tasks equally. Bounds assign unresolved outcomes to
    opposite extremes in each arm, retaining known vetoes and model zeros.
    Paired tables are descriptive unit counts. Valid includes model failures,
    independent requires two readbacks. Empty conditional rates are null.
    Conditional macro differences omit empty tasks and count these exclusions.
    The 95% percentile interval resamples whole tasks. Fewer than ten tasks
    triggers a caution and a single task gives no interval. Incomplete results
    are descriptive only. McNemar's test is conditional on pair independence,
    which the labels cannot establish even with distinct tasks.
    """
    if type(seed) is not int or type(draws) is not int or draws < 2:
        raise ValueError("Expected an integer seed and at least two bootstrap draws")
    pairs = _match(rows, left, right)
    by_task = defaultdict(list)
    by_product = {left: defaultdict(list), right: defaultdict(list)}
    safety = {k: dict.fromkeys(_SAFETY, 0) for k in _SAFETY}
    for a, b in pairs:
        by_task[a["task"]].append((a, b))
        for row in (a, b):
            by_product[row["arm"]][row["product"]].append(row)
        safety[a["safety"]][b["safety"]] += 1

    arms = {left: _arm([a for a, _ in pairs]), right: _arm([b for _, b in pairs])}
    incomplete = any(v["unavailable"] for v in arms.values())
    paired = _paired(pairs)
    tasks = {key: _task(by_task[key], left, right) for key in sorted(by_task)}
    deltas = [t["paired"]["planned"]["delta"] for t in tasks.values()]
    return {
        "schema": "hisgym-paired-v1",
        "left": left, "right": right, "direction": "right_minus_left",
        "planned": len(pairs), "status": "incomplete" if incomplete else "completed",
        "arms": arms,
        "primary": {
            "estimand": "task_macro_success_per_planned",
            "tasks": len(tasks),
            "left_rate": mean(t["paired"]["planned"]["left_rate"] for t in tasks.values()),
            "right_rate": mean(t["paired"]["planned"]["right_rate"] for t in tasks.values()),
            "delta": mean(deltas),
            "bounds": [mean(t["bounds"][i] for t in tasks.values()) for i in (0, 1)],
            "bootstrap": _bootstrap(deltas, seed, draws, incomplete),
        },
        "paired": paired,
        "conditional_macro": {
            subset: _conditional_macro(tasks, subset) for subset in ("valid", "independent")
        },
        "mcnemar": _mcnemar(paired["planned"], len(tasks), incomplete),
        "safety_pairs_left_by_right": safety,
        "tasks": tasks,
        "products": {
            arm: {key: _arm(group) for key, group in groups.items()}
            for arm, groups in by_product.items()
        },
    }
