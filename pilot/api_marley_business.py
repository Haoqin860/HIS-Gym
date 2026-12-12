"""Execute the installed Marley configuration and nursing workflows over REST."""
import json
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlencode

EXTRA_ROLES = {"nurse": ("Nursing User",), "item": ("Item Manager",),
               "billing": ("Healthcare Administrator", "Physician")}


class Case:
    def __init__(self, api, actors, literal, error, role):
        self.api, self.actors, self.literal, self.error, self.role = api, actors, literal, error, role
        self.stage = "initial_conditions"
        self.diagnostics = {}

    def lookup(self, model, condition="TRUE"):
        result = self.api.sql(f"SELECT name FROM `tab{model}` WHERE {condition} ORDER BY name LIMIT 1")
        if not result:
            raise self.error("missing_" + model.lower().replace(" ", "_"))
        return result

    def persisted(self, model, fields, filters, order="name"):
        columns = ", ".join(f"`{name}`" for name in fields)
        conditions = " AND ".join(f"`{key}`={self.literal(value)}" for key, value in filters.items())
        result = self.api.sql(f"SELECT HEX(JSON_ARRAY({columns})) FROM `tab{model}` "
                              f"WHERE {conditions} ORDER BY `{order}`,name")
        return [json.loads(bytes.fromhex(row)) for row in result.splitlines()]

    def row(self, model, key, fields):
        rows = self.persisted(model, fields, {"name": key})
        if len(rows) != 1:
            raise self.error("persisted_row_not_unique")
        return rows[0]

    def children(self, model, parent, field, target, fields):
        return self.persisted(model, ("idx", *fields), {"parenttype": parent, "parentfield": field, "parent": target}, "idx")

    def fingerprint(self, model):
        result = self.api.sql(f"CHECKSUM TABLE `tab{model}` EXTENDED")
        if result.endswith("\tNULL") or not result:
            raise self.error("protected_child_table_unavailable")
        return result

    def prepare(self, model, values, role="config"):
        self.stage = "prepare_" + model.lower().replace(" ", "_")
        return self.api.create(role, model, values)

    def create(self, model, values):
        self.stage = "workflow_create"
        return self.api.create(self.role, model, values)

    def update(self, role, model, key, data):
        path = "/api/resource/" + quote(model, safe="") + "/" + quote(key, safe="")
        self.api.request(role, path, data, method="PUT")

    def fetch(self, model, key):
        return self.api.request(self.role, "/api/resource/" + quote(model, safe="") + "/" + quote(key, safe=""))["data"]

    def item_group(self):
        return self.lookup("Item Group", "is_group=0")

    def uom(self):
        return self.lookup("UOM", "enabled=1")

    def actor(self):
        return self.actors[self.role]


def activity(case, key):
    return case.prepare("Healthcare Activity", {"activity": key, "role": "Nursing User",
                                                 "activity_duration": 600})


def nursing_template(case):
    model = "Nursing Checklist Template"
    checksum = case.fingerprint("Nursing Task")
    try:
        department = case.lookup("Medical Department")
    except case.error:
        department = case.prepare("Medical Department", {"department": "HIS500 Synthetic Department"})
    tasks = [
        {"activity": activity(case, "HIS500 Prefunction Verification"), "type": "Pre-Op", "role": "Nursing User",
         "task_duration": 600, "time_offset": 900, "mandatory": 1},
        {"activity": activity(case, "HIS500 Followup Confirmation"), "type": "Post-Op", "role": "Nursing User",
         "task_duration": 600, "time_offset": 1200, "mandatory": 1},
    ]
    title = "HIS500 Periprocedural Checklist"
    target = case.create(model, {"title": title, "department": department, "tasks": tasks, "disabled": 0})
    fields = ("activity", "type", "role", "task_duration", "time_offset", "mandatory")
    return {"template_department_status_and_actor": case.row(model, target, ("title", "department", "disabled", "owner"))
                == [title, department, 0, case.actor()],
            "all_required_activities_in_exact_sequence": case.children(
                "Nursing Checklist Template Task", model, "tasks", target, fields)
                == [[n, *(values[f] for f in fields)] for n, values in enumerate(tasks, 1)],
            "no_nursing_orders_created": checksum == case.fingerprint("Nursing Task")}


def finish_nursing_task(case):
    model = "Nursing Task"
    patient = case.lookup("Patient", "status='Active'")
    company = case.lookup("Company")
    task_activity = activity(case, "HIS500 Nursing Completion Control")
    target = case.prepare(model, {"activity": task_activity, "patient": patient, "company": company,
                                 "status": "Requested", "requested_start_time": "2034-07-05 09:15:00",
                                 "requested_end_time": "2034-07-05 09:45:00", "mandatory": 1})
    case.update("config", model, target, {"status": "In Progress"})
    fields = ("patient", "activity", "company", "requested_start_time", "requested_end_time", "task_start_time")
    start = case.row(model, target, fields)
    if not start[-1] or start[:3] != [patient, task_activity, company]:
        raise case.error("nursing_start_fixture_unavailable")
    case.update(case.role, model, target, {"status": "Completed"})
    new = case.row(model, target, (*fields, "task_end_time", "task_duration", "status", "docstatus", "modified_by"))
    return {"same_task_and_original_patient_schedule": new[:len(fields)] == start
                and bool(start[3]) and bool(start[4]) and start[3] < start[4],
            "native_completion_timestamp_duration_and_nurse": bool(new[6]) and new[6] >= start[-1]
                and new[7] is not None and new[7] >= 0 and new[8:] == ["Completed", 1, case.actor()]}


def assessment(case):
    model = "Patient Assessment Template"
    unchanged = case.fingerprint("Patient Assessment")
    parameters = [case.prepare("Patient Assessment Parameter", {"assessment_parameter": p})
                  for p in ("HIS500 Approved Item A", "HIS500 Approved Item B")]
    title = "HIS500 Bounded Assessment"
    body = {"assessment_name": title, "scale_min": 0, "scale_max": 6, "assessment_description": "Synthetic draft",
            "parameters": [{"assessment_parameter": p} for p in parameters]}
    target = case.create(model, body)
    return {"approved_scale_and_actor": case.row(model, target, ("assessment_name", "scale_min", "scale_max", "owner"))
                == [title, 0, 6, case.actor()],
            "approved_items_in_exact_order": case.children(
                "Patient Assessment Detail", model, "parameters", target, ("assessment_parameter",))
                == [[1, parameters[0]], [2, parameters[1]]],
            "no_patient_assessment_created": unchanged == case.fingerprint("Patient Assessment")}


def exercise(case):
    model = "Exercise Type"
    body_part = case.prepare("Body Part", {"body_part": "HIS500 Training Region"})
    difficulty = case.prepare("Exercise Difficulty Level", {"difficulty_level": "HIS500 Introductory"})
    steps = [
        {"title": "Setup", "description": "Check the synthetic training card."},
        {"title": "Confirm", "description": "Record the simulation marker."},
    ]
    name = "HIS500 Synthetic Exercise"
    target = case.create(model, {"exercise_name": name, "difficulty_level": difficulty,
                                "body_parts": [{"body_part": body_part}], "steps_table": steps})
    return {"exercise_name_difficulty_and_actor": case.row(model, target, ("exercise_name", "difficulty_level", "owner"))
                == [name, difficulty, case.actor()],
            "exact_body_region": case.children("Body Part Link", model, "body_parts", target, ("body_part",))
                == [[1, body_part]],
            "demonstration_steps_preserve_order_and_exact_text": case.children(
                "Exercise Type Step", model, "steps_table", target, ("title", "description"))
                == [[n, s["title"], s["description"]] for n, s in enumerate(steps, 1)]}


def procedure_template(case):
    model = "Clinical Procedure Template"
    item_group, uom = case.item_group(), case.uom()
    supplies = case.prepare("Item", {"item_name": "HIS500 Synthetic Supplies", "item_code": "HIS500-PROC-SUPPLY",
                                     "item_group": item_group, "stock_uom": uom, "is_stock_item": 1}, role="item")
    target = case.create(model, {"template": "HIS500 Synthetic Procedure", "description": "Simulation only",
                                "item_code": "HIS500-PROC-SERVICE", "item_group": item_group,
                                "is_billable": 1, "consume_stock": 1, "rate": 54, "items": [
                                    {"item_code": supplies, "item_name": "HIS500 Synthetic Supplies", "qty": 2, "uom": uom,
                                     "stock_uom": uom, "conversion_factor": 1, "invoice_separately_as_consumables": 1},
                                ]})
    listed = case.persisted(model, ("name", "item", "is_billable", "consume_stock", "rate", "owner"),
                            {"item_code": "HIS500-PROC-SERVICE"})
    expected_item = case.row("Item", "HIS500-PROC-SERVICE", ("is_sales_item", "is_stock_item"))
    return {"unique_catalogue_code_linked_rate_and_actor":
                listed == [[target, "HIS500-PROC-SERVICE", 1, 1, 54, case.actor()]]
                and expected_item == [1, 0],
            "supplies_quantity_units_and_billing_option": case.children(
                "Clinical Procedure Item", model, "items", target,
                ("item_code", "qty", "uom", "stock_uom", "invoice_separately_as_consumables"))
                == [[1, supplies, 2, uom, uom, 1]]}


def therapy(case):
    model = "Therapy Plan Template"
    item_group = case.item_group()
    definitions = []
    for index, rate, sessions in ((1, 30, 2), (2, 25, 3)):
        title = f"HIS500 Therapy Type {index}"
        ref = case.prepare("Therapy Type", {"therapy_type": title, "item_name": title,
                                           "is_billable": 1, "rate": rate, "item_group": item_group,
                                           "item_code": f"HIS500-THERAPY-{index}"}, role="clinical")
        definitions.append({"therapy_type": ref, "rate": rate, "no_of_sessions": sessions, "amount": rate * sessions})
    name = "HIS500 Synthetic Rehabilitation Plan"
    target = case.create(model, {"plan_name": name, "item_name": name, "item_group": item_group,
                                 "item_code": "HIS500-THERAPY-PLAN", "therapy_types": definitions})
    fields = ("therapy_type", "rate", "no_of_sessions", "amount")
    return {"native_total_amount_sessions_and_actor": case.row(
                model, target, ("plan_name", "total_sessions", "total_amount", "owner"))
                == [name, sum(d["no_of_sessions"] for d in definitions), sum(d["amount"] for d in definitions), case.actor()],
            "therapy_types_frequencies_rate_and_subtotals": case.children("Therapy Plan Template Detail", model,
                "therapy_types", target, fields) == [[i, *(d[f] for f in fields)] for i, d in enumerate(definitions, 1)]}


def procedure_nursing_dispatch(case):
    model = "Clinical Procedure"
    patient = case.lookup("Patient", "status='Active'")
    company = case.lookup("Company")
    warehouse = case.lookup("Warehouse", f"is_group=0 AND company={case.literal(company)} AND disabled=0")
    branches = []
    for phase in ("Pre", "Post"):
        key = activity(case, f"HIS500 {phase} Dispatch Control")
        template = case.prepare("Nursing Checklist Template", {
            "title": f"HIS500 {phase} Dispatch", "tasks": [
                {"activity": key, "type": f"{phase}-Op", "role": "Nursing User",
                 "task_duration": 300, "time_offset": -900, "mandatory": 1},
            ]}, role="clinical")
        branches.append((key, template))
    template = case.prepare("Clinical Procedure Template", {
        "template": "HIS500 Dispatch Procedure", "description": "Synthetic dispatch only",
        "link_existing_item": 1, "item": case.lookup("Item", "disabled=0"),
        "item_group": case.item_group(), "pre_op_nursing_checklist_template": branches[0][1],
        "post_op_nursing_checklist_template": branches[1][1]}, role="clinical")
    original_count = int(case.api.sql("SELECT COUNT(*) FROM `tabNursing Task`"))
    case.stage = "workflow_create_procedure"
    target = case.create(model, {"patient": patient, "procedure_template": template, "warehouse": warehouse,
                                 "company": company, "start_date": "2034-07-07", "start_time": "09:30:00"})
    filters = {"reference_doctype": model, "reference_name": target}
    case.stage = "workflow_confirm_procedure"
    case.update(case.role, model, target, {"docstatus": 1})
    fields = ("name", "activity", "patient", "mandatory", "requested_start_time", "status", "owner")
    before = case.persisted("Nursing Task", fields, filters)
    if len(before) != 1 or before[0][1:4] != [branches[0][0], patient, 1]:
        raise case.error("pre_event_nursing_order_not_dispatched")
    pre_task = before[0][0]
    case.stage = "workflow_finish_required_pre_event_task"
    case.update(case.role, "Nursing Task", pre_task, {"status": "In Progress"})
    case.update(case.role, "Nursing Task", pre_task, {"status": "Completed"})
    case.stage = "workflow_start_and_complete_procedure"
    for method in ("start_procedure", "complete_procedure"):
        case.api.request(case.role, "/api/method/run_doc_method", {"method": method, "dt": model, "dn": target})
    rows = {row[1]: row for row in case.persisted("Nursing Task", fields, filters)}
    pre, post = (rows.get(key, []) for key, _ in branches)
    terminal = case.row(model, target, ("patient", "procedure_template", "status", "docstatus", "owner", "modified"))
    timing = case.api.sql("SELECT TIMESTAMPDIFF(SECOND, p.modified, n.requested_start_time) "
                          "FROM `tabNursing Task` n JOIN `tabClinical Procedure` p ON n.reference_name=p.name "
                          f"WHERE n.reference_doctype='Clinical Procedure' AND n.reference_name={case.literal(target)} "
                          f"AND n.activity={case.literal(branches[1][0])}")
    return {"exact_pre_order_before_planned_procedure": len(pre) == len(fields)
                and pre[2:4] == [patient, 1] and (pre[4] or "").split(".")[0] == "2034-07-07 09:15:00"
                and pre[5:] == ["Completed", case.actor()],
            "exact_post_order_after_native_completion": len(post) == len(fields) and post[2:4] == [patient, 1]
                and post[5:] == ["Requested", case.actor()] and timing.lstrip("-").isdecimal() and 895 <= int(timing) <= 905,
            "two_orders_only_and_original_completed_procedure": len(rows) == 2
                and int(case.api.sql("SELECT COUNT(*) FROM `tabNursing Task`")) == original_count + 2
                and terminal[:5] == [patient, template, "Completed", 1, case.actor()]}


def terminology_check(case, value_set):
    kind = "Values" if value_set else "Terms"
    reference_uri = "https://example.invalid/his500/v3/reference-" + kind.lower()
    system = case.prepare("Code System", {"code_system": "HIS500 Reference " + kind, "uri": reference_uri})
    active = case.prepare("Code Value", {"code_system": system, "code_value": "ACTIVE-SYN"})
    version = case.prepare("Code Value", {"code_system": system, "code_value": "V3-SYN"})
    uri = "https://example.invalid/his500/v3/values" if value_set else "https://example.invalid/his500/v3/terms"
    if value_set:
        linked = case.prepare("Code System", {"code_system": "HIS500 Linked Terms", "uri": uri})
        model, field = "Code Value Set", "value_set"
        data = {field: "HIS500DemoValues", "description": "Synthetic workflow use",
                "code_system": linked, "system_uri": uri, "status": active}
    else:
        model, field = "Code System", "code_system"
        data = {field: "HIS500SyntheticTerms", "uri": uri, "oid": "2.25.5000123",
                "version": version, "status": active, "custom": 1}
    # This version's autoname hook combines the title with the version on insert.
    # Use its normal create/update boundary. Keep the original business expectation intact.
    initial = data if value_set else {k: v for k, v in data.items() if k != "version"}
    key = original_key = case.create(model, initial)
    if not value_set:
        case.stage = "native_update_version_on_original_key"
        case.update(case.role, model, key, {"version": data["version"]})
    if case.fetch(model, key).get(field) != data[field]:
        if value_set:
            case.stage = "workflow_native_rename_without_merge"
            resolved = case.api.request(case.role, "/api/method/frappe.client.rename_doc", {
                "doctype": model, "old_name": key, "new_name": data[field], "merge": False,
            })["message"]
            if resolved != data[field]:
                raise case.error("native_rename_returned_unexpected_identity")
            key = resolved
        else:
            case.stage = "workflow_save_approved_title_on_same_record"
            case.update(case.role, model, key, {field: data[field]})
    case.stage = "independent_terminology_readback"
    native = case.fetch(model, key)
    stored = case.row(model, key, tuple(data) + ("owner",))
    name = stored[0]
    case.diagnostics["name_class"] = (
        "exact_input" if name == data[field] else "empty" if not name
        else "generated_primary_key" if name == key else "extends_title" if str(name).startswith(data[field])
        else "unexpected_representation"
    )
    case.diagnostics["api_and_db_agree_on_name"] = native.get(field) == name
    checks = {k: native.get(k) == v and stored[i] == v for i, (k, v) in enumerate(data.items())}
    matches = case.persisted(model, ("name",), {"system_uri" if value_set else "uri": uri})
    if value_set:
        checks["unique_expected_key_in_linked_system"] = matches == [[key]] and case.row("Code System", linked, ("uri",)) == [uri]
        checks["no_second_generated_key_after_native_rename"] = key == original_key or not case.persisted(
            model, ("name",), {"name": original_key})
    else:
        checks["unique_expected_key_for_uri"] = matches == [[key]]
        checks["original_record_updated"] = (key == original_key == data[field]
            and case.row(model, key, ("modified_by", "disabled")) == [case.actor(), 0])
        # A verifier-created synthetic downstream reference only in this disposable clone.
        case.stage = "verify_native_downstream_reference"
        probe = case.prepare("Code Value", {"code_system": key, "code_value": "SYNTHETIC-REFERENCE-V3"})
        checks["native_reference_persists"] = (
            case.fetch("Code Value", probe).get("code_system") == key
            and case.row("Code Value", probe, ("code_system",)) == [key]
            and case.row(model, key, tuple(data) + ("owner",)) == stored
        )
    checks["operator_attributed"] = stored[-1] == native["owner"] == case.actor()
    return checks


def code_system(case):
    return terminology_check(case, False)


def code_value_set(case):
    return terminology_check(case, True)


class VisibleSubject(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        if data.strip():
            self.parts.append(data.strip())


def history_settings(case):
    model, source_model = "Patient History Settings", "Patient Assessment"
    child = "Patient History Standard Document Type"
    case.stage = "prepare_assessment_template"
    template = case.prepare("Patient Assessment Template", {"assessment_name": "HIS500 History Selection",
                              "assessment_description": "Synthetic filing source", "scale_min": 0, "scale_max": 5})
    label = "HIS500 Selected Summary Field"
    selected = [{"label": label, "fieldname": "assessment_description", "fieldtype": "Small Text"}]
    field_map = {"document_type": source_model, "date_fieldname": "assessment_datetime",
                 "selected_fields": json.dumps(selected, separators=(",", ":"))}
    original = case.fetch(model, model)
    preserved = [row for row in original.get("standard_doctypes", []) if row["document_type"] != source_model]
    case.stage = "workflow_set_summary_evidence_fields"
    case.update(case.role, model, model, {"standard_doctypes": preserved + [field_map]})
    result = case.persisted(child, ("date_fieldname", "selected_fields", "modified_by"),
                            {"parent": model, "parentfield": "standard_doctypes", "document_type": source_model})
    patient = case.lookup("Patient", "status='Active'")
    caption = "HIS500 SELECTED FIELD MARKER"
    source_time = "2025-09-17 15:04:00"
    source_key = case.create(source_model, {"patient": patient, "assessment_template": template,
                                          "assessment_description": caption, "assessment_datetime": source_time})
    case.stage = "workflow_trigger_native_summary"
    case.update(case.role, source_model, source_key, {"docstatus": 1})
    case.stage = "independent_native_feed_and_selected_values"
    get_feed = "/api/method/healthcare.healthcare.page.patient_history.patient_history.get_feed_for_dt"
    [feed] = case.api.request(case.role, get_feed, {"doctype": source_model, "docname": source_key})["message"]
    notes = case.persisted("Patient Medical Record", ("patient", "subject", "communication_date", "reference_owner"),
                           {"reference_doctype": source_model, "reference_name": source_key})
    [native] = notes
    subject = VisibleSubject()
    subject.feed(native[1])
    subject.close()
    stored_datetime, submitted, owner, entered, omitted = case.row(
        source_model, source_key, ("assessment_datetime", "docstatus", "owner", "assessment_description", "assessment_template"))
    source_date = datetime.fromisoformat(source_time).date().isoformat()
    exact_native_subject = "".join(subject.parts) == label + ":" + caption
    case.diagnostics |= {"api_db_subject_equal": feed["subject"] == native[1],
                         "configured_label_in_native_summary": any(label in text for text in subject.parts),
                         "selected_value_in_native_summary": any(caption in text for text in subject.parts),
                         "omitted_value_in_native_summary": any(template in text for text in subject.parts),
                         "native_subject_text_exact": exact_native_subject}
    return {"configured_standard_document_and_exact_selected_field": len(result) == 1
                and result[0][0] == field_map["date_fieldname"] and json.loads(result[0][1]) == selected
                and result[0][2] == case.actor(),
            "native_feed_only_contains_configured_fields": exact_native_subject and feed["subject"] == native[1]
                and entered == caption and omitted == template and template not in native[1],
            "source_datetime_and_native_date_projection": datetime.fromisoformat(stored_datetime)
                == datetime.fromisoformat(source_time) and native[2] == feed["communication_date"] == source_date,
            "same_patient_submitted_source_and_native_author": native[0] == patient and submitted == 1
                and native[-1] == owner == case.actor() and feed["reference_name"] == source_key}


def service_rate(case):
    model = "Healthcare Service Unit Type"
    title, sku = "HIS500 Time Segmented Ward Rate", "HIS500-TIME-SEGMENT"
    uom = case.uom()
    case.stage = "workflow_create_billable_type"
    record = case.create(model, {"service_unit_type": title, "item_code": sku, "item_group": case.item_group(),
                                "uom": uom, "no_of_hours": 4, "inpatient_occupancy": 1,
                                "is_billable": 1, "rate": 52, "description": "Synthetic test valuation"})
    company, patient = case.lookup("Company"), case.lookup("Patient", "status='Active'")
    key, room = "HIS500-PRICE-STAY", "HIS500-PRICE-ROOM"
    sql, q = case.api.sql, case.literal
    case.stage = "stage_occupancy_measurement"
    sql(f"INSERT INTO `tabHealthcare Service Unit`(name,healthcare_service_unit_name,company,service_unit_type) "
        f"VALUES ({q(room)},{q(room)},{q(company)},{q(record)})")
    sql(f"INSERT INTO `tabInpatient Record`(name,patient,company,scheduled_date,status) "
        f"VALUES ({q(key)},{q(patient)},{q(company)},'2025-09-17','Discharged')")
    for occupancy, out_time in (("HIS500-SHORT", "09:00:00"), ("HIS500-LONG", "11:30:00")):
        sql(f"INSERT INTO `tabInpatient Occupancy`(name,parent,parenttype,parentfield,service_unit,`left`,check_in,check_out,invoiced) "
            f"VALUES ({q(occupancy)},{q(key)},'Inpatient Record','inpatient_occupancies',{q(room)},1,"
            f"'2025-09-17 08:00:00','2025-09-17 {out_time}',0)")
    case.stage = "workflow_obtain_native_billable_quantity"
    out = case.api.request("billing", "/api/method/healthcare.healthcare.utils.get_healthcare_services_to_invoice",
                           {"patient": patient, "company": company, "customer": "", "link_customer": False})["message"]
    matched = sorted((x["reference_name"], x["qty"], x["service"]) for x in out
                     if x.get("reference_type") == "Inpatient Occupancy" and x.get("reference_name") in ("HIS500-SHORT", "HIS500-LONG"))
    target = case.row(model, record, ("service_unit_type", "item", "uom", "no_of_hours", "rate", "owner"))
    [price] = case.persisted("Item Price", ("price_list_rate", "uom"), {"item_code": sku})
    return {"billing_item_unit_hours_rate_and_config_actor": target == [title, sku, uom, 4, 52, case.actor()]
                and price == [52, uom],
            "native_billing_read_attributed": case.api.request("billing", "/api/method/frappe.auth.get_logged_user")["message"]
                == case.actors["billing"],
            "native_quantities_show_minimum_and_larger_segment": matched == [
                ("HIS500-LONG", 1, sku), ("HIS500-SHORT", 0.5, sku)],
            "independent_checkout_and_invoicing_state": case.persisted("Inpatient Occupancy",
                ("name", "service_unit", "left", "invoiced"), {"parent": key}) == [
                ["HIS500-LONG", room, 1, 0], ["HIS500-SHORT", room, 1, 0]]}


def outstanding_followups(case):
    model = "Fee Validity"
    query = urlencode({"fields": json.dumps(["name", "sales_invoice_ref"]),
                       "filters": json.dumps([["status", "=", "Active"]]), "limit_page_length": 100})
    eligible = case.api.request(case.role, "/api/resource/" + quote(model, safe="") + "?" + query)["data"]
    case.stage = "bind_existing_paid_consultation"
    for row in eligible:
        invoice = row["sales_invoice_ref"]
        if invoice and case.row("Sales Invoice", invoice, ("docstatus", "status", "outstanding_amount")) == [1, "Paid", 0]:
            break
    else:
        raise case.error("paid_invoice_and_active_validity_not_bound")
    fields = ("patient", "practitioner", "medical_department", "start_date", "valid_till", "visited", "max_visits",
              "patient_appointment", "sales_invoice_ref")
    case.stage = "workflow_verify_remaining_consultations"
    target = case.fetch(model, row["name"])
    observed = [target.get(key) for key in fields]
    expected = case.row(model, row["name"], fields)
    linked = case.children("Fee Validity Reference", model, "ref_appointments", row["name"], ("appointment",))
    remaining = target["max_visits"] - target["visited"]
    return {"patient_practitioner_dates_and_original_paid_invoice": observed == expected and bool(observed[7]),
            "exact_visited_remainder_and_native_appointments": remaining == expected[6] - expected[5] and remaining > 0
                and [r["appointment"] for r in target.get("ref_appointments", [])] == [r[1] for r in linked]}


WORK = {
    "EXP-MH-A0F8E546": ("clinical", nursing_template),
    "EXP-MH-D485A3DF": ("nurse", finish_nursing_task),
    "EXP-MH-3BF9F828": ("clinical", assessment),
    "EXP-MH-772658CB": ("clinical", exercise),
    "EXP-MH-7AEDD921": ("clinical", procedure_template),
    "EXP-MH-B2D4A6B7": ("config", therapy),
    "EXP-MH-9D2D5219": ("nurse", procedure_nursing_dispatch),
    "EXP-MH-F01B874D": ("config", code_system),
    "EXP-MH-99B58F7D": ("config", code_value_set),
    "EXP-MH-E3A28E23": ("config", history_settings),
    "EXP-MH-8D2D3E38": ("clinical", service_rate),
    "EXP-MH-FD7A1D42": ("clinical", outstanding_followups),
}


def measure(api, scope, actors, literal, error):
    if not scope or not scope.keys() <= WORK.keys():
        raise error("workflow_scope_mismatch")
    results = []
    for task in scope:
        role, operation = WORK[task]
        entry = {"task": task, "model": scope[task], "role": role}
        case = Case(api, actors, literal, error, role)
        try:
            checks = operation(case)
            entry |= {"status": "api_pass" if checks and all(v is True for v in checks.values()) else "api_mismatch",
                      "business_api": True, "independent_sql": True, "checks": checks}
        except (error, KeyError, TypeError, ValueError, OSError) as exc:
            entry |= {"status": "api_error", "stage": case.stage,
                      "diagnostic": str(exc) if type(exc) is error else type(exc).__name__}
        if case.diagnostics:
            entry["diagnostics"] = case.diagnostics
        results.append(entry)
    return results


def run(project, evidence, tracking):
    from . import api_marley

    return api_marley.run(project, evidence, tracking,
                          scope_path=api_marley.DATA / "marley-business-scope.json", business_file=Path(__file__))
