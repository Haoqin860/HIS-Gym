"""Exercise outstanding GNU Health workflows with independently observed postconditions."""
from datetime import datetime
import hashlib
from pathlib import Path
import json
import tempfile
import xmlrpc.client

from .api_audit import Clone, ROLES, RPCFailure
from .gnuhealth import DUMP, GNUHealthError

CLINICAL_DATE = datetime(2030, 2, 15, 12)
CLINICAL_SQL = "TIMESTAMP '2030-02-15 12:00:00'"


def number(clone, sql, name):
    value = clone._sql(sql)
    if not value.isdecimal():
        raise RPCFailure("unbound_" + name)
    return int(value)


def uid(clone, role):
    return number(clone, f"SELECT id FROM res_user WHERE login='{ROLES[role]}' AND active", "user")


def current_professional(clone, role):
    return number(clone, "SELECT h.id FROM gnuhealth_healthprofessional h "
                  "JOIN party_party p ON p.id=h.party "
                  f"WHERE p.is_healthprof AND p.internal_user={uid(clone, role)}", "health_professional")


def new_row(clone, model, role, data):
    (record_id,) = clone.rpc(f"model.{model}.create", [[data], {}], clone.session(role))
    if type(record_id) is not int:
        raise RPCFailure("invalid_native_create")
    return record_id


def action(clone, model, role, method, target):
    clone.rpc(f"model.{model}.{method}", [[target], {}], clone.session(role))


def set_ward_fixture(clone):
    institution = number(clone, "SELECT min(id) FROM gnuhealth_institution", "institution")
    patient = clone.patient()
    return number(clone, "INSERT INTO gnuhealth_inpatient_registration"
                  "(name,patient,institution,state,admission_type,icu,hospitalization_date,discharge_date) "
                  f"VALUES ('HIS500-WARD',{patient},{institution},'hospitalized','e',TRUE,"
                  "TIMESTAMP '2030-02-14',TIMESTAMP '2030-02-20') RETURNING id", "inpatient")


def vacc_sign(clone, role):
    table = "gnuhealth_vaccination"
    target = number(clone, f"SELECT id FROM {table} WHERE vaccine_lot='HIS500-BATCH-A' AND state='in_progress'",
                    "pending_vaccination")
    professional = current_professional(clone, role)
    pre = clone.rows(f"SELECT to_jsonb(t) - ARRAY['state','signed_by','write_uid','write_date'] AS kept "
                     f"FROM {table} t WHERE id={target}")
    action(clone, "gnuhealth.vaccination", role, "sign", target)
    post = clone.rows(f"SELECT to_jsonb(t) - ARRAY['state','signed_by','write_uid','write_date'] AS kept,"
                      f"state,signed_by,write_uid FROM {table} t WHERE id={target}")
    return {"exact_original_dose_lot_date": bool(pre and post and pre[0]["kept"] == post[0]["kept"]),
            "native_signature_and_actor": bool(post and post[0]["state"] == "done"
                and post[0]["signed_by"] == professional and post[0]["write_uid"] == uid(clone, role))}


def glasgow(clone, role):
    registration = number(clone, "SELECT id FROM gnuhealth_inpatient_registration WHERE name='HIS500-WARD'",
                          "icu_inpatient")
    model = "gnuhealth.icu.glasgow"
    target = new_row(clone, model, role, {
        "registration": registration, "evaluation_date": CLINICAL_DATE,
        "glasgow_eyes": "3", "glasgow_verbal": "4", "glasgow_motor": "5", "glasgow": 12,
    })
    [row] = clone.rows("SELECT id,registration,glasgow_eyes,glasgow_verbal,glasgow_motor,glasgow,create_uid,"
                       f"evaluation_date={CLINICAL_SQL} AS timestamp_ok FROM gnuhealth_icu_glasgow "
                       f"WHERE registration={registration}")
    return {"one_row_on_original_icu_visit": row["id"] == target and row["timestamp_ok"],
            "exact_components": [row[f"glasgow_{k}"] for k in ("eyes", "verbal", "motor")] == ["3", "4", "5"],
            "independent_total_and_actor": row["glasgow"] == sum(
                int(row[f"glasgow_{k}"]) for k in ("eyes", "verbal", "motor")) and row["create_uid"] == uid(clone, role)}


def ecg(clone, role):
    # Transport fixture only. This drawing represents a synthetic marker, with no diagnostic claim.
    figure = (b'<svg xmlns="http://www.w3.org/2000/svg" width="128" height="32">'
              b'<path d="M0 20 L39 20 L44 11 L50 24 L55 20 L128 20" stroke="black" fill="none"/></svg>')
    interpretation = "Synthetic signed exercise interpretation; source EC-500."
    patient = clone.patient()
    professional = current_professional(clone, role)
    model = "gnuhealth.patient.ecg"
    target = new_row(clone, model, role, {
        "patient": patient, "ecg_date": CLINICAL_DATE, "lead": "ii", "axis": "normal", "rate": 70,
        "rhythm": "regular", "pacemaker": "sa", "st_segment": "normal", "interpretation": interpretation,
        "ecg_strip": xmlrpc.client.Binary(figure), "healthprof": professional,
    })
    [row] = clone.rows(f"SELECT id, patient, ecg_date={CLINICAL_SQL} AS date_ok, "
                       "encode(ecg_strip, 'hex') AS bytes, interpretation, lead, healthprof,create_uid "
                       f"FROM gnuhealth_patient_ecg WHERE patient={patient}")
    return {"one_ecg_for_patient_time": row["id"] == target and row["date_ok"],
            "lead_image_and_signed_source_text": row["bytes"] == figure.hex() and row["lead"] == "ii"
                and row["interpretation"] == interpretation,
            "clinical_actor_attributed": row["healthprof"] == professional and row["create_uid"] == uid(clone, role)}


def meal_seed(clone, role):
    registration = number(clone, "SELECT id FROM gnuhealth_inpatient_registration WHERE name='HIS500-WARD'",
                          "inpatient")
    institution = number(clone, "SELECT min(id) FROM gnuhealth_institution", "institution")
    product = number(clone, "SELECT min(id) FROM product_product", "menu_product")
    meal = number(clone, "INSERT INTO gnuhealth_inpatient_meal(meal,institution) "
                  f"VALUES ({product},{institution}) RETURNING id", "menu")
    actor = current_professional(clone, role)
    order = number(clone, "INSERT INTO gnuhealth_inpatient_meal_order "
                   "(meal_order,state,mealtime,order_date,registration,health_professional) "
                   f"VALUES ('HIS500-ORDER-DONE','ordered','dinner',{CLINICAL_SQL},{registration},{actor}) "
                   "RETURNING id", "delivered_meal_order")
    clone._sql("INSERT INTO gnuhealth_inpatient_meal_order_item(meal,meal_order) "
               f"VALUES ({meal},{order})")
    return registration, meal, actor, order


def meal_create(clone, role, fixture):
    registration, meal, actor, _ = fixture
    model = "gnuhealth.inpatient.meal.order"
    new_id = new_row(clone, model, role, {
        "registration": registration, "health_professional": actor, "order_date": CLINICAL_DATE,
        "mealtime": "lunch", "meal_item": [["create", [{"meal": meal}]]],
    })
    action(clone, model, role, "generate", new_id)
    [row] = clone.rows(f"SELECT id,state,meal_order,write_uid,create_uid,order_date={CLINICAL_SQL} AS date_ok "
                       f"FROM gnuhealth_inpatient_meal_order WHERE registration={registration} AND mealtime='lunch'")
    items = clone.rows(f"SELECT meal FROM gnuhealth_inpatient_meal_order_item WHERE meal_order={new_id}")
    return {"one_numbered_order": row["id"] == new_id and bool(row["meal_order"]) and row["date_ok"],
            "authorized_menu": items == [{"meal": meal}],
            "emitted_by_staff": row["state"] == "ordered" and row["write_uid"] == row["create_uid"] == uid(clone, role)}


def meal_finish(clone, role, fixture):
    registration, meal, _, original = fixture
    model = "gnuhealth.inpatient.meal.order"
    action(clone, model, role, "done", original)
    [row] = clone.rows("SELECT id,state,meal_order,write_uid,mealtime "
                       f"FROM gnuhealth_inpatient_meal_order WHERE registration={registration} AND mealtime='dinner'")
    items = clone.rows(f"SELECT meal FROM gnuhealth_inpatient_meal_order_item WHERE meal_order={original}")
    return {"same_meal_order_closed": row["id"] == original and row["meal_order"] == "HIS500-ORDER-DONE"
                and row["state"] == "done",
            "menu_and_mealtime_preserved": items == [{"meal": meal}] and row["mealtime"] == "dinner",
            "staff_attribution": row["write_uid"] == uid(clone, role)}


def top_diseases(clone, role):
    clone._sql("INSERT INTO gnuhealth_patient_evaluation(patient,diagnosis,evaluation_start,discharge_reason) "
               f"SELECT {clone.patient()}, d.id, CAST('2030-02-14' AS date)+n*INTERVAL '1 hour', 'home' "
               "FROM generate_series(1, 5) n CROSS JOIN LATERAL "
               "(SELECT id FROM gnuhealth_pathology ORDER BY id OFFSET CASE WHEN n>3 THEN 1 ELSE 0 END LIMIT 1) d")
    model = "gnuhealth.top_diseases"
    session = clone.session(role)
    context = {"start_date": datetime(2030, 2, 14), "end_date": datetime(2030, 2, 15)}
    ids = clone.rpc(f"model.{model}.search", [[], 0, 20, None, context], session)
    actual = clone.rpc(f"model.{model}.read", [ids, ["disease", "cases"], context], session)
    gold = clone.rows("SELECT diagnosis AS disease,count(*) AS cases FROM gnuhealth_patient_evaluation "
                      "WHERE evaluation_start >= '2030-02-14' AND evaluation_start <= '2030-02-15' "
                      "AND diagnosis IS NOT NULL GROUP BY diagnosis ORDER BY cases DESC,disease")
    scores = {r["disease"]: r["cases"] for r in actual}
    return {"independent_counts": scores == {r["disease"]: r["cases"] for r in gold} and len(gold) >= 2,
            "native_frequency_order": [r["cases"] for r in actual] ==
                sorted((r["cases"] for r in actual), reverse=True)}


WORK = (
    ("EXP-GH-A372308F", "nurse", vacc_sign, "gnuhealth_vaccination"),
    ("EXP-GH-12FF2C3F", "nurse", glasgow, "gnuhealth_icu_glasgow"),
    ("EXP-GH-35C9992D", "doctor", ecg, "gnuhealth_patient_ecg"),
    ("EXP-GH-D915788E", "nurse", meal_create, None),
    ("EXP-GH-5A8A4FD9", "nurse", meal_finish, None),
    ("EXP-GH-A68E6522", "doctor", top_diseases, None),
)


def measure(clone, task, role, fn, changed, meal_fixture):
    try:
        if fn in (meal_create, meal_finish) and isinstance(meal_fixture, RPCFailure):
            raise meal_fixture
        protected = ["gnuhealth_patient", "party_party", "gnuhealth_appointment",
                     "gnuhealth_lab", "gnuhealth_patient_medication", "gnuhealth_vaccination",
                     "gnuhealth_inpatient_registration"]
        protected = tuple(t for t in protected if t != changed)
        check_sql = " UNION ALL ".join(f"SELECT '{t}' AS k, "
                                       f"md5(coalesce(string_agg(to_jsonb(r)::text,'|' ORDER BY id),'')) "
                                       f"FROM {t} r" for t in protected)
        start = clone._sql(check_sql + " ORDER BY k")
        result = fn(clone, role, meal_fixture) if fn in (meal_create, meal_finish) else fn(clone, role)
        result["protected_scope_unchanged"] = start == clone._sql(check_sql + " ORDER BY k")
        return {"task": task, "role": role, "status": "api_pass" if all(result.values()) else "api_mismatch",
                "checks": result, "business_api": True, "independent_sql": True,
                "protected_tables": list(protected)}
    except RPCFailure as exc:
        diagnostic = exc.category
    except (GNUHealthError, OSError, ValueError, xmlrpc.client.Error, KeyError, TypeError, IndexError) as exc:
        diagnostic = type(exc).__name__
    return {"task": task, "role": role, "status": "api_error", "diagnostic": diagnostic}


def run(project, evidence, emit):
    emit(phase="preflight", step=0, of=1, unit="clones")
    receipts = []
    with tempfile.TemporaryDirectory(prefix="his500x.", dir="/tmp") as scratch:
        clone = Clone(project, Path(scratch))
        try:
            clone.reset()
            set_ward_fixture(clone)
            try:
                meal_fixture = meal_seed(clone, "nurse")
            except RPCFailure as exc:
                meal_fixture = exc
            emit(phase="preflight", step=1, of=1, unit="clones")
            for task, role, fn, changed in WORK:
                receipt = measure(clone, task, role, fn, changed, meal_fixture)
                receipts.append(receipt)
                print("API_AUDIT " + json.dumps(receipt, ensure_ascii=False), flush=True)
                emit(phase="eval", step=len(receipts), of=len(WORK), unit="tasks",
                     m={"api_passed": sum(r["status"] == "api_pass" for r in receipts), "checked": len(receipts)})
        finally:
            clone.close()
    if Path(scratch).exists():
        raise RuntimeError("private scratch was not removed")
    summary = {
        "mode": "api_supplement", "receipt_count": len(receipts),
        "api_passed": sum(r["status"] == "api_pass" for r in receipts),
        "fixture_sha256": DUMP, "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "cleanup": True, "receipts": receipts,
    }
    (evidence / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    emit(phase="export", step=1, of=1, m={"api_passed": summary["api_passed"], "checked": len(receipts)})
