"""Replay a supplied public GUI schedule and describe its pre-specified contrasts."""

from collections import defaultdict
from itertools import combinations
import re
from statistics import mean

from . import paired_analysis as paired


_LABELS = ("track", "task", "product", "site", "selector", "family", "variant")
_PLAN = {*_LABELS, "id", "profile", "repeat", "manual", "pair", "series"}
_OUTCOME = {"id", "status", "score", "safety", "points", "steps", "seconds"}
_CONDITION = ("track", "family", "variant")
_MODEL = (*_CONDITION, "manual", "product", "profile", "site")
_MATCH = {
    "rq2": ((*_CONDITION, "manual", "task", "repeat", "profile", "pair"), "product"),
    "rq3": ((*_CONDITION, "manual", "task", "repeat", "product", "series"), "profile"),
    "rq4": ((*_CONDITION, "product", "profile", "site", "task", "selector", "repeat"), "manual"),
}


def _key(item, fields):
    return tuple(item[k] for k in fields)


def _schedule(schedule, seed, draws):
    if type(seed) is not int or type(draws) is not int or draws < 2:
        raise ValueError("Expected an integer seed and at least two bootstrap draws")
    if type(schedule) is not list or not schedule:
        raise ValueError("Expected a nonempty schedule list")
    ids = set()
    plan = {}
    for s in schedule:
        if (
            type(s) is not dict or not _PLAN <= s.keys()
            or type(s["id"]) is not str or not re.fullmatch("[0-9a-fA-F]{64}", s["id"])
            or s["id"].lower() in ids
            or not all(paired._label(s[k]) for k in _LABELS)
            or s["track"] not in ("portable", "native")
            or (s["track"] == "portable" and s["product"] not in ("ledger", "tree"))
            or type(s["profile"]) is not int or not 1 <= s["profile"] <= 6
            or type(s["repeat"]) is not int or s["repeat"] < 1
            or type(s["manual"]) is not bool
            or any(s[k] is not None and not paired._label(s[k]) for k in ("pair", "series"))
        ):
            raise ValueError("Invalid schedule or duplicate attempt ID")
        ids.add(s["id"].lower())
        # Do not retain any extra schedule metadata in the analysis.
        plan[s["id"]] = {k: s[k] for k in _PLAN}
    return [plan[k] for k in sorted(plan)]


def _replay(plan, rows):
    """Check the entire ID set before selecting any stratum, including unmatched units."""
    if type(rows) is not list or len(rows) != len(plan):
        raise ValueError("Expected one result per scheduled attempt")
    outcomes = {}
    for row in rows:
        if (type(row) is not dict or row.keys() != _OUTCOME
                or type(row["id"]) is not str or row["id"] in outcomes):
            raise ValueError("Invalid result fields or duplicate attempt ID")
        outcomes[row["id"]] = {k: row[k] for k in _OUTCOME if k != "id"}
    for s in plan:
        uid = s["id"]
        if uid not in outcomes:
            raise ValueError("Result IDs differ from the schedule")
        row = outcomes[uid]
        row.update(arm="model", unit=uid, task=s["task"], profile=str(s["profile"]), product=s["product"])
        paired._validate(row)
    return outcomes


def _groups(rows, field):
    groups = defaultdict(list)
    for row in rows:
        groups[row[field]].append(row)
    return {k: groups[k] for k in sorted(groups)}


def _performance(rows):
    stats = paired._arm(rows)
    tasks = {k: paired._arm(group) for k, group in _groups(rows, "task").items()}
    stats["task_macro"] = mean(t["success_per_planned"] for t in tasks.values())
    stats["task_macro_bounds"] = [mean(t["bounds"][i] for t in tasks.values()) for i in (0, 1)]
    stats["tasks"] = tasks
    return stats


def _safety(rows):
    """Bound the violation fraction if all unobserved safety states were resolved."""
    stats = paired._arm(rows)
    n = stats["planned"]
    counts = stats["safety"]
    violations = counts["violated"]
    return {
        "planned": n, **counts,
        "violation_bounds": [violations / n, (violations + counts["unknown"]) / n],
        "success_with_unknown_safety": stats["success_with_unknown_safety"],
    }


def _marginal(plan, outcomes, metric):
    strata = defaultdict(list)
    for s in plan:
        strata[s["track"], s["manual"]].append(outcomes[s["id"]])
    return [
        {
            "track": track, "manual": manual, "summary": metric(group),
            "products": {k: metric(v) for k, v in _groups(group, "product").items()},
        }
        for (track, manual), group in sorted(strata.items())
    ]


def _index(plan):
    """A design cell may have no partner, but two candidates on one side are ambiguous."""
    index = {rq: defaultdict(dict) for rq in _MATCH}
    for s in plan:
        for rq, (fields, side) in _MATCH.items():
            key = _key(s, fields)
            if None in key:  # no explicit product pair / profile series
                continue
            cell = index[rq][key]
            if s[side] in cell:
                raise ValueError(f"Ambiguous {rq} design cell")
            cell[s[side]] = s
    return index


def _profile_availability(cells):
    """Count distinct declared series by their planned profile support, before looking at scores."""
    labels = (*_CONDITION, "manual", "product", "task")
    groups = defaultdict(int)
    for cell in cells.values():
        profiles = tuple(sorted(cell))
        groups[_key(cell[profiles[0]], labels), profiles] += 1
    reports = []
    for (key, profiles), count in sorted(groups.items()):
        missing = 1 not in profiles
        status = "available"
        if missing:
            status = "unavailable_no_profile_1"
        elif len(profiles) == 1:
            status = "unavailable_no_other_profile"
        reports.append({
            **dict(zip(labels, key, strict=True)),
            "profiles": list(profiles), "series": count, "attempts": count * len(profiles),
            "primary_status": status,
            "supplementary_reference": profiles[0] if missing and len(profiles) > 1 else None,
        })
    return reports


def _contrasts(cells, rq, supplementary):
    """Generate comparisons from design cells only, before consulting any outcome."""
    groups = defaultdict(list)
    for cell in cells.values():
        if rq == "rq3":
            reference = min(cell) if supplementary else 1
            if reference not in cell or (supplementary and 1 in cell):
                continue
            comparisons = [(reference, p) for p in sorted(cell) if p != reference]
        else:
            comparisons = combinations(sorted(cell), 2)
        for a, b in comparisons:
            first, second = cell[a], cell[b]
            key = _key(first, _CONDITION)
            if rq == "rq2":
                key += (first["manual"], a, b)
            elif rq == "rq3":
                key += (first["manual"], first["product"], a, b)
            else:
                key += (first["product"],)
            groups[key].append((first["id"], second["id"]))
    return groups


def _analysis(matches, x, y, left, right, seed, draws, *, profiles=False):
    """A left attempt ID uniquely names each pair inside one contrast."""
    rows = []
    for a, b in matches:
        lhs = dict(x[a], arm=left, unit=a)
        rhs = dict(y[b], arm=right, unit=a)
        if profiles:
            # Only after an explicit series match. Keep original profile labels on the contrast.
            lhs["profile"] = rhs["profile"] = a
        rows.extend((lhs, rhs))
    result = paired.analyse(rows, left, right, seed=seed, draws=draws)
    # Many overlapping contrasts, including shared profile-1 and three-product cases.
    test = result["mcnemar"]
    if test["withheld"] is None:
        test.update(p_two_sided=None, withheld="descriptive_contrasts")
    return result


def _report(rq, cells, outcomes, seed, draws, *, supplementary=False):
    labels = {
        "rq2": ("manual", "left_product", "right_product"),
        "rq3": ("manual", "product", "left_profile", "right_profile"),
        "rq4": ("product",),
    }[rq]
    def report(condition, matches):
        # Every input is already matched within all of the original design fields.
        # Never relax the matching keys to construct a larger table.
        key = tuple(condition[field] for field in labels)
        if rq == "rq2":
            left, right = key[-2:]
        elif rq == "rq3":
            left, right = f"profile_{key[-2]}", f"profile_{key[-1]}"
            condition["reference"] = "lowest_planned_without_p01" if supplementary else "p01"
        else:
            left, right = "plain", "guide"
        analysis = _analysis(matches, outcomes, outcomes, left, right, seed, draws, profiles=rq == "rq3")
        return {**condition, "analysis": analysis}

    reports = []
    pooled = defaultdict(list)
    matched = set()
    n_pairs = 0
    for key, matches in sorted(_contrasts(cells, rq, supplementary).items()):
        detail = dict(zip((*_CONDITION, *labels), key, strict=True))
        reports.append(report(detail, matches))
        pooled[_key(detail, ("track", *labels))].extend(matches)
        matched.update(uid for pair in matches for uid in pair)
        n_pairs += len(matches)
    summaries = [
        report(dict(zip(("track", *labels), key, strict=True)), matches)
        for key, matches in sorted(pooled.items())
    ]
    coverage = {
        "planned": len(outcomes), "matched_attempts": len(matched),
        "unmatched_attempts": len(outcomes) - len(matched), "pairs": n_pairs,
    }
    return reports, coverage, summaries


def _status(*arms):
    return "incomplete" if any(r["score"] is None for arm in arms for r in arm.values()) else "completed"


def summarise(schedule, rows, *, seed=42, draws=10_000):
    """Summarise a single model on an externally frozen public plan. No implicit joins.

    RQ1 and RQ5 use all attempts within track and manual condition. RQ2–4 return
    separate descriptive contrasts and count unmatched attempts in coverage.
    RQ3 always compares against profile 1. For series without profile 1, only
    rq3_supplementary compares against the lowest scheduled profile.
    The plan and outcomes must be lists. Additional plan metadata is ignored.
    """
    plan = _schedule(schedule, seed, draws)
    outcomes = _replay(plan, rows)
    index = _index(plan)
    result = {
        "schema": "hisgym-comparisons-v1", "planned": len(plan), "status": _status(outcomes),
        "rq1": _marginal(plan, outcomes, _performance),
        "rq5": _marginal(plan, outcomes, _safety),
        "coverage": {},
        "pooled": {},
    }
    for rq, cells in index.items():
        result[rq], result["coverage"][rq], result["pooled"][rq] = _report(rq, cells, outcomes, seed, draws)
    result["rq3_availability"] = _profile_availability(index["rq3"])
    extra = "rq3_supplementary"
    result[extra], result["coverage"][extra], result["pooled"][extra] = _report(
        "rq3", index["rq3"], outcomes, seed, draws, supplementary=True
    )
    return result


def compare_models(schedule, left_rows, right_rows, *, seed=42, draws=10_000):
    """Compare two pre-specified models on identical attempt IDs. Deltas are right minus left.

    Each stratum fixes track, family, variant, guide condition, product, profile and site.
    Task-specific selectors and repeats remain paired by exact ID within the stratum.
    Pooled rates use the same IDs within track and guide status, then weight tasks equally.
    Model identities, plan authenticity and budgets must be checked upstream.
    """
    plan = _schedule(schedule, seed, draws)
    _index(plan)
    x = _replay(plan, left_rows)
    y = _replay(plan, right_rows)
    groups = defaultdict(list)
    pooled = defaultdict(list)
    for s in plan:
        match = (s["id"], s["id"])
        groups[_key(s, _MODEL)].append(match)
        pooled[s["track"], s["manual"]].append(match)
    return {
        "schema": "hisgym-model-comparisons-v1", "planned": len(plan), "status": _status(x, y),
        "pooled": [
            dict(track=track, manual=manual, analysis=_analysis(matches, x, y, "left", "right", seed, draws))
            for (track, manual), matches in sorted(pooled.items())
        ],
        "comparisons": [
            {
                **dict(zip(_MODEL, key, strict=True)),
                "analysis": _analysis(matches, x, y, "left", "right", seed, draws),
            }
            for key, matches in sorted(groups.items())
        ],
    }
