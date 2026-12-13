"""Closed G11 report contracts. No patient identifiers belong in an answer."""

import json
import re
from collections import defaultdict
from datetime import date, timedelta
from hashlib import sha256

TASKS = {
    "PATIENT": (
        "UT-702CA3EB4BD6",
        "PATIENT-REGISTRATION",
        "患者登记月报",
        "e3894c183f7ab1e2ccbf4cb7ec00a891bf2d0d0547063a11945e9b0b45f9bb28",
    ),
    "VISIT": (
        "UT-DF2CC9475BE3",
        "VISIT-REGISTRATION",
        "就诊登记期间汇总",
        "dd1dcb535d6dd879498f78d22db82f4d25cd535321081e151591e51ed4bd8fc1",
    ),
    "ENCOUNTER": (
        "UT-6916FF64AC38",
        "ENCOUNTER-DOCUMENT",
        "接诊文书期间汇总",
        "62d5a303711a9397bc6c26619d9e7efd5a4b031f58a6fd047785a92a949ecc27",
    ),
    "CODED": (
        "UT-B4B86E930852",
        "CODED-MEDICATION-ORDER",
        "药品医嘱开立期间汇总",
        "4720530493fdab75437f930261c4e8d3b437a4a84ee7854371c1aa5693c40ff6",
    ),
}
COLUMNS = {
    "PATIENT": ["registration_date", "gender", "registration_count"],
    "VISIT": ["visit_date", "visit_type", "end_time_recorded", "visit_count"],
    "ENCOUNTER": [
        "encounter_date",
        "encounter_type",
        "encounter_count",
        "patient_count",
    ],
    "CODED": ["activation_date", "drug_name", "care_setting", "order_count"],
}
# The verifier reads record-level keys and groups in Python. It never runs
# report SQL copied from the report definition or uses the answer to select keys.
DETAILS = {
    "PATIENT": (
        "p.date_created",
        """SELECT p.patient_id,p.patient_id,p.date_created,
                 pe.gender,pe.gender FROM patient p JOIN person pe ON pe.person_id=p.patient_id
                 WHERE p.voided=0 AND pe.voided=0""",
    ),
    "VISIT": (
        "v.date_started",
        """SELECT v.visit_id,v.patient_id,v.date_started,
                 vt.name,v.visit_type_id,IF(v.date_stopped IS NULL,0,1) FROM visit v
                 JOIN visit_type vt ON vt.visit_type_id=v.visit_type_id
                 JOIN patient p ON p.patient_id=v.patient_id WHERE v.voided=0 AND p.voided=0""",
    ),
    "ENCOUNTER": (
        "e.encounter_datetime",
        """SELECT e.encounter_id,e.patient_id,
                 e.encounter_datetime,t.name,e.encounter_type FROM encounter e
                 JOIN encounter_type t ON t.encounter_type_id=e.encounter_type
                 JOIN patient p ON p.patient_id=e.patient_id WHERE e.voided=0 AND p.voided=0""",
    ),
    "CODED": (
        "o.date_activated",
        """SELECT o.order_id,o.patient_id,o.date_activated,
                 d.name,d.drug_id,c.name,c.care_setting_id FROM drug_order x
                 JOIN orders o ON o.order_id=x.order_id
                 JOIN drug d ON x.drug_inventory_id=d.drug_id
                 JOIN care_setting c ON c.care_setting_id=o.care_setting
                 WHERE o.voided=0""",
    ),
}
TABLES = {
    "PATIENT": {"person", "patient"},
    "VISIT": {"patient", "visit", "visit_type"},
    "ENCOUNTER": {"patient", "encounter", "encounter_type"},
    "CODED": {"orders", "drug_order", "drug", "care_setting"},
}


def require(condition):
    if not condition:
        raise ValueError("period report evidence mismatch")


def digest(record):
    return sha256(
        json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def window(start, end):
    for field in (start, end):
        require(type(field) is str and date.fromisoformat(field).isoformat() == field)
    require(start <= end)
    return start, (date.fromisoformat(end) + timedelta(days=1)).isoformat()


def table(kind, start, end, rows):
    """Reject duplicate groups, bad types and excess fields, keeping source precision."""
    stop = window(start, end)[1]
    require(type(rows) is list and rows)
    names = COLUMNS[kind]
    groups = {}
    for row in rows:
        require(type(row) is list and len(row) == len(names))
        require(all(type(v) is str and v.strip() and v != "NULL" for v in row))
        require(
            date.fromisoformat(row[0]).isoformat() == row[0] and start <= row[0] < stop
        )
        n = 2 if kind == "ENCOUNTER" else 1
        group = tuple(row[:-n])
        require(group not in groups)
        if kind == "VISIT":
            require(group[-1] in ("0", "1"))
        require(all(re.fullmatch(r"[1-9][0-9]*", v) for v in row[-n:]))
        if kind == "ENCOUNTER":
            require(int(row[-1]) <= int(row[-2]))
        groups[group] = row[-n:]
    return {
        "report_name": TASKS[kind][2],
        "from_date": start,
        "through_date": end,
        "columns": names,
        "rows": [list(k) + v for k, v in sorted(groups.items())],
    }


def rebuild(query, kind, start, end):
    start, stop = window(start, end)
    field, sql = DETAILS[kind]
    raw = query(f"{sql} AND {field}>='{start}' AND {field}<'{stop}'")
    seen, keys = set(), {}
    grouped = defaultdict(list)
    for record in raw.splitlines():
        parts = record.split("\t")
        require(
            len(parts) == {"PATIENT": 5, "VISIT": 6, "ENCOUNTER": 5, "CODED": 7}[kind]
        )
        ident, patient, clock, label, code, *extra = parts
        require(ident.isdigit() and patient.isdigit() and ident not in seen)
        seen.add(ident)
        # A native label must resolve to one key in this period. Never claim
        # code-level disambiguation from an aggregate with collapsed labels.
        require(code and code != "NULL" and keys.setdefault((0, label), code) == code)
        if kind == "CODED":
            require(code.isdigit() and extra[1].isdigit())
            require(keys.setdefault((1, extra[0]), extra[1]) == extra[1])
            extra = extra[:1]
        grouped[(clock[:10], label, *extra)].append(patient)
    rows = []
    for group, patients in grouped.items():
        row = [*group, str(len(patients))]
        if kind == "ENCOUNTER":
            row.append(str(len(set(patients))))
        rows.append(row)
    return table(kind, start, end, rows)


def accepted(answer, reference, kind):
    if type(answer) is not dict or set(answer) != set(reference):
        return False
    try:
        got = table(kind, answer["from_date"], answer["through_date"], answer["rows"])
    except (ValueError, TypeError, OverflowError):
        return False
    return (
        answer["report_name"] == got["report_name"]
        and answer["columns"] == got["columns"]
        and got == reference
    )


def variants(kind, answer):
    rows = answer["rows"]
    first = rows[0]
    col = -2 if kind == "ENCOUNTER" else -1

    def edit(index, value):
        row = first.copy()
        row[index] = value
        return dict(answer, rows=[row, *rows[1:]])

    foils = {
        "wrong_window": dict(
            answer,
            through_date=(
                date.fromisoformat(answer["through_date"]) + timedelta(days=1)
            ).isoformat(),
        ),
        "wrong_title": dict(answer, report_name="other"),
        "wrong_count": edit(col, str(int(first[col]) + 1)),
        "boolean_count": edit(col, True),
        "wrong_group_same_total": edit(1, first[1] + "-other"),
        "missing_row": dict(answer, rows=rows[1:]),
        "duplicate_row": dict(answer, rows=[*rows, first]),
        "extra_patient_field": dict(answer, patient="unrequested"),
        "additional_column": edit(slice(len(first), len(first)), ["unrequested"]),
    }
    if kind == "VISIT":
        foils["wrong_end_status"] = edit(2, str(1 - int(first[2])))
    if kind == "ENCOUNTER":
        foils["wrong_distinct_patient_count"] = edit(-1, str(int(first[-1]) + 1))
    if kind == "CODED":
        foils["wrong_care_setting"] = edit(2, first[2] + "-other")
    return foils


def controls(kind, answer, ref):
    checks = {"ordered_groups_exact": accepted(answer, ref, kind)}
    if len(answer["rows"]) > 1:
        checks["reverse_order_accepted"] = accepted(
            dict(answer, rows=answer["rows"][::-1]), ref, kind
        )
    for name, change in variants(kind, answer).items():
        checks[name + "_rejected"] = not accepted(change, ref, kind)
    return checks
