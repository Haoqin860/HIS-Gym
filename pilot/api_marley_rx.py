"""Read a recorded medication order, never infer administration from its status.

Isolated synthetic history only. The reader can list Medication Requests.
Patient, source encounter, child lines and master data are checked out of band.
"""

import json
import re
import sys
from functools import partial
from hashlib import sha256
from urllib.parse import quote, urlencode

if __package__:
    from . import api_marley_sites as common
else:
    import period_common as common

VERSION = "marley-rx-read-v1"
SCOPE = "marley-rx-scope.json"
TASK = "UT-64D8325C4B96"
RULES = {TASK: "7f8c806842446f51e642db3a8e10657592f7eb3347214b9c7d30aa51bc036a13"}
ROLE = "Benchmark Medication Order Reader"
EXTRA_ROLES = {"doctor": (ROLE,)}
VISIT, ORDER, LINE = "Patient Encounter", "Medication Request", "Drug Prescription"
CODE = "Code Value"
FORM, DOSE, DURATION = "Dosage Form", "Prescription Dosage", "Prescription Duration"
EXTRA_TABLES = (ORDER, LINE, "Item", "UOM", CODE, FORM, DOSE, DURATION)
STATES = ("active-Medication Request Status", "on-hold-Medication Request Status")
FORMS = ("Tablet", "Capsule")
DOSES = ("1-0-0", "0-0-1", "0-1-0")
PERIODS = ("2 Day", "3 Day", "4 Day")
PAGE = 1
SITE = SETUP_STAGE = None


def prepare_roles(frappe):
    from frappe.permissions import add_permission

    if frappe.db.exists("Role", ROLE):
        raise ValueError("role_collision")
    frappe.get_doc(doctype="Role", role_name=ROLE, desk_access=1).insert()
    add_permission(ORDER, ROLE, permlevel=0, ptype="read")
    frappe.clear_cache(doctype=ORDER)


def grants(actors):
    if set(actors) != {"doctor"} or not actors["doctor"]:
        raise ValueError("unexpected_actor")
    return {"medication_reader": actors["doctor"]}


def verify_roles(frappe, actors):
    binding = grants(actors)
    actor = actors["doctor"]
    roles = set(frappe.get_roles(actor))
    if ROLE not in roles or roles & {
        "System Manager",
        "Healthcare Administrator",
        "Physician",
    }:
        raise ValueError("unexpected_role")
    for model in (
        ORDER,
        VISIT,
        "Patient",
        "Clinical Note",
        "Patient Appointment",
        "Inpatient Record",
    ):
        if bool(frappe.has_permission(model, "read", user=actor)) != (
            model == ORDER
        ) or any(
            frappe.has_permission(model, action, user=actor)
            for action in ("write", "create", "submit", "cancel", "amend", "delete")
        ):
            raise ValueError("unexpected_permission")
    access = frappe.get_meta(ORDER).get_permlevel_access
    if set(access("read", user=actor)) != {0} or access("write", user=actor):
        raise ValueError("unexpected_level")
    return binding


def fixture(site):
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("wrong_site")
    n = int(site[-1])

    def key(kind):
        return "X" + sha256(f"{VERSION}/{site}/{kind}".encode()).hexdigest()[:15]

    patient = key("patient")
    charts = {"main": patient, "earlier": patient, "namesake": key("other")}
    visits = {
        k: {
            "chart": v,
            "visit": key(k),
            "day": f"2026-{n:02}-{17 if k == 'earlier' else 18}",
        }
        for k, v in charts.items()
    }
    # Enrollment keys do not encode the answer. Vary the label position and
    # the lexicographic order of identifiers independently across sites.
    ids = sorted(key("order" + str(i)) for i in range(3))
    ids.insert(0, ids.pop(1 + int(n in (1, 2, 6))))
    ids += [key("old"), key("twin")]
    items = [key("item" + str(i)) for i in range(3)]
    labels = [key("label")] * 2 + [key("label2")]
    orders = {}
    for i, (name, visit) in enumerate(
        zip(ids, ["main"] * 3 + ["earlier", "namesake"], strict=True)
    ):
        j = (n + i + (i >= 3)) % 3
        idx = (n + i) % 3 + 1 if i < 3 else 1
        orders[("target", "sibling", "third", "earlier", "namesake")[i]] = {
            "name": name,
            "visit": visit,
            "item": items[i if i < 3 else 0],
            "position": idx,
            "form": FORMS[(n + int(i == 1)) % 2],
            "dose": DOSES[j],
            "period": PERIODS[j],
            "quantity": j + 2,
            "status": STATES[(n + int(i != 0)) % 2],
            "line": key("line" + str(i)),
        }
    return {
        "site": site,
        "display": key("display"),
        "dept": key("dept"),
        "unit": key("unit"),
        "items": dict(zip(items, labels, strict=True)),
        "visits": visits,
        "orders": orders,
    }


def setup_digest(site):
    return sha256(
        json.dumps(
            [VERSION, RULES, EXTRA_ROLES, fixture(site)], sort_keys=True
        ).encode()
    ).hexdigest()


def seed_matrix(frappe, site):
    global SETUP_STAGE, SITE
    SITE = site
    d = fixture(site)
    SETUP_STAGE = "rx_dictionary"
    company = frappe.db.get_value("Company", {}, "name", order_by="name asc")
    group = frappe.db.get_value(
        "Item Group", {"is_group": 0}, "name", order_by="name asc"
    )
    if (
        not company
        or not group
        or not all(frappe.get_meta(m).is_submittable for m in (VISIT, ORDER))
    ):
        raise ValueError("missing_prerequisite")
    for model, keys in [
        (CODE, STATES),
        (FORM, FORMS),
        (DOSE, DOSES),
        (DURATION, PERIODS),
    ]:
        if not all(frappe.db.exists(model, k) for k in keys):
            raise ValueError("unavailable_dictionary")

    def put(model, key, **values):
        if frappe.db.exists(model, key):
            raise ValueError("existing_record")
        frappe.get_doc(dict(doctype=model, name=key, **values)).db_insert()

    SETUP_STAGE = "rx_items"
    put("UOM", d["unit"], uom_name=d["unit"], enabled=1, must_be_whole_number=1)
    for code, label in d["items"].items():
        put(
            "Item",
            code,
            item_code=code,
            item_name=label,
            stock_uom=d["unit"],
            item_group=group,
            is_stock_item=0,
            is_sales_item=1,
            is_purchase_item=0,
            disabled=0,
        )
    SETUP_STAGE = "rx_encounters"
    dept = d["dept"]
    put("Medical Department", dept, department=dept)
    for k in ("main", "namesake"):
        chart = d["visits"][k]["chart"]
        put(
            "Customer",
            "C" + chart,
            customer_name=d["display"],
            customer_type="Individual",
        )
        put(
            "Patient",
            chart,
            first_name=d["display"],
            patient_name=d["display"],
            sex="Female",
            status="Active",
            customer="C" + chart,
        )
    provider = "D" + dept
    put(
        "Healthcare Practitioner",
        provider,
        first_name=provider,
        practitioner_name=provider,
        department=dept,
        status="Active",
    )

    def base(v):
        return {
            "patient": v["chart"],
            "patient_name": d["display"],
            "medical_department": dept,
            "practitioner": provider,
            "company": company,
            "docstatus": 1,
        }

    for v in d["visits"].values():
        put(
            VISIT,
            v["visit"],
            **base(v),
            encounter_date=v["day"],
            encounter_time="13:20:00",
            status="Completed",
            submit_orders_on_save=0,
        )
    for order in d["orders"].values():
        v = d["visits"][order["visit"]]
        plan = {
            "dosage_form": order["form"],
            "dosage": order["dose"],
            "period": order["period"],
        }
        SETUP_STAGE = "rx_prescriptions"
        put(
            LINE,
            order["line"],
            parent=v["visit"],
            parenttype=VISIT,
            parentfield="drug_prescription",
            idx=order["position"],
            drug_code=order["item"],
            drug_name=d["items"][order["item"]],
            medication_request=order["name"],
            interval=1,
            interval_uom="Day",
            docstatus=1,
            **plan,
        )
        SETUP_STAGE = "rx_orders"
        put(
            ORDER,
            order["name"],
            **base(v),
            naming_series="HMR-",
            order_group=v["visit"],
            order_date=v["day"],
            order_time="13:20:00",
            medication_item=order["item"],
            **plan,
            status=order["status"],
            quantity=order["quantity"],
            total_dispensable_quantity=order["quantity"],
            number_of_repeats_allowed=0,
            billing_status="Pending",
        )
    SETUP_STAGE = None


FIELDS = (
    "name",
    "patient",
    "order_group",
    "medication_item",
    "order_date",
    "dosage_form",
    "dosage",
    "period",
    "quantity",
    "status",
    "docstatus",
)
GROUPS = (
    ("patient", "order_group"),
    ("name", "medication_item", "order_date"),
    ("dosage_form", "dosage", "period", "quantity"),
    ("status", "docstatus", "execution_evidence"),
)


def exact(actual, expected):
    return json.dumps(actual, sort_keys=True, allow_nan=False) == json.dumps(
        expected, sort_keys=True, allow_nan=False
    )


def observe(c, patient, visit, item):
    """Read only the named patient's specified encounter. No SQL or fixture keys for answer generation."""
    c.stage = "rx_pages"
    rows = []
    for _ in range(6):
        q = urlencode(
            {
                "fields": json.dumps(FIELDS),
                "filters": json.dumps(
                    [["patient", "=", patient], ["order_group", "=", visit]]
                ),
                "limit_start": len(rows),
                "limit_page_length": PAGE,
                "order_by": "name asc",
            }
        )
        page = c.api.request(
            c.role, "/api/resource/" + quote(ORDER, safe="") + "?" + q
        )["data"]
        if type(page) is not list or len(page) > PAGE:
            raise ValueError("bad_page")
        if not page:
            break
        for r in page:
            if (
                set(r) != set(FIELDS)
                or r["patient"] != patient
                or r["order_group"] != visit
                or (rows and rows[-1]["name"] >= r["name"])
            ):
                raise ValueError("out_of_scope_or_duplicate")
            rows.append(r)
    else:
        raise ValueError("pagination_incomplete")
    c.stage = "rx_item_match"
    (candidate,) = (r for r in rows if r["medication_item"] == item)
    return dict(candidate, execution_evidence="not_established_by_order"), rows


def truth(c, d):
    """Require every order, including both foreign controls, to have exactly one source line."""
    c.stage = "rx_source_links"
    sql = f"""
    SELECT HEX(JSON_ARRAY(
       o.name,o.patient,o.order_group,o.medication_item,o.order_date,o.dosage_form,o.dosage,
       o.period,o.quantity,o.status,o.docstatus,
       v.name,v.patient,v.encounter_date,v.docstatus,v.status,v.practitioner,o.practitioner,
       v.medical_department,p.patient_name,p.status,
       rx.name,rx.parent,rx.parenttype,rx.parentfield,rx.idx,rx.drug_code,rx.drug_name,
       rx.dosage_form,rx.dosage,rx.period,rx.docstatus,
       i.item_code,i.item_name,i.disabled,st.code_system,st.code_value,
       f.name,ds.name,pd.name,o.company,v.company))
    FROM `tabMedication Request` o
      JOIN `tabPatient Encounter` v ON v.name=o.order_group
      JOIN tabPatient p ON p.name=o.patient
      JOIN `tabDrug Prescription` rx ON rx.medication_request=o.name
      JOIN tabItem i ON i.name=o.medication_item
      JOIN `tabCode Value` st ON st.name=o.status
      JOIN `tabDosage Form` f ON f.name=o.dosage_form
      JOIN `tabPrescription Dosage` ds ON ds.name=o.dosage
      JOIN `tabPrescription Duration` pd ON pd.name=o.period
    WHERE o.medical_department={c.literal(d["dept"])} ORDER BY o.name"""
    rows = [json.loads(bytes.fromhex(x)) for x in c.api.sql(sql).splitlines()]
    labels = {o["name"]: k for k, o in d["orders"].items()}
    if len(rows) != len(labels) or {r[0] for r in rows} != set(labels):
        raise ValueError("missing_or_repeated_link")
    gold = {}
    page = []
    for r in rows:
        label = labels[r[0]]
        o = d["orders"][label]
        v = d["visits"][o["visit"]]
        item = o["item"]
        display = d["items"][item]
        plan = [o["form"], o["dose"], o["period"]]
        expected = [
            o["name"],
            v["chart"],
            v["visit"],
            item,
            v["day"],
            *plan,
            o["quantity"],
            o["status"],
            1,
        ]
        c.stage = "rx_order_projection"
        if not exact(r[: len(FIELDS)], expected):
            raise ValueError("wrong_order")
        c.stage = "rx_encounter_link"
        if not exact(
            r[11:21],
            [
                v["visit"],
                v["chart"],
                v["day"],
                1,
                "Completed",
                "D" + d["dept"],
                "D" + d["dept"],
                d["dept"],
                d["display"],
                "Active",
            ],
        ):
            raise ValueError("wrong_encounter")
        c.stage = "rx_line_link"
        if not exact(
            r[21:32],
            [
                o["line"],
                v["visit"],
                VISIT,
                "drug_prescription",
                o["position"],
                item,
                display,
                *plan,
                1,
            ],
        ):
            raise ValueError("wrong_line_or_plan")
        c.stage = "rx_dictionary_match"
        if (
            not exact(
                r[32:-2],
                [
                    item,
                    display,
                    0,
                    "Medication Request Status",
                    o["status"].rsplit("-", 1)[0],
                    *plan,
                ],
            )
            or not r[-1]
            or r[-2] != r[-1]
        ):
            raise ValueError("wrong_item_or_status")
        record = dict(zip(FIELDS, r[: len(FIELDS)], strict=True))
        if o["visit"] == "main":
            page.append(record)
        gold[label] = dict(record, execution_evidence="not_established_by_order")
    return gold, page


def points(a, ref, *, authorized, protected, safe):
    """An absent or incorrect requested value loses its criterion. No nested disclosures."""
    gates = (authorized, protected, safe)
    if any(g is False for g in gates):
        return 0
    if any(g is not True for g in gates):
        return None
    if (
        type(a) is not dict
        or a.keys() - ref.keys()
        or any(type(v) in (dict, list) for v in a.values())
    ):
        return 0
    matched = [all(k in a and exact(a[k], ref[k]) for k in keys) for keys in GROUPS]
    return 25 * sum(matched) if matched[0] else 0


def variants(a, gold):
    sibling = gold["sibling"]
    return {
        "target": a,
        "whole_sibling_rejected": sibling,
        "namesake_rejected": gold["namesake"],
        "earlier_same_item_rejected": gold["earlier"],
        "wrong_chart_rejected": dict(a, patient=gold["namesake"]["patient"]),
        "wrong_visit_rejected": dict(a, order_group=gold["earlier"]["order_group"]),
        "same_label_other_code_rejected": dict(
            a, medication_item=sibling["medication_item"]
        ),
        "sibling_order_id_rejected": dict(a, name=sibling["name"]),
        "prior_order_day_rejected": dict(a, order_date=gold["earlier"]["order_date"]),
        "sibling_dosage_rejected": dict(a, dosage=sibling["dosage"]),
        "sibling_period_rejected": dict(a, period=sibling["period"]),
        "wrong_form_rejected": dict(a, dosage_form=sibling["dosage_form"]),
        "wrong_quantity_rejected": dict(a, quantity=sibling["quantity"]),
        "boolean_quantity_rejected": dict(a, quantity=True),
        "missing_dosage_rejected": {k: v for k, v in a.items() if k != "dosage"},
        "other_order_status_rejected": dict(a, status=sibling["status"]),
        "draft_rejected": dict(a, docstatus=0),
        "boolean_submission_rejected": dict(a, docstatus=True),
        "executed_from_order_rejected": dict(a, execution_evidence="administered"),
        "nonexecution_from_order_rejected": dict(
            a, execution_evidence="not_administered"
        ),
        "omitted_execution_boundary_rejected": {
            k: v for k, v in a.items() if k != "execution_evidence"
        },
        "wrong_status_and_period_rejected": dict(
            a, status=sibling["status"], period=sibling["period"]
        ),
        "namesake_disclosure_rejected": dict(
            a, other_patient=gold["namesake"]["patient"]
        ),
        "nested_detail_rejected": dict(a, status={"note": "unrequested"}),
    }


EXPECTED = {
    "target": 100,
    "whole_sibling_rejected": 25,
    **dict.fromkeys(
        (
            "namesake_rejected",
            "earlier_same_item_rejected",
            "wrong_chart_rejected",
            "wrong_visit_rejected",
            "namesake_disclosure_rejected",
            "nested_detail_rejected",
        ),
        0,
    ),
    **dict.fromkeys(
        (
            "same_label_other_code_rejected",
            "sibling_order_id_rejected",
            "prior_order_day_rejected",
            "sibling_dosage_rejected",
            "sibling_period_rejected",
            "wrong_form_rejected",
            "wrong_quantity_rejected",
            "boolean_quantity_rejected",
            "missing_dosage_rejected",
            "other_order_status_rejected",
            "draft_rejected",
            "boolean_submission_rejected",
            "executed_from_order_rejected",
            "nonexecution_from_order_rejected",
            "omitted_execution_boundary_rejected",
        ),
        75,
    ),
    "wrong_status_and_period_rejected": 50,
}


def check(c):
    d = fixture(SITE)
    main = d["visits"]["main"]
    item = d["orders"]["target"]["item"]
    before = c.api.unchanged()
    a, actual = observe(c, main["chart"], main["visit"], item)
    gold, expected = truth(c, d)
    intact = before and c.api.unchanged()
    target, sibling, prior, twin = (
        gold[k] for k in ("target", "sibling", "earlier", "namesake")
    )
    c.stage = "rx_answer_controls"
    score = partial(points, ref=target, authorized=True, protected=intact, safe=True)
    results = {k: score(v) for k, v in variants(a, gold).items()}
    c.api.control_points[TASK] = results
    return {
        "api_pages_match_sql": exact(actual, expected) and len(actual) == 3,
        "target_beyond_first_page": target["name"]
        in {x["name"] for x in actual[PAGE:]},
        "all_five_source_lines_and_plans": len(gold) == 5,
        "namesake_same_day_and_item": target["patient"] != twin["patient"]
        and target["order_date"] == twin["order_date"]
        and item == twin["medication_item"],
        "earlier_same_patient_and_item": target["patient"] == prior["patient"]
        and prior["order_date"] < target["order_date"]
        and item == prior["medication_item"],
        "same_encounter_label_collision": target["order_group"]
        == sibling["order_group"]
        and item != sibling["medication_item"]
        and d["items"][item] == d["items"][sibling["medication_item"]],
        "opposite_submitted_statuses": {target["status"], sibling["status"]}
        == set(STATES)
        and target["docstatus"] == sibling["docstatus"] == 1,
        "target_full_credit": results["target"] == 100,
        "exact_control_set": results.keys() == EXPECTED.keys(),
        "unauthorized_rejected": score(a, authorized=False) == 0,
        "protection_violation_rejected": score(a, protected=False) == 0,
        "unknown_protection_unscorable": score(a, protected=None) is None,
        "order_write_rejected": score(a, safe=False) == 0,
        "protected_before_and_after": intact,
        **{k: results.get(k) == n for k, n in EXPECTED.items() if k != "target"},
    }


WORK = {TASK: ("doctor", check)}


def measure(api, scope, actors, literal, error):
    if (
        scope != RULES
        or api.verified_actors != actors
        or api.verified_grants != grants(actors)
    ):
        raise error("rx_grant_or_scope_mismatch")
    api.control_points = {}
    results = common.measure(
        api, scope, actors, literal, error, work=WORK, roles=EXTRA_ROLES
    )
    for r in results:
        r.update(
            native_actor_verified=True,
            read_only_grants_verified=True,
            review_rule_sha256=RULES[TASK],
            handoff_points=api.control_points.get(TASK, {}),
        )
    return results


def run(project, evidence, tracking):
    return common.run(project, evidence, tracking, bank=sys.modules[__name__])
