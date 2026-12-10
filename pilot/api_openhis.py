"""Replay two frozen OpenHIS COM cards on a private native Java and PostgreSQL stack."""
from copy import deepcopy
from hashlib import file_digest, sha256
from importlib import import_module
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


RELEASE = "his-gym-preflight-r81455a73371a9c08-20261201"
CARD_SHA = "1cc8e2436b0150936cdd479f0d6455f3a75c40e0b39ed3ec05ae3c879e7706d1"
DUMP_SHA = "9ce4c567683550a3cbab85f0e65ed091d8f1a92216d7956b738355e389f4227b"
JAVA_SHA = "60f4e7751ca06967fb950b749b1dad252bfb9cb4f8d32f5019d66f0e234750b4"
RUNNER_SHA = {
    "replay_gnu_appointments.py": "a15625baec29804808ba111051a4c93944d5c28a6e555831e23f347fc69a6223",
    "replay_openhis_patient.py": "230aeb1d37c815f16306cfc7627c7cbcb359c1e12cb2b430cd4d18cf31313211",
}
CASES = {"OH-COM-04-04": "UT-791BAE347839", "OH-COM-05-01": "UT-7D1BE9AC63D3"}
AUTH = "/api/app/auth/"


class AuditFailure(RuntimeError):
    pass


def sealed(file, expected):
    with file.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != expected:
            raise AuditFailure("source_seal_mismatch")


def runner(project):
    path = project / "benchmarks" / RELEASE / "dx" / "runners"
    for file, expected in RUNNER_SHA.items():
        sealed(path / file, expected)
    sys.path.insert(0, str(path))
    try:
        native = import_module("replay_openhis_patient")
    finally:
        sys.path.pop(0)
    if not native.DX.samefile(project.parent / "DX" / "24-hospitals"):
        raise AuditFailure("native_runner_source_mismatch")
    return native


def cards(source, selected=CASES):
    sealed(source, CARD_SHA)
    rows = {}
    with source.open(encoding="utf-8") as stream:
        for line in stream:
            card = json.loads(line)
            key = card["task_id"]
            if key in selected:
                if key in rows:
                    raise AuditFailure("case_binding_not_unique")
                rows[key] = card
    if rows.keys() != selected.keys():
        raise AuditFailure("case_binding_unavailable")
    return rows


def row(sql, table, columns, predicate):
    result = sql(f"SELECT coalesce(json_agg(q),'[]') FROM (SELECT {columns} FROM {table} WHERE {predicate} ORDER BY id) q")
    return json.loads(result)


def protection(sql, scopes):
    return [sql(f"SELECT md5(coalesce(string_agg(to_jsonb(t)::text,'|' ORDER BY id),'')) "
                f"FROM {table} t WHERE {predicate}") for table, predicate in scopes]


def activate_encounter(sql, encounter, patient, kind):
    changed = sql("UPDATE adm_encounter SET status_enum='IN_PROGRESS',end_time=NULL,out_way_code=NULL "
                  f"WHERE id={encounter} AND patient_id={patient} AND class_enum='{kind}' "
                  "AND status_enum='DISCHARGED' AND NOT is_deleted RETURNING id")
    if changed != str(encounter):
        raise AuditFailure("frozen_encounter_not_bound")


def discharge(sql, card, steps, account):
    fixture = card["fixture"]
    encounter, patient, old = (int(fixture[x]) for x in ("admission_id", "patient_id", "discharge_order"))
    body = steps[-1]["body"]
    if (int(body["encounterId"]), int(body["patientId"])) != (encounter, patient):
        raise AuditFailure("original_discharge_binding_mismatch")
    actor = sql(f"SELECT p.id FROM adm_practitioner p JOIN whale_users u ON u.id=p.user_id "
                f"JOIN adm_encounter_participant e ON e.practitioner_id=p.id AND e.encounter_id={encounter} "
                f"WHERE e.role_code='ATTENDING_DOCTOR' AND NOT e.is_deleted AND u.user_name='{account}'")
    if not actor.isdecimal():
        raise AuditFailure("original_attending_role_unbound")
    target = f"encounter_id={encounter} AND category_enum='34'"
    open_orders = target + " AND NOT is_deleted"
    if sql(f"SELECT id FROM wkf_service_request WHERE {open_orders} AND patient_id={patient}") != str(old):
        raise AuditFailure("frozen_discharge_order_binding_mismatch")
    activate_encounter(sql, encounter, patient, "IMP")
    sql(f"UPDATE adm_encounter_location SET status_enum='ACTIVE',end_time=NULL WHERE id IN "
        f"(SELECT DISTINCT ON (form_enum) id FROM adm_encounter_location WHERE encounter_id={encounter} "
        "AND NOT is_deleted AND form_enum IN ('WARD','HOUSE','BED') ORDER BY form_enum,start_time DESC NULLS LAST,id DESC)")
    sql(f"UPDATE adm_encounter_participant SET status_enum='ACTIVE',end_time=NULL WHERE encounter_id={encounter} "
        "AND role_code IN ('ATTENDING_DOCTOR','ADMITTER') AND NOT is_deleted")
    sql("UPDATE adm_location SET operational_enum='IN_USE' WHERE id IN (SELECT location_id FROM adm_encounter_location "
        f"WHERE encounter_id={encounter} AND NOT is_deleted AND form_enum='BED' AND end_time IS NULL)")
    sql(f"UPDATE wkf_service_request SET is_deleted=TRUE WHERE id={old} AND {target}")
    if sql(f"SELECT count(*) FROM wkf_service_request WHERE {open_orders}") != "0":
        raise AuditFailure("independent_discharge_initial_state_mismatch")
    scopes = [("wkf_service_request", f"id={old} OR NOT ({target})"), ("med_medication_request", "TRUE")]

    def verify():
        found = row(sql, "wkf_service_request", "id,patient_id,encounter_id,status_enum,requester_id,"
                    "req_authored_time IS NOT NULL AS signed,reason_text", open_orders)
        return {"exactly_one_signed_order_for_original_encounter": len(found) == 1 and
                found[0]["id"] != old and (found[0]["patient_id"], found[0]["encounter_id"], found[0]["status_enum"])
                == (patient, encounter, "ACTIVE") and found[0]["signed"],
                "signed_by_original_attending_and_exact_reason": len(found) == 1 and
                str(found[0]["requester_id"]) == actor and found[0]["reason_text"] == body["reasonText"]}

    return scopes, verify


def prescription(sql, card, steps, account):
    fixture = card["fixture"]
    encounter, patient, med_id = (int(fixture[x]) for x in ("encounter_id", "patient_id", "medication_request_id"))
    path = f"id={med_id} AND encounter_id={encounter} AND patient_id={patient} AND NOT is_deleted"
    [actor] = row(sql, "adm_practitioner", "id", f"user_id=(SELECT id FROM whale_users WHERE user_name='{account}')")
    query = "id,patient_id,encounter_id,medication_id,quantity,unit_code,dose,dose_unit_code,method_code,rate_code,requester_id"
    original = row(sql, "med_medication_request", query, path)
    [values] = original
    if values["requester_id"] != actor["id"] or int(steps[-1]["body"]["signTargets"][0]["requestId"]) != med_id:
        raise AuditFailure("original_prescription_or_role_unbound")
    activate_encounter(sql, encounter, patient, "AMB")
    restored = sql("UPDATE med_medication_request SET status_enum='DRAFT',prescription_no=NULL,req_authored_time=NULL "
                   f"WHERE {path} AND status_enum='COMPLETED' RETURNING id")
    if restored != str(med_id):
        raise AuditFailure("prescription_draft_not_restored")
    scopes = [("med_medication_request", f"id<>{med_id}"), ("wkf_service_request", "TRUE"),
              ("med_medication_dispense", "TRUE"), ("wkf_inventory_item", "TRUE")]

    def verify():
        [status] = row(sql, "med_medication_request", "status_enum,prescription_no,req_authored_time IS NOT NULL AS signed", path)
        return {"same_prescription_and_original_dose_content": row(sql, "med_medication_request", query, path) == original,
                "native_signed_state_and_new_prescription_number": status["status_enum"] == "ACTIVE" and
                status["signed"] and isinstance(status["prescription_no"], str) and bool(status["prescription_no"].strip())}

    return scopes, verify


def measure(clone, card, task, passwords, error):
    steps = deepcopy(card["api_workflow"]["steps"])
    [account] = set(step["account"] for step in steps)
    receipt = {"task": task, "role": steps[-1]["role"]}
    stage = "prepare_original_case"
    sql = lambda statement: clone.sql("baseline", statement)
    try:
        bind = discharge if task == CASES["OH-COM-04-04"] else prescription
        target_scopes, verify = bind(sql, card, steps, account)
        scopes = [("adm_patient", "TRUE"), ("adm_encounter", "TRUE"), *target_scopes]
        before = protection(sql, scopes)
        token = None
        for index, step in enumerate(steps, start=1):
            stage = f"native_request_{index}"
            path = step["path"]
            if path == AUTH + "login":
                step["body"]["password"] = passwords[account]
            if not token and path != AUTH + "login":
                raise AuditFailure("native_login_did_not_return_token")
            result, status = clone.request(path, step["body"], token)
            if isinstance(result, dict) and isinstance(result.get("accessToken"), str):
                token = result["accessToken"]
            if status != 200:
                raise AuditFailure("native_non_success_http")
        stage = "independent_readback"
        checks = verify() | {"all_other_business_records_unchanged": before == protection(sql, scopes)}
        return receipt | {"status": "api_pass" if checks and all(v is True for v in checks.values()) else "api_mismatch",
                          "business_api": True, "independent_sql": True, "checks": checks}
    except (AuditFailure, error, KeyError, ValueError, TypeError, OSError) as exc:
        diagnostic = str(exc) if type(exc) is AuditFailure else type(exc).__name__
        return receipt | {"status": "api_error", "stage": stage, "diagnostic": diagnostic}


def run(project, evidence, emit, selected=CASES, evaluate=measure, mode="api_openhis"):
    native = runner(project)
    source = cards(native.DX / "training" / "DX训练卡总汇.jsonl", selected)
    sealed(native.DX / "systems" / "openhis" / "com.jar", JAVA_SHA)
    receipts = []
    emit(phase="preflight", step=0, of=2, unit="steps")
    with TemporaryDirectory(prefix="his500oh.", dir="/tmp") as scratch:
        clone = native.OpenHIS(Path(scratch))
        try:
            if clone.open("com") != DUMP_SHA:
                raise AuditFailure("cold_fixture_digest_mismatch")
            accounts = {step["account"] for card in source.values() for step in card["api_workflow"]["steps"]}
            passwords = {}
            for account in sorted(accounts):
                clone.set_login(account)
                passwords[account] = clone.password
            emit(phase="preflight", step=1, of=2, unit="steps")
            clone.serve_db("com", "baseline")
            emit(phase="preflight", step=2, of=2, unit="steps")
            for key, task in selected.items():
                receipt = evaluate(clone, source[key], task, passwords, native.common.Failure)
                receipts.append(receipt)
                print("API_AUDIT " + json.dumps(receipt, ensure_ascii=False), flush=True)
                emit(phase="eval", step=len(receipts), of=len(selected), unit="tasks", m={"checked": len(receipts)})
        finally:
            clone.close()
    passed = sum(r["status"] == "api_pass" for r in receipts)
    summary = {"mode": mode, "runner_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
               "case_verifier_sha256": sha256(Path(sys.modules[evaluate.__module__].__file__).read_bytes()).hexdigest(),
               "fixture_sha256": DUMP_SHA, "card_sha256": CARD_SHA, "native_java_sha256": JAVA_SHA,
               "cleanup": not Path(scratch).exists(), "receipt_count": len(receipts), "api_passed": passed,
               "receipts": receipts}
    (evidence / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    emit(phase="export", step=1, of=1, m={"checked": len(receipts), "api_passed": passed})
