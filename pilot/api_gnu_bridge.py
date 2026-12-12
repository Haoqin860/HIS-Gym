"""Cross-product feasibility for three original OpenHospital read tasks.

A private synthetic cohort limits all three observations. The native accounts
perform no writes and no clinical recommendations or administrations are made.
"""

from datetime import datetime, timedelta
from functools import partial

from .api_audit import DATA, ROLES
from .api_gnu_scenarios import one_site, run_grid
from .api_gnu_sites import PINS, TABLES, SiteClone, check_pins, stamp

MODE = "api_gnu_bridge"
VERSION = "gnu-bridge-v1"
RESULT = "UT-FE43FF30FF65"
LEDGER = "UT-3D2646F1D192"
PLAN = "UT-DEF5D2CEE416"
ACTORS = {RESULT: "lab", LEDGER: "lab", PLAN: "doctor"}
SITES = tuple(PINS)
LOCAL = timedelta(hours=8)


def interval(n):
    return 6 if n % 2 else 8


def fixture(n):
    if type(n) is not int or n not in range(1, 7):
        raise ValueError("site_index")
    return (
        (DATA / "gnu-bridge-inputs.sql")
        .read_text()
        .replace("@P@", f"HBR{n}")
        .replace("@DAY@", str(12 + n))
        .replace("@V@", str(10 + n))
        .replace("@FREQ@", str(interval(n)))
    )


class Bridge(SiteClone):
    logins = (ROLES["lab"], ROLES["doctor"])
    protected_tables = (*TABLES, "gnuhealth_lab_test_type")

    def __init__(self, project, work, site):
        super().__init__(project, work, site)
        self.prefix = f"HBR{self.n}-"
        self.unavailable = {}
        self.patients = ()

    def prepare_fixture(self):
        self.stage = "prerequisites"
        flags = self._sql(f"""SELECT
         NOT EXISTS(SELECT 1 FROM party_party WHERE code LIKE '{self.prefix}%'),
         NOT EXISTS(SELECT 1 FROM gnuhealth_lab WHERE name LIKE '{self.prefix}%'),
         EXISTS(SELECT 1 FROM res_user WHERE active AND login='{ROLES["lab"]}'),
         EXISTS(SELECT 1 FROM res_user WHERE active AND login='{ROLES["doctor"]}'),
         (SELECT count(*) FROM gnuhealth_lab_test_type WHERE active)>=2,
         EXISTS(SELECT 1 FROM gnuhealth_healthprofessional),
         EXISTS(SELECT 1 FROM gnuhealth_medicament WHERE active AND NOT is_vaccine)""").split(
            "|"
        )
        if len(flags) != 7 or set(flags) - {"t", "f"} or flags[:2] != ["t", "t"]:
            raise RuntimeError("fixture_preconditions")
        if flags[2:4] != ["t", "t"]:
            raise RuntimeError("missing_service_role")
        if flags[4:6] != ["t", "t"]:
            self.unavailable.update(
                {
                    RESULT: "lab_directory_unavailable",
                    LEDGER: "lab_directory_unavailable",
                }
            )
        if flags[6] != "t":
            self.unavailable[PLAN] = "active_non_vaccine_absent"
        self.stage = "seed"
        self._sql(fixture(self.n))
        self.stage = "cohort_binding"
        people = self.rows(f"""SELECT a.code,p.id FROM gnuhealth_patient p
             JOIN party_party a ON p.party=a.id
             WHERE p.active AND a.active AND a.is_patient AND a.name='Synthetic Pair HBR{self.n}'
               AND a.code IN ('{self.prefix}P1','{self.prefix}P2') ORDER BY a.code""")
        if [x["code"] for x in people] != [
            self.prefix + "P1",
            self.prefix + "P2",
        ] or len({x["id"] for x in people}) != 2:
            raise RuntimeError("cohort_not_unique")
        self.patients = tuple(x["id"] for x in people)
        self.stage = "api_startup"

    @property
    def start(self):
        return datetime(2030, 4, 12 + self.n) - LOCAL


def lab_rows(c, role, extra):
    return c.read(
        role,
        "gnuhealth.lab",
        [["patient", "in", list(c.patients)]],
        ["patient", "test", "name", "source_type", "state", "date_analysis", *extra],
    )


def single_result(c, role):
    records = lab_rows(c, role, ["specimen_type", "results"])
    pid, other = c.patients
    name = c.prefix + "L1"
    hits = [r for r in records if r["name"] == name and r["patient"] == pid]
    sql = c.rows(f"""SELECT l.id,l.patient,l.test,l.specimen_type,l.results,
                       to_char(l.date_analysis,'YYYYMMDD HH24:MI:SS') AS analysed
                   FROM gnuhealth_lab l JOIN gnuhealth_lab_test_type d ON l.test=d.id
                   WHERE d.active AND l.name='{name}' AND l.patient={pid}
                    AND l.state='done' AND l.source_type='patient'""")
    unique = len(sql) == len(hits) == 1
    target = hits[0] if unique else None
    return {
        "exact_result_patient_and_directory_item": unique
        and target["source_type"] == "patient"
        and target["state"] == "done"
        and all(target[k] == sql[0][k] for k in ("id", "patient", "test")),
        "analysis_time_and_specimen": unique
        and stamp(target["date_analysis"]) == stamp(sql[0]["analysed"]) == c.start
        and target["specimen_type"] == sql[0]["specimen_type"] == "plasma",
        "literal_precision_and_unit": unique
        and target["results"] == sql[0]["results"] == f"{10 + c.n}.20 AU/mL",
        "other_item_unit_and_same_name_excluded": unique
        and len(records) == 5
        and any(
            r["patient"] == pid
            and r["test"] != target["test"]
            and r["results"] == f"{10 + c.n}.20 AU/L"
            for r in records
        )
        and any(
            r["patient"] == other
            and r["test"] == target["test"]
            and r["results"] != target["results"]
            for r in records
        ),
    }


def ledger(c, role):
    records = lab_rows(c, role, ["date_requested"])
    # The read uses a half-open UTC interval. The independent SQL selects a
    # local calendar day and computes both totals over the matched rows.
    end = c.start + timedelta(days=1)
    selected = [r for r in records if c.start <= stamp(r["date_analysis"]) < end]
    sql = c.rows(f"""WITH matched AS (
        SELECT id,patient,test,name,to_char(date_analysis,'YYYYMMDD HH24:MI:SS') AS analysed
        FROM gnuhealth_lab WHERE patient IN ({c.patients[0]},{c.patients[1]})
            AND (date_analysis + INTERVAL '8 hours')::date = DATE '2030-04-{12 + c.n}'
            AND source_type='patient' AND state='done')
        SELECT *, (SELECT count(*) FROM matched) AS entries,
          (SELECT count(DISTINCT patient) FROM matched) AS people FROM matched ORDER BY id""")
    observed = sorted(
        (r["id"], r["patient"], r["test"], r["name"], stamp(r["date_analysis"]))
        for r in selected
    )
    expected = [
        (r["id"], r["patient"], r["test"], r["name"], stamp(r["analysed"])) for r in sql
    ]
    requested = {
        r["id"] for r in records if c.start <= stamp(r["date_requested"]) < end
    }
    return {
        "analysis_day_not_request_day": len(records)
        == len({r["id"] for r in records})
        == 5
        and all(r["source_type"] == "patient" and r["state"] == "done" for r in records)
        and {stamp(r["date_analysis"]) for r in records}
        == {c.start + timedelta(minutes=m) for m in (-1, 0, 60, 90, 1440)}
        and requested != {r["id"] for r in selected},
        "exact_ledger_rows": len(expected) == 3 and observed == expected,
        "entry_count_and_no_duplicate_ids": bool(sql)
        and len({r["id"] for r in selected}) == len(selected) == sql[0]["entries"] == 3,
        "distinct_patient_ids_not_names": bool(sql)
        and len({r["patient"] for r in selected}) == sql[0]["people"] == 2
        and sum(r["patient"] == c.patients[0] for r in selected) == 2,
    }


def plan(c, role):
    records = c.read(
        role,
        "gnuhealth.patient.medication",
        [["patient", "in", list(c.patients)]],
        [
            "patient",
            "medicament",
            "prescription",
            "start_treatment",
            "end_treatment",
            "frequency",
            "frequency_unit",
            "frequency_prn",
            "is_active",
            "discontinued",
            "course_completed",
        ],
    )
    pid, other = c.patients
    active = [
        r
        for r in records
        if r["patient"] == pid
        and r["prescription"] is None
        and r["is_active"] is True
        and r["discontinued"] is False
        and r["course_completed"] is False
    ]
    sql = c.rows(f"""SELECT m.id,m.patient,m.medicament,m.frequency,m.frequency_unit,
             to_char(m.start_treatment,'YYYYMMDD HH24:MI:SS') AS begins,
             to_char(m.end_treatment,'YYYYMMDD HH24:MI:SS') AS ends
             FROM gnuhealth_patient_medication m JOIN gnuhealth_medicament d ON m.medicament=d.id
             WHERE m.patient={pid} AND m.prescription IS NULL AND m.is_active
               AND NOT m.discontinued AND NOT m.course_completed AND NOT m.frequency_prn
               AND d.active AND NOT d.is_vaccine""")
    unique = len(active) == len(sql) == 1
    t = active[0] if unique else None
    return {
        "active_standalone_plan_for_patient": unique
        and t["id"] == sql[0]["id"]
        and t["patient"] == sql[0]["patient"],
        "native_medicine_id": unique and t["medicament"] == sql[0]["medicament"],
        "both_dates_and_expired_decoy": unique
        and stamp(t["start_treatment"])
        == stamp(sql[0]["begins"])
        == c.start + timedelta(hours=9)
        and stamp(t["end_treatment"])
        == stamp(sql[0]["ends"])
        == c.start + timedelta(days=7, hours=9)
        and len(records) == 3
        and any(
            r["patient"] == pid
            and r["course_completed"] is True
            and r["medicament"] == t["medicament"]
            and stamp(r["end_treatment"]) < c.start
            for r in records
        ),
        "frequency_with_unit_not_administration": unique
        and t["frequency"] == sql[0]["frequency"] == interval(c.n)
        and t["frequency_unit"] == sql[0]["frequency_unit"] == "hours"
        and t["frequency_prn"] is False
        and any(
            r["patient"] == other
            and r["is_active"] is True
            and r["medicament"] == t["medicament"]
            and r["frequency"] != t["frequency"]
            for r in records
        ),
    }


WORK = {RESULT: single_result, LEDGER: ledger, PLAN: plan}


def run(project, evidence, tracking):
    check_pins()
    if (
        len(SITES) != 6
        or tuple(WORK) != tuple(ACTORS)
        or len(Bridge.protected_tables) != 13
    ):
        raise ValueError("invalid_grid")
    return run_grid(
        project,
        evidence,
        tracking,
        sites=SITES,
        tasks=WORK,
        version=VERSION,
        mode=MODE,
        execute=partial(
            one_site, factory=Bridge, work=WORK, roles=ACTORS, setup=fixture, mode=MODE
        ),
        protected_tables=Bridge.protected_tables,
    )
