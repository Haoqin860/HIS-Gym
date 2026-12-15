"""Appointment policy for the scripted GUI navigator.

Inputs are the user question and a complete list of visible records. No
fixture imports, SQL, site access, database row IDs or privileged API calls.
"""

import re
from collections import defaultdict
from datetime import datetime, timedelta


def _require(ok, gate):
    if not ok:
        raise ValueError(gate)


def display_row(booking, patient, doctor, day, start, status):
    for value, pattern in [
        (booking, r"A[A-F0-9]{8}"),
        (patient, r"PT[A-F0-9]{6}"),
        (doctor, r"DR[A-F0-9]{6}"),
    ]:
        _require(type(value) is str and re.fullmatch(pattern, value), "booking_visible_key")
    labels = {
        "confirmed": "confirmed",
        "cancelled": "cancelled",
        "canceled": "cancelled",
        "cancelled by health center": "cancelled",
        "cancelled by patient": "cancelled",
    }
    state = labels.get(status.strip().lower())
    _require(state, "booking_visible_status")
    value = day + " " + start
    stamp = datetime.strptime(value, "%Y-%m-%d %H:%M")
    _require(value == stamp.strftime("%Y-%m-%d %H:%M"), "booking_visible_time")
    return dict(booking=booking, patient=patient, doctor=doctor, date=day, start=start, state=state)


def answer(q, visible):
    ids = {r["booking"] for r in visible}
    _require(len(visible) == len(ids) and len(ids) > 1, "booking_visible_scope")
    today = [r for r in visible if r["date"] == q["date"]]
    live = [r for r in today if r["state"] == "confirmed"]
    _require(live and any(r["state"] == "cancelled" for r in today), "booking_visible_control")
    if "patient" in q:
        groups = defaultdict(list)
        for row in live:
            if row["patient"] == q["patient"]:
                groups[row["start"]].append(row)
        result = []
        for events in groups.values():
            if len({r["doctor"] for r in events}) > 1:
                result.extend({k: r[k] for k in ("booking", "doctor", "start")} for r in events)
        return dict(q, conflicts=result)
    if "doctor" in q:
        affected = []
        a, b = (_minutes(q[key]) for key in ("start", "end"))
        for r in live:
            at = _minutes(r["start"])
            if r["doctor"] == q["doctor"] and a < at + 30 and at < b:
                affected.append(dict(booking=r["booking"], action="review" if at < a else "rebook"))
        return dict(q, affected=affected)
    reviews = []
    for change in q["requests"]:
        found = [r for r in today if r["booking"] == change["booking"]]
        _require(len(found) == 1, "booking_visible_original")
        row = found[0]

        def active(key):
            target = datetime.strptime(change[key], "%H:%M")
            booked = datetime.strptime(row["start"], "%H:%M")
            return [row["booking"]] if row in live and abs(booked - target) < timedelta(minutes=30) else []

        reviews.append(
            dict(
                change,
                doctor=row["doctor"],
                patient=row["patient"],
                actual=row["start"],
                state=row["state"],
                old_active=active("original"),
                new_active=active("revised"),
            )
        )
    return dict(date=q["date"], reviews=reviews)


def _minutes(clock):
    hh, mm = clock.split(":")
    return 60 * int(hh) + int(mm)
