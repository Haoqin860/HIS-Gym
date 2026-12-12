"""Read feasibility for two original laboratory tasks. No report or model scores.

All inserted data are isolated fixture setup. The authenticated role makes
read-only requests. Result date is distinct from registration date. This does
not establish equivalence to an analysis timestamp on another HIS.
"""

import json
import sys
from datetime import date, timedelta
from typing import NamedTuple

if __package__:
    from . import api_marley_sites as common
else:
    import period_common as common

VERSION = "marley-lab-v1"
SCOPE = "marley-lab-scope.json"
EXTRA_ROLES = {"lab": ("Laboratory User",)}
EXTRA_TABLES = (
    "Lab Test",
    "Normal Test Result",
    "Lab Test Template",
    "Lab Test UOM",
    "Sample Collection",
    "Lab Test Sample",
    "Item Group",
)
RESULT = "UT-FE43FF30FF65"
LEDGER = "UT-3D2646F1D192"
FIELDS = ["name", "patient", "template", "result_date", "status", "docstatus", "date"]


def name(key):
    return common.PREFIX + key


def local_day(delta=0):
    return (
        date(2030, 4, 12 + int(common.PREFIX[-3:-1])) + timedelta(days=delta)
    ).isoformat()


def seed_matrix(frappe, site):
    common.PREFIX = "LCheck-" + site[-3:] + "-"
    company = frappe.db.get_value("Company", {}, "name")
    group = frappe.db.get_value("Item Group", {}, "name")
    if not company or not group:
        raise ValueError("catalogue_required")

    def put(model, key, **values):
        if frappe.db.exists(model, name(key)):
            raise ValueError("existing_fixture")
        frappe.get_doc({"doctype": model, "name": name(key), **values}).db_insert()

    for key in ("A", "B"):
        put(
            "Customer",
            "Cust" + key,
            customer_name=name("Cust" + key),
            customer_type="Individual",
        )
        put(
            "Patient",
            key,
            first_name=name("Twin"),
            patient_name=name("Twin"),
            customer=name("Cust" + key),
            sex="Female",
            status="Active",
        )
    put("Medical Department", "Dept", department=name("Dept"))
    for code, material, unit in (("X", "Plasma", "AU/mL"), ("Y", "Serum", "AU/L")):
        put("Lab Test Sample", "Material" + code, sample=material)
        put("Lab Test UOM", "Unit" + code, lab_test_uom=unit)
        put(
            "Lab Test Template",
            "Test" + code,
            lab_test_name=name("Test" + code),
            lab_test_template_type="Single",
            lab_test_group=group,
            department=name("Dept"),
            disabled=0,
            is_billable=0,
            sample=name("Material" + code),
            lab_test_uom=name("Unit" + code),
        )
    # The same patient has another test with the same literal number in a different
    # unit. A second patient has the same name and the same test on the same day.
    number = int(site[-2:]) + 10
    for label, who, code, registered, result, status, docstatus, offset in (
        ("L1", "A", "X", -1, 0, "Completed", 1, 0),
        ("L2", "A", "Y", 0, 0, "Completed", 1, 0),
        ("L3", "B", "X", 0, 0, "Completed", 1, 3),
        ("L4", "A", "X", -2, -1, "Completed", 1, 4),
        ("L5", "B", "X", 0, 1, "Completed", 1, 5),
        ("L6", "A", "X", 0, 0, "Cancelled", 2, 6),
        ("L7", "A", "Y", 0, 0, "Draft", 0, 7),
    ):
        put(
            "Sample Collection",
            "Sample" + label,
            patient=name(who),
            patient_name=name("Twin"),
            company=company,
            sample=name("Material" + code),
            status="Collected",
            collected_time=local_day(registered) + " 09:30:00",
        )
        put(
            "Lab Test",
            label,
            patient=name(who),
            patient_name=name("Twin"),
            patient_sex="Female",
            template=name("Test" + code),
            lab_test_name=name("Test" + code),
            company=company,
            lab_test_group=group,
            department=name("Dept"),
            date=local_day(registered),
            time="10:00:00",
            result_date=local_day(result),
            docstatus=docstatus,
            status=status,
            sample=name("Sample" + label),
            normal_toggle=1,
        )
        put(
            "Normal Test Result",
            "Child" + label,
            idx=1,
            parent=name(label),
            parenttype="Lab Test",
            parentfield="normal_test_items",
            template=name("Test" + code),
            docstatus=docstatus,
            lab_test_name=name("Test" + code),
            lab_test_uom=name("Unit" + code),
            result_value=f"{number + offset}.20",
            require_result_value=1,
            allow_blank=0,
        )


class Reading(NamedTuple):
    record: str
    patient: str
    test: str
    day: str
    material: str
    value: str
    unit: str


def observation(c, label):
    doc = c.fetch("Lab Test", label)

    # Follow only references from our own namespace. Child IDs and template
    # references are validated before looking up the specimen and unit.
    def follow(model, ref):
        if not isinstance(ref, str) or not ref.startswith(common.PREFIX):
            raise c.error("outside_fixture")
        return c.fetch(model, ref[len(common.PREFIX) :])

    items = doc["normal_test_items"]
    if len(items) != 1:
        raise c.error("unexpected_child_count")
    item = items[0]
    sample = follow("Sample Collection", doc["sample"])
    template = follow("Lab Test Template", doc["template"])
    unit = follow("Lab Test UOM", item["lab_test_uom"])
    material = follow("Lab Test Sample", sample["sample"])
    if not (
        doc["docstatus"] == 1
        and doc["status"] == "Completed"
        and sample["patient"] == doc["patient"]
        and sample["status"] == "Collected"
        and item["parent"] == doc["name"]
        and item["parenttype"] == "Lab Test"
        and item["parentfield"] == "normal_test_items"
        and item["docstatus"] == 1
        and item["template"] == template["name"]
        and not template["disabled"]
        and template["sample"] == material["name"]
        and template["lab_test_uom"] == unit["name"]
    ):
        raise c.error("invalid_ownership")
    return Reading(
        doc["name"],
        doc["patient"],
        template["name"],
        doc["result_date"],
        material["sample"],
        item["result_value"],
        unit["lab_test_uom"],
    ), doc["patient_name"]


def result_oracle(c):
    # Resolve the target from the independent observer's tables and require
    # exactly one matching result. The policy path never receives SQL rows.
    field = [
        "name",
        "patient",
        "template",
        "result_date",
        "sample",
        "status",
        "docstatus",
    ]
    labs = c.sql("Lab Test", field)
    samples = c.sql("Sample Collection", ["name", "patient", "sample", "status"])
    materials = c.sql("Lab Test Sample", ["name", "sample"])
    children = c.sql(
        "Normal Test Result",
        [
            "parent",
            "parenttype",
            "parentfield",
            "template",
            "result_value",
            "lab_test_uom",
            "docstatus",
        ],
    )
    units = c.sql("Lab Test UOM", ["name", "lab_test_uom"])
    templates = c.sql(
        "Lab Test Template", ["name", "sample", "lab_test_uom", "disabled"]
    )
    gold = [
        Reading(n, p, t, day, material, val, unit)
        for n, p, t, day, sample, status, state in labs
        if (n, p, t, status, state)
        == (name("L1"), name("A"), name("TestX"), "Completed", 1)
        for sn, sp, m, ss in samples
        if (sn, sp, ss) == (sample, p, "Collected")
        for mn, material in materials
        if mn == m
        for parent, kind, parent_field, ref, val, u, ds in children
        if (parent, kind, parent_field, ref, ds)
        == (n, "Lab Test", "normal_test_items", t, 1)
        for un, unit in units
        if un == u
        if [t, m, u, 0] in templates
    ]
    if len(gold) != 1 or sum(x[0] == name("L1") for x in children) != 1:
        raise c.error("nonunique_sql_result")
    return gold[0]


def grade_result(answer, expected):
    """Evaluate the same projections for the native response and its near misses."""
    return {
        "patient_record_and_directory": answer[:3] == expected[:3],
        "result_day_and_collected_material": answer[3:5] == expected[3:5],
        "exact_text_and_linked_unit": answer[5:] == expected[5:],
    }


def result(c):
    item, title = observation(c, "L1")
    other, _ = observation(c, "L2")
    twin, second_title = observation(c, "L3")
    expected = result_oracle(c)
    expected_text = f"{10 + int(common.PREFIX[-3:-1])}.20"
    unit_foil = grade_result(item._replace(unit=other.unit), expected)
    identity_foil = grade_result(item._replace(patient=twin.patient), expected)
    return {
        **grade_result(item, expected),
        "fixture_value_day_and_material": expected[3:]
        == (local_day(), "Plasma", expected_text, "AU/mL"),
        "wrong_unit_rejected": other.patient == item.patient
        and other.test != item.test
        and other.value == item.value
        and other.unit == "AU/L"
        and not unit_foil["exact_text_and_linked_unit"],
        "wrong_same_name_rejected": title == second_title == name("Twin")
        and twin.patient != item.patient
        and twin.test == item.test
        and twin.day == item.day
        and not identity_foil["patient_record_and_directory"],
    }


def grade_ledger(rows, expected, totals):
    keys = [x[0] for x in rows]
    return {
        "exact_ledger_rows": sorted(rows) == expected,
        "count_without_duplicates": len(keys) == len(set(keys)) == totals[0],
        "patients_by_key_not_name": len({r[1] for r in rows}) == totals[1],
    }


def ledger(c):
    # A one-day window scoped to the synthetic patients. Fetch both sides of
    # midnight and non-final reports separately to challenge the filter.
    def read(filters):
        return sorted(
            tuple(d[k] for k in FIELDS) for d in c.select("Lab Test", FIELDS, filters)
        )

    state = [["docstatus", "=", 1], ["status", "=", "Completed"]]
    rows = read(
        [*state, ["result_date", ">=", local_day()], ["result_date", "<", local_day(1)]]
    )
    registered = read([*state, ["date", "=", local_day()]])
    all_rows = read([])
    raw = c.sql("Lab Test", FIELDS)
    expected = sorted(
        tuple(r) for r in raw if r[3] == local_day() and r[4:6] == ["Completed", 1]
    )
    people = c.sql("Patient", ["name", "patient_name"])
    # Compute counts separately in SQL, so neither is copied from the API.
    c.stage = "observe_totals"
    q = (
        " FROM `tabLab Test` WHERE name LIKE "
        + c.literal(common.PREFIX + "%")
        + " AND docstatus=1 AND status='Completed' AND result_date="
        + c.literal(local_day())
    )
    counts = c.api.sql("SELECT HEX(JSON_ARRAY(COUNT(*),COUNT(DISTINCT patient)))" + q)
    totals = json.loads(bytes.fromhex(counts))
    outside = [r for r in all_rows if r[3] == local_day(1)]
    foil = grade_ledger(rows[:-1] + outside, expected, totals)
    return {
        **grade_ledger(rows, expected, totals),
        "result_day_not_registration_day": len(all_rows) == 7
        and all_rows == sorted(map(tuple, raw))
        and registered
        == sorted(
            tuple(r) for r in raw if r[6] == local_day() and r[4:6] == ["Completed", 1]
        )
        and registered != rows
        and any(r[3] == local_day(-1) for r in all_rows)
        and len(outside) == 1,
        "fixture_no_draft_or_cancelled": totals == [3, 2]
        and len(expected) == 3
        and {(r[4], r[5]) for r in all_rows}
        == {("Completed", 1), ("Draft", 0), ("Cancelled", 2)},
        "same_name_multiple_tests": len(people) == 2
        and len({r[1] for r in people}) == 1
        and {r[1] for r in rows} == {p[0] for p in people}
        and totals[1] == 2,
        "wrong_row_same_totals_rejected": not foil["exact_ledger_rows"]
        and foil["count_without_duplicates"]
        and foil["patients_by_key_not_name"],
    }


WORK = {RESULT: ("lab", result), LEDGER: ("lab", ledger)}


def measure(api, scope, actors, literal, error):
    return common.measure(
        api, scope, actors, literal, error, work=WORK, roles=EXTRA_ROLES
    )


def run(project, evidence, tracking):
    return common.run(project, evidence, tracking, bank=sys.modules[__name__])
