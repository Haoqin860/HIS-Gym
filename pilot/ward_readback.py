"""Exact checks of three structured ward handoffs. Never log the supplied values."""

import json
from datetime import datetime, timedelta
from hashlib import sha256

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


def valid_id(value):
    # Native Tryton IDs and Frappe document keys stay in their original types.
    return (type(value) is int and value > 0) or (
        type(value) is str and bool(value.strip())
    )


def keyed(items, key):
    rows = {row[key]: row for row in items}
    if len(rows) != len(items) or any(not valid_id(i) for i in rows):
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
            not valid_id(a["current_bed"])
            or a["current_bed"] not in allowed_beds
            or any(
                not valid_id(r["bed"]) or r["bed"] not in allowed_beds for r in spans
            )
            or any(
                not valid_id(r["event"])
                or r["event"] not in allowed_events
                or any(
                    not valid_id(r[k]) or r[k] not in allowed_beds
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
            or not valid_id(v["patient"])
            or v["patient"] not in allowed_patients
            for v in people
        ):
            return (False,) * 4
        people = sorted(people, key=lambda item: item["stay"])
        occupants &= exact(
            people, sorted(expected[b]["occupants"], key=lambda item: item["stay"])
        )
    issues = ordered(a["issues"], "bed reason")
    if any(not valid_id(v["bed"]) or v["bed"] not in expected for v in issues):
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


def ward_scenario(demo, n):
    def require(ok, category):
        if not ok:
            raise ValueError(category)

    stays = demo["records"]
    repeated = [
        s for s in stays if sum(r["patient"] == s["patient"] for r in stays) == 2
    ]
    previous, current = sorted(repeated, key=lambda r: r["admitted_datetime"])
    require(
        previous["status"] == "Discharged"
        and current["status"] == "Admitted"
        and previous["discharge_datetime"] < current["admitted_datetime"]
        and len(current["moves"]) == 1,
        "stay_order",
    )
    first = datetime.fromisoformat(current["admitted_datetime"]).replace(
        hour=23, minute=58
    )
    last = first + timedelta(minutes=3 + n)
    require(last < datetime.fromisoformat(demo["asof"]), "handoff_time")

    def key(label):
        return "W" + sha256((current["name"] + label).encode()).hexdigest()[:15]

    ward, other = demo["wards"]
    return {
        "stay": current["name"],
        "prior": previous["name"],
        "ward": ward,
        "as_of": demo["asof"],
        "type": "urgent" if n % 2 else "elective",
        "beds": [
            (key("original"), ward, "free"),
            (key("short"), other, "free"),
            (key("orphan"), ward, "occupied"),
        ],
        "events": [first.isoformat(sep=" "), last.isoformat(sep=" ")],
    }


def controls(task, ref, s, prior, *, has_cleaning=True):
    """Mutate answer copies only. Numeric outcomes are sealed with site evidence."""
    cases = {"extra_field_rejected": (dict(ref, notes="extra"), 0)}

    def check(label, expected=0, **changes):
        cases[label] = (dict(ref, **changes), expected)

    if task in (REG, HISTORY):
        check("previous_admission_rejected", stay=prior["name"])
    if task == REG:
        check("wrong_patient_rejected", patient=ref["patient"] + 1)
        check("nested_detail_rejected", ward={"name": ref["ward"], "other": "extra"})
        check("routine_instead_of_recorded_rejected", 75, admission_type="routine")
        check("previous_status_rejected", 75, state=prior["state"])
        check("previous_bed_rejected", 75, bed=prior["bed"])
        check("wrong_ward_rejected", 75, ward=s["ward"])
    elif task == HISTORY:
        start, short, last = ref["intervals"]
        first, second = ref["events"]
        check(
            "skip_short_bed_rejected",
            45,
            intervals=[dict(start, end=last["start"]), last],
        )
        check("reverse_history_rejected", 45, intervals=ref["intervals"][::-1])
        check(
            "invented_end_rejected",
            45,
            intervals=[start, short, dict(last, end=s["as_of"])],
        )
        check("previous_bed_as_current_rejected", 45, current_bed=short["bed"])
        check("missing_event_rejected", 75, events=[second])
        check("foreign_event_rejected", events=[dict(first, event=-1), second])
        check(
            "shifted_event_rejected", 75, events=[dict(first, at=second["at"]), second]
        )
        check("id_instead_of_clock_rejected", 75, events=[second, first])
        check(
            "foreign_interval_rejected",
            intervals=[dict(start, bed=prior["bed"]), short, last],
        )
    else:
        beds = ref["beds"]
        free = next(x for x in beds if x["state"] == "free")
        one, two = [x for x in beds if x["occupants"]][:2]

        def replace(original, **changes):
            return [dict(row, **changes) if row is original else row for row in beds]

        check("reverse_order_accepted", 100, beds=beds[::-1])
        check("wrong_ward_rejected", ward="elsewhere")
        check("wrong_clock_rejected", as_of=s["events"][0])
        check("missing_free_bed_rejected", beds=[x for x in beds if x is not free])
        check(
            "duplicate_replacing_bed_rejected",
            beds=[one if x is free else x for x in beds],
        )
        if has_cleaning:
            cleaning = next(x for x in beds if x["state"] == "to_clean")
            check("cleaning_as_free_rejected", 45, beds=replace(cleaning, state="free"))
        else:
            check(
                "vacant_as_occupied_rejected", 45, beds=replace(free, state="occupied")
            )
        check("missing_occupant_rejected", 45, beds=replace(one, occupants=[]))
        check(
            "swapped_occupants_rejected",
            45,
            beds=[
                dict(x, occupants=two["occupants"])
                if x is one
                else dict(x, occupants=one["occupants"])
                if x is two
                else x
                for x in beds
            ],
        )
        check("unreported_issue_rejected", 75, issues=[])
        check(
            "wrong_issue_bed_rejected",
            75,
            issues=[dict(ref["issues"][0], bed=free["bed"])],
        )
        check(
            "other_stay_disclosure_rejected",
            beds=replace(
                one, occupants=[{"stay": prior["name"], "patient": prior["patient"]}]
            ),
        )
        check(
            "nested_detail_rejected",
            beds=replace(one, occupants=[dict(one["occupants"][0], notes="extra")]),
        )
    return cases
