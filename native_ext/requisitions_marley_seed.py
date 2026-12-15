"""Install the complete synthetic record set. Check both links independently with SQL."""

import json
from zoneinfo import ZoneInfo

if __package__:
    from . import requisitions_events as e
else:
    import requisitions_events as e
VISIT, ORDER, TEST, RX, PAT, APPT, CODE = e.VISIT, e.ORDER, e.TEST, e.RX, e.PAT, e.APPT, e.CODE
MODELS = e.MODELS["request"]
DENIED = (PAT, VISIT, APPT, "Lab Test", "Clinical Note")
EXTRA_TABLES = e.EXTRA_TABLES
HEADINGS, PRIORITIES, STATES = e.HEADINGS, e.PRIORITIES, e.STATES
fixture = e.fixture


def seed_matrix(frappe, site):
    """Seed the isolated restore before starting REST or taking protection checksums."""
    SITE_ZONE = frappe.db.get_single_value("System Settings", "time_zone")
    ZoneInfo(SITE_ZONE)
    data = fixture(site)
    company = frappe.db.get_value("Company", {}, "name", order_by="name asc")
    group = frappe.db.get_value("Item Group", {"is_group": 0}, "name", order_by="name asc")
    if not company or not group or not all(frappe.db.exists(CODE, x) for x in (*PRIORITIES, *STATES)):
        raise ValueError("unavailable_directory")
    if not frappe.get_meta(VISIT).is_submittable:
        raise ValueError("no_document_lifecycle")

    def put(kind, name, **values):
        if frappe.db.exists(kind, name):
            raise ValueError("existing_document")
        frappe.get_doc(dict(doctype=kind, name=name, **values)).db_insert()

    display, dept = data["display"], data["dept"]
    put("Medical Department", dept, department=dept)
    for t in data["tests"]:
        put(
            TEST,
            t["name"],
            lab_test_name=t["name"],
            lab_test_code=t["code"],
            lab_test_template_type="Single",
            lab_test_group=group,
            department=dept,
            disabled=0,
            is_billable=0,
        )
    for index in ("A", "D"):
        chart = data["visits"][index]["chart"]
        put("Customer", "C" + chart, customer_name=display, customer_type="Individual")
        put(
            PAT,
            chart,
            first_name=display,
            patient_name=display,
            sex="Female",
            status="Active",
            customer="C" + chart,
        )
        put(
            "Healthcare Practitioner",
            "D" + chart,
            first_name="D" + chart,
            practitioner_name="D" + chart,
            department=dept,
            status="Active",
        )

    def base(v):
        return dict(
            patient=v["chart"],
            patient_name=display,
            practitioner="D" + v["chart"],
            company=company,
        )

    for v in data["visits"].values():
        put(
            APPT,
            v["appointment"],
            **base(v),
            appointment_date=v["day"],
            appointment_time=v["booking"],
            appointment_for="Practitioner",
            duration=30,
            department=dept,
            status="Closed",
            docstatus=0,
        )
        body = "\n".join(f"{h}｜{text}" for h, text in zip(HEADINGS, v["sections"], strict=True))
        put(
            VISIT,
            v["number"],
            **base(v),
            appointment=v["appointment"],
            medical_department=dept,
            encounter_date=v["day"],
            encounter_time=v["clock"],
            encounter_comment=body,
            docstatus=v["submitted"],
            status="Completed" if v["submitted"] else "Open",
            creation=v["day"] + " " + v["clock"],
            modified=v["edited"],
            submit_orders_on_save=0,
        )
        frappe.db.set_value(VISIT, v["number"], "modified", v["edited"], update_modified=False)
    for o in data["orders"].values():
        v = data["visits"][o["parent"]]
        t = data["tests"][o["test"]]
        put(
            RX,
            "R" + o["number"],
            parent=v["number"],
            parenttype=VISIT,
            parentfield="lab_test_prescription",
            idx=o["position"],
            lab_test_code=t["name"],
            lab_test_name=t["name"],
            service_request=o["number"],
            priority=o["priority"],
            docstatus=1,
        )
        put(
            ORDER,
            o["number"],
            **base(v),
            medical_department=dept,
            naming_series="HSR-",
            source_doc=VISIT,
            order_group_doctype=VISIT,
            order_group=v["number"],
            order_date=v["day"],
            order_time=v["clock"],
            template_dt=TEST,
            template_dn=t["name"],
            priority=o["priority"],
            quantity=o["quantity"],
            status=o["state"],
            docstatus=1,
        )


ORDER_LIST = (
    "name",
    "patient",
    "order_group",
    "source_doc",
    "template_dt",
    "template_dn",
    "priority",
    "quantity",
    "status",
    "docstatus",
)
TEST_FIELDS = ("name", "lab_test_name", "lab_test_code", "disabled")


def sql_rows(c, statement):
    return [json.loads(bytes.fromhex(line)) for line in c.sql(statement).splitlines()]


def exact(x, y):
    # Do not let Python equate bool and int, or floats and integers.
    return json.dumps(x, sort_keys=True, allow_nan=False) == json.dumps(y, sort_keys=True, allow_nan=False)


def request_truth(c, d):
    c.stage = "request_sql"
    rows = sql_rows(
        c,
        f"""SELECT HEX(JSON_ARRAY(
       o.name,o.patient,o.order_group,o.source_doc,o.template_dt,o.template_dn,o.priority,
       o.quantity,o.status,o.docstatus,t.lab_test_name,t.lab_test_code,t.disabled,
       e.patient,e.status,e.docstatus,e.medical_department,p.patient_name,
       rx.parent,rx.parenttype,rx.parentfield,rx.lab_test_code,rx.priority,rx.idx,rx.docstatus,
       pr.code_system,pr.code_value,st.code_system,st.code_value,o.practitioner,e.practitioner))
       FROM `tabService Request` o JOIN `tabLab Test Template` t ON t.name=o.template_dn
       JOIN `tabPatient Encounter` e ON e.name=o.order_group
       JOIN tabPatient p ON p.name=o.patient
       JOIN `tabLab Prescription` rx ON rx.service_request=o.name
       JOIN `tabCode Value` pr ON pr.name=o.priority
       JOIN `tabCode Value` st ON st.name=o.status
       WHERE o.medical_department={c.quote(d["dept"])} ORDER BY o.name""",
    )
    if len(rows) != 4 or len({r[0] for r in rows}) != 4:
        raise ValueError("wrong_order_count_or_link")
    labels = {v["number"]: k for k, v in d["orders"].items()}
    gold = {}
    listing = []
    for r in rows:
        label = labels[r[0]]
        o = d["orders"][label]
        v = d["visits"][o["parent"]]
        t = d["tests"][o["test"]]
        expected = [
            o["number"],
            v["chart"],
            v["number"],
            VISIT,
            TEST,
            t["name"],
            o["priority"],
            1,
            o["state"],
            1,
            t["name"],
            t["code"],
            0,
            v["chart"],
            "Completed",
            1,
            d["dept"],
            d["display"],
            v["number"],
            VISIT,
            "lab_test_prescription",
            t["name"],
            o["priority"],
            o["position"],
            1,
            "Priority",
            o["priority"].split("-")[0],
            "Request Status",
            o["state"].removesuffix("-Request Status"),
            "D" + v["chart"],
            "D" + v["chart"],
        ]
        if not exact(r, expected):
            raise ValueError("request_history_mismatch")
        gold[label] = dict(
            request=r[0],
            patient=r[1],
            encounter=r[2],
            test=r[10],
            code=r[11],
            priority=r[6],
            quantity=r[7],
            status=r[8],
            docstatus=r[9],
        )
        if r[1] == d["visits"]["C"]["chart"]:
            listing.append(dict(zip(ORDER_LIST, r[:10], strict=True)))
    return gold, listing


def seen_keys(t, rows):
    e.actor(t)
    return {ORDER: {v["request"] for v in rows.values()}, TEST: {v["test"] for v in rows.values()}}


def reference(c, demo):
    gold, listing = request_truth(c, demo)
    keys = seen_keys(c.task, gold)
    c.stage = "requisition_extras"
    ids = "(" + ",".join(c.quote(k) for k in sorted(keys[ORDER])) + ")"
    visits = "(" + ",".join(c.quote(v["number"]) for v in demo["visits"].values()) + ")"
    prescriptions = c.rows("tab" + RX, ["service_request"], f"service_request IN {ids} OR parent IN {visits}")
    if sorted(k for (k,) in prescriptions) != sorted(keys[ORDER]) or len(listing) != 3:
        raise ValueError("requisition_reverse")
    orders = c.rows(
        "tab" + ORDER,
        ["name"],
        "medical_department=" + c.quote(demo["dept"]) + f" OR order_group IN {visits}",
    )
    if sorted(o[0] for o in orders) != sorted(keys[ORDER]):
        raise ValueError("requisition_scope")
    c.stage = "requisition_witness"
    e.witness(c.profile, gold)
    (target,) = [r for r in gold.values() if r["request"] == c.query["request"]]
    return gold, target
