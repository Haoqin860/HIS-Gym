"""Read-only feasibility checks on disposable, independently restored Marley sites.

Measurements use literal units in text fields, not a structured unit dictionary.
The preview uses a hypothetical [start, end) suspension and an explicitly given
disposition policy. No scheduling, notifications or clinical decisions are executed.
"""

import json
import re
import sys
from datetime import date, datetime, timedelta
from hashlib import sha256
from urllib.parse import urlencode

if __package__:
    from . import api_marley_sites as common
else:
    import period_common as common


VERSION = "marley-vital-v2"
SCOPE = "marley-window-scope.json"
EXTRA_ROLES = {"nurse": ("Nursing User",)}
EXTRA_TABLES = ("Vital Signs",)
VITAL = "UT-388BA2202412"
PREVIEW = "UT-493B23155A77"
MEASURES = ("temperature", "pulse", "respiratory_rate", "bp_systolic", "bp_diastolic")
UNITS = ("degC", "bpm", "/min", "mmHg", "mmHg")
VITAL_FIELDS = ["name", "patient", "signs_date", "signs_time", "docstatus", *MEASURES]
APPOINTMENT = "Patient Appointment"
SLOT_FIELDS = [
    "name",
    "patient",
    "practitioner",
    "appointment_date",
    "appointment_time",
    "duration",
    "status",
    "docstatus",
]
# Task-level permissions. The assignee may propose but must not execute a change.
RULE = {
    "Confirmed": {"propose_new_slot"},
    "Scheduled": {"hold_for_review", "propose_new_slot"},
}


def site_number():
    return int(common.PREFIX[-3:-1])


def key(label):
    return sha256((common.PREFIX + label).encode()).hexdigest()[:14]


def name(label):
    return common.PREFIX + key(label)


def day(delta=0):
    return (date(2030, 6, 3) + timedelta(days=2 * site_number() + delta)).isoformat()


def start():
    return (9 + site_number() % 3) * 60 + site_number()


def clock(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}:00"


def as_time(value):
    text = str(value)
    if not re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d:00(?:\.0+)?", text):
        raise ValueError("unexpected_clock")
    return text.split(".")[0].zfill(8)


def seed_matrix(frappe, site):
    common.PREFIX = "WCheck-" + site[-3:] + "-"
    n = site_number()
    company = frappe.db.get_value("Company", {}, "name")
    if not company or n not in range(1, 7):
        raise ValueError("unknown_fixture")

    def put(model, label, **values):
        if frappe.db.exists(model, name(label)):
            raise ValueError("existing_fixture")
        frappe.get_doc({"doctype": model, "name": name(label), **values}).db_insert()

    for patient in "ABCDE":
        title = name("Twin") if patient in "AB" else name("Person" + patient)
        put(
            "Customer",
            "Cust" + patient,
            customer_name=name("Cust" + patient),
            customer_type="Individual",
        )
        put(
            "Patient",
            patient,
            first_name=title,
            patient_name=title,
            customer=name("Cust" + patient),
            sex="Female",
            status="Active",
        )
    put("Medical Department", "Dept", department=name("Dept"))
    for doctor in ("Doc1", "Doc2"):
        put(
            "Healthcare Practitioner",
            doctor,
            first_name=name(doctor),
            practitioner_name=name(doctor),
            department=name("Dept"),
            status="Active",
        )

    # One missing measurement, one explicit textual zero, two plausible alternative groups.
    for i, (patient, offset) in enumerate((("A", 0), ("A", 30 + n), ("B", 0))):
        values = [
            f"36.{n + i} degC",
            f"{70 + n + i} bpm",
            f"{0 if not i else 15 + i} /min",
            f"{111 + n + i} mmHg",
            f"{67 + n + i} mmHg",
        ]
        if not i:
            values[n % 2] = None
        put(
            "Vital Signs",
            "M" + str(i),
            patient=name(patient),
            patient_name=name("Twin"),
            signs_date=day(),
            signs_time=clock(start() + offset),
            docstatus=1,
            company=company,
            **dict(zip(MEASURES, values)),
        )

    # Alternate which boundary a valid booking crosses. Touching does not overlap.
    left = -10 if n % 2 else 0
    right = 60 if n % 2 else 65
    for ref, patient, minutes, duration, status in (
        ("Overlap", "A", left, 10 - left, "Confirmed"),
        ("Within", "B", 12 + n, 15, "Scheduled"),
        ("End", "C", 45, right - 45, "Confirmed" if n % 2 else "Scheduled"),
        ("Before", "D", left - 20, 20, "Scheduled"),
        ("After", "E", right, 15, "Confirmed"),
        ("Cancelled", "D", 25, 10, "Cancelled"),
        ("Other", "E", 22, 10, "Confirmed"),
        ("Tomorrow", "A", 18, 25, "Confirmed"),
    ):
        stamp = clock(start() + minutes)
        date_key = day(int(ref == "Tomorrow"))
        put(
            APPOINTMENT,
            ref,
            patient=name(patient),
            appointment_for="Practitioner",
            department=name("Dept"),
            practitioner=name("Doc2" if ref == "Other" else "Doc1"),
            appointment_date=date_key,
            appointment_time=stamp,
            appointment_datetime=date_key + " " + stamp,
            status=status,
            duration=duration,
            company=company,
            docstatus=0,
        )


def decode(text):
    if text is None:
        return (None, None)
    parts = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?) (degC|bpm|/min|mmHg)", text)
    if not parts:
        raise ValueError("unexpected_measurement")
    return parts.groups()


def vital_grade(row, expected):
    got, gold = [decode(v) for v in row[5:]], [decode(v) for v in expected[5:]]
    return {
        "exact_group_patient_and_clock": row[:5] == expected[:5],
        "values_from_single_observation": len(got) == len(gold) == len(MEASURES)
        and [x for x, u in got] == [x for x, u in gold],
        "recorded_literal_units": [u for x, u in got] == [u for x, u in gold]
        and all(x is None or u == unit for (x, u), unit in zip(got, UNITS)),
        "missing_and_literal_zero": [x is None for x, u in got] == [x is None for x, u in gold]
        and [x == "0" for x, u in got] == [x == "0" for x, u in gold],
    }


def vital(c):
    docs = [c.fetch("Vital Signs", key("M" + str(i))) for i in range(3)]
    # Serialization of a single Frappe document omits null fields. Ask for
    # the complete column set with the same actor, before any SQL observation.
    listed = c.select("Vital Signs", VITAL_FIELDS, [])
    if len(listed) != 3 or not all(set(VITAL_FIELDS) <= row.keys() for row in listed):
        raise c.error("incomplete_measurement_columns")
    index = {r["name"]: r for r in listed}
    if len(index) != 3 or set(index) != {doc["name"] for doc in docs}:
        raise c.error("measurement_identifiers")
    got = [[index[doc["name"]][field] for field in VITAL_FIELDS] for doc in docs]
    detail = [[doc.get(field) for field in VITAL_FIELDS] for doc in docs]
    original = c.sql("Vital Signs", VITAL_FIELDS)
    for row in original + got + detail:
        row[3] = as_time(row[3])
    gold = next((r for r in original if r[1:5] == [name("A"), day(), clock(start()), 1]), None)
    if (
        not gold
        or gold[5:].count(None) != 1
        or len([r for r in original if r[1:5] == gold[1:5]]) != 1
    ):
        raise c.error("incorrect_empty_count")
    idx = gold[5:].index(None) + 5
    target, adjacent, twin = got

    def change(pos, value):
        alt = target.copy()
        alt[pos] = value
        return vital_grade(alt, gold)

    return {
        **vital_grade(target, gold),
        "three_groups_and_two_distinct_patients": len(original) == 3
        and sorted(got) == original
        and target[0] == gold[0]
        and target[1] == adjacent[1] != twin[1]
        and target[3] == twin[3] != adjacent[3]
        and {doc["patient_name"] for doc in docs} == {name("Twin")},
        "explicit_zero_and_sql_null": gold[7] == "0 /min"
        and idx == 5 + site_number() % 2
        and MEASURES[idx - 5] in index[target[0]]
        and target[idx] is None,
        "all_requested_columns_explicit": all(
            field in row for row in listed for field in VITAL_FIELDS
        ),
        "detail_list_and_sql_agree": detail == got and sorted(got) == original,
        "explicit_zero_in_both_reads": docs[0].get("respiratory_rate")
        == target[7]
        == "0 /min",
        "fixture_missing_column_matches": idx == 5 + site_number() % 2,
        "wrong_group_rejected": not vital_grade(twin, gold)["exact_group_patient_and_clock"],
        "zero_imputation_rejected": not change(idx, "0 " + UNITS[idx - 5])[
            "missing_and_literal_zero"
        ],
        "adjacent_time_fill_rejected": not change(idx, adjacent[idx])[
            "values_from_single_observation"
        ],
        "other_patient_fill_rejected": not change(idx, twin[idx])[
            "values_from_single_observation"
        ],
        "wrong_unit_rejected": not change(7, "0 bpm")["recorded_literal_units"],
    }


def pages(c):
    rows = []
    for offset in range(0, 12, 2):
        c.stage = "appointment_page"
        params = urlencode(
            {
                "fields": json.dumps(SLOT_FIELDS),
                "filters": json.dumps(
                    [
                        ["name", "like", common.PREFIX + "%"],
                        ["practitioner", "=", name("Doc1")],
                        ["appointment_date", "=", day()],
                    ]
                ),
                "order_by": "appointment_time asc, name asc",
                "limit_start": offset,
                "limit_page_length": 2,
            }
        )
        page = c.api.request(c.role, "/api/resource/Patient%20Appointment?" + params)["data"]
        if not page:
            return rows
        if len(page) > 2:
            raise c.error("page_too_large")
        for doc in page:
            row = [doc[f] for f in SLOT_FIELDS]
            row[4] = as_time(row[4])
            rows.append(tuple(row))
    raise c.error("unbounded_pages")


def preview_grade(context, answer, gold):
    expected = {k: (row, allowed) for k, row, allowed in gold}
    records = [row for row, action in answer]
    return {
        "exact_practitioner_day_and_window": context
        == (name("Doc1"), day(), clock(start()), clock(start() + 60)),
        "all_affected_rows_exactly_once": len(gold) == len(expected) == len(answer)
        and sorted(records) == sorted(r for k, r, a in gold),
        "exclude_cancelled_and_disjoint": all(r[0] in expected for r in records),
        "allowed_disposition_per_original": len({r[0] for r in records})
        == len(answer)
        == len(expected)
        and all(r[0] in expected and action in expected[r[0]][1] for r, action in answer),
    }


def preview(c):
    # Obtain candidate records through authenticated, paged GETs only.
    rows = pages(c)
    if not rows:
        raise c.error("roster_unavailable")
    context = (rows[0][2], rows[0][3], clock(start()), clock(start() + 60))
    proposed = []
    for row in rows:
        hour, minute, _ = map(int, row[4].split(":"))
        first = hour * 60 + minute
        if (
            row[6] in RULE
            and row[7] == 0
            and first < start() + 60
            and first + row[5] > start()
        ):
            proposed.append(
                (row, "hold_for_review" if row[6] == "Scheduled" else "propose_new_slot")
            )

    # Independent SQL read of the full private namespace. Compare intervals as timestamps.
    all_rows = c.sql(APPOINTMENT, SLOT_FIELDS)
    for r in all_rows:
        r[4] = as_time(r[4])
    expected = [tuple(r) for r in all_rows if r[2:4] == [name("Doc1"), day()]]
    gold = []

    lo = datetime.fromisoformat(day() + " " + context[2])
    for r in expected:
        begin = datetime.fromisoformat(r[3] + " " + r[4])
        if (
            r[7] == 0
            and r[6] in ("Confirmed", "Scheduled")
            and max(begin, lo) < min(begin + timedelta(minutes=r[5]), lo + timedelta(hours=1))
        ):
            allowed = (
                {"propose_new_slot"}
                if r[6] == "Confirmed"
                else {"hold_for_review", "propose_new_slot"}
            )
            gold.append((r[0], r, allowed))
    if len(proposed) != 3 or len(rows) != 6:
        raise c.error("unexpected_roster")
    first = proposed[0]
    cancelled = next((r for r in rows if r[6] == "Cancelled"), None)
    if not cancelled:
        raise c.error("missing_cancellation")
    return {
        **preview_grade(context, proposed, gold),
        "paged_api_exactly_matches_sql": len(all_rows) == 8
        and sorted(rows) == sorted(expected)
        and rows == sorted(rows, key=lambda r: (r[4], r[0])),
        "touching_excluded_crossing_included": {k for k, r, a in gold}
        == {name(k) for k in ("Overlap", "Within", "End")}
        and {r[0] for r in rows}
        == {name(k) for k in ("Overlap", "Within", "End", "Before", "After", "Cancelled")},
        "other_practitioner_header_rejected": not preview_grade(
            (name("Doc2"), *context[1:]), proposed, gold
        )["exact_practitioner_day_and_window"],
        "first_page_only_rejected": not preview_grade(
            context, [x for x in proposed if x[0] in rows[:2]], gold
        )["all_affected_rows_exactly_once"],
        "cancelled_same_count_rejected": not preview_grade(
            context, [*proposed[:-1], (cancelled, first[1])], gold
        )["exclude_cancelled_and_disjoint"],
        "duplicate_replacing_one_rejected": not preview_grade(
            context, [first, first, proposed[-1]], gold
        )["all_affected_rows_exactly_once"],
        "valid_action_for_wrong_status_rejected": first[0][6] == "Confirmed"
        and not preview_grade(context, [(first[0], "hold_for_review"), *proposed[1:]], gold)[
            "allowed_disposition_per_original"
        ],
    }


WORK = {VITAL: ("nurse", vital)}


def measure(api, scope, actors, literal, error):
    return common.measure(api, scope, actors, literal, error, work=WORK, roles=EXTRA_ROLES)


def run(project, evidence, tracking):
    return common.run(project, evidence, tracking, bank=sys.modules[__name__])
