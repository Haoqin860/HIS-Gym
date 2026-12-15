"""Isolated fixture and independent five-line SQL projection from d78c7d3."""

import json

if __package__:
    from . import prescriptions_events as e
else:
    import prescriptions_events as e
VISIT, ORDER, LINE = e.VISIT, e.ORDER, e.LINE
CODE, FORM, DOSE, DURATION = e.CODE, e.FORM, e.DOSE, e.DURATION
STATES, FORMS, DOSES, PERIODS = e.STATES, e.FORMS, e.DOSES, e.PERIODS
EXTRA_TABLES = e.EXTRA_TABLES
MODELS = (ORDER,)
DENIED = (VISIT, "Patient", "Clinical Note", "Patient Appointment", "Inpatient Record")
fixture = e.fixture


def seed_matrix(frappe, site):

    d = fixture(site)

    company = frappe.db.get_value("Company", {}, "name", order_by="name asc")
    group = frappe.db.get_value("Item Group", {"is_group": 0}, "name", order_by="name asc")
    if not company or not group or not all(frappe.get_meta(m).is_submittable for m in (VISIT, ORDER)):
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


def exact(actual, expected):
    return json.dumps(actual, sort_keys=True, allow_nan=False) == json.dumps(
        expected, sort_keys=True, allow_nan=False
    )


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
    WHERE o.medical_department={c.quote(d["dept"])} ORDER BY o.name"""
    rows = [json.loads(bytes.fromhex(x)) for x in c.sql(sql).splitlines()]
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


def seen_keys(t, rows):
    e.actor(t)
    return {ORDER: {r["name"] for r in rows.values()}}


def reference(c, demo):
    gold, listing = truth(c, demo)
    keys = seen_keys(c.task, gold)[ORDER]
    c.stage = "prescription_reverse"
    visits = "(" + ",".join(c.quote(v["visit"]) for v in demo["visits"].values()) + ")"
    orders = "(" + ",".join(c.quote(k) for k in sorted(keys)) + ")"
    lines = c.rows(
        "tab" + LINE, ["medication_request"], f"medication_request IN {orders} OR parent IN {visits}"
    )
    found = c.rows(
        "tab" + ORDER,
        ["name"],
        "medical_department=" + c.quote(demo["dept"]) + f" OR order_group IN {visits}",
    )
    if any(sorted(k for (k,) in rows) != sorted(keys) for rows in (lines, found)) or len(listing) != 3:
        raise ValueError("prescription_scope")
    c.stage = "prescription_witness"
    e.witness(c.profile, gold)
    q = c.query
    (target,) = [
        r for r in gold.values() if all(r[k] == q[k] for k in ("patient", "order_group", "medication_item"))
    ]
    return gold, target
