"""Descriptive reliability across distinct hospitals, deployments and products.

Within a question, enumerate every unordered pair of represented contexts.
Conditional on a pair, average the Cartesian product of observed outcomes.
No independent repeats, extra GUI trials or new points are assumed.
"""

from __future__ import annotations
from itertools import combinations
from math import comb, isclose
from statistics import fmean
from .bundle import require
from . import catalog as blueprint

AXES = {"site": (), "deployment": ("site",), "product": ("deployment", "site")}
EXPECTED = {"site": (186, 9604, 1542), "deployment": (42, 199, 767), "product": (42, 167, 767)}


def population(rows):
    data = {}
    for axis in AXES:
        groups = blueprint.group(rows, ("task",))
        sizes = [(len({r[axis] for r in g}), len(g)) for g in groups.values()]
        selected = [(n, k) for n, k in sizes if n >= 2]
        total = (len(selected), sum(comb(n, 2) for n, k in selected), sum(k for n, k in selected))
        require(total == EXPECTED[axis], "Unexpected set of eligible pairs")
        data[axis] = dict(zip(("tasks", "pairs", "conditions"), total, strict=True))
    return data


def value(rows, path, metric):
    if not path:
        return fmean(r[metric] for r in rows)
    return fmean(value(q, path[1:], metric) for q in blueprint.group(rows, path[:1]).values())


def question(group, axis):
    contexts = blueprint.group(group, (axis,))
    require(
        len(contexts) >= 2 and len({r["task"] for r in group}) == 1,
        "Distinct contexts of one task required",
    )
    levels = AXES[axis]
    observed = sum(r["score"] is not None for r in group)
    missed = len(group) - observed

    def mean(k):
        xs = [value(g, levels, k) for g in contexts.values()]
        return fmean(xs), fmean(a * b for a, b in combinations(xs, 2))

    lo, bothlo = mean("success_floor")
    hi, bothhi = mean("success_ceiling")
    require(
        0 <= bothlo <= bothhi <= 1 and bothlo <= lo + 1e-12 and bothhi <= hi + 1e-12,
        "Inconsistent pair bounds",
    )

    def clamp(x):
        return max(0.0, min(1.0, x))

    # Exactly one = E[x(1-y)+y(1-x)]. Do not estimate from incomplete cells.
    return dict(
        axis=axis,
        task=group[0]["task"],
        contexts=len(contexts),
        pairs=comb(len(contexts), 2),
        conditions=len(group),
        missing=missed,
        surfaces=len({r["surface"] for r in group}),
        entry_points=len({r["entry_point"] for r in group}),
        single=None if missed else lo,
        single_floor=lo,
        single_ceiling=hi,
        both=None if missed else bothlo,
        both_floor=bothlo,
        both_ceiling=bothhi,
        one_only=None if missed else clamp(2 * (lo - bothlo)),
        neither=None if missed else clamp(1 - 2 * lo + bothlo),
    )


def assemble(rows):
    tasks = blueprint.group(rows, ("task",))
    report = population(rows)
    table = []
    for axis, block in report.items():
        g = [
            question(group, axis)
            for _, group in sorted(tasks.items())
            if len({r[axis] for r in group}) >= 2
        ]
        missing = sum(x["missing"] for x in g)
        require(
            sum(r["pairs"] for r in g) == block["pairs"]
            and sum(r["conditions"] for r in g) == block["conditions"]
            and len(g) == block["tasks"],
            "Broken question weights",
        )
        eligible = 0
        for item in g:
            if not item["missing"]:
                eligible += 1
                require(
                    isclose(item["both"] + item["one_only"] + item["neither"], 1.0, abs_tol=1e-12),
                    "Pair fractions do not sum to one",
                )
        block.update(
            missing=missing,
            complete_tasks=eligible,
            mixed_surfaces=sum(x["surfaces"] > 1 for x in g),
            varied_entry_points=sum(x["entry_points"] > 1 for x in g),
        )
        for key in (
            "single_floor",
            "single_ceiling",
            "both_floor",
            "both_ceiling",
            "single",
            "both",
            "one_only",
            "neither",
        ):
            block[key] = None if any(q[key] is None for q in g) else fmean(q[key] for q in g)
        table.extend(g)
    return report, table


def compare(left, right, draws):
    from .metrics import interval

    x, xs = assemble(left)
    y, ys = assemble(right)
    stats = {}
    for axis in AXES:
        a = {r["task"]: r for r in xs if r["axis"] == axis}
        b = {r["task"]: r for r in ys if r["axis"] == axis}
        require(a.keys() == b.keys(), "Consistency comparison needs identical tasks")
        missing = x[axis]["missing"] or y[axis]["missing"]
        lower = [b[k]["both_floor"] - a[k]["both_ceiling"] for k in a]
        upper = [b[k]["both_ceiling"] - a[k]["both_floor"] for k in a]
        stats[axis] = dict(
            tasks=len(a),
            floor=fmean(lower),
            ceiling=fmean(upper),
            difference=None if missing else fmean(lower),
            paired_95=None if missing else interval(lower, draws),
        )
    return stats
