"""Verify readback for two native OpenHIS laboratory configuration objectives."""
from copy import deepcopy
import re

from . import api_openhis as core

DEVICE = "OHX-6ec22a9efd44"
SPECIMEN = "OHX-a413ff11b5f4"
TUBES = "OHX-a8e6ff2047bc"
SOURCE = {"OH-COM-07-01": TUBES}
PROTECTED = ("adm_patient", "adm_encounter", "wkf_service_request", "wkf_service_request_detail",
             "cln_diagnostic_report", "cus_specimen_tube_merge")
ROLE = {DEVICE: "检验设备岗", SPECIMEN: "检验主数据岗", TUBES: "检验配置岗"}
PERMISSION = {DEVICE: "Navigation.LabDevice", SPECIMEN: "Navigation.SpecimenDefinition",
              TUBES: "Navigation.SpecimenTubeMerge"}


class Technician:
    def __init__(self, clone, card, passwords, permission):
        self.clone = clone
        steps = [deepcopy(s) for s in card["api_workflow"]["steps"]
                 if s["role"] == "检验技师" and s["path"].startswith(core.AUTH)]
        [account] = {s["account"] for s in steps}
        if account != "dxqa_com_technician" or permission not in PERMISSION.values():
            raise core.AuditFailure("original_lab_operator_missing")
        [actor] = core.row(self.sql, "whale_users", "id",
                           f"user_name='{account}' AND is_active AND NOT is_deleted")
        self.actor = int(actor["id"])
        modal_roles = self.sql("SELECT string_agg(r.name,',' ORDER BY r.name) "
                               "FROM whale_user_roles ur JOIN whale_roles r ON r.id=ur.role_id "
                               f"WHERE ur.user_id={self.actor} AND NOT ur.is_deleted AND NOT r.is_deleted")
        if modal_roles != "medical_technician":
            raise core.AuditFailure("lab_actor_is_not_scoped_technician")
        grant_scope = (f"permission_name='{permission}' AND provider_name='U' "
                       f"AND provider_key='{self.actor}' AND NOT is_deleted")
        self.granted = self.sql(f"SELECT count(*) FROM whale_permission_grants WHERE {grant_scope}") == "0"
        if self.granted:
            # Existing native permission, provisioned for this named actor only in the disposable fixture.
            self.sql("INSERT INTO whale_permission_grants(id,permission_name,provider_name,provider_key,created_at) "
                     "SELECT max(id)+1,"
                     f"'{permission}','U','{self.actor}',CURRENT_TIMESTAMP FROM whale_permission_grants "
                     f"WHERE EXISTS (SELECT 1 FROM whale_permissions WHERE name='{permission}' AND NOT is_deleted)")
        if self.sql(f"SELECT count(*) FROM whale_permission_grants WHERE {grant_scope}") != "1":
            raise core.AuditFailure("scoped_native_lab_grant_not_verified")
        self.token = None
        for step in steps:
            if step["path"] == core.AUTH + "login":
                step["body"]["password"] = passwords[account]
            reply, status = clone.request(step["path"], step["body"], self.token)
            if isinstance(reply, dict) and reply.get("accessToken"):
                self.token = reply["accessToken"]
            if status != 200 or not self.token:
                raise core.AuditFailure("native_technician_login_failed")

    def sql(self, statement):
        return self.clone.sql("baseline", statement)

    def post(self, area, method, body=None):
        result, status = self.clone.request(f"/api/app/{area}/{method}", body or {}, self.token)
        if status != 200:
            raise core.AuditFailure("native_http_unsuccessful")
        return result

    def page(self, area, keyword, state=None):
        filters = {"pageNo": 1, "pageSize": 50, "keyword": keyword}
        if state is not None:
            filters["statusEnum"] = state
        result = self.post(area, "page", filters)
        rows = result["content"]
        if not isinstance(rows, list):
            raise core.AuditFailure("native_catalogue_page_not_readable")
        return rows


def retirement(actor):
    area, table = "labDevice", "adm_device"
    names = ("Synthetic HIS500 Lab Counter A", "Synthetic HIS500 Lab Counter B")
    actor.post(area, "init")
    for name in names:
        actor.post(area, "createLabDevice", {"name": name, "modelNumber": "Synthetic L100"})
    fixture = core.row(actor.sql, table, "id,name,model_number,bus_no,status_enum",
                       "NOT is_deleted AND name IN ('" + "','".join(names) + "')")
    if len(fixture) != 2 or {r["name"] for r in fixture} != set(names) or len({r["bus_no"] for r in fixture}) != 2:
        raise core.AuditFailure("independent_two_same_model_devices_not_bound")
    target, distractor = [next(r for r in fixture if r["name"] == name) for name in names]
    target_id, decoy_id = str(target["id"]), str(distractor["id"])
    for item in (target, distractor):
        if item["status_enum"] != "ACTIVE":
            actor.post(area, "enableLabDevice", {"value": str(item["id"])})
    before = actor.page(area, "Synthetic HIS500 Lab Counter", "ACTIVE")
    if {str(r["id"]) for r in before} != {target_id, decoy_id}:
        raise core.AuditFailure("both_original_devices_must_be_active_and_selectable")
    scopes = [(t, "TRUE") for t in PROTECTED] + [(table, f"id<>{int(target_id)}")]
    start = core.protection(actor.sql, scopes)
    actor.post(area, "disableLabDevice", {"value": target_id})
    detail = actor.post(area, "getLabDevice", {"id": target_id})
    after = actor.page(area, "Synthetic HIS500 Lab Counter", "ACTIVE")
    stored = core.row(actor.sql, table, "id,name,model_number,bus_no,status_enum,is_deleted,updated_by",
                      f"id={int(target_id)}")
    checks = {
        "original_row_retained_and_native_inactive_state": len(stored) == 1 and {
            k: v for k, v in stored[0].items() if k != "updated_by"
        } == target | {"status_enum": "INACTIVE", "is_deleted": False},
        "native_device_update_attributed_to_scoped_technician": len(stored) == 1
            and stored[0]["updated_by"] == actor.actor,
        "native_detail_is_same_retired_device": str(detail["id"]) == target_id
            and detail["statusEnum"] == "INACTIVE" and detail["busNo"] == target["bus_no"],
        "same_model_decoy_remains_the_only_active_selection": {str(r["id"]) for r in after} == {decoy_id},
        "other_device_rows_order_patient_and_encounter_unchanged": start == core.protection(actor.sql, scopes),
    }
    return checks


def publish(actor):
    area, table = "specimenDefinition", "adm_specimen_definition"
    expected = {"name": "Synthetic HIS500 Urine Collection", "typeEnum": "URINE"}
    options = actor.post(area, "init")["typeEnumOptions"]
    if "URINE" not in {str(o.get("value")) for o in options}:
        raise core.AuditFailure("approved_native_specimen_type_not_available")
    scope = "NOT is_deleted AND (name='Synthetic HIS500 Urine Collection' OR type_enum='URINE')"
    if actor.sql(f"SELECT count(*) FROM {table} WHERE {scope}") != "0":
        raise core.AuditFailure("duplicate_type_or_name_at_fixture_start")
    domain = [(t, "TRUE") for t in PROTECTED] + [(table, f"({scope}) IS NOT TRUE")]
    start = core.protection(actor.sql, domain)
    actor.post(area, "createSpecimenDefinition", expected)
    [new] = core.row(actor.sql, table, "id,name,bus_no,type_enum,status_enum,created_by", scope)
    identifier = str(new["id"])
    if new["status_enum"] != "ACTIVE":
        actor.post(area, "enableSpecimenDefinition", {"value": identifier})
    detail = actor.post(area, "getSpecimenDefinition", {"id": identifier})
    active = actor.page(area, expected["name"], "ACTIVE")
    [stored] = core.row(actor.sql, table, "id,name,bus_no,type_enum,status_enum,created_by", scope)
    return {
        "exact_approved_name_type_native_unique_number_and_actor": stored == new | {"status_enum": "ACTIVE"}
            and new["name"] == expected["name"] and new["type_enum"] == expected["typeEnum"]
            and new["created_by"] == actor.actor and bool(new["bus_no"]),
        "identical_definition_selectable_in_native_active_catalogue": len(active) == 1
            and str(active[0]["id"]) == str(detail["id"]) == identifier and detail["statusEnum"] == "ACTIVE",
        "existing_specimen_definitions_patients_and_orders_unchanged": start == core.protection(actor.sql, domain),
    }


def tube_merge(actor):
    area, bindings = "specimenTubeMerge", "cus_specimen_tube_merge"
    approved = ("[COM]肾功能组合", "[COM]血脂组合")
    unrelated = "[COM]尿液常规"
    registry = core.row(actor.sql, "wkf_activity_definition", "id,name,tenant_id",
        "status_enum='ACTIVE' AND category_code='22' AND NOT is_deleted AND "
        "name IN ('" + "','".join((*approved, unrelated)) + "')")
    if len(registry) != 3 or {r["name"] for r in registry} != {*approved, unrelated}:
        raise core.AuditFailure("approved_panel_and_incompatible_control_not_bound")
    mapping = {r["name"]: str(r["id"]) for r in registry}
    tenant_sql = str(int(registry[0]["tenant_id"])) if registry[0]["tenant_id"] is not None else "NULL"
    device, tube = 851000000000000221, 851000000000000222
    actor.sql("INSERT INTO adm_device(id,tenant_id,created_at,bus_no,name,model_number,status_enum) "
              f"VALUES ({device},{tenant_sql},CURRENT_TIMESTAMP,'HIS500-CO-TUBE','Synthetic HIS500 Serum Rack',"
              "'Synthetic rack model','ACTIVE')")
    actor.sql("INSERT INTO adm_device_definition(id,tenant_id,created_at,bus_no,name,category_code,type_code,"
              "purchase_unit_code,stock_unit_code,package_unit_code,status_enum,active_flag) "
              f"SELECT {tube},tenant_id,CURRENT_TIMESTAMP,'HIS500-TUBE','Synthetic HIS500 Serum Tube',"
              "category_code,type_code,purchase_unit_code,stock_unit_code,package_unit_code,'ACTIVE',TRUE "
              "FROM adm_device_definition WHERE name='DX 模拟耗材闭环-COM' AND NOT is_deleted")
    [consumable] = core.row(actor.sql, "adm_device_definition", "id,name,package_unit_code", f"id={tube}")
    page = actor.post(area, "pageDevices", {"pageNo": 1, "pageSize": 50, "keyword": "Synthetic HIS500 Serum Rack"})
    if str(device) not in {str(r["id"]) for r in page["content"]}:
        raise core.AuditFailure("fixture_device_not_available_in_native_selector")
    if actor.sql(f"SELECT count(*) FROM {bindings} WHERE device_id={device} AND NOT is_deleted") != "0":
        raise core.AuditFailure("initial_tube_binding_not_empty")
    options = actor.post(area, "unitOptionsByTarget", {"targetTable": "adm_device_definition", "targetId": str(tube)})
    unit = consumable["package_unit_code"]
    if not unit or str(unit) not in {str(r["value"]) for r in options["unitOptions"]}:
        raise core.AuditFailure("approved_native_tube_unit_unavailable")
    groups = [(t, "TRUE") for t in PROTECTED if t != bindings] + [
        (bindings, f"device_id<>{device}"), ("adm_device", "TRUE"),
        ("adm_device_definition", "TRUE"), ("wkf_activity_definition", "TRUE")]
    start = core.protection(actor.sql, groups)
    actor.post(area, "saveBindings", {"deviceId": str(device), "activityIds": [mapping[n] for n in approved],
                                     "bindBloodCollectionFee": False,
                                     "consumableLines": [{"targetId": str(tube), "unitCode": str(unit),
                                                          "quantity": 1, "displayOrder": 1}]})
    reply = actor.post(area, "getBindings", {"deviceId": str(device)})
    stored = core.row(actor.sql, bindings, "target_id,target_table,quantity,unit_code,display_order,created_by",
                      f"device_id={device} AND NOT is_deleted")
    service = [r for r in stored if r["target_table"] == "wkf_activity_definition"]
    materials = [r for r in stored if r["target_table"] == "adm_device_definition"]
    native_materials = reply["consumableLines"]
    return {
        "exact_approved_activities_and_not_incompatible_specimen": len(stored) == 3 and len(service) == 2
            and {str(r["target_id"]) for r in service} == {mapping[n] for n in approved}
            and {str(r) for r in reply["activityIds"]} == {mapping[n] for n in approved}
            and reply["bindBloodCollectionFee"] is False,
        "one_native_serum_tube_with_exact_unit_and_quantity": len(materials) == len(native_materials) == 1
            and materials[0]["target_id"] == tube and materials[0]["unit_code"] == unit
            and materials[0]["quantity"] == 1 and materials[0]["display_order"] == 1
            and str(native_materials[0]["targetId"]) == str(tube) and str(native_materials[0]["unitCode"]) == str(unit)
            and native_materials[0]["quantity"] == 1,
        "all_native_rows_attributed_to_scoped_technician": bool(stored)
            and all(r["created_by"] == actor.actor for r in stored),
        "other_device_bindings_existing_catalogues_patients_and_orders_preserved": start == core.protection(actor.sql, groups),
    }


def measure(clone, card, task, passwords, native_error):
    receipt = {"task": task, "role": ROLE[task]}
    stage = "bind_existing_technician_and_named_native_grant"
    try:
        actor = Technician(clone, card, passwords, PERMISSION[task])
        receipt |= {"private_target_grant_required": actor.granted, "actor_class": "medical_technician"}
        stage = "original_native_lab_configuration"
        checks = {DEVICE: retirement, SPECIMEN: publish, TUBES: tube_merge}[task](actor)
        return receipt | {"status": "api_pass" if all(checks.values()) else "api_mismatch",
                          "business_api": True, "independent_sql": True, "checks": checks}
    except (core.AuditFailure, native_error, TypeError, ValueError, KeyError, OSError) as exc:
        code = re.search(r"(?:HTTP |code=)([0-9]{3})$", str(exc)) if type(exc) is native_error else None
        diagnostic = str(exc) if type(exc) is core.AuditFailure else f"native_code_{code[1]}" if code else type(exc).__name__
        return receipt | {"status": "api_error", "stage": stage, "diagnostic": diagnostic}


def run(project, evidence, emit):
    return core.run(project, evidence, emit, SOURCE, measure, "api_openhis_lab_config")
