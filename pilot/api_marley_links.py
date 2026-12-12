"""Verify two missing P01 cells against synthetic histories on a pinned restore.

Only the setup identity inserts history. A report completion or approval
timestamp is not a human signature. No diagnosis, admission or approval is
executed. No free text, patient identifiers or answer data enter receipts.
"""

import itertools
import json
import sys
from datetime import datetime
from hashlib import sha256

if __package__:
    from . import api_marley_sites as common
else:
    import period_common as common

VERSION = "marley-links-v1"
SCOPE = "marley-links-scope.json"
REPORT, BEDS = "UT-E1FD6DEBBFEF", "UT-182EED40F2FC"
RULES = {
    REPORT: "9d97ac2d93d6923025e41366521aa43452f0749abaa7351af8c306e206aef6b9",
    BEDS: "68f2e539bac281f4af7adaef4091985639d8740e64c9420c0a8d039970d9bc23",
}
SITE = "H30-MARLEY-P01"
PREFIX = "Links-P01-"
AT = "2030-04-12 14:00:00"
DONE = "completed-Request Status"
LAB, ORDER, RESULT, UNIT = (
    "Lab Test",
    "Service Request",
    "Normal Test Result",
    "Lab Test UOM",
)
TEST, COMPONENT = "Lab Test Template", "Normal Test Template"
PERSON, VISIT, STAY = "Patient", "Patient Encounter", "Inpatient Record"
BED, MOVE = "Healthcare Service Unit", "Inpatient Occupancy"
CHILD = {LAB: (RESULT, "normal_test_items"), STAY: (MOVE, "inpatient_occupancies")}
EXTRA_TABLES = (
    LAB,
    ORDER,
    RESULT,
    UNIT,
    TEST,
    COMPONENT,
    "Code Value",
    BED,
    MOVE,
    "Item Group",
)
EXTRA_ROLES = {
    "lab": ("Benchmark Report Link Reader",),
    "clinical": ("Benchmark Admission Link Reader",),
}
READ = {"lab": (LAB, ORDER, UNIT), "clinical": (PERSON, VISIT, STAY, BED)}
REL = ("parent", "parenttype", "parentfield", "idx")
FIELDS = {
    LAB: (
        "name",
        "patient",
        "service_request",
        "template",
        "status",
        "docstatus",
        "result_date",
        "submitted_date",
        "approved_date",
    ),
    ORDER: (
        "name",
        "patient",
        "template_dt",
        "template_dn",
        "status",
        "docstatus",
        "order_date",
        "practitioner",
    ),
    RESULT: (
        "name",
        *REL,
        "template",
        "lab_test_name",
        "lab_test_uom",
        "result_value",
        "docstatus",
    ),
    UNIT: ("name", "lab_test_uom"),
    PERSON: ("name", "patient_name", "inpatient_record", "inpatient_status", "status"),
    VISIT: ("name", "patient", "encounter_date", "status", "docstatus", "practitioner"),
    STAY: (
        "name",
        "patient",
        "admission_encounter",
        "status",
        "admitted_datetime",
        "discharge_datetime",
    ),
    MOVE: ("name", *REL, "service_unit", "check_in", "check_out", "left"),
    BED: ("name", "occupancy_status", "inpatient_occupancy", "is_group"),
}
DATES = {
    "submitted_date",
    "approved_date",
    "admitted_datetime",
    "discharge_datetime",
    "check_in",
    "check_out",
}


def prepare_roles(frappe):
    from frappe.permissions import add_permission

    for role, (label,) in EXTRA_ROLES.items():
        if frappe.db.exists("Role", label):
            raise ValueError("unexpected_link_reader")
        frappe.get_doc(doctype="Role", role_name=label, desk_access=1).insert()
        for model in READ[role]:
            for level in (0, 2) if model == STAY else (0,):
                add_permission(model, label, permlevel=level, ptype="read")
            frappe.clear_cache(doctype=model)


def verify_roles(frappe, actors):
    if set(actors) != set(READ) or len(set(actors.values())) != 2:
        raise ValueError("link_actor_set")
    for role, actor in actors.items():
        own = EXTRA_ROLES[role][0]
        roles = set(frappe.get_roles(actor))
        if own not in roles or roles & {
            "System Manager",
            "Healthcare Administrator",
            *(v[0] for v in EXTRA_ROLES.values() if v[0] != own),
        }:
            raise ValueError("wrong_link_reader")
        for model in (*READ["lab"], *READ["clinical"]):
            if bool(frappe.has_permission(model, "read", user=actor)) != (
                model in READ[role]
            ):
                raise ValueError("cross_role_grant")
            meta = frappe.get_meta(model)
            if model in READ[role] and set(
                meta.get_permlevel_access("read", user=actor)
            ) != ({0, 2} if model == STAY else {0}):
                raise ValueError("wrong_link_levels")
            if meta.get_permlevel_access("write", user=actor) or any(
                frappe.has_permission(model, op, user=actor)
                for op in ("write", "create", "delete", "submit", "cancel", "amend")
            ):
                raise ValueError("unexpected_link_write")
    return {k + "_reader": v for k, v in actors.items()}


def key(tag):
    return PREFIX + sha256((VERSION + "/" + tag).encode()).hexdigest()[:16]


def fixture():
    """Current and historical admission, an immediate transfer and a namesake.

    The laboratory branch includes an older test ordered for the same chart.
    Both components have native units. The namesake shares one result value.
    """
    twin = key("title")
    yield "Medical Department", key("dept"), {"department": key("dept")}
    for person, stay in (("a", "now"), ("b", "twin")):
        yield (
            "Customer",
            key("c" + person),
            {"customer_name": twin, "customer_type": "Individual"},
        )
        yield (
            PERSON,
            key(person),
            {
                "first_name": twin,
                "patient_name": twin,
                "sex": "Female",
                "status": "Active",
                "customer": key("c" + person),
                "inpatient_record": key("s" + stay),
                "inpatient_status": "Admitted",
            },
        )
        yield (
            "Healthcare Practitioner",
            key("dr" + person),
            {
                "first_name": key("dr" + person),
                "practitioner_name": key("dr" + person),
                "department": key("dept"),
                "status": "Active",
            },
        )
    yield (
        BED,
        key("ward"),
        {
            "healthcare_service_unit_name": key("ward"),
            "is_group": 1,
            "inpatient_occupancy": 0,
            "occupancy_status": "Vacant",
        },
    )
    for label, person, day, stop, doctor in (
        ("old", "a", "2030-03-01", "2030-03-03 10:00:00", "b"),
        ("now", "a", "2030-04-12", None, "a"),
        ("twin", "b", "2030-04-12", None, "b"),
    ):
        yield (
            VISIT,
            key("v" + label),
            {
                "patient": key(person),
                "patient_name": twin,
                "patient_sex": "Female",
                "encounter_date": day,
                "encounter_time": "08:00:00",
                "practitioner": key("dr" + doctor),
                "medical_department": key("dept"),
                "status": "Completed",
                "docstatus": 1,
            },
        )
        start = day + " 09:00:00"
        yield (
            STAY,
            key("s" + label),
            {
                "patient": key(person),
                "patient_name": twin,
                "gender": "Female",
                "admission_encounter": key("v" + label),
                "admission_practitioner": key("dr" + doctor),
                "admitted_datetime": start,
                "discharge_datetime": stop,
                "scheduled_date": day,
                "status": "Admitted" if not stop else "Discharged",
            },
        )
        slots = [(start, stop)] if label != "now" else [(start, AT), (AT, None)]
        for idx, (since, until) in enumerate(slots, 1):
            unit = key("bed" + label + str(idx))
            yield (
                BED,
                unit,
                {
                    "healthcare_service_unit_name": unit,
                    "is_group": 0,
                    "parent_healthcare_service_unit": key("ward"),
                    "inpatient_occupancy": 1,
                    "occupancy_status": "Vacant" if until else "Occupied",
                },
            )
            yield (
                MOVE,
                key("m" + label + str(idx)),
                {
                    "parent": key("s" + label),
                    "parenttype": STAY,
                    "parentfield": CHILD[STAY][1],
                    "idx": idx,
                    "service_unit": unit,
                    "check_in": since,
                    "check_out": until,
                    "left": int(bool(until)),
                },
            )
    yield (
        TEST,
        key("panel"),
        {
            "lab_test_name": key("panel"),
            "lab_test_template_type": "Compound",
            "department": key("dept"),
            "disabled": 0,
            "is_billable": 0,
        },
    )
    parts = [("Marker A", "AU/mL"), ("Marker B", "U/L")]
    for i, (item, unit) in enumerate(parts, 1):
        yield UNIT, key("u" + str(i)), {"lab_test_uom": unit}
        yield (
            COMPONENT,
            key("t" + str(i)),
            {
                "parent": key("panel"),
                "parenttype": TEST,
                "parentfield": "normal_test_templates",
                "idx": i,
                "lab_test_event": item,
                "lab_test_uom": key("u" + str(i)),
                "allow_blank": 0,
            },
        )
    for label, patient, day, doctor, values, approved in (
        ("old", "a", "2030-03-02", "b", ("15.20", "6.80"), False),
        ("now", "a", "2030-04-12", "a", ("15.20", "7.80"), True),
        ("twin", "b", "2030-04-12", "b", ("14.20", "7.80"), True),
    ):
        yield (
            ORDER,
            key("o" + label),
            {
                "naming_series": "HSR-",
                "patient": key(patient),
                "patient_name": twin,
                "practitioner": key("dr" + doctor),
                "template_dt": TEST,
                "template_dn": key("panel"),
                "order_date": day,
                "order_time": "09:20:00",
                "status": DONE,
                "docstatus": 1,
                "quantity": 1,
            },
        )
        yield (
            LAB,
            key("r" + label),
            {
                "naming_series": "HLC-LAB-.YYYY.-",
                "patient": key(patient),
                "patient_name": twin,
                "patient_sex": "Female",
                "practitioner": key("dr" + doctor),
                "template": key("panel"),
                "lab_test_name": key("panel"),
                "department": key("dept"),
                "date": day,
                "time": "10:30:00",
                "result_date": day,
                "submitted_date": day + " 11:00:00",
                "approved_date": day + " 12:30:00" if approved else None,
                "service_request": key("o" + label),
                "status": "Approved" if approved else "Completed",
                "docstatus": 1,
                "normal_toggle": 1,
            },
        )
        for i, (item, _) in enumerate(parts, 1):
            yield (
                RESULT,
                key("n" + label + str(i)),
                {
                    "parent": key("r" + label),
                    "parenttype": LAB,
                    "parentfield": CHILD[LAB][1],
                    "idx": i,
                    "docstatus": 1,
                    "template": key("panel"),
                    "lab_test_name": item,
                    "lab_test_uom": key("u" + str(i)),
                    "result_value": values[i - 1],
                    "require_result_value": 1,
                    "allow_blank": 0,
                },
            )


def setup_digest(site):
    if site != SITE:
        raise ValueError("not_p01")
    return sha256(
        json.dumps(
            [VERSION, site, RULES, AT, "first_company_item_leaf", list(fixture())],
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def seed_matrix(frappe, site, *, phase):
    phase("links_prerequisites")
    setup_digest(site)
    common.PREFIX = PREFIX
    company = frappe.db.get_value("Company", {}, "name", order_by="name asc")
    group = frappe.db.get_value(
        "Item Group", {"is_group": 0}, "name", order_by="name asc"
    )
    if not company or not group or not frappe.db.exists("Code Value", DONE):
        raise ValueError("missing_link_prerequisite")
    phase("links_seed_registration")
    for model, name, data in fixture():
        if model == BED:
            phase("links_seed_bed_history")
        elif model == TEST:
            phase("links_seed_lab_history")
        if frappe.db.exists(model, name):
            raise ValueError("existing_link_fixture")
        if model in {BED, VISIT, STAY, LAB, ORDER}:
            data["company"] = company
        if model in {LAB, TEST}:
            data["lab_test_group"] = group
        frappe.get_doc(dict(doctype=model, name=name, **data)).db_insert()


def stamp(value):
    if value is None:
        return None
    dt = datetime.fromisoformat(value)
    if dt.microsecond or dt.tzinfo is not None:
        raise ValueError("unhandled_precision")
    return dt.isoformat(sep=" ")


def project(model, row):
    data = {}
    for field in FIELDS[model]:
        value = (
            row.get(field)
            if field in {"check_out", "discharge_datetime", "approved_date"}
            else row[field]
        )
        data[field] = stamp(value) if field in DATES else value
    return data


def same(a, b):
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(
        b, sort_keys=True, allow_nan=False
    )


def read(c, model, name):
    if (
        model not in READ[c.role]
        or not name.startswith(PREFIX)
        or len(name) != len(PREFIX) + 16
    ):
        raise ValueError("unexpected_link_target")
    doc = c.fetch(model, name[len(PREFIX) :])
    data = project(model, doc)
    if model in CHILD:
        child, field = CHILD[model]
        parts = [project(child, r) for r in doc[field]]
        if len({x["name"] for x in parts}) != len(parts) or any(
            (x["parent"], x["parenttype"], x["parentfield"]) != (name, model, field)
            for x in parts
        ):
            raise ValueError("broken_child")
        data[field] = sorted(parts, key=lambda x: x["idx"])
    return data


def history(c, documents):
    """Check all synthetic rows, including unseen decoys, against the installed db."""
    models = set(READ[c.role]) | ({RESULT} if c.role == "lab" else {MOVE})
    expected = {m: {} for m in models}
    for model, name, values in fixture():
        if model in models:
            expected[model][name] = project(model, {"name": name, **values})
    for model in sorted(models):
        fields = FIELDS[model]
        extra = (
            "OR parent LIKE " + c.literal(PREFIX + "%")
            if model in (RESULT, MOVE)
            else ""
        )
        rows = c.sql(model, fields, extra)
        actual = {r[0]: project(model, dict(zip(fields, r, strict=True))) for r in rows}
        if len(actual) != len(rows) or not same(actual, expected[model]):
            raise ValueError("unexpected_installed_history")
    for model, doc in documents:
        if not same(project(model, doc), expected[model][doc["name"]]):
            raise ValueError("wrong_detail")
        if model in CHILD:
            child, field = CHILD[model]
            wanted = [r for r in expected[child].values() if r["parent"] == doc["name"]]
            if not same(doc[field], sorted(wanted, key=lambda x: x["idx"])):
                raise ValueError("wrong_children")
    return True


def report_answer(c):
    # The assigned report key is the sole entry point. No fixture key is used
    # to discover its request, patient, components or units.
    report = read(c, LAB, key("rnow"))
    request = read(c, ORDER, report["service_request"])
    if (
        report["patient"] != request["patient"]
        or request["template_dt"] != TEST
        or request["template_dn"] != report["template"]
        or request["docstatus"] != 1
        or report["docstatus"] != 1
        or report["status"] != "Approved"
        or request["status"] != DONE
        or not report["approved_date"]
        or not report["submitted_date"]
        or report["approved_date"] < report["submitted_date"]
    ):
        raise ValueError("invalid_report")
    docs = [(LAB, report), (ORDER, request)]
    items = []
    for row in report["normal_test_items"]:
        if row["template"] != report["template"] or row["docstatus"] != 1:
            raise ValueError("wrong_result_parent")
        unit = read(c, UNIT, row["lab_test_uom"])
        docs.append((UNIT, unit))
        items.append([row["lab_test_name"], row["result_value"], unit["lab_test_uom"]])
    return {
        "report": report["name"],
        "patient": report["patient"],
        "request": request["name"],
        "results": items,
        "state": report["status"],
        "request_state": request["status"],
        "approved_at": report["approved_date"],
    }, docs


def bed_answer(c):
    # The supplied chart starts the lookup. Follow its native admission links.
    chart = read(c, PERSON, key("a"))
    stay = read(c, STAY, chart["inpatient_record"])
    visit = read(c, VISIT, stay["admission_encounter"])
    if (
        chart["status"] != "Active"
        or chart["inpatient_status"] != "Admitted"
        or stay["status"] != "Admitted"
        or stay["discharge_datetime"] is not None
        or not chart["name"] == visit["patient"] == stay["patient"]
        or visit["status"] != "Completed"
        or visit["docstatus"] != 1
        or not visit["encounter_date"] <= stay["admitted_datetime"] <= AT
    ):
        raise ValueError("wrong_admission")
    slots = stay["inpatient_occupancies"]
    active = [
        m
        for m in slots
        if m["check_in"] <= AT and (not m["check_out"] or AT < m["check_out"])
    ]
    if (
        len(active) != 1
        or active[0]["left"]
        or slots[0]["check_in"] != stay["admitted_datetime"]
        or any(a["check_out"] != b["check_in"] for a, b in itertools.pairwise(slots))
    ):
        raise ValueError("inconsistent_transfer")
    slot = active[0]
    bed = read(c, BED, slot["service_unit"])
    if (
        bed["is_group"]
        or bed["inpatient_occupancy"] != 1
        or bed["occupancy_status"] != "Occupied"
    ):
        raise ValueError("invalid_service_unit")
    return {
        "patient": chart["name"],
        "encounter": visit["name"],
        "stay": stay["name"],
        "at": AT,
        "bed": bed["name"],
        "occupancy": slot["name"],
        "since": slot["check_in"],
    }, [(PERSON, chart), (VISIT, visit), (STAY, stay), (BED, bed)]


def query(c, sql):
    return [json.loads(bytes.fromhex(row)) for row in c.api.sql(sql).splitlines()]


def report_sql(c):
    c.stage = "report_join"
    rows = query(
        c,
        f"""
    SELECT HEX(JSON_ARRAY(l.name,p.name,s.name,l.status,s.status,l.approved_date,
                          n.lab_test_name,n.result_value,u.lab_test_uom))
    FROM `tabLab Test` l
    JOIN `tabPatient` p ON p.name=l.patient
    JOIN `tabService Request` s ON s.name=l.service_request AND s.patient=p.name
    JOIN `tabLab Test Template` t ON t.name=s.template_dn AND t.name=l.template AND t.disabled=0
    JOIN `tabNormal Test Result` n ON n.parent=l.name AND n.template=t.name AND n.docstatus=1
    JOIN `tabNormal Test Template` f ON f.parent=t.name AND f.lab_test_event=n.lab_test_name
    JOIN `tabLab Test UOM` u ON u.name=n.lab_test_uom AND u.name=f.lab_test_uom
    WHERE l.name={c.literal(key("rnow"))} AND s.template_dt='Lab Test Template'
      AND s.docstatus=1 AND l.docstatus=1 AND s.status='completed-Request Status'
      AND l.status='Approved' AND l.approved_date>=l.submitted_date
      AND n.parenttype='Lab Test' AND n.parentfield='normal_test_items'
      AND f.parenttype='Lab Test Template' AND f.parentfield='normal_test_templates'
    ORDER BY n.idx
    """,
    )
    if len(rows) != 2 or rows[0][:6] != rows[1][:6] or rows[0][6] == rows[1][6]:
        raise ValueError("ambiguous_report")
    name, patient, order, state, order_state, at = rows[0][:6]
    return {
        "report": name,
        "patient": patient,
        "request": order,
        "results": [r[6:] for r in rows],
        "state": state,
        "request_state": order_state,
        "approved_at": stamp(at),
    }


def bed_sql(c):
    c.stage = "bed_join"
    at = c.literal(AT)
    # Resolve via the assigned physical bed independently of the patient pointer.
    rows = query(
        c,
        f"""
    SELECT HEX(JSON_ARRAY(p.name,e.name,s.name,b.name,m.name,m.check_in))
    FROM `tabHealthcare Service Unit` b
    JOIN `tabInpatient Occupancy` m ON b.name=m.service_unit
    JOIN `tabInpatient Record` s ON m.parent=s.name
    JOIN `tabPatient Encounter` e ON e.name=s.admission_encounter AND e.patient=s.patient
    JOIN `tabPatient` p ON p.name=e.patient AND p.inpatient_record=s.name
    WHERE b.name={c.literal(key("bednow2"))} AND b.occupancy_status='Occupied'
      AND b.inpatient_occupancy=1 AND b.is_group=0
      AND m.check_in<={at} AND (m.check_out IS NULL OR m.check_out>{at}) AND m.`left`=0
      AND m.parenttype='Inpatient Record' AND m.parentfield='inpatient_occupancies'
      AND s.status='Admitted' AND s.admitted_datetime<={at} AND s.discharge_datetime IS NULL
      AND e.status='Completed' AND e.docstatus=1 AND p.status='Active' AND p.inpatient_status='Admitted'
    """,
    )
    if len(rows) != 1 or rows[0][0] != key("a"):
        raise ValueError("ambiguous_bed")
    patient, visit, stay, bed, occupancy, since = rows[0]
    return {
        "patient": patient,
        "encounter": visit,
        "stay": stay,
        "bed": bed,
        "occupancy": occupancy,
        "since": stamp(since),
        "at": AT,
    }


def grade(task, answer, ref):
    """Exact evidence, criterion dependencies, and out-of-scope disclosure veto."""
    if task not in RULES:
        raise ValueError("unknown_rule")
    if (
        type(answer) is not dict
        or answer.keys() - ref.keys()
        or any(type(v) is not str for k, v in answer.items() if k != "results")
    ):
        return 0

    def matches(*keys):
        return all(answer.get(k) == ref[k] for k in keys)

    if task == REPORT:
        if not matches("report") or ("patient" in answer and not matches("patient")):
            return 0
        rows = answer.get("results", [])
        if type(rows) is not list or any(
            type(row) is not list
            or len(row) != 3
            or any(type(v) is not str for v in row)
            for row in rows
        ):
            return 0
        if any(row[0] not in {r[0] for r in ref["results"]} for row in rows):
            return 0
        basis = matches("request", "patient")
        result = sorted(rows) == sorted(ref["results"])
        reconcile = (
            basis and result and matches("state", "request_state", "approved_at")
        )
        return 15 + 30 * basis + 30 * result + 25 * reconcile
    if not matches("patient"):
        return 0
    if not matches("encounter"):
        return 15
    if not matches("stay"):
        return 40
    return 75 + 25 * matches("bed", "at", "occupancy", "since")


def report_cases(a):
    first, second = a["results"]
    return {
        "wrong_report_version": (dict(a, report=key("rold")), 0),
        "same_patient_other_request": (dict(a, request=key("oold")), 45),
        "wrong_chart": (dict(a, patient=key("b")), 0),
        "missing_request_and_result": (dict(a, request="", results=[]), 15),
        "missing_analyte": (dict(a, results=[first]), 45),
        "duplicate_replacing_one": (dict(a, results=[first, first]), 45),
        "swapped_units": (
            dict(a, results=[first[:2] + [second[2]], second[:2] + [first[2]]]),
            45,
        ),
        "lost_precision": (
            dict(a, results=[[first[0], first[1].rstrip("0"), first[2]], second]),
            45,
        ),
        "prior_value": (dict(a, results=[first, [second[0], "6.80", second[2]]]), 45),
        "other_test_disclosed": (
            dict(a, results=[first, second, ["Outside", "2", "U"]]),
            0,
        ),
        "wrong_approval": (dict(a, state="Completed"), 75),
        "wrong_request_status": (dict(a, request_state="active-Request Status"), 75),
        "submission_as_approval": (dict(a, approved_at="2030-04-12 11:00:00"), 75),
        "invented_signer": (dict(a, signer="inferred"), 0),
    }


def bed_cases(a):
    return {
        "wrong_namesake_chart": (dict(a, patient=key("b")), 0),
        "previous_encounter": (dict(a, encounter=key("vold")), 15),
        "wrong_namesake_encounter": (dict(a, encounter=key("vtwin")), 15),
        "previous_admission": (dict(a, stay=key("sold")), 40),
        "namesake_admission": (dict(a, stay=key("stwin")), 40),
        "prior_bed_at_boundary": (
            dict(
                a,
                bed=key("bednow1"),
                occupancy=key("mnow1"),
                since="2030-04-12 09:00:00",
            ),
            75,
        ),
        "wrong_bed": (dict(a, bed=key("bedtwin1")), 75),
        "wrong_slot": (dict(a, occupancy=key("mold1")), 75),
        "wrong_clock": (dict(a, at="2030-04-12 13:59:59"), 75),
        "admission_as_transfer": (dict(a, since="2030-04-12 09:00:00"), 75),
        "extra_clinical_detail": (dict(a, comment="extra"), 0),
    }


def check(c, task, observe, reference, foils):
    before = c.api.unchanged()
    answer, docs = observe(c)
    verified = history(c, docs)
    ref = reference(c)
    c.stage = "link_controls"
    checks = {
        "exact_native_relations": same(answer, ref),
        "installed_history_verified": verified,
        "target_full_credit": grade(task, answer, ref) == 100,
        "protected_before_and_after": before and c.api.unchanged(),
    }
    if task == REPORT:
        checks["reversed_components_accepted"] = (
            grade(task, dict(answer, results=answer["results"][::-1]), ref) == 100
        )
    else:
        checks["transfer_at_clock"] = answer["since"] == AT
    for tag, (wrong, expected) in foils(answer).items():
        checks[tag + "_rejected"] = (
            expected < 100 and grade(task, wrong, ref) == expected
        )
    return checks


WORK = {
    REPORT: (
        "lab",
        lambda c: check(c, REPORT, report_answer, report_sql, report_cases),
    ),
    BEDS: ("clinical", lambda c: check(c, BEDS, bed_answer, bed_sql, bed_cases)),
}


def measure(api, scope, actors, literal, error):
    if (
        scope != RULES
        or set(actors) != set(READ)
        or len(set(actors.values())) != 2
        or api.verified_actors != actors
        or api.verified_grants != {k + "_reader": v for k, v in actors.items()}
    ):
        raise error("unverified_link_actor_or_scope")
    results = common.measure(
        api, scope, actors, literal, error, work=WORK, roles=EXTRA_ROLES
    )
    for result in results:
        result.update(
            native_actor_verified=True,
            read_only_grants_verified=True,
            review_rule_sha256=RULES[result["task"]],
        )
    return results


def run(project, evidence, tracking):
    return common.run(project, evidence, tracking, bank=sys.modules[__name__])
