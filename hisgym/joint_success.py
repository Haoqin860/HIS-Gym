"""Descriptive consistency on complete product sets and exact profile supports.

Each matched cell contributes one joint outcome even when three products give
rise to three pairwise comparisons. No subset is selected from observed scores.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from statistics import mean

from . import comparisons
from .bundle import require

SCHEMA = "his/joint-success/1"
AXES = ("rq2", "rq3")


def _groups(rows):
    plan = comparisons._schedule(rows, 42, 2)
    cells = comparisons._index(plan)
    strata = Counter((r["track"], r["manual"]) for r in plan)
    clusters = defaultdict(list)
    linked = Counter()
    for axis in AXES:
        for cell in cells[axis].values():
            if len(cell) < 2:
                continue
            group = [cell[k] for k in sorted(cell)]
            a = group[0]
            products = sorted({v["product"] for v in group})
            profiles = sorted({v["profile"] for v in group})
            require(all("/" not in item for item in products), "Ambiguous product code")
            if axis == "rq2":
                require(len(profiles) == 1 and len(products) == len(group), "Incompatible profiles")
                domain = "products" if a["track"] == "native" else "layouts"
                sites = ""
            else:
                require(len(products) == 1 and len(profiles) == len(group), "Incompatible products")
                domain = "six_profiles" if len(profiles) == 6 else "partial_profiles"
                sites = "/".join(f"P{i:02d}" for i in profiles)
            key = (
                a["track"],
                axis,
                "guide" if a["manual"] else "plain",
                domain,
                "/".join(products),
                sites,
                len(group),
            )
            clusters[key].append((a["task"], [r["id"] for r in group]))
            linked[axis, a["track"], a["manual"]] += len(group)
    support = []
    for axis in AXES:
        for (track, manual), n in sorted(strata.items()):
            k = linked[axis, track, manual]
            require(k <= n, "Duplicate set membership")
            support.append(
                dict(
                    track=track,
                    question=axis,
                    guide="guide" if manual else "plain",
                    planned=n,
                    matched=k,
                    unmatched=n - k,
                )
            )
    return plan, support, clusters


def _label(scope):
    return dict(
        zip(("track", "question", "guide", "domain", "products", "profiles", "width"), scope, strict=True)
    )


def design(schedule):
    _, support, clusters = _groups(schedule)
    return dict(
        support=support,
        scopes=[
            dict(
                _label(scope),
                sets=len(units),
                attempts=len(units) * scope[-1],
                tasks=len({task for task, _ in units}),
            )
            for scope, units in sorted(clusters.items())
        ],
    )


def _unit(outcomes, ids):
    rows = [outcomes[k] for k in ids]
    missing = sum(r["score"] is None for r in rows)
    unknown = sum(r["safety"] == "unknown" for r in rows)
    veto = sum(r["safety"] == "violated" for r in rows)
    status = "failed" if veto or any(x["score"] == 0 for x in rows) else "unresolved" if missing else "passed"
    return Counter(
        {
            status: 1,
            "sets": 1,
            "attempts": len(rows),
            "missing": missing,
            "safety_unknown": unknown,
            "vetoes": veto,
            "complete": int(not missing),
        }
    )


def _metrics(per_task):
    n = sum(per_task.values(), Counter())
    task_rates = [
        (r["passed"] / r["sets"], (r["passed"] + r["unresolved"]) / r["sets"]) for r in per_task.values()
    ]
    return dict(
        tasks=len(per_task),
        sets=n["sets"],
        attempts=n["attempts"],
        passed=n["passed"],
        failed=n["failed"],
        unresolved=n["unresolved"],
        complete=n["complete"],
        missing=n["missing"],
        safety_unknown=n["safety_unknown"],
        vetoes=n["vetoes"],
        lower=n["passed"] / n["sets"],
        upper=(n["passed"] + n["unresolved"]) / n["sets"],
        task_lower=mean(x[0] for x in task_rates),
        task_upper=mean(x[1] for x in task_rates),
    )


def summarise(schedule, *arms):
    """Require the full denominator before any grouping, retain unknown outcomes."""
    require(len(arms) in (1, 2), "Expected one or two sealed deployments")
    plan, support, clusters = _groups(schedule)
    names = ("model",) if len(arms) == 1 else ("left", "right")
    totals = []
    tasks = []
    for name, arm in zip(names, arms, strict=True):
        indexed = comparisons._replay(plan, arm)
        for scope, units in sorted(clusters.items()):
            by_task = defaultdict(Counter)
            for task, keys in units:
                by_task[task].update(_unit(indexed, keys))
            label = dict(arm=name, **_label(scope))
            totals.append(dict(label, **_metrics(by_task)))
            tasks.extend(
                dict(label, task=task, **_metrics({task: counts})) for task, counts in sorted(by_task.items())
            )
    return dict(schema=SCHEMA, support=support, totals=totals, tasks=tasks)


COUNTS = (
    "sets",
    "attempts",
    "passed",
    "failed",
    "unresolved",
    "complete",
    "missing",
    "safety_unknown",
    "vetoes",
)
SCOPE = ("track", "question", "guide", "domain", "products", "profiles", "width")


def _prefix(row):
    return tuple(row[k] for k in SCOPE[:3])


def _validate_counts(row):
    n, w, a = row["sets"], row["width"], row["attempts"]
    require(
        all(type(row[k]) is int and row[k] >= 0 for k in COUNTS)
        and type(w) is int
        and 2 <= w <= 6
        and n > 0
        and n * w == a
        and n == row["passed"] + row["failed"] + row["unresolved"]
        and row["passed"] <= row["complete"] <= n - row["unresolved"]
        and n - row["complete"] <= row["missing"] <= (n - row["complete"]) * w
        and row["vetoes"] <= row["failed"] * w
        and row["safety_unknown"] + row["vetoes"] <= a,
        "Invalid joint success counts",
    )


def tables(report, planned, *, paired):
    """Recompute all bounds and reconcile membership before emitting aggregate rows."""
    from .catalog import by_id
    from .rubric import fingerprint

    require(report["schema"] == SCHEMA, "Wrong joint success report")
    arms = ("left", "right") if paired else ("model",)
    coverage = {}
    for s in report["support"]:
        k = _prefix(s)
        require(
            k not in coverage
            and k[0] in {"portable", "native"}
            and k[1] in AXES
            and k[2] in {"plain", "guide"}
            and set(s) == {*SCOPE[:3], "planned", "matched", "unmatched"}
            and all(type(s[t]) is int and s[t] >= 0 for t in ("planned", "matched", "unmatched"))
            and s["planned"] == s["matched"] + s["unmatched"] > 0,
            "Invalid joint support",
        )
        coverage[k] = s
    require(
        all(sum(v["planned"] for k, v in coverage.items() if k[1] == axis) == planned for axis in AXES)
        and all(
            coverage.get((k[0], axis, k[2]), {}).get("planned") == v["planned"]
            for k, v in coverage.items()
            for axis in AXES
        ),
        "Partial joint denominator",
    )
    aggregate = defaultdict(dict)
    count = Counter()
    known = by_id("tasks.csv")
    eligibility = {}
    for r in report["tasks"]:
        arm = r["arm"]
        task = r["task"]
        scope = tuple(r[k] for k in SCOPE)
        require(
            arm in arms and task in known and scope[:3] in coverage and task not in aggregate[arm, scope],
            "Missing or duplicate joint cell",
        )
        _validate_counts(r)
        products = r["products"].split("/")
        available = (
            {"ledger", "tree"} if r["track"] == "portable" else {"gnuhealth", "marley", "openhospital"}
        )
        require(
            products == sorted(set(products)) and set(products) <= available, "Wrong deployment membership"
        )
        if r["question"] == "rq2":
            require(
                r["domain"] == ("layouts" if r["track"] == "portable" else "products")
                and len(products) == r["width"]
                and r["profiles"] == "",
                "Wrong cross-product scope",
            )
        else:
            sites = r["profiles"].split("/")
            require(
                len(products) == 1
                and sites == sorted(set(sites))
                and len(sites) == r["width"]
                and set(sites) <= {f"P{p:02d}" for p in range(1, 7)}
                and r["domain"] == ("six_profiles" if len(sites) == 6 else "partial_profiles"),
                "Wrong profile scope",
            )
        c = Counter({k: r[k] for k in COUNTS})
        check = dict(arm=arm, task=task, **_label(scope), **_metrics({task: c}))
        require(fingerprint(check) == fingerprint(r), "Unverified task rate")
        aggregate[arm, scope][task] = c
        count[arm, scope[:3]] += r["attempts"]
        eligibility[arm, scope, task] = r["sets"]
    require(
        all(count[a, k] == v["matched"] for k, v in coverage.items() for a in arms)
        and all(eligibility.get((a, s, t)) == n for (_, s, t), n in eligibility.items() for a in arms),
        "Mismatched planned memberships",
    )
    totals = [dict(arm=a, **_label(scope), **_metrics(aggregate[a, scope])) for a, scope in sorted(aggregate)]
    require(fingerprint(totals) == fingerprint(report["totals"]), "Inconsistent joint summaries")
    return dict(joint_support=report["support"], joint_success=totals, joint_tasks=report["tasks"])
