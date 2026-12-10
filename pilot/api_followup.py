"""Native GNU Health case operations and independent PostgreSQL readback."""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
import tempfile
import xmlrpc.client

from .api_audit import Clone, PROTECTED, RPCFailure
from .api_supplement import action, current_professional, new_row, number, uid
from .gnuhealth import DUMP, GNUHealthError

DATE = "2025-05-06"
START = f"TIMESTAMP '{DATE} 09:00:00'"
END = f"TIMESTAMP '{DATE} 10:00:00'"
BASE_PROTECTION = (*PROTECTED, "gnuhealth_inpatient_registration", "gnuhealth_surgery",
                   "gnuhealth_patient_evaluation", "gnuhealth_inpatient_medication",
                   "gnuhealth_inpatient_medication_log")


@dataclass(frozen=True)
class Scope:
    table: str
    keep_rows: str = "TRUE"
    ignored_fields: tuple = ()

    def read(self, clone):
        projection = "to_jsonb(r)"
        if self.ignored_fields:
            fields = ", ".join(f"'{name}'" for name in self.ignored_fields)
            projection += f" - ARRAY[{fields}]"
        return clone._sql(
            f"SELECT md5(coalesce(string_agg(({projection})::text, '|' ORDER BY id),'')) "
            f"FROM {self.table} r WHERE {self.keep_rows}"
        )


def guard(clone, mutable=(), extra=()):
    all_scopes = [Scope(table) for table in BASE_PROTECTION if table not in {s.table for s in mutable}]
    all_scopes.extend(mutable)
    all_scopes.extend(extra)
    saved = [scope.read(clone) for scope in all_scopes]
    return lambda: saved == [scope.read(clone) for scope in all_scopes]


def signed(clone, role, model, table, button, target, state="done", end_field=None, other_scopes=()):
    changed = ("state", "signed_by", "write_date", "write_uid")
    if end_field:
        changed += (end_field,)
    unchanged = guard(clone, (
        Scope(table, f"id<>{target}"), Scope(table, f"id={target}", changed), *other_scopes,
    ))
    action(clone, model, role, button, target)
    [row] = clone.rows(f"SELECT state,signed_by,write_uid FROM {table} WHERE id={target}")
    result = {
        "signature_and_native_actor": row == {"state": state, "signed_by": current_professional(clone, role),
                                              "write_uid": uid(clone, role)},
        "original_fields_other_records_protected": unchanged(),
    }
    if end_field:
        result["native_end_timestamp"] = clone._sql(
            f"SELECT ({end_field} IS NOT NULL AND {end_field}>={END})::integer FROM {table} WHERE id={target}"
        ) == "1"
    return result


def party(clone, n):
    return number(clone, f"SELECT id FROM party_party WHERE code='HIS500-P{n}'", "synthetic_party")


def patient(clone, n):
    return number(clone, f"SELECT id FROM gnuhealth_patient WHERE party={party(clone, n)}", "synthetic_patient")


def lookup(clone, table, condition="TRUE"):
    return number(clone, f"SELECT min(id) FROM {table} WHERE {condition}", table)


def one_insert(clone, table, columns, values):
    return number(clone, f"INSERT INTO {table} ({columns}) VALUES ({values}) RETURNING id", table)


def ward(clone):
    current = clone._sql("SELECT id FROM gnuhealth_inpatient_registration WHERE name='HIS500-FOLLOWUP-WARD'")
    if current:
        return int(current)
    return one_insert(clone, "gnuhealth_inpatient_registration",
                      "name,patient,institution,state,admission_type,icu,hospitalization_date,discharge_date",
                      f"'HIS500-FOLLOWUP-WARD',{clone.patient()},{lookup(clone, 'gnuhealth_institution')},"
                      f"'hospitalized','e',FALSE,{START},{END}+INTERVAL '2 days'")


def ambulatory(clone, role):
    table = "gnuhealth_patient_ambulatory_care"
    target = one_insert(clone, table, "name,patient,health_professional,session_start,session_number,next_session,state",
                        f"'HIS500-DAY',{clone.patient()},{current_professional(clone, role)},"
                        f"{START},1,{END}+INTERVAL '1 day','draft'")
    result = signed(clone, role, "gnuhealth.patient.ambulatory_care", table, "end_session", target,
                    end_field="session_end")
    result["same_session_and_next_booking"] = clone.rows(
        f"SELECT patient,name,session_number,next_session={END}+INTERVAL '1 day' AS next_ok FROM {table} WHERE id={target}"
    ) == [{"patient": clone.patient(), "name": "HIS500-DAY", "session_number": 1, "next_ok": True}]
    return result


def rounding(clone, role):
    table = "gnuhealth_patient_rounding"
    registration = ward(clone)
    target = one_insert(clone, table, "code,registration,health_professional,evaluation_start,round_summary,state",
                        f"'HIS500-ROUND',{registration},{current_professional(clone, role)},"
                        f"{START},'Synthetic rounding record R500','draft'")
    result = signed(clone, role, "gnuhealth.patient.rounding", table, "end_rounding", target,
                    end_field="evaluation_end")
    result["original_round_visit_start_and_summary"] = clone.rows(
        f"SELECT code,registration,evaluation_start={START} AS start_ok,round_summary FROM {table} WHERE id={target}"
    ) == [{"code": "HIS500-ROUND", "registration": registration, "start_ok": True,
           "round_summary": "Synthetic rounding record R500"}]
    return result


def prepared_surgery(clone, role, code):
    doctor = current_professional(clone, role)
    procedure = lookup(clone, "gnuhealth_procedure")
    target = one_insert(clone, "gnuhealth_surgery",
                        "code,patient,institution,main_procedure,surgeon,state,surgery_date,surgery_end_date",
                        f"'{code}',{clone.patient()},{lookup(clone,'gnuhealth_institution')},{procedure},"
                        f"{doctor},'done',{START},{END}")
    return target, procedure


def surgery_sign(clone, role):
    table = "gnuhealth_surgery"
    target, procedure = prepared_surgery(clone, role, "HIS500-OPERATIVE-RECORD")
    result = signed(clone, role, "gnuhealth.surgery", table, "signsurgery", target, state="signed")
    result["actual_procedure_and_end_unchanged"] = clone.rows(
        f"SELECT patient,main_procedure,surgery_end_date={END} AS ended FROM {table} WHERE id={target}"
    ) == [{"patient": clone.patient(), "main_procedure": procedure, "ended": True}]
    return result


def surgery_supply(clone, role):
    table = "gnuhealth_surgery_supply"
    surgery_id, _ = prepared_surgery(clone, role, "HIS500-MATERIAL")
    product = lookup(clone, "product_product", "active AND (is_medical_supply OR is_medicament OR is_vaccine)")
    target = one_insert(clone, table, "surgery,supply,qty,qty_used", f"{surgery_id},{product},6,0")
    unchanged = guard(clone, (
        Scope(table, f"id<>{target}"), Scope(table, f"id={target}", ("qty_used", "write_date", "write_uid")),
    ))
    clone.rpc("model.gnuhealth.surgery_supply.write", [[target], {"qty_used": 4}, {}], clone.session(role))
    [row] = clone.rows(f"SELECT surgery,supply,qty,qty_used,qty-qty_used AS remainder,write_uid FROM {table} WHERE id={target}")
    return {"material_preparation_actual_and_residual_exact":
                row == {"surgery": surgery_id, "supply": product, "qty": 6, "qty_used": 4,
                        "remainder": 2, "write_uid": uid(clone, role)},
            "original_surgery_and_other_lines_intact": unchanged()}


def archive_preop(clone, role):
    table = "gnuhealth_preoperative_assessment"
    target_patient = clone.patient()
    professional = current_professional(clone, role)
    before = Scope(table).read(clone)
    unchanged = guard(clone)
    record = new_row(clone, "gnuhealth.preoperative_assessment", role, {
        "patient": target_patient, "health_professional": professional,
        "assessment_date": rpc_date(2025, 5, 6), "preop_asa": "ps2", "surgical_decision": "revision",
    })
    [row] = clone.rows(f"SELECT patient,health_professional,assessment_date='{DATE}' AS assessed,preop_asa,"
                       f"surgical_decision,surgery,create_uid FROM {table} WHERE id={record}")
    return {"assessment_and_predeclared_decision_exact":
                row == {"patient": target_patient, "health_professional": professional, "assessed": True,
                        "preop_asa": "ps2", "surgical_decision": "revision", "surgery": None,
                        "create_uid": uid(clone, role)},
            "one_new_assessment_no_surgery_change": before == Scope(table, f"id<>{record}").read(clone) and unchanged()}


def scheduled_medication(clone):
    registration = ward(clone)
    dose_unit = lookup(clone, "gnuhealth_dose_unit")
    drug = lookup(clone, "gnuhealth_medicament", "active")
    form = lookup(clone, "gnuhealth_drug_form")
    route = lookup(clone, "gnuhealth_drug_route")
    medication = one_insert(clone, "gnuhealth_inpatient_medication",
                            "registration,dose,dose_unit,form,route,medicament,qty,start_treatment,is_active",
                            f"{registration},1,{dose_unit},{form},{route},{drug},1,{START},TRUE")
    return medication, dose_unit, registration


def medication_times(clone, role):
    med, unit, registration = scheduled_medication(clone)
    table = "gnuhealth_inpatient_medication_admin_time"
    prescription = "gnuhealth_inpatient_medication"
    unchanged = guard(clone, mutable=(
        Scope(prescription, f"id<>{med}"), Scope(prescription, f"id={med}", ("write_date", "write_uid")),
    ), extra=(Scope(table, f"medication IS DISTINCT FROM {med}"),))
    session = clone.session(role)
    slots = [
        {"admin_time": {"__class__": "time", "hour": hour, "minute": minute, "second": 0, "microsecond": 0},
         "dose": dose, "dose_unit": unit}
        for hour, minute, dose in ((9, 15, 1), (10, 45, 2))
    ]
    clone.rpc("model.gnuhealth.inpatient.medication.write", [[med], {"admin_times": [["create", slots]]}, {}], session)
    rows = clone.rows(f"SELECT admin_time,dose,dose_unit,create_uid FROM {table} WHERE medication={med} ORDER BY admin_time")
    parent_before_and_after = clone.rows(
        f"SELECT registration,dose,dose_unit,is_active,write_uid FROM {prescription} WHERE id={med}"
    ) == [{"registration": registration, "dose": 1, "dose_unit": unit, "is_active": True,
           "write_uid": uid(clone, role)}]
    return {"two_exact_scheduled_entries": rows == [
                {"admin_time": time, "dose": dose, "dose_unit": unit, "create_uid": uid(clone, role)}
                for time, dose in (("09:15:00", 1), ("10:45:00", 2))],
            "prescription_and_actual_medication_log_intact": parent_before_and_after and unchanged()}


def medication_log(clone, role):
    med, unit, _ = scheduled_medication(clone)
    table = "gnuhealth_inpatient_medication_log"
    unchanged = guard(clone, mutable=[Scope(table, f"medication IS DISTINCT FROM {med}")],
                      extra=[Scope("gnuhealth_inpatient_medication_admin_time")])
    professional = current_professional(clone, role)
    created = new_row(clone, "gnuhealth.inpatient.medication.log", role, {
        "medication": med, "admin_time": datetime(2025, 5, 6, 9, 15), "dose": 1, "dose_unit": unit,
        "health_professional": professional, "remarks": "Synthetic completed administration M500",
    })
    rows = clone.rows(f"SELECT id,admin_time={START}+INTERVAL '15 min' AS time_ok,dose,dose_unit,"
                      f"health_professional,create_uid,remarks FROM {table} WHERE medication={med}")
    return {"one_actual_entry_with_exact_time_units_actor": rows == [
                {"id": created, "time_ok": True, "dose": 1, "dose_unit": unit, "health_professional": professional,
                 "create_uid": uid(clone, role), "remarks": "Synthetic completed administration M500"}],
            "prescription_and_all_planned_doses_intact": unchanged()}


def eye(clone, role):
    table = "gnuhealth_ophthalmology_evaluation"
    target = one_insert(clone, table,
                        "patient,health_professional,visit_date,rdva,ldva,riop,liop,state",
                        f"{clone.patient()},{current_professional(clone, role)},{START},'6_6','6_12',13,17,'draft'")
    result = signed(clone, role, "gnuhealth.ophthalmology.evaluation", table, "end_evaluation", target)
    result["distinct_left_and_right_measurements"] = clone.rows(
        f"SELECT patient,rdva,ldva,riop,liop FROM {table} WHERE id={target}"
    ) == [{"patient": clone.patient(), "rdva": "6_6", "ldva": "6_12", "riop": 13, "liop": 17}]
    return result


def social(clone, role):
    table = "gnuhealth_ses_assessment"
    target = one_insert(clone, table, "patient,assessment_date,health_professional,housing,"
                        "fam_apgar_help,fam_apgar_discussion,fam_apgar_decisions,fam_apgar_timesharing,"
                        "fam_apgar_affection,fam_apgar_score,state",
                        f"{clone.patient()},{START},{current_professional(clone, role)},"
                        "'2','1','0','2','1','2',6,'in_progress'")
    result = signed(clone, role, "gnuhealth.ses.assessment", table, "end_assessment", target)
    [row] = clone.rows(f"SELECT patient,assessment_date={START} AS assessed,housing,fam_apgar_score,"
                       "fam_apgar_help::int+fam_apgar_discussion::int+fam_apgar_decisions::int+"
                       f"fam_apgar_timesharing::int+fam_apgar_affection::int AS independent_total FROM {table} WHERE id={target}")
    result["housing_and_family_assessment_total"] = row == {
        "patient": clone.patient(), "assessed": True, "housing": "2", "fam_apgar_score": 6, "independent_total": 6,
    }
    return result


def newborn(clone, role):
    table = "gnuhealth_newborn"
    baby_party = party(clone, 2)
    baby, mother = patient(clone, 2), patient(clone, 3)
    clone._sql(f"UPDATE party_party SET dob='{DATE}' WHERE id={baby_party}")
    target = one_insert(clone, table, "patient,mother,birth_date,sex,state,cephalic_perimeter,length,weight",
                        f"{baby},{mother},{START},'f','draft',34,48,3100")
    result = signed(clone, role, "gnuhealth.newborn", table, "sign_newborn", target, state="signed",
                    other_scopes=(Scope("party_party", f"id<>{baby_party}"),
                                  Scope("party_party", f"id={baby_party}", ("write_uid", "write_date"))))
    result["mother_baby_birth_time_and_source_measures"] = clone.rows(
        f"SELECT patient,mother,birth_date={START} AS born,cephalic_perimeter,length,weight FROM {table} WHERE id={target}"
    ) == [{"patient": baby, "mother": mother, "born": True, "cephalic_perimeter": 34, "length": 48, "weight": 3100}]
    return result


def certificate(clone, role, kind):
    table = f"gnuhealth_{kind}_certificate"
    country = lookup(clone, "country_country")
    institution = lookup(clone, "gnuhealth_institution")
    person = party(clone, 2 if kind == "birth" else 3)
    if kind == "birth":
        clone._sql(f"UPDATE party_party SET dob='{DATE}' WHERE id={person}")
        fields = "party,code,country,institution,dob,state"
        values = f"{person},'HIS500-BIRTH',{country},{institution},'{DATE}','draft'"
        confirmed = f"c.dob='{DATE}'"
        affected = ("birth_certificate", "write_uid", "write_date")
        person_check = "p.birth_certificate={target}"
    else:
        cause = lookup(clone, "gnuhealth_pathology")
        fields = "party,code,country,institution,dod,cod,state,type_of_death,place_of_death"
        values = f"{person},'HIS500-DEATH',{country},{institution},{START},{cause},'draft','natural','health_center'"
        confirmed = f"c.dod={START} AND c.cod={cause}"
        affected = ("death_certificate", "deceased", "write_uid", "write_date")
        person_check = "p.deceased AND p.death_certificate={target}"
    target = one_insert(clone, table, fields, values)
    result = signed(clone, role, table.replace("gnuhealth_", "gnuhealth.", 1), table, "sign", target,
                    state="signed", end_field="certification_date",
                    other_scopes=(Scope("party_party", f"id<>{person}"),
                                  Scope("party_party", f"id={person}", affected)))
    result["certificate_still_matches_party_institution_and_source"] = clone._sql(
        f"SELECT COUNT(*) FROM {table} c JOIN party_party p ON p.id=c.party WHERE "
        f"c.id={target} AND c.party={person} AND c.institution={institution} AND c.country={country} "
        f"AND ({confirmed}) AND {person_check.format(target=target)}"
    ) == "1"
    return result


def birth(clone, role):
    return certificate(clone, role, "birth")


def death(clone, role):
    return certificate(clone, role, "death")


def rpc_date(year, month, day):
    return {"__class__": "date", "year": year, "month": month, "day": day}


def injury(clone, role):
    table = "gnuhealth_iss"
    eval_id = one_insert(clone, "gnuhealth_patient_evaluation",
                         "patient,evaluation_start,discharge_reason",
                         f"{clone.patient()},{START},'home'")
    area = one_insert(clone, "gnuhealth_operational_area", "name", "'HIS500 Synthetic Area'")
    region = one_insert(clone, "gnuhealth_operational_sector", "name,operational_area",
                        f"'HIS500 Synthetic District',{area}")
    body = {"evaluation": eval_id, "code": "HIS500-ISS", "injury_date": rpc_date(2025, 5, 6),
            "injury_type": "accidental", "operational_sector": region, "disposition": "treated_sent",
            "place_occurrance": "school", "alcohol": "unknown", "drugs": "unknown"}
    before = Scope(table).read(clone)
    unchanged = guard(clone, extra=(Scope("gnuhealth_operational_area"), Scope("gnuhealth_operational_sector")))
    record = new_row(clone, "gnuhealth.iss", role, body)
    rows = clone.rows(f"SELECT id,code,injury_date='{DATE}' AS date_ok,injury_type,operational_sector,"
                      f"disposition,place_occurrance,create_uid FROM {table} WHERE evaluation={eval_id}")
    return {"one_exact_injury_entry_and_actor": rows == [
                {"id": record, "code": body["code"], "date_ok": True, "injury_type": body["injury_type"],
                 "operational_sector": region, "disposition": body["disposition"],
                 "place_occurrance": body["place_occurrance"], "create_uid": uid(clone, role)}],
            "original_encounter_other_surveillance_data_intact": unchanged() and before == Scope(table, f"id<>{record}").read(clone)}


def immunization_schedule(clone, role):
    vaccine = lookup(clone, "gnuhealth_medicament", "active AND is_vaccine")
    country = lookup(clone, "country_country")
    t = "gnuhealth_immunization_schedule"
    line = t + "_line"
    dose = t + "_dose"
    before = [Scope(table).read(clone) for table in (t, line, dose)]
    unchanged = guard(clone)
    src = {"sched": "HIS500-IMM-SCHEDULE", "desc": "Synthetic regional schedule", "country": country, "year": 2035,
           "vaccines": [["create", [{"vaccine": vaccine, "scope": "systematic", "doses": [["create", [
               {"dose_number": 1, "age_dose": 2, "age_unit": "months"},
               {"dose_number": 2, "age_dose": 5, "age_unit": "months"},
           ]]]}]]]}
    record = new_row(clone, "gnuhealth.immunization_schedule", role, src)
    rows = clone.rows(f"SELECT id,sched,active,create_uid FROM {t} WHERE country={country} AND year=2035")
    [vline] = clone.rows(f"SELECT id,vaccine,scope,create_uid FROM {line} WHERE sched={record}")
    doses = clone.rows(f"SELECT dose_number,age_dose,age_unit,create_uid FROM {dose} WHERE vaccine={vline['id']} "
                       "ORDER BY dose_number")
    actor = uid(clone, role)
    return {"one_schedule_for_region_year_and_actor": rows == [
                {"id": record, "sched": src["sched"], "active": True, "create_uid": actor}],
            "exact_vaccine_and_two_dose_steps": vline["vaccine"] == vaccine and vline["scope"] == "systematic"
                and vline["create_uid"] == actor and doses == [
                    {"dose_number": n, "age_dose": age, "age_unit": "months", "create_uid": actor}
                    for n, age in ((1, 2), (2, 5))],
            "other_schedules_and_patient_records_intact": unchanged() and before == [
                Scope(t, f"id<>{record}").read(clone), Scope(line, f"sched<>{record}").read(clone),
                Scope(dose, f"vaccine<>{vline['id']}").read(clone)]}


WORK = (
    ("EXP-GH-1D9163F7", "nurse", ambulatory),
    ("EXP-GH-6309DA73", "nurse", rounding),
    ("EXP-GH-3C47505A", "doctor", surgery_sign),
    ("EXP-GH-8528BBA0", "doctor", surgery_supply),
    ("EXP-GH-E346965B", "doctor", archive_preop),
    ("EXP-GH-AAF48B6D", "nurse", medication_times),
    ("EXP-GH-D826E957", "nurse", medication_log),
    ("EXP-GH-3637B199", "doctor", eye),
    ("EXP-GH-3459491B", "doctor", social),
    ("EXP-GH-6DD022CB", "doctor", newborn),
    ("EXP-GH-ED16B6D2", "doctor", birth),
    ("EXP-GH-12A04130", "doctor", death),
    ("EXP-GH-73D23C81", "doctor", injury),
    ("EXP-GH-FB08DF2C", "doctor", immunization_schedule),
)


def attempt(clone, task, role, operation):
    entry = {"task": task, "role": role}
    try:
        checks = operation(clone, role)
        passed = bool(checks) and all(value is True for value in checks.values())
        return entry | {"status": "api_pass" if passed else "api_mismatch",
                        "business_api": True, "independent_sql": True, "checks": checks}
    except RPCFailure as exc:
        diagnostic = exc.category
    except (GNUHealthError, OSError, ValueError, xmlrpc.client.Error, KeyError, TypeError, IndexError) as exc:
        diagnostic = type(exc).__name__
    return entry | {"status": "api_error", "diagnostic": diagnostic}


def run(project, evidence, emit, work=WORK, mode="api_followup", runner=Path(__file__)):
    emit(phase="preflight", step=0, of=1, unit="clones")
    receipts = []
    with tempfile.TemporaryDirectory(prefix="his500g.", dir="/tmp") as scratch:
        clone = Clone(project, Path(scratch))
        try:
            clone.reset()
            emit(phase="preflight", step=1, of=1, unit="clones")
            for task, role, operation in work:
                row = attempt(clone, task, role, operation)
                receipts.append(row)
                print("API_AUDIT " + json.dumps(row, ensure_ascii=False), flush=True)
                emit(phase="eval", step=len(receipts), of=len(work), unit="tasks",
                     m={"checked": len(receipts), "api_passed": sum(r["status"] == "api_pass" for r in receipts)})
        finally:
            clone.close()
    if Path(scratch).exists():
        raise RuntimeError("private scratch was not removed")
    summary = {"mode": mode, "fixture_sha256": DUMP,
               "runner_sha256": hashlib.sha256(runner.read_bytes()).hexdigest(), "cleanup": True,
               "receipt_count": len(receipts), "api_passed": sum(r["status"] == "api_pass" for r in receipts),
               "receipts": receipts}
    (evidence / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    emit(phase="export", step=1, of=1, m={"checked": len(receipts), "api_passed": summary["api_passed"]})
