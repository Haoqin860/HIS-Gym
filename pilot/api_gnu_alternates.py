"""Calibrate two alternate tasks in the installed GNU Health workflow."""
from pathlib import Path

from . import api_followup as followup
from .api_audit import RPCFailure
from .api_followup import Scope, current_professional, guard, lookup, one_insert, party, patient, rpc_date, uid
from .api_supplement import new_row


ALLERGY = "ALT-GH-ALLERGY-01"
RECONCILE = "ALT-GH-ALLERGY-RECONCILE-01"
PLAN = "ALT-GH-INPATIENT-PLAN-01"
REACTION = "Synthetic reviewed reaction: skin rash only"
NURSING_TEXT = "Goal 1: record mobility assistance at handoff.\nGoal 2: verify call bell access during rounds."


def allergy_operation(clone, stage, operation):
    logpath = clone.service / "services.log"
    offset = logpath.stat().st_size
    try:
        return operation()
    except RPCFailure as exc:
        with logpath.open("rb") as log:
            log.seek(max(offset, logpath.stat().st_size - 12000))
            tail = log.read(12000).splitlines()
        causes = ("IntegrityError", "ForeignKeyViolation", "NotNullViolation", "CheckViolation",
                  "UniqueViolation", "TypeError", "ValueError", "AccessError", "UserError",
                  "AttributeError", "MissingReferenceError", "KeyError", "ValidationError")
        cause = next((name for line in reversed(tail) for name in causes
                      if name.encode() + b":" in line), "")
        raise RPCFailure("_".join(filter(None, (stage, exc.category, cause)))) from None


def register_allergy(clone, role):
    table, model = "gnuhealth_patient_disease", "gnuhealth.patient.disease"
    target, decoy = patient(clone, 1), patient(clone, 2)
    source_person = party(clone, 1)
    account = "XXX0000000140"
    clone._sql(f"UPDATE party_party SET federation_account='{account}',dob=DATE '1990-05-23' WHERE id={source_person}")
    institution = lookup(clone, "gnuhealth_institution")
    code = one_insert(clone, "gnuhealth_pathology", "name,code,active",
                      "'Synthetic approved allergen A','HIS500-ALT-A',TRUE")
    other_code = one_insert(clone, "gnuhealth_pathology", "name,code,active",
                            "'Synthetic similar allergen B','HIS500-ALT-B',TRUE")
    for individual, condition in ((decoy, code), (target, other_code)):
        one_insert(clone, table, "patient,pathology,is_active,is_allergy,allergy_type,disease_severity",
                   f"{individual},{condition},TRUE,TRUE,'da','1_mi'")
    native_codes = allergy_operation(clone, "allergen_dictionary_read", lambda: clone.read(
        role, "gnuhealth.pathology", [["id", "in", [code, other_code]]], ["code", "active"]))
    if len(native_codes) != 2 or {r["id"] for r in native_codes if r["active"] and r["code"] == "HIS500-ALT-A"} != {code}:
        raise RPCFailure("the_native_allergen_dictionary_is_unavailable")
    observation = f"patient={target} AND pathology={code}"
    page = f"person={source_person} AND health_condition={code} AND medical_context='health_condition'"
    original = guard(clone, extra=(Scope(table, f"({observation}) IS NOT TRUE"), Scope("gnuhealth_pathology"),
                                   Scope("gnuhealth_pol", f"({page}) IS NOT TRUE")))
    if clone.rows(f"SELECT id FROM {table} WHERE {observation}"):
        raise RPCFailure("target_reaction_already_present")
    doctor = current_professional(clone, role)
    data = {"patient": target, "pathology": code, "disease_severity": "2_mo", "allergy_type": "da",
            "is_active": True, "is_allergy": True, "diagnosed_date": rpc_date(2026, 12, 4),
            "short_comment": REACTION, "institution": institution, "healthprof": doctor}
    result = allergy_operation(clone, "allergy_native_create", lambda: new_row(clone, model, role, data))
    fields = [key for key in data if key != "diagnosed_date"]
    [visible] = allergy_operation(clone, "saved_allergy_readback", lambda: clone.read(role, model, [["id", "=", result]], fields))
    sql_fields = ",".join(fields)
    stored = clone.rows(f"SELECT id,{sql_fields},diagnosed_date,create_uid FROM {table} WHERE {observation}")
    return {"original_patient_and_exact_active_reaction_visible_in_native_record":
                visible == {"id": result, **{key: data[key] for key in fields}},
            "single_exact_record_with_date_and_independent_drug_allergy_attribution": stored == [
                visible | {"diagnosed_date": "2026-12-04", "create_uid": uid(clone, role)}],
            "one_native_history_page_for_the_same_reaction_and_patient": clone.rows(
                f"SELECT federation_account,summary,create_uid FROM gnuhealth_pol WHERE {page}") == [
                {"federation_account": account, "summary": REACTION, "create_uid": uid(clone, role)}],
            "distractors_patient_state_and_treatment_records_preserved": original()}


def reconcile_allergy(clone, role):
    table, model = "gnuhealth_patient_disease", "gnuhealth.patient.disease"
    target, decoy = patient(clone, 1), patient(clone, 2)
    institution = lookup(clone, "gnuhealth_institution")
    code = one_insert(clone, "gnuhealth_pathology", "name,code,active",
                      "'Synthetic reviewed allergen A','HIS500-RECONCILE-A',TRUE")
    other = one_insert(clone, "gnuhealth_pathology", "name,code,active",
                       "'Synthetic reviewed allergen B','HIS500-RECONCILE-B',TRUE")
    for individual, condition in ((target, code), (target, other), (decoy, code)):
        one_insert(clone, table, "patient,pathology,is_active,is_allergy,allergy_type,disease_severity,"
                   "short_comment,institution,healthprof,diagnosed_date",
                   f"{individual},{condition},TRUE,TRUE,'da','1_mi','Synthetic prior account',"
                   f"{institution},{current_professional(clone, role)},'2026-12-03'")
    domain = [["patient", "=", target], ["pathology", "=", code], ["is_allergy", "=", True], ["is_active", "=", True]]
    fields = ["patient", "pathology", "is_active", "is_allergy", "allergy_type", "disease_severity", "short_comment"]
    [before] = allergy_operation(clone, "native_original_allergy_search", lambda: clone.read(role, model, domain, fields))
    if before != {"id": before["id"], "patient": target, "pathology": code, "is_active": True, "is_allergy": True,
                  "allergy_type": "da", "disease_severity": "1_mi", "short_comment": "Synthetic prior account"}:
        raise RPCFailure("original_allergy_mismatch")
    record = before["id"]
    protected = guard(clone, (Scope(table, f"id<>{record}"),
                              Scope(table, f"id={record}", ("short_comment", "disease_severity", "write_uid", "write_date"))),
                      (Scope("gnuhealth_pathology"), Scope("gnuhealth_pol")))
    approved = {"disease_severity": "2_mo", "short_comment": REACTION}
    expected = before | approved
    allergy_operation(clone, "authored_allergy_correction", lambda: clone.rpc(
        f"model.{model}.write", [[record], approved, {}], clone.session(role)))
    visible = allergy_operation(clone, "native_corrected_allergy_read", lambda: clone.read(role, model, domain, fields))
    persisted = clone.rows(f"SELECT id,{','.join(fields)},write_uid,write_date IS NOT NULL AS dated FROM {table} "
                           f"WHERE patient={target} AND pathology={code} AND is_active AND is_allergy")
    return {
        "same_original_single_active_allergy_and_exact_reviewed_values": visible == [expected],
        "independent_correction_attributed_to_authorized_clinician_with_native_time": persisted == [
            expected | {"write_uid": uid(clone, role), "dated": True}],
        "other_reactions_health_history_and_protected_state_unchanged": protected(),
    }


def write_ward_plan(clone, role):
    table, model = "gnuhealth_inpatient_registration", "gnuhealth.inpatient.registration"
    target, decoy, ward = patient(clone, 1), patient(clone, 2), lookup(clone, "gnuhealth_institution")
    for name, patient_id, state in (("HIS500-ALTPLAN-ORIGINAL", target, "hospitalized"),
                                    ("HIS500-ALTPLAN-PAST", target, "done"),
                                    ("HIS500-ALTPLAN-OTHER", decoy, "hospitalized")):
        one_insert(clone, table, "name,patient,institution,state,admission_type,hospitalization_date,discharge_date,nursing_plan",
                   f"'{name}',{patient_id},{ward},'{state}','e','2026-12-04 08:30:00','2026-12-06 10:00:00',"
                   + ("NULL" if name.endswith("ORIGINAL") else "'Synthetic protected alternate plan'"))
    candidates = clone.read(role, model, [["patient", "=", target], ["state", "=", "hospitalized"],
                            ["name", "=", "HIS500-ALTPLAN-ORIGINAL"]], ["patient", "nursing_plan"])
    if len(candidates) != 1 or candidates[0]["patient"] != target or candidates[0]["nursing_plan"]:
        raise RPCFailure("no_unique_unplanned_current_stay")
    episode = candidates[0]["id"]
    original = guard(clone, (Scope(table, f"id<>{episode}"),
                                    Scope(table, f"id={episode}", ("nursing_plan", "write_uid", "write_date"))))
    clone.rpc(f"model.{model}.write", [[episode], {"nursing_plan": NURSING_TEXT}, {}], clone.session(role))
    visible = clone.read("nurse", model, [["id", "=", episode]], ["patient", "nursing_plan", "state"])
    stored = clone.rows(f"SELECT patient,nursing_plan,state,write_uid,write_date IS NOT NULL AS dated FROM {table} "
                        f"WHERE id={episode}")
    return {"both_approved_goals_readable_by_ward_nursing_role_in_same_stay": visible == [
                {"id": episode, "patient": target, "nursing_plan": NURSING_TEXT, "state": "hospitalized"}],
            "plan_write_attributed_to_clinician_with_native_time": stored == [
                {"patient": target, "nursing_plan": NURSING_TEXT, "state": "hospitalized",
                 "write_uid": uid(clone, role), "dated": True}],
            "other_stays_and_current_object_business_fields_preserved": original()}


WORK = ((RECONCILE, "doctor", reconcile_allergy),)


def run(project, evidence, emit):
    return followup.run(project, evidence, emit, WORK, "api_gnu_alternates", Path(__file__))
