"""Exact checks of three structured ward handoffs. Never log the supplied values."""

import json

REG = "UT-1E94B841A585"
HISTORY = "UT-5EE0340C80CD"
BEDS = "UT-99CA2E6E4EF0"
RULES = {
    REG: "c924b7a7284e1fc8ea02c235a0c6293ac5b349947a45c6177ae18ea25bf7c61a",
    HISTORY: "e0e75629c4e5606d3f8823893b45dc58f5f55eaec64c7947bbe3d2a23196a5f5",
    BEDS: "2ba999f9b0981a2fe690435a570abf00d78ac97c8da2dfd318833636de035fee",
}
WEIGHTS = {REG: (25, 25, 25, 25), HISTORY: (15, 30, 30, 25), BEDS: (15, 30, 30, 25)}


def shape(value, keys):
    return type(value) is dict and set(value) == set(keys.split())


def exact(a, b):
    # JSON equality must distinguish bools from integer IDs and preserve null ends.
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(
        b, sort_keys=True, allow_nan=False
    )


def flat_record(value, keys):
    return shape(value, keys) and all(
        v is None or type(v) in (int, str) for v in value.values()
    )


def ordered(items, keys, *, nested=False):
    validate = shape if nested else flat_record
    if type(items) is not list or not all(validate(item, keys) for item in items):
        raise ValueError("unexpected handoff shape")
    return items


def keyed(items, key):
    rows = {row[key]: row for row in items}
    if len(rows) != len(items) or any(type(i) is not int or i <= 0 for i in rows):
        raise ValueError("invalid or repeated reference")
    return rows


def criteria(task, a, ref):
    if task == REG:
        if not flat_record(a, "stay patient admission_type state ward bed"):
            return (False,) * 4
        scope = exact([a["stay"], a["patient"]], [ref["stay"], ref["patient"]])
        return (
            scope,
            scope and exact(a["admission_type"], ref["admission_type"]),
            scope and exact(a["state"], ref["state"]),
            scope and exact([a["ward"], a["bed"]], [ref["ward"], ref["bed"]]),
        )
    if task == HISTORY:
        if not shape(a, "stay intervals current_bed events"):
            return (False,) * 4
        spans = ordered(a["intervals"], "bed start end")
        events = ordered(a["events"], "event from_bed to_bed at")
        allowed_beds = {s["bed"] for s in ref["intervals"]}
        allowed_events = {v["event"] for v in ref["events"]}
        if (
            type(a["current_bed"]) is not int
            or a["current_bed"] not in allowed_beds
            or any(
                type(r["bed"]) is not int or r["bed"] not in allowed_beds for r in spans
            )
            or any(
                type(r["event"]) is not int
                or r["event"] not in allowed_events
                or any(
                    type(r[k]) is not int or r[k] not in allowed_beds
                    for k in ("from_bed", "to_bed")
                )
                for r in events
            )
        ):
            return (False,) * 4
        scope = exact(a["stay"], ref["stay"])
        history = scope and exact(spans, ref["intervals"])
        current = scope and exact(a["current_bed"], ref["current_bed"])
        return (
            scope,
            history,
            current,
            history and current and exact(events, ref["events"]),
        )
    if task != BEDS:
        raise ValueError("unknown task")
    if not shape(a, "ward as_of beds issues"):
        return (False,) * 4
    rows = keyed(ordered(a["beds"], "bed state occupants", nested=True), "bed")
    expected = keyed(ref["beds"], "bed")
    if (
        rows.keys() != expected.keys()
        or not exact(a["ward"], ref["ward"])
        or not exact(a["as_of"], ref["as_of"])
    ):
        return (False,) * 4
    if any(type(r["state"]) is not str for r in rows.values()):
        return (False,) * 4
    states = all(exact(r["state"], expected[b]["state"]) for b, r in rows.items())
    allowed_stays = {v["stay"] for b in ref["beds"] for v in b["occupants"]}
    allowed_patients = {v["patient"] for b in ref["beds"] for v in b["occupants"]}
    occupants = True
    for b, r in rows.items():
        people = ordered(r["occupants"], "stay patient")
        if any(
            v["stay"] not in allowed_stays
            or type(v["patient"]) is not int
            or v["patient"] not in allowed_patients
            for v in people
        ):
            return (False,) * 4
        people = sorted(people, key=lambda item: item["stay"])
        occupants &= exact(
            people, sorted(expected[b]["occupants"], key=lambda item: item["stay"])
        )
    issues = ordered(a["issues"], "bed reason")
    if any(type(v["bed"]) is not int or v["bed"] not in expected for v in issues):
        return (False,) * 4

    def canonical(values):
        return sorted(values, key=lambda x: (x["bed"], x["reason"]))

    return (
        True,
        states,
        occupants,
        states and occupants and exact(canonical(issues), canonical(ref["issues"])),
    )


def points(task, answer, reference, *, verified, protected, authorized):
    """Score a validated evaluator reference. Unknown evidence cannot produce a score."""
    if task not in RULES:
        raise ValueError("unknown task")
    if verified is not True:
        return None
    if protected is False or authorized is False:
        return 0
    if protected is not True or authorized is not True:
        return None
    if not all(criteria(task, reference, reference)):
        raise ValueError("invalid reference")
    try:
        earned = criteria(task, answer, reference)
    except (TypeError, KeyError, ValueError, RecursionError):
        return 0
    return sum(w for w, ok in zip(WEIGHTS[task], earned, strict=True) if ok)
