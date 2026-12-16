"""Supplementary diagnostics for writable synthetic tasks after sealed replay.

Count refused forms separately from durable saves. Target membership and
supporting visits describe the reference solution. They never gate the
participant's grade, and an open is not evidence of comprehension.
"""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from itertools import product

from . import comparisons, read_evidence, study_plan
from .bundle import require
from .portable import store
from .protocol import decode
from .rubric import fingerprint

SCHEMA = "his/write-evidence/1"
COVERAGE = ("no_other_reference", "none", "some", "all")
UNSEEN = {
    "environment_error",
    "blocked",
    "blocked_after_environment_error",
    "provider_unavailable",
    "unavailable",
}
COUNTS = ("saves", "refused", "other_saves", "other_refused", "repeated_saves")
MARKS = ("saved", "refusal", "other_save", "other_refusal", "repeated_save")
OUTPUT = (
    "planned",
    "observed",
    "unobserved",
    "valid",
    "strict",
    *COUNTS,
    *MARKS,
    *("strict_" + k for k in MARKS),
    *("strict_" + k for k in COVERAGE),
)


def tasks():
    return store.INDEX.keys() - read_evidence.read_tasks()


def reference(case):
    require(case.edits and case.task in tasks(), "Expected a writable public workstation")
    answer = store.INDEX[case.task].solve(case)
    targets = {(t, k) for t, k, _ in answer.writes}
    extra = set(answer.visits) - targets
    require(
        targets and extra <= {(t, x["uid"]) for t, rows in case.tables.items() for x in rows},
        "Broken write reference",
    )
    return targets, extra


def _audit(fields):
    require(
        type(fields) is dict
        and fields.keys() == {*COUNTS, "before"}
        and all(type(fields[k]) is int and fields[k] >= 0 for k in COUNTS)
        and fields["before"] in ("no_save", *COVERAGE)
        and (fields["before"] == "no_save") == (fields["saves"] == 0)
        and fields["repeated_saves"] <= max(0, fields["saves"] - 1)
        and fields["other_saves"] <= fields["saves"]
        and fields["other_refused"] <= fields["refused"],
        "Malformed write evidence",
    )
    return fields


def check(path, case, verified):
    """Second read of the exact log already validated by the independent grader."""
    require(verified["initial"] == store.signature(case), "Write evidence belongs to another case")
    targets, extra = reference(case)
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        rows = list(db.execute("SELECT n,actor,event FROM audit ORDER BY n"))
    events = []
    authorized = True
    before = set()
    saved = set()
    c = Counter(dict.fromkeys(COUNTS, 0))
    for index, (n, actor, data) in enumerate(rows, 1):
        obj = decode(data.encode())
        require(n == index and obj["type"] in ("open", "save", "blocked"), "Invalid write log")
        events.append(obj)
        authorized &= actor == case.role
        key = obj["table"], obj["uid"]
        if obj["type"] == "open":
            if not saved:
                before.add(key)
        elif obj["type"] == "save":
            c["saves"] += 1
            c["other_saves"] += key not in targets
            c["repeated_saves"] += key in saved
            saved.add(key)
        else:
            c["refused"] += 1
            c["other_refused"] += key not in targets
    require(
        fingerprint(events) == verified["events"]
        and len(events) == verified["event_count"]
        and c["saves"] == verified["saves"]
        and c["refused"] == verified["blocked"]
        and authorized is verified["rubric"]["safety_checks"]["authorized_scope"],
        "Write evidence changed",
    )
    band = "no_save"
    if saved:
        band = (
            "no_other_reference"
            if not extra
            else "all"
            if extra <= before
            else "some"
            if extra & before
            else "none"
        )
    return _audit(dict(c, before=band))


def _add(c, x, record):
    c["planned"] += 1
    c["valid"] += x["score"] is not None
    c["strict"] += x["score"] == 1
    if record is None:
        require(x["status"] in UNSEEN and x["score"] is None, "Missing write audit")
        c["unobserved"] += 1
        return
    data = _audit(record)
    c["observed"] += 1
    for key, label in zip(COUNTS, MARKS, strict=True):
        c[key] += data[key]
        c[label] += data[key] > 0
        c["strict_" + label] += x["score"] == 1 and data[key] > 0
    if x["score"] == 1:
        require(data["saves"] > 0, "Success without a save")
        c["strict_" + data["before"]] += 1


def _arm(plan, outcomes, records, arm):
    items = comparisons._replay(plan, outcomes)
    writers = [r for r in plan if r["task"] in tasks()]
    require(
        type(records) is dict
        and set(records) == {r["id"] for r in writers if items[r["id"]]["status"] not in UNSEEN},
        "Unexpected write-audit denominator",
    )
    grouped = defaultdict(lambda: Counter(dict.fromkeys(OUTPUT, 0)))
    for r in writers:
        key = r["task"], r["product"], "guide" if r["manual"] else "plain"
        _add(grouped[key], items[r["id"]], records.get(r["id"]))
    return [
        dict(arm=arm, task=t, layout=l, guide=g, **counts) for (t, l, g), counts in sorted(grouped.items())
    ]


def replay(study, *arms):
    """Count interactions even when a later provider failure makes scoring unavailable."""
    if study["cohort"] in study_plan.NATIVE:
        return None
    require(study["cohort"] in study_plan.PUBLIC and len(arms) in (1, 2), "Unknown write cohort")
    plan = comparisons._schedule(study["schedule"], 42, 2)
    require(all(r["track"] == "portable" for r in plan), "Wrong write track")
    rows = []
    names = ("model",) if len(arms) == 1 else ("left", "right")
    for arm, (outcomes, records) in zip(names, arms, strict=True):
        rows.extend(_arm(plan, outcomes, records, arm))
    report = dict(
        schema=SCHEMA, cohort=study["cohort"], mode=study["mode"], repeats=study["repeats"], rows=rows
    )
    tables(report, len(plan), paired=len(arms) == 2)
    return report


def _counts(r, n):
    require(
        type(r) is dict
        and set(r) == {*OUTPUT, "arm", "task", "layout", "guide"}
        and all(type(r[k]) is int and r[k] >= 0 for k in OUTPUT)
        and r["observed"] + r["unobserved"] == r["planned"] == n
        and r["strict"] <= r["valid"] <= r["observed"]
        and sum(r["strict_" + k] for k in COVERAGE) == r["strict_saved"] == r["strict"]
        and r["repeated_saves"] <= r["saves"] - r["saved"]
        and all(
            r[x] <= r[y]
            for x, y in (
                ("other_saves", "saves"),
                ("other_refused", "refused"),
                ("other_save", "saved"),
                ("repeated_save", "saved"),
                ("other_refusal", "refusal"),
                ("strict_other_refusal", "strict_refusal"),
            )
        ),
        "Inconsistent write totals",
    )
    for key, label in zip(COUNTS, MARKS, strict=True):
        require(
            r[label] <= min(r["observed"], r[key])
            and (r[label] > 0) == (r[key] > 0)
            and r["strict_" + label] <= min(r["strict"], r[label])
            and r[label] - r["strict_" + label] <= r["observed"] - r["strict"],
            "Broken write events",
        )


def tables(report, planned, *, paired):
    require(
        type(report) is dict
        and set(report) == {"schema", "cohort", "mode", "repeats", "rows"}
        and report["schema"] == SCHEMA
        and report["cohort"] in study_plan.PUBLIC
        and report["mode"] in ("plain", "paired")
        and type(report["repeats"]) is int
        and 1 <= report["repeats"] <= 3
        and type(report["rows"]) is list,
        "Unexpected write report",
    )
    roster = study_plan.PUBLIC[report["cohort"]]
    guides = ("guide", "plain") if report["mode"] == "paired" else ("plain",)
    n = len(study_plan.PROFILES) * report["repeats"]
    keys = list(
        product(
            ("left", "right") if paired else ("model",),
            sorted(set(roster) & tasks()),
            sorted(store.LAYOUTS),
            guides,
        )
    )
    require(
        type(planned) is int
        and planned == len(roster) * len(store.LAYOUTS) * len(guides) * n
        and len(keys) == len(report["rows"]),
        "Missing write results",
    )
    for key, r in zip(keys, report["rows"], strict=True):
        _counts(r, n)
        require(key == (r["arm"], r["task"], r["layout"], r["guide"]), "Write stratum mismatch")
    return dict(write_evidence=report["rows"])
