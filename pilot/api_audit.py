"""Run the 500-task catalog's GNU Health feasibility checks against a private clone."""
import base64
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import socket
import tempfile
import xmlrpc.client
from pathlib import Path

from .gnuhealth import Adapter, DB, DUMP, GNUHealthError, HOST_PYTHON, _cached_runtime, _wait

DATA = Path(__file__).with_name("data")
ROLES = {role: "dxqa_" + role for role in ("front", "doctor", "lab", "nurse", "pharmacy")}
WORKFLOWS = {
    "N01": "front",
    "N02": "lab",
    "N03": "doctor",
    "N04": "nurse",
    "N05": "doctor",
}
# A role probe measures access to the installed model. The official task stage has its own gate.
PROBES = (
    ("EXP-GH-ED16B6D2", "gnuhealth.birth_certificate", "doctor"),
    ("EXP-GH-12A04130", "gnuhealth.death_certificate", "doctor"),
    ("EXP-GH-A372308F", "gnuhealth.vaccination", "nurse"),
    ("EXP-GH-88E84DF6", "gnuhealth.immunization_status_report", "doctor"),
    ("EXP-GH-FB08DF2C", "gnuhealth.immunization_schedule", "doctor"),
    ("EXP-GH-D915788E", "gnuhealth.inpatient.meal.order", "nurse"),
    ("EXP-GH-5A8A4FD9", "gnuhealth.inpatient.meal.order", "nurse"),
    ("EXP-GH-AAF48B6D", "gnuhealth.inpatient.medication.admin_time", "nurse"),
    ("EXP-GH-D826E957", "gnuhealth.inpatient.medication.log", "nurse"),
    ("EXP-GH-6309DA73", "gnuhealth.patient.rounding", "nurse"),
    ("EXP-GH-1D9163F7", "gnuhealth.patient.ambulatory_care", "nurse"),
    ("EXP-GH-12FF2C3F", "gnuhealth.icu.glasgow", "nurse"),
    ("EXP-GH-E346965B", "gnuhealth.preoperative_assessment", "doctor"),
    ("EXP-GH-8528BBA0", "gnuhealth.surgery_supply", "doctor"),
    ("EXP-GH-3C47505A", "gnuhealth.surgery", "doctor"),
    ("EXP-GH-6DD022CB", "gnuhealth.newborn", "doctor"),
    ("EXP-GH-3637B199", "gnuhealth.ophthalmology.evaluation", "doctor"),
    ("EXP-GH-35C9992D", "gnuhealth.patient.ecg", "doctor"),
    ("EXP-GH-3459491B", "gnuhealth.ses.assessment", "doctor"),
    ("EXP-GH-73D23C81", "gnuhealth.iss", "doctor"),
    ("EXP-GH-A68E6522", "gnuhealth.top_diseases", "doctor"),
    ("EXP-GH-DA5E44D6", "gnuhealth.epidemics.report", "doctor"),
    ("EXP-GH-0B467F1E", "gnuhealth.summary.report", "doctor"),
)
PROTECTED = (
    "gnuhealth_du", "party_party", "gnuhealth_patient", "gnuhealth_appointment",
    "gnuhealth_patient_lab_test", "gnuhealth_lab", "gnuhealth_patient_medication",
    "gnuhealth_vaccination", "gnuhealth_medicament", "gnuhealth_healthprofessional",
)


class RPCFailure(RuntimeError):
    def __init__(self, category):
        self.category = category
        super().__init__(category)


class Clone(Adapter):
    expected_digest = DUMP
    role_logins = ROLES
    logins = tuple(ROLES.values())

    def prepare_fixture(self):
        self._sql((DATA / "api-audit-fixture.sql").read_text())

    def reset(self):
        runtime = _cached_runtime(self.root)
        self.work.chmod(0o711)
        self._directory(self.service)
        self.owns_service = True
        self.log = (self.service / "services.log").open("wb")
        dump = self.service / "input.dump"
        shutil.copyfile(self.dump, dump)
        if hashlib.sha256(dump.read_bytes()).hexdigest() != self.expected_digest:
            raise GNUHealthError("fixture_digest_mismatch")
        dump.chmod(0o400)
        self._assign(dump)
        self._command([self.pg_bin / "initdb", "-D", "pg", "-U", "bench", "-A", "trust",
                       "--encoding=UTF8", "--locale=C"])
        self.postgres = self._start([
            self.pg_bin / "postgres", "-D", "pg", "-k", self.service, "-c", "listen_addresses=",
            "-c", "max_connections=24", "-c", "shared_buffers=32MB",
        ])
        _wait(self._postgres_ready, "postgres_not_ready", 25)
        self._sql(f"CREATE DATABASE {DB}", "postgres")
        self._command([self.pg_bin / "pg_restore", "--no-owner", "--no-acl", "--exit-on-error",
                       "-d", DB, dump], timeout=180)
        dump.unlink()
        self.prepare_fixture()
        config = self.service / "trytond.conf"
        config.write_text(f"[database]\nuri=postgresql:///\npath={self.service}\nlist=False\n"
                          "[bus]\nallow_subscribe=False\n")
        launcher = self.service / "server.py"
        shutil.copyfile(DATA / "gnuhealth-api-server.py", launcher)
        for path in (config, launcher):
            path.chmod(0o600)
            self._assign(path)
        self.sock = self.service / "rpc.sock"
        ready = self.service / "ready"
        self.sessions = {}
        self.secrets = {login: secrets.token_urlsafe(30) for login in self.logins}
        env = self.env | {
            "LD_LIBRARY_PATH": str(runtime / "lib"),
            "PYTHONPATH": str(runtime / "site-packages"),
        }
        self.app = self._start([HOST_PYTHON, "-BS", launcher, config, self.sock, ready],
                               data=json.dumps(self.secrets).encode(), env=env)

        def is_ready():
            if self.app.poll() is not None:
                raise GNUHealthError("native_api_exited")
            return ready.is_file() and self.sock.is_socket()

        _wait(is_ready, "native_api_not_ready", 100)

    def rpc(self, method, args, session=None):
        data = xmlrpc.client.dumps(tuple(args), methodname=method, allow_none=True).encode()
        headers = {"Content-Type": "text/xml"}
        if session:
            headers["Authorization"] = session
        conn = http.client.HTTPConnection("localhost", timeout=35)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as local:
            local.settimeout(35)
            local.connect(str(self.sock))
            conn.sock = local
            try:
                conn.request("POST", f"/{DB}/", data, headers)
                response = conn.getresponse()
                payload = response.read()
            finally:
                conn.close()
        if response.status != 200:
            raise RPCFailure(f"HTTP_{response.status}")
        try:
            return xmlrpc.client.loads(payload)[0][0]
        except xmlrpc.client.Fault as fault:
            allowed = ("AccessError", "UserError", "UserWarning", "KeyError", "AttributeError",
                       "NotImplementedError", "LoginException", "ValidationError")
            category = next((name for name in allowed if name in fault.faultString), "native_fault")
            raise RPCFailure(category) from None

    def session(self, role):
        if role not in self.sessions:
            login = self.role_logins[role]
            user, token = self.rpc("common.db.login", [login, {"password": self.secrets[login]}, "en"])
            expected_id = self._sql(f"SELECT id FROM res_user WHERE login='{login}' AND active")
            if str(user) != expected_id or not token:
                raise RPCFailure("original_role_mismatch")
            self.sessions[role] = "Session " + base64.b64encode(
                f"{login}:{user}:{token}".encode()).decode()
        return self.sessions[role]

    def read(self, role, model, domain, fields):
        session = self.session(role)
        ids = self.rpc(f"model.{model}.search", [domain, 0, 100, [["id", "ASC"]], {}], session)
        if not ids:
            return []
        return self.rpc(f"model.{model}.read", [ids, fields, {}], session)

    def rows(self, statement):
        return json.loads(self._sql(f"SELECT coalesce(json_agg(t), '[]') FROM ({statement}) t"))

    def patient(self):
        return int(self._sql("SELECT p.id FROM gnuhealth_patient p JOIN party_party r "
                             "ON r.id=p.party WHERE r.code='HIS500-P1'"))

    def snapshot(self):
        return [
            self._sql(f"SELECT md5(coalesce(string_agg(to_jsonb(t)::text, E'\n' ORDER BY id), '')) FROM {table} t")
            for table in PROTECTED
        ]


def app_datetime(value):
    if isinstance(value, xmlrpc.client.DateTime):
        return value.value.replace("T", " ")
    if isinstance(value, str):
        return re.sub(r"(?<=\d)-(?=\d)", "", value).replace("T", " ")
    return value


def appointment(clone, role):
    fields = ["patient", "healthprof", "appointment_date", "state"]
    patient = clone.patient()
    rows = clone.read(role, "gnuhealth.appointment", [["patient", "=", patient]],
                      fields)
    active = [r for r in rows if r["state"] == "confirmed" and r["patient"] == patient]
    pairs = sorted([a["id"], b["id"]] for a in active for b in active
                   if a["id"] < b["id"] and a["healthprof"] != b["healthprof"]
                   and app_datetime(a["appointment_date"]) == app_datetime(b["appointment_date"]))
    gold = clone.rows(
        "SELECT ARRAY[a.id,b.id] AS pair FROM gnuhealth_appointment a JOIN gnuhealth_appointment b "
        "ON a.patient=b.patient AND a.appointment_date=b.appointment_date AND a.healthprof<>b.healthprof "
        f"WHERE a.id<b.id AND a.patient={patient} AND a.state='confirmed' AND b.state='confirmed' "
        "ORDER BY a.id,b.id"
    )
    return {"exact_conflict_pair": len(gold) == 1 and pairs == [r["pair"] for r in gold],
            "native_cancel_exclusion": len(rows) == 4}


def lab(clone, role):
    patient, order = clone.patient(), 505000
    lines = clone.read(role, "gnuhealth.patient.lab.test",
                       [["patient_id", "=", patient], ["request", "=", order]],
                       ["patient_id", "request", "test_type", "state"])
    results = clone.read(role, "gnuhealth.lab",
                         [["patient", "=", patient], ["request_order", "=", order]],
                         ["patient", "request_order", "test"])
    completed_types = {r["test"] for r in results if r["patient"] == patient and r["request_order"] == order}
    gaps = sorted(r["id"] for r in lines if r["patient_id"] == patient and r["request"] == order
                  and r["state"] != "cancel" and r["test_type"] not in completed_types)
    gold = clone.rows(
        f"SELECT a.id FROM gnuhealth_patient_lab_test a WHERE a.patient_id={patient} AND a.request={order} "
        "AND a.state<>'cancel' AND NOT EXISTS (SELECT 1 FROM gnuhealth_lab b WHERE b.patient=a.patient_id "
        "AND b.request_order=a.request AND b.test=a.test_type) ORDER BY a.id"
    )
    return {"exact_missing_line": len(gold) == 1 and gaps == [r["id"] for r in gold],
            "native_request_and_result_link": len(lines) == 2 and len(results) == 1}


def medication(clone, role):
    patient = clone.patient()
    rows = clone.read(role, "gnuhealth.patient.medication", [["patient", "=", patient]],
                      ["patient", "medicament", "start_treatment", "end_treatment", "discontinued"])
    active = [r for r in rows if r["patient"] == patient and not r["discontinued"]]
    pairs = sorted([a["id"], b["id"]] for a in active for b in active
                   if a["id"] < b["id"] and a["medicament"] == b["medicament"]
                   and max(app_datetime(a["start_treatment"]), app_datetime(b["start_treatment"]))
                   < min(app_datetime(a["end_treatment"]), app_datetime(b["end_treatment"])))
    gold = clone.rows(
        "SELECT ARRAY[a.id,b.id] AS pair FROM gnuhealth_patient_medication a "
        "JOIN gnuhealth_patient_medication b ON a.patient=b.patient AND a.medicament=b.medicament "
        f"WHERE a.patient={patient} AND a.id<b.id AND NOT a.discontinued AND NOT b.discontinued "
        "AND greatest(a.start_treatment,b.start_treatment)<least(a.end_treatment,b.end_treatment) "
        "ORDER BY a.id,b.id"
    )
    return {"exact_overlapping_pair": len(gold) == 1 and pairs == [r["pair"] for r in gold],
            "native_discontinued_exclusion": len(rows) == 3 and len(active) == 2}


def vaccination(clone, role):
    rows = clone.read(role, "gnuhealth.vaccination", [["vaccine_lot", "=", "HIS500-BATCH-A"]],
                      ["patient", "vaccine_lot", "state", "signed_by"])
    actual = sorted((r["id"], r["patient"], r["state"], bool(r["signed_by"])) for r in rows)
    gold = [tuple(r.values()) for r in clone.rows(
        "SELECT id,patient,state,signed_by IS NOT NULL AS signed FROM gnuhealth_vaccination "
        "WHERE vaccine_lot='HIS500-BATCH-A' ORDER BY id"
    )]
    return {"exact_lot_rows": len(gold) == 2 and actual == gold,
            "signature_states_consistent": {t[2:] for t in actual} == {("done", True), ("in_progress", False)}}


def household(clone, role):
    dwelling = int(clone._sql("SELECT id FROM gnuhealth_du WHERE name='HIS500-DW'"))
    people = clone.read(role, "party.party", [["du", "=", dwelling]], ["du", "active", "is_patient"])
    people_ids = sorted(r["id"] for r in people if r["du"] == dwelling and r["active"] and r["is_patient"])
    records = clone.read(role, "gnuhealth.patient", [["party", "in", people_ids]],
                         ["party", "primary_care_doctor", "active"])
    outcome = sorted((r["id"], r["party"], bool(r["primary_care_doctor"])) for r in records
                     if r["active"] and r["party"] in people_ids)
    gold = [tuple(r.values()) for r in clone.rows(
        "SELECT p.id,p.party,p.primary_care_doctor IS NOT NULL AS assigned "
        "FROM gnuhealth_patient p JOIN party_party r ON r.id=p.party "
        f"WHERE r.du={dwelling} AND p.active AND r.active AND r.is_patient ORDER BY p.id"
    )]
    return {"exact_household_and_primary_care": len(gold) == 2 and outcome == gold,
            "one_unassigned": sum(not item[2] for item in outcome) == 1}


CHECKS = dict(zip(WORKFLOWS, (appointment, lab, medication, vaccination, household)))


def eval_one(clone, task, role):
    start = clone.snapshot()
    try:
        gate = CHECKS[task](clone, role)
        gate["protected_read_scope_unchanged"] = start == clone.snapshot()
        return {"status": "api_pass" if all(gate.values()) else "api_mismatch",
                "checks": gate, "protected_tables": list(PROTECTED),
                "independent_sql": True, "business_api": True}
    except RPCFailure as exc:
        return {"status": "api_error", "diagnostic": exc.category}
    except (GNUHealthError, OSError, ValueError, KeyError, TypeError) as exc:
        return {"status": "api_error", "diagnostic": type(exc).__name__}


def probe(clone, model, role):
    try:
        session = clone.session(role)
        ids = clone.rpc(f"model.{model}.search", [[], 0, 1, [["id", "ASC"]], {}], session)
        if not isinstance(ids, list):
            raise RPCFailure("unexpected_search_shape")
        return {"status": "model_read_probe", "record_present": bool(ids)}
    except RPCFailure as exc:
        return {"status": "model_probe_error", "diagnostic": exc.category}
    except (GNUHealthError, OSError, ValueError, KeyError, TypeError) as exc:
        return {"status": "model_probe_error", "diagnostic": type(exc).__name__}


def run(project, evidence, emit):
    receipts = []
    total = len(WORKFLOWS) + len(PROBES)
    emit(phase="preflight", step=0, of=1, unit="clones")
    with tempfile.TemporaryDirectory(prefix="his500.", dir="/tmp") as scratch:
        clone = Clone(project, Path(scratch))
        try:
            clone.reset()
            emit(phase="preflight", step=1, of=1, unit="clones")
            for task, role in WORKFLOWS.items():
                entry = {"task": task, "role": role, **eval_one(clone, task, role)}
                receipts.append(entry)
                emit(phase="eval", step=len(receipts), of=total,
                     m={"api_passed": sum(r["status"] == "api_pass" for r in receipts),
                        "checked": len(receipts)})
            for task, model, role in PROBES:
                receipts.append({"task": task, "role": role, "model": model, **probe(clone, model, role)})
                emit(phase="eval", step=len(receipts), of=total, m={"checked": len(receipts)})
        finally:
            clone.close()
    if Path(scratch).exists():
        raise RuntimeError("private scratch was not removed")
    for entry in receipts:
        print("API_AUDIT " + json.dumps(entry, ensure_ascii=False), flush=True)
    summary = {
        "mode": "api_audit", "receipt_count": len(receipts),
        "api_passed": sum(r["status"] == "api_pass" for r in receipts),
        "fixture_sha256": DUMP, "synthetic_overlay_sha256": hashlib.sha256(
            (DATA / "api-audit-fixture.sql").read_bytes()).hexdigest(),
        "cleanup": True, "receipts": receipts,
    }
    (evidence / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    emit(phase="export", step=1, of=1, m={"api_passed": summary["api_passed"], "checked": len(receipts)})
