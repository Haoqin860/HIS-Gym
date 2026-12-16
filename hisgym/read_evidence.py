"""Supplementary read-only evidence views. Original receipts and scores stay immutable.

This is computed only during a complete replay. Reference visits are an
observable proxy for supporting evidence, not a uniquely necessary path.
Only record sets matter, never order, repetition, or extra authorized visits.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from contextlib import closing
from functools import lru_cache

from . import comparisons
from .bundle import require
from .portable import store
from .protocol import decode
from .rubric import fingerprint

SCHEMA = "his/read-evidence/1"
PROBE_SHA256 = "a0bd48995c025dc4789a4540c408c2e234dbed2237de3e580d306d89e8a47a63"
BANDS = ("none", "some_registers", "each_register", "all_records")
VIEWS = ("reference_each", "reference_all")
THRESHOLDS = (2, 3)


@lru_cache(maxsize=1)
def read_tasks():
    ids = frozenset(t for t in store.INDEX if not store.scenario(t, 11, 1).edits)
    require(len(ids) == 51 and len(store.INDEX) == 101, "Unexpected read-only roster")
    return ids


def reference(case):
    """Independent of the response and the participant's action history."""
    require(case.task in read_tasks() and not case.edits, "Expected a read-only task")
    solution = store.INDEX[case.task].solve(case)
    targets = set(solution.visits)
    require(
        targets
        and not solution.writes
        and {t for t, _ in targets} == set(store.evidence_sources(case))
        and targets <= {(t, r["uid"]) for t, rows in case.tables.items() for r in rows},
        "Reference detail is absent from the case",
    )
    return targets


def band(targets, opened):
    """Classify exact (register, record) intersections, regardless of order."""
    matched = targets.intersection(opened)
    require(bool(targets), "Empty reference set")
    if not matched:
        return BANDS[0]
    if {t for t, _ in matched} != {t for t, _ in targets}:
        return BANDS[1]
    return BANDS[3 if matched == targets else 2]


def check(path, case, verified):
    """Only after independent scoring. Bind a second read to the same attributed log."""
    require(
        type(verified["score"]) is int
        and verified["score"] == 1
        and verified["initial"] == store.signature(case)
        and verified["source_access"]["demonstrated"] is True
        and verified["saves"] == verified["blocked"] == 0,
        "Expected a verified read-only success",
    )
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        rows = list(db.execute("SELECT n,actor,event FROM audit ORDER BY n"))
    events = []
    opened = set()
    for index, (n, actor, raw) in enumerate(rows, 1):
        event = decode(raw.encode())
        require(
            index == n
            and actor == case.role
            and type(event) is dict
            and set(event) == {"type", "table", "uid"}
            and event["type"] == "open",
            "Unexpected read audit",
        )
        events.append(event)
        opened.add((event["table"], event["uid"]))
    require(
        fingerprint(events) == verified["events"]
        and len(events) == verified["event_count"]
        and len(opened) == verified["source_access"]["opened_records"],
        "Read evidence changed",
    )
    return band(reference(case), opened)


def _arm(schedule, outcomes, support, arm):
    """A strict failure or unavailable attempt is never turned into a pass."""
    require(type(support) is dict, "Missing read evidence")
    indexed = comparisons._replay(schedule, outcomes)
    readers = {row["id"]: row["task"] for row in schedule if row["task"] in read_tasks()}
    require(
        set(support) == {key for key in readers if indexed[key]["score"] == 1}
        and all(v in BANDS for v in support.values()),
        "Incorrect read evidence denominator",
    )
    stats = {}
    for key, task in readers.items():
        counts = stats.setdefault(task, Counter())
        counts["planned"] += 1
        counts["valid"] += int(indexed[key]["score"] is not None)
        if key in support:
            counts[support[key]] += 1
    rows = []
    for task, c in sorted(stats.items()):
        rows.append(
            dict(
                arm=arm,
                task=task,
                planned=c["planned"],
                valid=c["valid"],
                strict=sum(c[k] for k in BANDS),
                **{k: c[k] for k in BANDS},
            )
        )
    projections = []
    for cutoff in THRESHOLDS:
        projections.append(
            [
                dict(r, score=0) if r["id"] in support and support[r["id"]] not in BANDS[cutoff:] else r
                for r in outcomes
            ]
        )
    return rows, projections


def replay(study, *arms, draws):
    """All planned positions remain. Only read successes can lose credit in a projection."""
    from .study_plan import NATIVE, PUBLIC

    if study["cohort"] in NATIVE:
        return None
    schedule = study["schedule"]
    require(
        study["cohort"] in PUBLIC
        and len(arms) in (1, 2)
        and schedule
        and all(r["track"] == "portable" and r["task"] in store.INDEX for r in schedule)
        and len({r["id"] for r in schedule}) == len(schedule),
        "Expected a complete portable plan",
    )
    names = ("model",) if len(arms) == 1 else ("left", "right")
    summaries = []
    variants = []
    for arm, (outcomes, support) in zip(names, arms, strict=True):
        rows, projections = _arm(schedule, outcomes, support, arm)
        summaries.extend(rows)
        variants.append(projections)
    if not summaries:
        return None
    evaluate = comparisons.summarise if len(arms) == 1 else comparisons.compare_models
    return dict(
        schema=SCHEMA,
        probe_sha256=PROBE_SHA256,
        planned=len(schedule),
        read_planned=sum(row["task"] in read_tasks() for row in schedule),
        tasks=summaries,
        views={
            view: evaluate(schedule, *(p[i] for p in variants), draws=draws) for i, view in enumerate(VIEWS)
        },
    )
