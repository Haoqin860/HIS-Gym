"""Pre-outcome native task groups and a secondary whole-group bootstrap.

The primary estimator, original contrasts, denominators, missing-outcome
bounds and task-level intervals are never edited. This module reads only the
registered task membership and existing task-level aggregates.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from math import fsum, isclose, isfinite
from random import Random
from statistics import mean, quantiles

from . import qualification
from .bundle import require
from .rubric import fingerprint

SCHEMA = "his/native-event-sensitivity/1"
SINGLE = "hisgym-comparisons-v1"
DUAL = "hisgym-model-comparisons-v1"
QUESTIONS = ("rq2", "rq3", "rq3_supplementary", "rq4")
FIELDS = (
    "track",
    "manual",
    "product",
    "left_product",
    "right_product",
    "left_profile",
    "right_profile",
    "reference",
)


def design(cases):
    """Group all task IDs connected by a nonempty same-site event witness."""
    edges = defaultdict(set)
    adjacency = {}
    covered = Counter()
    for item in cases.values():
        task = item["task"]
        adjacency.setdefault(task, set())
        if key := item.get("events_sha256"):
            edges[item["product"], item["site"], key].add(task)
            covered[task] += 1
    shared = Counter()
    for tasks in edges.values():
        if len(tasks) > 1:
            shared.update(tasks)
            for task in tasks:
                adjacency[task].update(tasks - {task})
    # A task can link disjoint collections on separate sites. Solve this
    # once for the whole registered release, before selecting subgroups.
    member = {}
    for task in sorted(adjacency):
        if task not in member:
            waiting = [task]
            while waiting:
                nxt = waiting.pop()
                if nxt not in member:
                    member[nxt] = task
                    waiting.extend(adjacency[nxt])
    sizes = Counter(member.values())
    rows = [
        dict(
            task=t,
            group=member[t],
            group_tasks=sizes[member[t]],
            witnessed_conditions=covered[t],
            shared_witnesses=shared[t],
        )
        for t in sorted(member)
    ]
    summary = dict(
        rule="same_product_site_and_event_sha256_transitive",
        tasks=len(member),
        groups=len(sizes),
        linked_tasks=sum(n for n in sizes.values() if n > 1),
        multi_task_groups=sum(n > 1 for n in sizes.values()),
        shared_witnesses=sum(len(v) > 1 for v in edges.values()),
        tasks_without_event_digest=sum(covered[t] == 0 for t in member),
        membership_sha256=fingerprint(rows),
    )
    return summary, rows


def interval(values, membership, *, incomplete, seed, draws):
    """Use the ratio of sampled task sums to sampled task counts.

    A draw of a three-task component carries three contributions even if
    another component has just one. Within a contrast retain only the tasks
    in that contrast, but never split a predeclared group.
    """
    require(
        type(draws) is int and draws >= 2 and type(seed) is int and type(incomplete) is bool,
        "Invalid group sampling settings",
    )
    require(
        values
        and values.keys() <= membership.keys()
        and all(type(v) in (int, float) and isfinite(v) and -1 <= v <= 1 for v in values.values()),
        "Invalid group contributions",
    )
    groups = defaultdict(list)
    for task in sorted(values):
        groups[membership[task]].append(values[task])
    cells = [(fsum(vals), len(vals)) for vals in groups.values()]
    n = len(cells)
    estimate = mean(values.values())
    limits = []
    result = dict(
        method="whole_event_component_task_ratio_percentile",
        seed=seed,
        draws=draws,
        estimate=estimate,
        tasks=len(values),
        groups=n,
        multi_task_groups=sum(size > 1 for _, size in cells),
        largest_group=max(size for _, size in cells),
        ci95=None,
        leave_one_group_out_range=None,
        limitations=limits,
    )
    if incomplete:
        limits.append("incomplete_schedule_descriptive_only")
    if n < 2:
        limits.append("single_group")
        return result
    if n < 10:
        limits.append("few_groups")
    leave_out = [
        mean(value for task, value in values.items() if membership[task] != group) for group in groups
    ]
    result["leave_one_group_out_range"] = [min(leave_out), max(leave_out)]
    if len({total / size for total, size in cells}) == 1:
        limits.append("no_between_group_variation")
        result["ci95"] = [estimate, estimate]
        return result
    rng = Random(seed)
    estimates = []
    for _ in range(draws):
        chosen = rng.choices(cells, k=n)
        estimates.append(fsum(total for total, size in chosen) / sum(size for total, size in chosen))
    cuts = quantiles(estimates, n=40, method="inclusive")
    result["ci95"] = [cuts[0], cuts[-1]]
    return result


def _row(question, level, detail, stats, *, member, seed, draws):
    scope = {k: detail[k] for k in FIELDS if k in detail}
    tasks = stats["tasks"]
    require(scope.get("track") == "native" and tasks, "Expected native task support")
    if question == "rq1":
        values = {k: v["success_per_planned"] for k, v in tasks.items()}
        incomplete = stats["unresolved"] > 0
        expected = stats["task_macro"]
        planned = sum(t["planned"] for t in tasks.values())
        measure = "task_macro"
    else:
        values = {k: v["paired"]["planned"]["delta"] for k, v in tasks.items()}
        incomplete = stats["status"] == "incomplete"
        expected = stats["primary"]["delta"]
        planned = sum(t["paired"]["planned"]["pairs"] for t in tasks.values())
        measure = "right_minus_left"
        require(
            stats["primary"]["tasks"] == len(values)
            and stats["direction"] == "right_minus_left"
            and stats["primary"]["bootstrap"]["seed"] == seed
            and stats["primary"]["bootstrap"]["draws"] == draws,
            "Grouped contrast mismatch",
        )
    sample = interval(values, member, incomplete=incomplete, seed=seed, draws=draws)
    require(
        planned == stats["planned"] and isclose(sample["estimate"], expected, rel_tol=0, abs_tol=1e-14),
        "Grouped check changed the primary estimate",
    )
    return dict(
        question=question,
        level=level,
        scope=scope,
        measure=measure,
        planned=planned,
        incomplete=incomplete,
        **sample,
    )


def review(analysis, *, seed=42, draws=10_000):
    """Use only after the complete study and all outcomes have been verified."""
    require(analysis["schema"] in (SINGLE, DUAL), "Invalid analysis")
    definition, rows = design(qualification.inventory())
    options = dict(member={row["task"]: row["group"] for row in rows}, seed=seed, draws=draws)
    records = []
    single = analysis["schema"] == SINGLE
    if single:
        require(
            sum(d["summary"]["planned"] for d in analysis["rq1"]) == analysis["planned"],
            "Missing native marginal",
        )
        for d in analysis["rq1"]:
            records.append(_row("rq1", "track", d, d["summary"], **options))
            require(
                sum(x["planned"] for x in d["products"].values()) == d["summary"]["planned"],
                "Missing product marginal",
            )
            for name, stats in sorted(d["products"].items()):
                records.append(_row("rq1", "product", dict(d, product=name), stats, **options))
    for q in QUESTIONS if single else ("models",):
        rows = analysis["pooled"][q] if single else analysis["pooled"]
        wanted = analysis["coverage"][q]["pairs"] if single else analysis["planned"]
        require(sum(d["analysis"]["planned"] for d in rows) == wanted, "Missing native contrast")
        for d in rows:
            records.append(_row(q, "pooled", d, d["analysis"], **options))
    require(records, "No registered contrasts or marginals")
    return dict(schema=SCHEMA, design=definition, records=records)
