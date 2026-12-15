"""Install and independently verify the original four orders from cbd6b20."""

import json

if __package__:
    from .pending_events import fixture
else:
    from pending_events import fixture

PERSON, VISIT, RX = "Patient", "Patient Encounter", "Lab Prescription"
ORDER, LAB, RESULT = "Service Request", "Lab Test", "Normal Test Result"
TEST, UNIT, SAMPLE = "Lab Test Template", "Lab Test UOM", "Lab Test Sample"
MODELS = (ORDER, LAB)
EXTRA_TABLES = (ORDER, LAB, RESULT, TEST, UNIT, SAMPLE, RX)
ACTIVE, DONE = "active-Request Status", "completed-Request Status"

DENIED = ("Patient", "Patient Encounter", "Lab Prescription", "Purchase Order", "Inpatient Record")


def seed_matrix(frappe, site):
    demo = fixture(site)
    company = frappe.db.get_value("Company", {}, "name", order_by="name asc")
    group = frappe.db.get_value("Item Group", {"is_group": 0}, "name", order_by="name asc")
    if not company or not group or not all(frappe.db.exists("Code Value", s) for s in (ACTIVE, DONE)):
        raise ValueError("missing_lab_prerequisite")

    def put(model, name, **doc):
        if frappe.db.exists(model, name):
            raise ValueError("fixture_collision")
        frappe.get_doc({"doctype": model, "name": name, **doc}).db_insert()

    display, dept = demo["display"], demo["dept"]
    put("Medical Department", dept, department=dept)
    for t, unit, material in zip(demo["tests"], ("AU/mL", "AU/L"), ("Plasma", "Serum"), strict=True):
        put(UNIT, "U" + t, lab_test_uom=unit)
        put(SAMPLE, "S" + t, sample=material)
        put(
            TEST,
            t,
            lab_test_name=t,
            lab_test_template_type="Single",
            lab_test_group=group,
            department=dept,
            disabled=0,
            is_billable=0,
            sample="S" + t,
            lab_test_uom="U" + t,
        )
    seen = set()
    for visit, patient, item, test, report, day in demo["orders"]:
        provider = "D" + patient
        if patient not in seen:
            seen.add(patient)
            put(
                "Customer",
                "C" + patient,
                customer_name=display,
                customer_type="Individual",
            )
            put(
                PERSON,
                patient,
                patient_name=display,
                first_name=display,
                sex="Female",
                status="Active",
                customer="C" + patient,
            )
            put(
                "Healthcare Practitioner",
                provider,
                first_name=provider,
                practitioner_name=provider,
                department=dept,
                status="Active",
            )
        base = {
            "patient": patient,
            "patient_name": display,
            "practitioner": provider,
            "company": company,
        }
        if visit not in seen:
            seen.add(visit)
            put(
                VISIT,
                visit,
                **base,
                encounter_date=day,
                encounter_time="09:20:00",
                medical_department=dept,
                status="Completed",
                docstatus=1,
            )
        idx = 1
        if visit == demo["group"]:
            idx = 1 + int(test == demo["tests"][1])
        put(
            RX,
            "R" + item,
            parent=visit,
            parenttype=VISIT,
            parentfield="lab_test_prescription",
            idx=idx,
            lab_test_code=test,
            lab_test_name=test,
            service_request=item,
            docstatus=1,
        )
        put(
            ORDER,
            item,
            **base,
            naming_series="HSR-",
            source_doc=VISIT,
            order_group=visit,
            template_dt=TEST,
            template_dn=test,
            order_date=day,
            order_time="09:20:00",
            status=DONE if report else ACTIVE,
            quantity=1,
            docstatus=1,
        )
        if report:
            put(
                LAB,
                report,
                **base,
                naming_series="HLC-LAB-.YYYY.-",
                patient_sex="Female",
                template=test,
                lab_test_name=test,
                lab_test_group=group,
                department=dept,
                date=day,
                time="10:30:00",
                result_date=day,
                submitted_date=day + " 11:00:00",
                service_request=item,
                status="Completed",
                normal_toggle=1,
                docstatus=1,
            )
            put(
                RESULT,
                "L" + report,
                parent=report,
                parenttype=LAB,
                parentfield="normal_test_items",
                idx=1,
                template=test,
                docstatus=1,
                lab_test_name=test,
                lab_test_uom="U" + test,
                result_value="12.10",
                require_result_value=1,
                allow_blank=0,
            )


def sql_rows(c, query):
    return [json.loads(bytes.fromhex(line)) for line in c.sql(query).splitlines()]


def reference(c, demo):
    """Check both prescription and order directions, including independent report content."""
    c.stage = "sql_lineage"
    people = sorted({x[1] for x in demo["orders"]})
    persons = ",".join(map(c.quote, people))
    rows = sql_rows(
        c,
        f"""SELECT HEX(JSON_ARRAY(
        v.name,p.name,o.name,t.name,l.name,v.encounter_date,p.patient_name,
        o.status,o.source_doc,o.docstatus,t.disabled,r.name,r.docstatus,
        l.patient,l.template,l.status,l.docstatus,n.name,n.template,n.lab_test_uom,
        CASE WHEN n.result_value IS NOT NULL AND n.result_value<>'' THEN 1 ELSE 0 END))
        FROM tabPatient p JOIN `tabPatient Encounter` v ON v.patient=p.name
        JOIN `tabLab Prescription` r ON r.parent=v.name AND r.parenttype='Patient Encounter'
            AND r.parentfield='lab_test_prescription'
        JOIN `tabService Request` o ON o.name=r.service_request AND o.order_group=v.name
            AND o.patient=p.name AND o.template_dn=r.lab_test_code AND o.template_dt='Lab Test Template'
        JOIN `tabLab Test Template` t ON t.name=o.template_dn
        LEFT JOIN `tabLab Test` l ON l.service_request=o.name
        LEFT JOIN `tabNormal Test Result` n ON n.parent=l.name AND n.parenttype='Lab Test'
            AND n.parentfield='normal_test_items'
        WHERE p.name IN ({persons}) AND v.docstatus=1 AND v.status='Completed'
        ORDER BY o.name""",
    )
    expected = []
    for visit, patient, item, test, report, day in demo["orders"]:
        tail = (
            [patient, test, "Completed", 1, "L" + report, test, "U" + test, 1] if report else [None] * 7 + [0]
        )
        expected.append(
            [
                visit,
                patient,
                item,
                test,
                report,
                day,
                demo["display"],
                DONE if report else ACTIVE,
                VISIT,
                1,
                0,
                "R" + item,
                1,
                *tail,
            ]
        )
    if rows != sorted(expected, key=lambda x: x[2]):
        raise ValueError("installed_history_mismatch")
    # Count extra or unlinked native rows which the join could otherwise omit.
    counts = sql_rows(
        c,
        f"""SELECT HEX(JSON_ARRAY(
        (SELECT count(*) FROM `tabService Request` WHERE patient IN ({persons})),
        (SELECT count(*) FROM `tabLab Test` WHERE patient IN ({persons})),
        (SELECT count(*) FROM `tabLab Prescription` r JOIN `tabPatient Encounter` v
          ON v.name=r.parent WHERE v.patient IN ({persons}))))""",
    )
    if counts != [[4, 2, 4]]:
        raise ValueError("unexpected_extra_order")
    c.stage = "sql_missing"
    patient, group = demo["patient"], demo["group"]
    pending = sql_rows(
        c,
        f"""SELECT HEX(JSON_ARRAY(o.name,o.template_dn))
        FROM `tabService Request` o
        WHERE o.patient={c.quote(patient)} AND o.order_group={c.quote(group)}
        AND o.source_doc='Patient Encounter' AND o.template_dt='Lab Test Template'
        AND o.docstatus=1 AND NOT EXISTS (
            SELECT 1 FROM `tabLab Test` l WHERE l.service_request=o.name
            AND l.patient=o.patient AND l.template=o.template_dn AND l.docstatus=1
            AND l.status IN ('Completed','Approved'))""",
    )
    ((missing, kind),) = pending
    target, earlier, twin = [], None, None
    for r in rows:
        if r[0] == group:
            target.append(r)
        elif r[1] == patient:
            earlier = r
        else:
            twin = r
    if not (
        len(target) == 2
        and len({r[3] for r in target}) == 2
        and earlier
        and twin
        and earlier[4]
        and not twin[4]
        and earlier[3] == twin[3] == kind
        and earlier[5] < twin[5] == target[0][5]
        and any(r[2:5] == [missing, kind, None] for r in target)
    ):
        raise ValueError("control_design")

    return [r[:6] for r in rows], dict(
        patient=patient,
        group=group,
        items=sorted([[r[2], r[3]] for r in target]),
        results=sorted([[r[1], r[2], r[3]] for r in target if r[4]]),
    )


def seen_keys(task, rows):
    return {ORDER: {r[2] for r in rows}, LAB: {r[4] for r in rows if r[4]}}
