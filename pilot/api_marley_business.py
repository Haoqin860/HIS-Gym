"""Execute the installed Marley configuration and nursing workflows over REST."""
import json
from pathlib import Path
from urllib.parse import quote

EXTRA_ROLES = {"nurse": "Nursing User", "item": "Item Manager"}


class Case:
    def __init__(self, api, actors, literal, error, role):
        self.api, self.actors, self.literal, self.error, self.role = api, actors, literal, error, role
        self.stage = "initial_conditions"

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


WORK = {
    "EXP-MH-A0F8E546": ("clinical", nursing_template),
    "EXP-MH-D485A3DF": ("nurse", finish_nursing_task),
    "EXP-MH-3BF9F828": ("clinical", assessment),
    "EXP-MH-772658CB": ("clinical", exercise),
    "EXP-MH-7AEDD921": ("clinical", procedure_template),
    "EXP-MH-B2D4A6B7": ("clinical", therapy),
    "EXP-MH-9D2D5219": ("nurse", procedure_nursing_dispatch),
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
        results.append(entry)
    return results


def run(project, evidence, tracking):
    from . import api_marley

    return api_marley.run(project, evidence, tracking,
                          scope_path=api_marley.DATA / "marley-business-scope.json", business_file=Path(__file__))
