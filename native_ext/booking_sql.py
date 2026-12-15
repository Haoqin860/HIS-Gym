"""Grade against each application's independent read-only projection.

The SQL input has booking, patient, doctor, stamp, finishes and state. The
start and end are local ISO timestamps, with seconds. Only internally
generated question parameters are quoted. No answers supply SQL predicates.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta


def _stamp(day, clock):
    t = datetime.strptime(day + " " + clock, "%Y-%m-%d %H:%M")
    if t.strftime("%Y-%m-%d %H:%M") != day + " " + clock:
        raise ValueError("booking_query_time")
    return t


def _literal(v):
    if type(v) is not str or not re.fullmatch(r"(?:A[A-F0-9]{8}|(?:DR|PT)[A-F0-9]{6})", v):
        raise ValueError("booking_query_key")
    return "'" + v + "'"


def records(q, source, fetch):
    """Fetch returns text columns in SELECT order from a read-only session."""
    day = q["date"]
    begin = _stamp(day, "00:00")
    tomorrow = begin + timedelta(days=1)
    prefix = f"""WITH native AS ({source}), agenda AS (
        SELECT * FROM native WHERE stamp>='{begin}' AND stamp<'{tomorrow}') """
    if "patient" in q:
        sql = (
            prefix
            + f"""SELECT a.booking,a.doctor,SUBSTR(a.stamp,12,5)
          FROM agenda a WHERE a.patient={_literal(q["patient"])} AND a.state='confirmed'
          AND EXISTS (SELECT 1 FROM agenda b WHERE b.state='confirmed' AND b.patient=a.patient
            AND b.stamp=a.stamp AND b.doctor<>a.doctor AND b.booking<>a.booking) ORDER BY a.booking"""
        )
        return dict(q, conflicts=[dict(booking=k, doctor=d, start=s) for k, d, s in fetch(sql)])
    if "doctor" in q:
        start, end = _stamp(day, q["start"]), _stamp(day, q["end"])
        sql = (
            prefix
            + f"""SELECT booking,CASE WHEN stamp<'{start}' THEN 'review' ELSE 'rebook' END
            FROM agenda WHERE doctor={_literal(q["doctor"])} AND state='confirmed' AND stamp<'{end}'
            AND finishes>'{start}' ORDER BY booking"""
        )
        return dict(q, affected=[dict(booking=k, action=op) for k, op in fetch(sql)])
    revisions = []
    for row in q["requests"]:
        old = _stamp(day, row["original"])
        new = _stamp(day, row["revised"])

        def occupied(t):
            return f"""CASE WHEN state='confirmed' AND finishes>'{t}'
                 AND stamp<'{t + timedelta(minutes=30)}' THEN 'yes' ELSE 'no' END"""

        sql = (
            prefix
            + f"""SELECT patient,doctor,SUBSTR(stamp,12,5),state,
            {occupied(old)},{occupied(new)} FROM agenda WHERE booking={_literal(row["booking"])}"""
        )
        [(person, doctor, actual, state, left, right)] = fetch(sql)
        if {left, right} - {"yes", "no"}:
            raise ValueError("booking_occupancy_flag")
        revisions.append(
            dict(
                row,
                patient=person,
                doctor=doctor,
                actual=actual,
                state=state,
                old_active=[row["booking"]] if left == "yes" else [],
                new_active=[row["booking"]] if right == "yes" else [],
            )
        )
    return dict(date=day, reviews=revisions)
