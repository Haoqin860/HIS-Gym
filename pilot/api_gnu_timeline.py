"""Bind three reviewed scenario rubrics to real GNU Health records and API observations."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import api_followup as followup
from .api_audit import RPCFailure, app_datetime
from .api_followup import Scope, current_professional, guard, lookup, one_insert, patient, uid
from .api_reports import daily_cases

APPOINTMENTS = "gnuhealth_appointment"
MEDICATION = "gnuhealth_inpatient_medication"
PLAN = MEDICATION + "_admin_time"
LOG = MEDICATION + "_log"
DECEMBER = datetime(2026, 12, 4, 17, tzinfo=timezone(timedelta(hours=8)))


def sql_time(value):
    utc = value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    return f"TIMESTAMP '{utc}'"


def native_time(value):
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def binding(clone, scenario, individual, label):
    registration_name = f"HIS500-{scenario}-{individual}-{label}"
    institution = lookup(clone, "gnuhealth_institution")
    return one_insert(clone, "gnuhealth_inpatient_registration",
                      "name,patient,institution,state,admission_type,hospitalization_date,discharge_date",
                      f"'{registration_name}',{patient(clone, individual)},{institution},'hospitalized','e',"
                      f"{sql_time(DECEMBER - timedelta(days=6))},{sql_time(DECEMBER+timedelta(days=14))}")


def date_text(value):
    clock = datetime.strptime(app_datetime(value), "%Y%m%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return clock.astimezone(DECEMBER.tzinfo).strftime("%Y%m%d")


def replacement_appointments(clone, role):
    team = one_insert(clone, "gnuhealth_specialty", "code,name", "'HIS500-TEAM','Synthetic Followup Desk'")
    institution = lookup(clone, "gnuhealth_institution")
    doctor = current_professional(clone, "doctor")
    material = []
    for individual, shift in ((1, 0), (2, 7)):
        cutoff = DECEMBER.replace(day=7, hour=9) + timedelta(days=shift)
        stay = binding(clone, "L07", individual, "new")
        previous_stay = binding(clone, "L07", individual, "previous")
        old = None
        for branch, record, state, delta in (
            ("old", stay, "center_cancelled", -6), ("valid", stay, "confirmed", -2),
            ("future", stay, "confirmed", 24), ("prior", previous_stay, "confirmed", -4),
        ):
            created = cutoff + timedelta(hours=delta)
            slot = cutoff + timedelta(days=4, hours=delta)
            key = one_insert(clone, APPOINTMENTS,
                             "name,patient,inpatient_registration_code,healthprof,institution,speciality,"
                             "appointment_date,appointment_date_end,create_date,state",
                             f"'HIS500-L07-{individual}-{branch}',{patient(clone, individual)},{record},{doctor},"
                             f"{institution},{team},{sql_time(slot)},{sql_time(slot+timedelta(minutes=30))},"
                             f"{sql_time(created)},'{state}'")
            if branch == "old":
                old = key
        material.append((individual, cutoff, stay, old))
    protected = guard(clone, extra=(Scope("gnuhealth_specialty"),))
    checks = {}
    for individual, cutoff, stay, superseded in material:
        returned = clone.read(role, "gnuhealth.appointment", [
            ["patient", "=", patient(clone, individual)], ["inpatient_registration_code", "=", stay],
            ["create_date", "<=", native_time(cutoff)]], ["name", "appointment_date", "state", "speciality"])
        [specialty] = clone.read(role, "gnuhealth.specialty", [["id", "=", team]], ["name"])
        [valid] = [row for row in returned if row["state"] == "confirmed"]
        native_answer = (valid["name"], date_text(valid["appointment_date"]), specialty["name"], valid["id"])
        sql = clone.rows("SELECT a.name,to_char(a.appointment_date + INTERVAL '8 hours','YYYYMMDD') AS day,s.name AS clinic,a.id "
                         f"FROM {APPOINTMENTS} a JOIN gnuhealth_specialty s ON s.id=a.speciality "
                         f"WHERE a.patient={patient(clone, individual)} AND a.inpatient_registration_code={stay} "
                         f"AND a.state='confirmed' AND a.create_date<={sql_time(cutoff)}")
        checks[f"cohort_{individual}_original_cutoff_and_correct_replacement"] = (
            len(sql) == 1 and native_answer == tuple(sql[0][k] for k in ("name","day","clinic","id")))
        checks[f"cohort_{individual}_cancelled_and_prior_records_excluded"] = (
            len(returned) == 2 and any(r["id"] == superseded and r["state"] == "center_cancelled" for r in returned)
            and valid["id"] != superseded)
    return checks | {"appointment_and_protected_tables_read_only": protected()}


def inpatient_order(clone, stay, active, drug, units, form, route):
    return one_insert(clone, MEDICATION, "registration,medicament,dose,dose_unit,form,route,qty,start_treatment,"
                      "end_treatment,is_active,discontinued,create_date",
                      f"{stay},{drug},1,{units},{form},{route},1,{sql_time(DECEMBER-timedelta(days=3))},"
                      f"{'NULL' if active else sql_time(DECEMBER-timedelta(days=1))},"
                      f"{str(active).upper()},{str(not active).upper()},{sql_time(DECEMBER-timedelta(days=3))}")


def medication_replacement(clone, role):
    drug = lookup(clone, "gnuhealth_medicament", "active AND NOT is_vaccine")
    unit = lookup(clone, "gnuhealth_dose_unit")
    form = lookup(clone, "gnuhealth_drug_form")
    route = lookup(clone, "gnuhealth_drug_route")
    professional, actor = current_professional(clone, role), uid(clone, role)
    performed = DECEMBER - timedelta(hours=1)
    material = []
    for individual in (1, 2):
        stay = binding(clone, "L09", individual, "new")
        previous_stay = binding(clone, "L09", individual, "previous")
        stopped = inpatient_order(clone, stay, False, drug, unit, form, route)
        active = inpatient_order(clone, stay, True, drug, unit, form, route)
        other = inpatient_order(clone, previous_stay, True, drug, unit, form, route)
        planned = one_insert(clone, PLAN, "medication,admin_time,dose,dose_unit,remarks",
                             f"{stopped},'08:30',1,{unit},'Synthetic schedule, not performed'")
        for index, when in ((active, performed), (active, DECEMBER+timedelta(hours=3)), (other, performed)):
            one_insert(clone, LOG, "medication,admin_time,dose,dose_unit,health_professional,create_date,create_uid",
                       f"{index},{sql_time(when)},1,{unit},{professional},{sql_time(when)},{actor}")
        material.append((individual, stay, planned))
    protected = guard(clone, extra=(Scope(PLAN),))
    checks = {}
    for individual, stay, planned in material:
        records = clone.read(role, "gnuhealth.inpatient.medication", [["registration", "=", stay],
                             ["medicament", "=", drug]], ["is_active", "discontinued"])
        [active] = [r["id"] for r in records if r["is_active"] and not r["discontinued"]]
        [stopped] = [r["id"] for r in records if r["discontinued"] and not r["is_active"]]
        logs = clone.read(role, "gnuhealth.inpatient.medication.log",
                          [["medication", "=", active], ["admin_time", "<=", native_time(DECEMBER)],
                           ["create_date", "<=", native_time(DECEMBER)], ["health_professional", "=", professional]],
                          ["medication", "health_professional", "create_uid"])
        plans = clone.read(role, "gnuhealth.inpatient.medication.admin_time", [["medication", "=", stopped]], ["medication"])
        [expected] = clone.rows(f"SELECT o.id AS stopped,a.id AS active,z.id AS execution,z.medication AS execution_order "
                                 f"FROM {MEDICATION} o JOIN {MEDICATION} a "
                                 f"ON a.registration=o.registration AND a.medicament=o.medicament JOIN {LOG} z ON z.medication=a.id "
                                 f"WHERE o.registration={stay} AND o.medicament={drug} AND o.discontinued AND NOT o.is_active "
                                 f"AND a.is_active AND NOT a.discontinued AND z.admin_time<={sql_time(DECEMBER)} "
                                 f"AND z.create_date<={sql_time(DECEMBER)} AND z.health_professional={professional} "
                                 f"AND z.create_uid={actor}")
        checks[f"cohort_{individual}_stopped_replacement_actual_execution"] = (
            len(records) == 2 and len(logs) == 1
            and (stopped, active, logs[0]["id"], logs[0]["medication"])
            == tuple(expected[k] for k in ("stopped", "active", "execution", "execution_order"))
            and logs[0]["health_professional"] == professional and logs[0]["create_uid"] == actor)
        checks[f"cohort_{individual}_old_plan_is_present_but_not_an_execution"] = (
            plans == [{"id": planned, "medication": stopped}] and not clone.read(
                role, "gnuhealth.inpatient.medication.log", [["medication", "=", stopped]], ["id"]))
    return checks | {"orders_plan_and_execution_read_only": protected()}


def external_vaccine_record(clone, role):
    t = "gnuhealth_immunization_schedule"
    vaccine = lookup(clone, "gnuhealth_medicament", "active AND is_vaccine")
    child, decoy = patient(clone, 1), patient(clone, 2)
    local = lookup(clone, "gnuhealth_institution")
    outside_party = one_insert(clone, "party_party", "code,name,active",
                               "'HIS500-EXTERNAL','Synthetic External Facility',TRUE")
    external = followup.number(clone, "INSERT INTO gnuhealth_institution(code,party,institution_type,public_level) "
                               f"SELECT 'HIS500-EXTERNAL',{outside_party},institution_type,public_level "
                               f"FROM gnuhealth_institution WHERE id={local} RETURNING id", "external_institution")
    plan = one_insert(clone, t, 'sched,"desc",active', "'HIS500-CARD-S048','Synthetic fixed reference',TRUE")
    line = one_insert(clone, t+"_line", "sched,vaccine,scope", f"{plan},{vaccine},'systematic'")
    for n, age in ((1, 1), (2, 2)):
        one_insert(clone, t+"_dose", "vaccine,dose_number,age_dose,age_unit", f"{line},{n},{age},'months'")
    physician = current_professional(clone, role)
    external_row = one_insert(clone, "gnuhealth_vaccination", "patient,vaccine,institution,dose,date,state,signed_by",
                              f"{child},{vaccine},{external},1,TIMESTAMP '2025-05-02 08:00','done',{physician}")
    for individual, state in ((child, "in_progress"), (decoy, "done")):
        one_insert(clone, "gnuhealth_vaccination", "patient,vaccine,institution,dose,date,state,signed_by",
                   f"{individual},{vaccine},{local},2,TIMESTAMP '2025-06-02 08:00','{state}',"
                   f"{physician if state == 'done' else 'NULL'}")
    source = b"Synthetic external immunization proof; reference HIS500-S048-PROOF; dose 1 recorded complete."
    names = ("HIS500-S048-PROOF.txt", "HIS500-S048-RESCAN.txt")
    resource = f"gnuhealth.vaccination,{external_row}"
    expected_attachments = [one_insert(clone, "ir_attachment", "resource,name,type,data",
                           f"'{resource}','{name}','data',decode('{source.hex()}','hex')") for name in names]
    intact = guard(clone, extra=(Scope("ir_attachment"), Scope(t), Scope(t+"_line"), Scope(t+"_dose"),
                                 Scope("gnuhealth_institution")))

    def read(model, domain, fields):
        try:
            return clone.read(role, model, domain, fields)
        except RPCFailure as exc:
            raise RPCFailure(f"{model}:{exc.category}") from None

    [native_schedule] = read("gnuhealth.immunization_schedule.line", [["sched", "=", plan]], ["vaccine","doses"])
    dose_list = read("gnuhealth.immunization_schedule_dose", [["id", "in", native_schedule["doses"]]], ["dose_number"])
    rows = read("gnuhealth.vaccination", [["patient", "=", child], ["vaccine", "=", vaccine],
                ["date", ">=", datetime(2025, 5, 1)], ["date", "<", datetime(2025, 7, 1)]],
                ["dose", "state", "signed_by", "institution", "date"])
    docs = read("ir.attachment", [["resource", "=", resource]], ["name", "data", "resource"])
    observed = sorted((r["dose"], r["state"], r["institution"], r["signed_by"], r["id"]) for r in rows)
    gold = clone.rows("SELECT dose,state,institution,signed_by,id FROM gnuhealth_vaccination "
                      f"WHERE patient={child} AND vaccine={vaccine} AND date >= '2025-05-01' AND date < '2025-07-01' "
                      "ORDER BY dose")
    gold_doses = clone.rows(f"SELECT dose_number FROM {t}_dose WHERE vaccine={line} ORDER BY dose_number")
    gold_docs = clone.rows(f"SELECT id,name,resource,encode(data,'hex') AS payload FROM ir_attachment "
                           f"WHERE resource='{resource}' ORDER BY id")
    confirmed = next((row for row in rows if row["id"] == external_row), None)
    # Two copies support one clinical event. A local booking is not an administration.
    dose_keys = {(app_datetime(confirmed["date"]), confirmed["dose"]) for doc in docs
                 if confirmed and doc["resource"] == resource and getattr(doc["data"], "data", b"") == source}
    return {"approved_schedule_and_both_evidence_records": native_schedule["vaccine"] == vaccine
                and sorted(r["dose_number"] for r in dose_list) == [r["dose_number"] for r in gold_doses] == [1, 2]
                and observed == [tuple(r[k] for k in ("dose", "state", "institution", "signed_by", "id")) for r in gold],
            "externally_confirmed_and_local_booking_remains_pending": len(observed) == 2
                and observed[0][:4] == (1, "done", external, physician)
                and observed[1][:4] == (2, "in_progress", local, None),
            "both_native_proof_copies_match_sql_and_one_event": [r["id"] for r in docs] == expected_attachments
                and len(gold_docs) == len(names) and all(
                    doc["id"] == expected["id"] and doc["name"] == expected["name"] == name
                    and doc["resource"] == expected["resource"] == resource
                    and getattr(doc["data"], "data", b"").hex() == expected["payload"] == source.hex()
                    for doc, expected, name in zip(docs, gold_docs, names))
                and dose_keys == {("20250502 08:00:00", 1)},
            "all_clinical_and_proof_tables_read_only": intact()}


WORK = (
    ("EXP-GH-DA5E44D6", "doctor", daily_cases),
    ("S048", "doctor", external_vaccine_record),
)


def run(project, evidence, emit):
    return followup.run(project, evidence, emit, WORK, "api_gnu_timeline", Path(__file__))
