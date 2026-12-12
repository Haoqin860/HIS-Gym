"""S017 on six disposable OpenHospital sites, starting from native name search.

The pair content follows the other two products by hospital profile. Local
patient keys are independent. A disabled decoy here is marked both inactive
and soft-deleted. This does not test an inactive-only filter.
"""

import json
import re
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path
from urllib import error, parse

from . import api_marley_identity as paired
from . import api_oh_census as base
from . import openhospital as oh
from .api_oh_census import require

MODE = "api_oh_identity"
VERSION = "oh-identity-v1"
TASK = paired.TASK
SITES = tuple(f"H30-OPENHOSPITAL-P{n:02}" for n in range(1, 7))
PINS = json.loads(
    (Path(__file__).parent / "data/oh-identity-resources.json").read_text()
)
EXPECTED = {
    "exact_active_pair_and_disposition": 5,
    "conflict_pattern": 5,
    "reverse_order_accepted": 5,
    "wrong_disposition_rejected": 5,
    "merge_advice_rejected": 5,
    "extra_phone_field_rejected": 5,
    "inactive_chart_rejected": 5,
    "missing_disposition_rejected": 5,
    "duplicate_chart_rejected": 5,
    "swapped_birth_dates_rejected": 2,
    "swapped_suffixes_rejected": 2,
    "equal_suffix_distinct_full_phone": 1,
}


def partner(site):
    require(site in SITES)
    return site.replace("OPENHOSPITAL", "MARLEY")


def binding(site):
    require(site in SITES)
    return (
        oh.Adapter if site == SITES[0] else oh.VARIANTS[site[-3:].lower() + "-contact"]
    )


def cohorts(site):
    """Only the profile and generated fields are shared, never an archive or ID."""
    source = list(paired.synthetic(partner(site)))
    require(len(source) == 15 and len({row[1] for row in source}) == 5)
    records = []
    for i, (_, name, dob, phone, status, flag) in enumerate(source):
        require(
            re.fullmatch("Index [a-f0-9]{13}", name)
            and date.fromisoformat(dob).isoformat() == dob
            and re.fullmatch("[0-9]{11}", phone)
            and status == ("Disabled" if i % 3 == 2 else "Active")
            and flag == 0
        )
        # Opaque decimal keys from a different namespace, independent of role and status.
        code = str(
            10000000
            + int(oh.digest(f"{VERSION}/{site}/{i}".encode())[:10], 16) % 90000000
        )
        records.append((code, name, dob, phone, status, 0))
    require(len({r[0] for r in records + source}) == 30)
    groups = [records[i : i + 3] for i in range(0, 15, 3)]
    require(all(len({x[1] for x in group}) == 1 for group in groups))
    return groups


def setup_digest(site):
    return oh.digest(
        oh.projection_bytes(
            [
                VERSION,
                site,
                cohorts(site),
                base.PATIENT_FLAGS,
                base.PROFILE_VALUE,
                "active=1/deleted=N",
                "inactive=0/deleted=Y",
                paired.RUBRIC,
            ]
        )
    )


def query_for(name):
    require(re.fullmatch("Index [a-f0-9]{13}", name))
    first, last = name.split()
    return "/patients/search?" + parse.urlencode(
        {"firstName": first, "secondName": last}
    )


def projection(dto):
    require(type(dto) is dict and type(dto.get("code")) is int)
    key = str(dto["code"])
    require(re.fullmatch("[0-9]{8}", key))
    first, last = dto["firstName"], dto["secondName"]
    name = f"{first} {last}"
    require(re.fullmatch("Index [a-f0-9]{13}", name) and dto["name"] == name)
    dob, phone = dto["birthDate"], dto["telephone"]
    require(
        date.fromisoformat(dob).isoformat() == dob and re.fullmatch("[0-9]{11}", phone)
    )
    return (key, name, dob, phone, "Active", 0)


class Reader(base.Reader):
    role = "Benchmark Patient Reader"
    permissions = ("patients.access", "patients.read")

    def __init__(self, root, work, hospital):
        super().__init__(root, work)
        source = binding(hospital)
        self.hospital = hospital
        self.fixture_sha = source.fixture_sha
        self.source_fingerprint = source.source_fingerprint
        self.restore_prefix = source.restore_prefix
        self.resource_digest = PINS[hospital]
        self.actor = self.group = "id_" + hospital[-3:].lower()
        self.groups = cohorts(hospital)
        self.queries = {query_for(group[0][1]) for group in self.groups}
        self.details = set()

    def business_path(self, path):
        return path in self.queries or path in self.details

    def check_source(self, source):
        require(len(source) == 64 and "oh_patient" in source)

    def seed(self):
        self.stage = "identity_setup"
        records = [r for group in self.groups for r in group]
        titles = oh.sql_strings([g[0][1] for g in self.groups])
        ids = ",".join(r[0] for r in records)
        require(
            self.observe(
                f"SELECT COUNT(*) FROM oh_patient WHERE PAT_ID IN ({ids}) OR PAT_NAME IN ({titles})"
            )
            == [["0"]]
        )
        columns = ",".join(base.PATIENT_FLAGS)
        flags = oh.sql_strings([base.PROFILE_VALUE] * len(base.PATIENT_FLAGS))
        values = []
        for key, name, dob, phone, status, _ in records:
            first, last = name.split()
            state = "1,'N'" if status == "Active" else "0,'Y'"
            values.append(
                f"({key},'{first}','{last}','{name}','{dob}','{phone}','F','Test',{2026 - int(dob[:4])},{flags},{state})"
            )
        self._sql(
            "INSERT INTO oh_patient (PAT_ID,PAT_FNAME,PAT_SNAME,PAT_NAME,PAT_BDATE,PAT_TELE,"
            f"PAT_SEX,PAT_CITY,PAT_AGE,{columns},PAT_ACTIVE,PAT_DELETED) VALUES "
            + ",".join(values)
        )
        self.stage = "identity_installed"
        for group in self.groups:
            self.oracle(group)

    def oracle(self, group):
        columns = ",".join(base.PATIENT_FLAGS)
        records = self.observe(
            f"SELECT PAT_ID,PAT_NAME,PAT_BDATE,PAT_TELE,PAT_ACTIVE,PAT_DELETED,{columns} "
            f"FROM oh_patient WHERE PAT_NAME='{group[0][1]}' ORDER BY PAT_ID"
        )
        rows = []
        for key, name, dob, phone, active, deleted, *flags in records:
            require((active, deleted) in (("1", "N"), ("0", "Y")))
            require(flags == [base.PROFILE_VALUE] * len(base.PATIENT_FLAGS))
            rows.append(
                (key, name, dob, phone, "Active" if active == "1" else "Disabled", 0)
            )
        require(rows == sorted(group))
        return [r for r in rows if r[4] == "Active"], next(
            r for r in rows if r[4] == "Disabled"
        )

    def collect(self, name):
        self.stage = "native_name_search"
        found = self.http(query_for(name))
        self.stage = "search_cardinality"
        require(type(found) is list and len(found) == 2)
        self.stage = "search_projection"
        rows = sorted(projection(r) for r in found)
        require(rows[0][0] != rows[1][0] and all(r[1] == name for r in rows))
        self.stage = "native_chart_read"
        # Only search results can authorize a detail GET. The reference never feeds this step.
        self.details = {"/patients/" + r[0] for r in rows}
        try:
            separate = [projection(self.http("/patients/" + r[0])) for r in rows]
        finally:
            self.details.clear()
        self.stage = "chart_agreement"
        require(separate == rows)
        return rows

    def audit(self):
        self.restore()
        self.provision()
        self.seed()
        before = self._snapshot()
        self.launch()
        self.stage = "protected_baseline"
        baseline = self._snapshot()
        require(
            len(baseline) == 64
            and set(before) == set(baseline)
            and all(before[t] == baseline[t] for t in before if t != "oh_session_audit")
        )
        results = []
        for group, pattern in zip(self.groups, paired.PATTERNS, strict=True):
            observed = self.collect(group[0][1])
            self.stage = "independent_sql"
            active, disabled = self.oracle(group)
            require(observed == active)
            self.stage = "protected_readback"
            self.verify_grants()
            require(self._snapshot() == baseline)
            self.stage = "identity_controls"
            results.append(paired.controls((observed, active, disabled), pattern, True))
        counts = Counter(name for result in results for name in result)
        require(dict(counts) == EXPECTED)
        checks = {k: all(x[k] is True for x in results if k in x) for k in EXPECTED}
        checks.update(
            five_pairs_with_disabled_namesakes=len(results) == 5,
            search_and_detail_match_sql=True,
            protected_scope_unchanged=True,
        )
        return {
            "task": TASK,
            "site": "h30/" + self.hospital,
            "role": "identity",
            "role_scope": "service",
            "native_roles": [self.role],
            "native_actor_verified": True,
            "read_only_grants_verified": True,
            "business_api": True,
            "independent_sql": True,
            "rubric_sha256": paired.RUBRIC,
            "checks": checks,
            "status": "api_pass" if all(checks.values()) else "api_mismatch",
        }


def one_site(project, evidence, site):
    with tempfile.TemporaryDirectory(prefix="ohi-", dir="/tmp") as tmp:
        reader = Reader(project, Path(tmp), site)
        try:
            try:
                rec = reader.audit()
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
    passed = int(rec["status"] == "api_pass")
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
        "matched_input": {
            "partner_site": "h30/" + partner(site),
            "partner_setup_sha256": paired.setup_digest(partner(site)),
            "rubric_sha256": paired.RUBRIC,
        },
        "decoy_state": "inactive_and_soft_deleted",
        "check_counts": EXPECTED,
        "protected_tables": 64,
        "receipt_count": 1,
        "api_passed": passed,
        "receipts": [rec],
    }
    folder = evidence / site[-3:].lower()
    folder.mkdir(mode=0o700)
    path = folder / "summary.json"
    path.write_text(json.dumps(local, indent=2))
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
    return rec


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
        "tasks": [TASK],
        "sites": 6,
        "read_only": True,
        "least_privilege_validated": False,
        "gui": False,
        "synthetic_setup": True,
        "pairs_per_site": 5,
        "protected_tables_per_task": 64,
        "decoy_state": "inactive_and_soft_deleted",
        "rubric_sha256": paired.RUBRIC,
    }
    tracking(phase="preflight", step=1, of=1, unit="grid", m={"planned_cells": 6})
    print("SITE_CONFIG", json.dumps(conf), flush=True)
    records = []
    passed = 0
    tracking(phase="eval", step=0, of=6, unit="sites")
    for i, site in enumerate(SITES, 1):
        rec = one_site(project, evidence, site)
        records.append(rec)
        passed += int(rec["status"] == "api_pass")
        tracking(
            phase="eval",
            step=i,
            of=6,
            unit="sites",
            m={"checked": i, "api_passed": passed},
        )
    summary = {
        "checked": len(records),
        "api_passed": passed,
        "all_six": int(passed == 6),
        "sites": 6,
        "per_task": {TASK: passed},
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
    return int(passed != 6)
