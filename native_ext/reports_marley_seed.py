"""Install the pinned P01 matrix intact in an ephemeral clone, then independently rejoin its records."""

import json

if __package__:
    from . import reports_events as e
else:
    import reports_events as e

MODELS = e.READ["lab"]
DENIED = (*e.READ["clinical"], "Patient Appointment")
EXTRA_TABLES = (*e.EXTRA_TABLES, e.STAY)
ORDER, LAB, RESULT, UNIT = e.ORDER, e.LAB, e.RESULT, e.UNIT
BED, VISIT, STAY, TEST, DONE = e.BED, e.VISIT, e.STAY, e.TEST, e.DONE
stamp, key = e.stamp, e.key


def seed_matrix(frappe, site):
    company = frappe.db.get_value("Company", {}, "name", order_by="name asc")
    group = frappe.db.get_value("Item Group", {"is_group": 0}, "name", order_by="name asc")
    if not company or not group or not frappe.db.exists("Code Value", DONE):
        raise ValueError("missing_link_prerequisite")

    for model, name, data in e.fixture(site):
        if frappe.db.exists(model, name):
            raise ValueError("existing_link_fixture")
        if model in {BED, VISIT, STAY, LAB, ORDER}:
            data["company"] = company
        if model in {LAB, TEST}:
            data["lab_test_group"] = group
        frappe.get_doc(dict(doctype=model, name=name, **data)).db_insert()


def seen_keys(task, rows):
    if task != e.TASK:
        raise ValueError("report_task")
    return {model: set(rows[model]) for model in MODELS}


def query(c, sql):
    return [json.loads(bytes.fromhex(row)) for row in c.sql(sql).splitlines()]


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
    WHERE l.name={c.quote(key("rnow"))} AND s.template_dt='Lab Test Template'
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


def reference(c, demo):
    c.stage = "report_lineage"
    if e.digest(demo) != e.digest(e.fixture(e.site(c.profile))):
        raise ValueError("report_inputs")
    history = {}
    for model in (*MODELS, RESULT):
        fields = e.FIELDS[model]
        guard = "name LIKE " + c.quote(e.PREFIX + "%")
        if model == RESULT:
            guard += " OR parent LIKE " + c.quote(e.PREFIX + "%")
        rows = c.rows("tab" + model, fields, guard)
        actual = {r[0]: e.project(model, dict(zip(fields, r, strict=True))) for r in rows}
        if len(rows) != len(actual):
            raise ValueError("report_duplicate")
        history[model] = actual
    e.witness(c.profile, history)
    truth = report_sql(c)
    # The site database stores a local wall clock, while the new isolated
    # Desk reader uses an explicitly verified UTC+08 display timezone.
    if __package__:
        from . import paired_marley_worker as paired
    else:
        import paired_marley_worker as paired
    truth["approved_at"] = paired._clock(truth["approved_at"], c.zone, paired.USER_ZONE)
    return history, truth
