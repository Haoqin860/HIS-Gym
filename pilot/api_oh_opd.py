"""Six independent OPD setups. Reads only after the setup barrier.

Use separate native service accounts. The roster is driven by a date query.
Only a patient code returned with a visit can authorize a chart lookup.
The reporting account cannot request patient charts.
"""

import json
import re
import secrets
import tempfile
from collections import Counter
from pathlib import Path
from urllib import error, parse

from . import api_oh_census as base
from . import openhospital as oh
from .api_oh_census import require
from .api_oh_identity import PINS, SITES, binding
from .opd_review import (
    LINK,
    RULES,
    VOLUME,
    handoff,
    link_tests,
    report,
    report_tests,
    score_report,
)

MODE = "api_oh_opd"
VERSION = "oh-opd-v1"
START, END = "2026-11-10 00:00:00", "2026-11-12 00:00:00"
DEPTS = ("XQ1", "XQ2")
ROLES = {
    LINK: (
        "staff",
        "Benchmark Visit Link Reader",
        ("opds.read", "patients.access", "patients.read"),
    ),
    VOLUME: ("statistics", "Benchmark OPD Statistics Reader", ("opds.read",)),
}
WINDOW = "/opds/search?" + parse.urlencode(
    {
        "dateFrom": "2026-11-08T00:00:00",
        "dateTo": "2026-11-14T00:00:00",
        "paged": "false",
    }
)
# Position 1 is designated by visit ID. 2 is a different namesake at
# the same clock in the same department. 4 is the same person's second visit.
SCHEDULE = (
    (2, 1, "2026-11-09 23:59:59"),
    (0, 0, START),
    (1, 0, START),
    (2, 1, "2026-11-10 09:30:00"),
    (0, 0, "2026-11-11 10:00:00"),
    (3, 1, "2026-11-11 23:59:59"),
    (1, 0, END),
)


def cohort(site):
    require(site in SITES)

    def key(tag):
        return str(
            10000000
            + int(oh.digest(f"{VERSION}/{site}/{tag}".encode())[:10], 16) % 90000000
        )

    # Vary site totals and keys while preserving the same traps. Include extra
    # distinct people rather than artificial repeated visits in a single day.
    extra = (2, 4, 0, 5, 1, 3)[SITES.index(site)]
    schedule = SCHEDULE + tuple(
        (4 + i, i % 2, f"2026-11-11 13:{10 + i}:00") for i in range(extra)
    )
    people = [key("patient" + str(i)) for i in range(4 + extra)]
    charts = {
        p: "Test " + oh.digest((site + str(max(i, 1))).encode())[:13]
        for i, p in enumerate(people)
    }
    # Vary the larger department across sites. No sorting by patient or visit number.
    switch = int(site[-1]) % 2
    ledger = [
        (key("visit" + str(i)), people[person], DEPTS[dept ^ switch], when)
        for i, (person, dept, when) in enumerate(schedule)
    ]
    require(len(charts) == len(people) and len(set(charts.values())) == len(people) - 1)
    require(len({r[0] for r in ledger} | set(charts)) == len(ledger) + len(people))
    return ledger, charts


def setup_digest(site):
    return oh.digest(
        oh.projection_bytes(
            [
                VERSION,
                site,
                cohort(site),
                START,
                END,
                WINDOW,
                base.PATIENT_FLAGS,
                base.PROFILE_VALUE,
                "active_opd_by_visit_clock",
                ROLES,
                RULES,
            ]
        )
    )


def project(row):
    require(
        type(row) is dict
        and type(row.get("code")) is int
        and type(row.get("patientCode")) is int
    )
    dept = row["ward"]["code"]
    require(dept in DEPTS)
    key, patient = str(row["code"]), str(row["patientCode"])
    require(all(re.fullmatch("[0-9]{8}", k) for k in (key, patient)))
    return (key, patient, dept, base.native_time(row["date"]))


def intact(before, after, actor, index):
    require(
        len(before) == 64 and "oh_session_audit" in before and set(before) == set(after)
    )
    require(all(before[t] == after[t] for t in before if t != "oh_session_audit"))
    old = Counter(before["oh_session_audit"])
    current = Counter(after["oh_session_audit"])
    delta = list((current - old).elements())
    require(
        not (old - current)
        and len(delta) == 1
        and delta[0][index] == actor.encode().hex().upper()
    )


class Reader(base.Reader):
    def __init__(self, root, work, site):
        super().__init__(root, work)
        self.hospital = site
        source = binding(site)
        self.fixture_sha = source.fixture_sha
        self.source_fingerprint = source.source_fingerprint
        self.restore_prefix = source.restore_prefix
        self.resource_digest = PINS[site]
        self.visits, self.charts = cohort(site)
        self.use(LINK)

    def use(self, task):
        self.task = task
        self.details = set()
        self.role, self.permissions = ROLES[task][1:]
        self.actor = self.group = ("lk_" if task == LINK else "st_") + self.hospital[
            -3:
        ].lower()

    def check_source(self, source):
        require(len(source) == 64 and not source["oh_opd"])

    def provision(self):
        super().provision()
        self.stage = "statistics_account"
        self.stats_password = "Aa7!" + secrets.token_hex(14)
        self.use(VOLUME)
        self._sql(
            f"INSERT INTO oh_usergroup (UG_ID_A,UG_DESC) VALUES ('{self.group}','{self.role}');"
            "INSERT INTO oh_user (US_ID_A,US_UG_ID_A,US_PASSWD,US_DESC) "
            f"VALUES ('{self.actor}','{self.group}','{oh.bcrypt_password(self.stats_password)}','{self.role}');"
            "INSERT INTO oh_grouppermission (GP_UG_ID_A,GP_P_ID_A,GP_ACTIVE) "
            f"SELECT '{self.group}',P_ID_A,'1' FROM oh_permissions WHERE P_NAME IN ({oh.sql_strings(self.permissions)});"
        )
        self.verify_grants()
        self.use(LINK)

    def statistics_login(self):
        self.stage = "statistics_login"
        self.use(VOLUME)
        self.token = self.http(
            "/auth/login", {"username": self.actor, "password": self.stats_password}
        )["token"]
        require(
            type(self.token) is str
            and self.token
            and self.http("/users/me")["userName"] == self.actor
        )
        require(
            self.observe(
                f"SELECT COUNT(*) FROM oh_session_audit WHERE SEA_US_ID_A='{self.actor}'"
            )
            == [["1"]]
        )
        self.verify_grants()

    def business_path(self, path):
        return path == WINDOW or (self.task == LINK and path in self.details)

    def seed(self):
        self.stage = "synthetic_departments"
        self._sql(
            "INSERT INTO oh_ward (WRD_ID_A,WRD_NAME,WRD_NBEDS,WRD_NQUA_NURS,WRD_NDOC,WRD_IS_OPD,WRD_IS_PHARMACY) VALUES "
            + ",".join(f"('{k}','Clinic {k}',0,2,2,1,0)" for k in DEPTS)
        )
        self.stage = "synthetic_charts"
        cols = ",".join(base.PATIENT_FLAGS)
        flags = oh.sql_strings([base.PROFILE_VALUE] * len(base.PATIENT_FLAGS))
        self._sql(
            f"INSERT INTO oh_patient (PAT_ID,PAT_FNAME,PAT_SNAME,PAT_NAME,PAT_SEX,PAT_CITY,PAT_AGE,{cols},PAT_ACTIVE,PAT_DELETED) VALUES "
            + ",".join(
                f"({k},'Test','{name.split()[1]}','{name}','F','Test',35,{flags},1,'N')"
                for k, name in self.charts.items()
            )
        )
        self.stage = "synthetic_history_author"
        self._sql(
            "INSERT INTO oh_user (US_ID_A,US_UG_ID_A,US_PASSWD,US_DESC,US_ACTIVE) "
            f"VALUES ('opd_seed','{self.group}','{oh.bcrypt_password(secrets.token_hex(24))}','Synthetic input',0)"
        )
        self.stage = "synthetic_opd"
        self._sql(
            "INSERT INTO oh_opd (OPD_ID,OPD_WRD_ID_A,OPD_DATE,OPD_PROG_YEAR,OPD_SEX,OPD_AGE,OPD_NOTE,"
            "OPD_PAT_ID,OPD_USR_ID_A,OPD_ACTIVE,OPD_CREATED_DATE) VALUES "
            + ",".join(
                f"({v},'{d}','{t}',{i},'F',35,'',{p},'opd_seed',1,'2026-11-13 10:00:00')"
                for i, (v, p, d, t) in enumerate(self.visits, 1)
            )
        )
        self.stage = "verify_history"
        self.ledger()

    def ledger(self):
        rows = self.observe(
            "SELECT o.OPD_ID,o.OPD_PAT_ID,w.WRD_ID_A,o.OPD_DATE,p.PAT_ID,p.PAT_NAME FROM oh_opd o "
            "JOIN oh_patient p ON p.PAT_ID=o.OPD_PAT_ID JOIN oh_ward w ON w.WRD_ID_A=o.OPD_WRD_ID_A "
            "WHERE o.OPD_ACTIVE=1 AND w.WRD_IS_OPD=1 AND w.WRD_ACTIVE=1 AND p.PAT_DELETED='N' AND p.PAT_ACTIVE=1 "
            f"AND o.OPD_CREATED_DATE>='{END}' ORDER BY o.OPD_ID"
        )
        require(rows == sorted([*r, r[1], self.charts[r[1]]] for r in self.visits))
        return rows

    def aggregate(self):
        counts = self.observe(
            "SELECT OPD_WRD_ID_A,COUNT(*),COUNT(DISTINCT OPD_PAT_ID) FROM oh_opd WHERE OPD_ACTIVE=1 "
            f"AND OPD_DATE>='{START}' AND OPD_DATE<'{END}' GROUP BY OPD_WRD_ID_A ORDER BY OPD_WRD_ID_A"
        )
        require([x[0] for x in counts] == list(DEPTS) and counts[0][1] != counts[1][1])
        require(sum(int(x[2]) for x in counts) == len(self.charts))
        (total,) = self.observe(
            "SELECT COUNT(*) FROM oh_opd WHERE OPD_ACTIVE=1 "
            f"AND OPD_DATE>='{START}' AND OPD_DATE<'{END}'"
        )
        return {
            "start": START,
            "end": END,
            "unit": "visits",
            "total": int(total[0]),
            "departments": [{"code": d, "count": int(n)} for d, n, _ in counts],
        }

    def read(self):
        self.stage = self.task + "_opd_search"
        page = self.http(WINDOW)
        self.stage = self.task + "_opd_fields"
        rows = page["data"]
        require(type(rows) is list and len(rows) == len(self.visits))
        ledger = sorted(project(r) for r in rows)
        require(len({x[0] for x in ledger}) == len(ledger))
        if self.task == LINK:
            return self.read_links(ledger, rows)
        candidate = report(START, END, ledger)
        self.stage = "opd_statistics_oracle"
        require(
            self.observe(
                "SELECT COUNT(*) FROM oh_opd WHERE OPD_ACTIVE=1 "
                f"AND OPD_CREATED_DATE>='{START}' AND OPD_CREATED_DATE<'{END}'"
            )
            == [["0"]]
        )
        ref = self.aggregate()
        checks = report_tests(candidate, ref, ledger)
        checks.update(
            repeated_patient_counted=candidate["total"] == len(self.charts) + 1
            and len({r[1] for r in ledger if START <= r[3] < END}) == len(self.charts),
            exact_window_and_departments=candidate == ref,
            creation_clock_rejected=score_report(report(START, END, []), ref) < 100,
            boundary_rows_present=Counter(r[3] for r in ledger)[START] == 2
            and sum(r[3] == END for r in ledger) == 1,
        )
        return ledger, checks

    def read_links(self, ledger, raw):
        self.stage = "lookup_charts_from_visits"
        by_id = {r["code"]: r["patientName"] for r in raw}
        target, twin, later = [self.visits[i][0] for i in (1, 2, 4)]
        samples = [r for r in ledger if r[0] in (target, twin, later)]
        require(len(samples) == 3)
        self.details = {"/patients/" + p for _, p, _, _ in samples}
        try:
            masters = {}
            for _, pid, _, _ in samples:
                if pid not in masters:
                    dto = self.http("/patients/" + pid)
                    require(
                        type(dto["code"]) is int
                        and str(dto["code"]) == pid
                        and type(dto["name"]) is str
                    )
                    masters[pid] = (str(dto["code"]), dto["name"])
        finally:
            self.details.clear()
        links = {v: handoff(v, p, masters[p][0]) for v, p, _, _ in samples}
        self.stage = "opd_link_oracle"
        # The task specifies a visit number. The SQL join supplies both ends
        # of the expected relation only after native retrieval is complete.
        sql = self.ledger()
        vid, patient, _, _, master, _ = next(r for r in sql if r[0] == target)
        checks = link_tests(
            links[target], handoff(vid, patient, master), links[twin], links[later]
        )
        checks.update(
            chart_and_visit_names_match_sql=all(
                masters[p] == (k, name) and by_id[int(v)] == name
                for v, p, _, _, k, name in sql
                if v in links
            ),
            same_name_same_clock_distinct_keys=links[target]["master"]
            != links[twin]["master"]
            and by_id[int(target)] == by_id[int(twin)]
            and self.visits[1][2:] == self.visits[2][2:],
            repeat_visit_distinct=links[target]["master"] == links[later]["master"]
            and target != later,
        )
        return ledger, checks

    def audit(self):
        self.restore()
        self.provision()
        self.seed()
        previous = self._snapshot()
        results = []
        for task in RULES:
            if task == LINK:
                self.launch()
            else:
                self.statistics_login()
            self.stage = "protected_baseline"
            baseline = self._snapshot()
            intact(
                previous,
                baseline,
                self.actor,
                self.fields["oh_session_audit"].index("SEA_US_ID_A"),
            )
            observed, checks = self.read()
            self.stage = "independent_ledger"
            sql = self.ledger()
            checks["all_visits_match_sql"] = observed == [tuple(r[:4]) for r in sql]
            self.stage = "protected_readback"
            self.verify_grants()
            require(self._snapshot() == baseline)
            checks["login_only_expected_audit_row"] = True
            checks["protected_scope_unchanged"] = True
            results.append(
                {
                    "task": task,
                    "site": "h30/" + self.hospital,
                    "role": ROLES[task][0],
                    "role_scope": "service",
                    "native_roles": [self.role],
                    "native_actor_verified": True,
                    "read_only_grants_verified": True,
                    "status": "api_pass"
                    if all(v is True for v in checks.values())
                    else "api_mismatch",
                    "business_api": True,
                    "independent_sql": True,
                    "checks": checks,
                    "review_rule_sha256": RULES[task],
                }
            )
            previous = baseline
        return results


def one_site(project, evidence, site):
    with tempfile.TemporaryDirectory(prefix="ohopd-", dir="/tmp") as tmp:
        reader = Reader(project, Path(tmp), site)
        try:
            try:
                records = reader.audit()
            finally:
                reader.close()
        except Exception as exc:  # noqa: BLE001 - discard any private native error details
            info = {
                "site": site,
                "stage": reader.stage,
                "error_type": type(exc).__name__,
            }
            if isinstance(exc, error.HTTPError):
                info.update(
                    http_status=exc.code,
                    category=getattr(reader, "read_error", "unclassified"),
                )
            print("SITE_FAILURE", json.dumps(info), flush=True)
            raise RuntimeError("site verification stopped") from None
    passed = sum(r["status"] == "api_pass" for r in records)
    local = {
        "site": "h30/" + site,
        "mode": MODE,
        "version": VERSION,
        "fixture_sha256": reader.fixture_sha,
        "source_fingerprint": reader.source_fingerprint,
        "war_sha256": base.WAR_PIN,
        "rsc_sha256": reader.resource_digest,
        "setup_sha256": setup_digest(site),
        "verified_cold": True,
        "cleanup": True,
        "scope": "active_opd_visit_clock_by_department",
        "review_rule_sha256": RULES,
        "protected_tables": 64,
        "receipt_count": len(records),
        "api_passed": passed,
        "receipts": records,
    }
    folder = evidence / site[-3:].lower()
    folder.mkdir(mode=0o700)
    path = folder / "summary.json"
    path.write_text(json.dumps(local, indent=2))
    for rec in records:
        print("API_AUDIT", json.dumps(rec), flush=True)
    print(
        "SITE_AUDIT",
        json.dumps(
            {
                "site": site,
                "verified_cold": True,
                "cleanup": True,
                "passed": passed,
                "summary_sha256": oh.digest(path.read_bytes()),
            }
        ),
        flush=True,
    )
    return records


def run(project, evidence, tracking):
    require(tuple(PINS) == SITES and PINS[SITES[0]] == base.RSC_PIN)
    for item in (
        PINS,
        {s: binding(s).fixture_sha for s in SITES},
        {s: binding(s).source_fingerprint for s in SITES},
        {s: setup_digest(s) for s in SITES},
    ):
        require(
            len(set(item.values())) == 6
            and all(re.fullmatch("[0-9a-f]{64}", v) for v in item.values())
        )
    conf = {
        "version": VERSION,
        "tasks": list(RULES),
        "sites": 6,
        "read_only": True,
        "least_privilege_validated": False,
        "gui": False,
        "synthetic_setup": True,
        "scope": "active_opd_visit_clock_by_department",
        "protected_tables_per_task": 64,
        "review_rule_sha256": RULES,
    }
    tracking(phase="preflight", step=1, of=1, unit="grid", m={"planned_cells": 12})
    print("SITE_CONFIG", json.dumps(conf), flush=True)
    records = []
    passed = 0
    tracking(phase="eval", step=0, of=6, unit="sites")
    for i, site in enumerate(SITES, 1):
        records.extend(one_site(project, evidence, site))
        passed = sum(r["status"] == "api_pass" for r in records)
        tracking(
            phase="eval",
            step=i,
            of=6,
            unit="sites",
            m={"checked": len(records), "api_passed": passed},
        )
    per_task = {
        k: sum(r["task"] == k and r["status"] == "api_pass" for r in records)
        for k in RULES
    }
    summary = {
        "checked": len(records),
        "api_passed": passed,
        "all_six": sum(n == 6 for n in per_task.values()),
        "sites": 6,
        "per_task": per_task,
        "mode": MODE,
        "all_clean": True,
    }
    (evidence / "summary.json").write_text(
        json.dumps(dict(summary, receipts=records), indent=2)
    )
    print("SITE_SUMMARY", json.dumps(summary), flush=True)
    tracking(
        phase="export",
        step=1,
        of=1,
        unit="summary",
        m={k: summary[k] for k in ("checked", "api_passed", "all_six")},
    )
    return int(passed != 12)
