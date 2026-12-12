"""Per-site, read-only native feasibility checks. No GUI or minimum-role claims."""

import json
import re
import tempfile
import xmlrpc.client
from collections import Counter
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from .api_audit import DATA, PROTECTED, ROLES, Clone, RPCFailure, app_datetime
from .gnuhealth import DUMP, GNUHealthError

VERSION = "gnu-read-v1"
MODE = "api_gnu_sites"
PINS = json.loads((DATA / "gnu-site-dumps.json").read_text())
PROFILES = ("com", "mch", "reh", "sec", "tcm", "ter")
TABLES = (*PROTECTED, "gnuhealth_patient_evaluation", "gnuhealth_specialty")
EVALUATION = "gnuhealth.patient.evaluation"
# Timestamps stored in UTC. Scope is two local calendar days at UTC+08.
START, END = datetime(2026, 11, 9, 16), datetime(2026, 11, 11, 16)
ROLE = "doctor"
UNIT_HELP = {
    "systolic": "mmHg",
    "diastolic": "mmHg",
    "bpm": "beats per minute",
    "respiratory_rate": "breaths per minute",
    "temperature": "celcius",  # Literal spelling in the installed field help.
    "osat": "percentage",
}


def check_pins():
    if (
        list(PINS) != ["dx24/gnuhealth/" + x for x in PROFILES]
        or len(set(PINS.values())) != 6
        or not all(re.fullmatch("[a-f0-9]{64}", v) for v in PINS.values())
        or PINS["dx24/gnuhealth/com"] != DUMP
    ):
        raise RuntimeError("site_grid_invalid")


def fixture(n):
    if type(n) is not int or not 1 <= n <= 6:
        raise ValueError("site_index")
    return (
        (DATA / "gnu-site-inputs.sql")
        .read_text()
        .replace("@P@", f"HB{n}")
        .replace("@N@", str(n))
        .replace("@SEX@", "f" if n % 2 else "m")
        .replace("@GROUP@", "Y" if n % 2 else "X")
    )


class SiteClone(Clone):
    protected_tables = TABLES
    logins = (ROLES[ROLE],)

    def __init__(self, project, work, site):
        super().__init__(project, work)
        self.expected_digest = PINS[site]
        self.n = list(PINS).index(site) + 1
        self.prefix = f"HB{self.n}-"
        self.dump = self.dump.with_name(PROFILES[self.n - 1] + ".dump")
        self.stage = "restore"

    def prepare_fixture(self):
        self.stage = "seed_records"
        self._sql(fixture(self.n))
        self.stage = "check_seed_and_actor"
        p = self.prefix
        counts = self._sql(f"""SELECT
          (SELECT count(*) FROM gnuhealth_patient a JOIN party_party b ON a.party=b.id
           WHERE b.code LIKE '{p}%'),
          (SELECT count(*) FROM gnuhealth_patient_evaluation WHERE code LIKE '{p}%' AND discharge_reason='home'),
          (SELECT count(*) FROM gnuhealth_specialty WHERE code LIKE '{p}%'),
          (SELECT count(*) FROM res_user WHERE active AND login='{self.logins[0]}')""")
        if counts != "5|7|3|1":
            raise RuntimeError("fixture_or_actor_count")
        self.stage = "api_startup"

    def rpc(self, method, args, session=None):
        if method != "common.db.login" and not (
            method.startswith("model.")
            and method.rsplit(".", 1)[-1] in ("search", "read", "fields_get")
        ):
            raise RuntimeError("unexpected_operation")
        return super().rpc(method, args, session)

    def query(self, model, domain, fields):
        self.stage = "read_" + model
        return self.read(ROLE, model, domain, fields)

    def observe(self, statement):
        self.stage = "sql_readback"
        return self.rows(statement)

    def protected(self):
        self.stage = "protected_readback"
        # A single statement per boundary keeps all table snapshots consistent.
        parts = [
            f"(SELECT md5(coalesce(string_agg(to_jsonb(t)::text, '|' ORDER BY id),'')) FROM {table} t)"
            for table in self.protected_tables
        ]
        sig = self._sql("SELECT " + ",".join(parts)).split("|")
        if len(sig) != len(self.protected_tables) or not all(re.fullmatch("[a-f0-9]{32}", x) for x in sig):
            raise RuntimeError("missing_table")
        return sig


def stamp(x):
    return datetime.strptime(app_datetime(x), "%Y%m%d %H:%M:%S")


def visits(c, fields, labels):
    return c.query(EVALUATION, [["code", "in", [c.prefix + x for x in labels]]], fields)


def binding(c):
    p = c.prefix
    records = visits(c, ["code", "patient", "state"], ["Original", "Other"])
    patients = c.query(
        "gnuhealth.patient",
        [["id", "in", [r["patient"] for r in records]]],
        ["party", "active"],
    )
    people = c.query(
        "party.party",
        [["id", "in", [r["party"] for r in patients]]],
        ["name", "code", "is_patient"],
    )
    by_patient = {r["id"]: r for r in patients if r["active"]}
    by_party = {r["id"]: r for r in people if r["is_patient"]}
    seen = []
    for visit in records:
        patient = by_patient[visit["patient"]]
        party = by_party[patient["party"]]
        seen.append(
            {
                "visit": visit["id"],
                "code": visit["code"],
                "patient": patient["id"],
                "party": party["id"],
                "identity": party["code"],
                "name": party["name"],
            }
        )
    gold = c.observe(f"""SELECT v.id AS visit, v.code,v.patient,a.party,b.code AS identity,b.name
        FROM gnuhealth_patient_evaluation v JOIN gnuhealth_patient a ON a.id=v.patient
        JOIN party_party b ON b.id=a.party WHERE a.active AND b.is_patient AND v.state='done'
        AND v.code IN ('{p}Original','{p}Other') ORDER BY v.id""")
    return {
        "complete_encounter_patient_master_chain": len(records) == len(patients) == len(people) == 2
        and sorted(seen, key=lambda x: x["visit"]) == gold
        and all(x["state"] == "done" for x in records),
        "distinct_ids_same_name": len({x["name"] for x in seen}) == 1
        and all(len({x[k] for x in seen}) == 2 for k in ["visit", "patient", "party"]),
        "correct_original_excludes_decoy": {x["code"]: x["identity"] for x in seen}
        == {p + "Original": p + "A", p + "Other": p + "B"},
    }


def registrations(c):
    p = c.prefix
    people = c.query("party.party", [["code", "like", p + "%"]], ["code", "gender", "is_patient"])
    keys = {x["id"]: x for x in people if x["is_patient"]}
    records = c.query(
        "gnuhealth.patient",
        [["party", "in", list(keys)]],
        ["party", "create_date", "write_date", "active"],
    )
    current = [x for x in records if x["active"] and START <= stamp(x["create_date"]) < END]
    seen = sorted((x["id"], keys[x["party"]]["code"], keys[x["party"]]["gender"]) for x in current)
    old = [x for x in records if keys[x["party"]]["code"] == p + "Old"]
    gold = c.observe(f"""SELECT a.id,b.code,b.gender FROM gnuhealth_patient a
         JOIN party_party b ON b.id=a.party WHERE b.code LIKE '{p}%' AND a.active AND b.is_patient
         AND (a.create_date+interval '8 hours')::date BETWEEN '2026-11-10' AND '2026-11-11'
         ORDER BY a.id""")
    return {
        "exact_patient_creation_interval": seen == [(r["id"], r["code"], r["gender"]) for r in gold]
        and {r[1] for r in seen} == {p + "A", p + "B", p + "C"},
        "group_counts_and_total": Counter(r[2] for r in seen)
        == Counter(["f", "m", "f" if c.n % 2 else "m"])
        and len({r[0] for r in seen}) == 3,
        "old_update_and_cutoff_excluded": len(people) == len(records) == 5
        and len(old) == 1
        and START <= stamp(old[0]["write_date"]) < END
        and stamp(old[0]["create_date"]) < START
        and any(
            keys[x["party"]]["code"] == p + "Late" and stamp(x["create_date"]) == END for x in records
        ),
    }


def encounters(c):
    p = c.prefix
    records = c.query(
        EVALUATION,
        [["code", "like", p + "%"]],
        [
            "code",
            "patient",
            "evaluation_start",
            "specialty",
            "evaluation_type",
            "state",
        ],
    )
    groups = c.query("gnuhealth.specialty", [["code", "like", p + "%"]], ["code"])
    labels = {x["id"]: x["code"] for x in groups}
    seen = sorted(
        (v["id"], v["code"], v["patient"], labels[v["specialty"]])
        for v in records
        if v["state"] == "done"
        and v["evaluation_type"] == "outpatient"
        and START <= stamp(v["evaluation_start"]) < END
    )
    gold = c.observe(f"""SELECT v.id,v.code,v.patient,s.code AS specialty
       FROM gnuhealth_patient_evaluation v JOIN gnuhealth_specialty s ON s.id=v.specialty
       WHERE v.code LIKE '{p}%' AND v.state='done' AND v.evaluation_type='outpatient'
       AND (v.evaluation_start+interval '8 hours')::date BETWEEN '2026-11-10' AND '2026-11-11'
       ORDER BY v.id""")
    return {
        "completed_eval_dates_not_patient_dates": seen
        == [(r["id"], r["code"], r["patient"], r["specialty"]) for r in gold]
        and {x[1] for x in seen} == {p + k for k in ("Original", "Other", "Again", "Return")},
        "two_specialties_and_total": Counter(x[3] for x in seen)
        == Counter([p + "X", p + "X", p + "Y", p + ("Y" if c.n % 2 else "X")]),
        "repeat_encounters_distinct": len({x[0] for x in seen}) == 4
        and sorted(Counter(x[2] for x in seen).values()) == [1, 1, 2],
        "unfinished_and_both_edges": len(records) == 7
        and len(labels) == 3
        and any(x["state"] == "in_progress" for x in records)
        and any(stamp(x["evaluation_start"]) == END for x in records)
        and any(stamp(x["evaluation_start"]) < START for x in records),
    }


def observations(c):
    p = c.prefix
    fields = list(UNIT_HELP)
    records = visits(
        c,
        ["code", "patient", "evaluation_start", *fields],
        ["Original", "Other", "Again"],
    )
    c.stage = "unit_metadata"
    metadata = c.rpc("model." + EVALUATION + ".fields_get", [fields, {}], c.session(ROLE))
    gold = c.observe(f"""SELECT v.id,v.code,v.patient,b.code AS identity,
        to_char(v.evaluation_start,'YYYYMMDD HH24:MI:SS') AS stamp,{",".join("v." + f for f in fields)}
        FROM gnuhealth_patient_evaluation v JOIN gnuhealth_patient a ON a.id=v.patient
        JOIN party_party b ON b.id=a.party WHERE v.code IN ('{p}Original','{p}Other','{p}Again')
        ORDER BY v.id""")
    keyed = {v["code"]: v for v in records}
    target = keyed[p + "Original"]
    cols = ["id", "code", "patient", *fields]
    return {
        "exact_group_and_sql_values": len(gold) == len(records) == len(keyed) == 3
        and all(
            all(keyed[g["code"]][k] == g[k] for k in cols)
            and stamp(keyed[g["code"]]["evaluation_start"]).strftime("%Y%m%d %H:%M:%S") == g["stamp"]
            and g["identity"] == p + ("B" if g["code"] == p + "Other" else "A")
            for g in gold
        ),
        "all_six_native_units": all(
            help_text in metadata[k]["help"] for k, help_text in UNIT_HELP.items()
        ),
        "null_distinct_from_recorded_zero": {k for k in fields if target[k] is None} == {"osat"}
        and type(target["respiratory_rate"]) is int
        and target["respiratory_rate"] == 0,
        "no_fill_from_other_time_or_patient": keyed[p + "Again"]["patient"]
        == target["patient"]
        != keyed[p + "Other"]["patient"]
        and keyed[p + "Again"]["evaluation_start"] != target["evaluation_start"]
        and keyed[p + "Again"]["osat"] == keyed[p + "Other"]["osat"] == 97,
    }


WORK = {
    "UT-3972D48426CE": binding,
    "UT-702CA3EB4BD6": registrations,
    "UT-DF2CC9475BE3": encounters,
    "UT-388BA2202412": observations,
}


def attempt(c, site, task, check, baseline):
    if c.protected() != baseline:
        raise RuntimeError("untrusted_start")
    record = {
        "task": task,
        "site": site,
        "role": ROLE,
        "role_scope": "service",
        "native_actor_verified": True,
    }
    try:
        checks = check(c)
        if not checks or any(type(v) is not bool for v in checks.values()):
            raise RuntimeError("invalid_check_shape")
        record.update(
            status="api_pass" if all(checks.values()) else "api_mismatch",
            business_api=True,
            independent_sql=True,
            checks=checks,
        )
    except (
        RPCFailure,
        GNUHealthError,
        ValueError,
        TypeError,
        IndexError,
        KeyError,
        xmlrpc.client.Error,
        OSError,
    ) as exc:
        record.update(
            status="api_error",
            stage=c.stage,
            diagnostic=exc.category if isinstance(exc, RPCFailure) else type(exc).__name__,
        )
    intact = c.protected() == baseline
    record.setdefault("checks", {})["protected_scope_unchanged"] = intact
    if not intact:
        record["status"] = "api_mismatch"
    print("API_AUDIT", json.dumps(record), flush=True)
    if not intact:
        raise RuntimeError("changed_protection")
    return record


def write(path, data):
    content = (json.dumps(data, indent=2) + "\n").encode()
    with path.open("xb") as f:
        f.write(content)
    return sha256(content).hexdigest()


def one_site(project, evidence, site):
    with tempfile.TemporaryDirectory(prefix="hbg.", dir="/tmp") as scratch:
        c = SiteClone(project, Path(scratch), site)
        try:
            c.reset()
            c.stage = "actor"
            if not c.session(ROLE):
                raise RuntimeError("invalid_native_role")
            baseline = c.protected()
            rows = [attempt(c, site, k, fn, baseline) for k, fn in WORK.items()]
        except Exception as exc:  # noqa: BLE001 - avoid leaking native error payloads
            print(
                "SITE_FAILURE",
                json.dumps({"site": site, "stage": c.stage, "error_type": type(exc).__name__}),
                flush=True,
            )
            raise RuntimeError("site_verification_stopped") from None
        finally:
            c.close()
    if Path(scratch).exists():
        raise RuntimeError("scratch_not_removed")
    passed = sum(r["status"] == "api_pass" for r in rows)
    folder = evidence / site.rsplit("/", 1)[1]
    folder.mkdir(mode=0o700)
    digest = write(
        folder / "summary.json",
        {
            "mode": MODE,
            "site": site,
            "fixture_sha256": c.expected_digest,
            "setup_sha256": sha256(fixture(c.n).encode()).hexdigest(),
            "cleanup": True,
            "receipt_count": len(rows),
            "api_passed": passed,
            "receipts": rows,
        },
    )
    print(
        "SITE_AUDIT",
        json.dumps(
            {
                "site": site,
                "verified_cold": True,
                "cleanup": True,
                "passed": passed,
                "summary_sha256": digest,
            }
        ),
        flush=True,
    )
    return rows


def run(project, evidence, tracking):
    check_pins()
    expected = len(WORK) * len(PINS)
    tracking(phase="preflight", step=1, of=1, unit="grid", m={"planned_cells": expected})
    print(
        "SITE_CONFIG",
        json.dumps(
            {
                "version": VERSION,
                "tasks": list(WORK),
                "sites": len(PINS),
                "read_only": True,
                "least_privilege_validated": False,
                "gui": False,
                "synthetic_setup": True,
                "protected_tables_per_task": len(TABLES),
            }
        ),
        flush=True,
    )
    tracking(phase="eval", step=0, of=len(PINS), unit="sites")
    rows = []
    for n, site in enumerate(PINS, 1):
        rows.extend(one_site(project, evidence, site))
        counts = Counter(x["task"] for x in rows if x["status"] == "api_pass")
        metrics = {"checked": len(rows), "api_passed": sum(counts.values())}
        tracking(step=n, of=len(PINS), m=metrics)
    summary = dict(
        **metrics,
        all_six=sum(n == 6 for n in counts.values()),
        sites=len(PINS),
        per_task=dict(counts),
        mode=MODE,
        all_clean=True,
    )
    write(evidence / "summary.json", dict(**summary, receipts=rows))
    print("SITE_SUMMARY", json.dumps(summary), flush=True)
    tracking(
        phase="export",
        step=1,
        of=1,
        unit="summary",
        m=dict(**metrics, all_six=summary["all_six"]),
    )
    return 0 if len(rows) == sum(counts.values()) == expected else 1
