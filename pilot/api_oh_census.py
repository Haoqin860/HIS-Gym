"""OpenHospital P01. Verify two *reads* of a synthetic native inpatient ledger.

The native admission carries one ward. Only stays that began before the
reporting interval change wards, during setup. For stays inside the interval
we can prove first ward = recorded ward, without reconstructing lost history.
The roster represents the current handoff snapshot.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import tempfile
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from urllib import error, parse, request

from . import openhospital as oh
from .api_marley_census import (
    ADMISSIONS,
    CENSUS,
    RULES,
    admission_answer,
    roster_answer,
    score_admissions,
    score_roster,
)
from .runner import EpisodeError

MODE = "api_oh_census"
VERSION = "oh-census-v1"
SITE = "H30-OPENHOSPITAL-P01"
ACTOR = "census_p01"
GROUP = "census_p01"
ROLE = "Benchmark Admission Statistics Reader"
WAR_PIN = "d9eb8ea32508995f6c4a810b7829998c21b2a9e51a9e40a2a683fc2e9a61d039"
RSC_PIN = "e418fbd083b8d27e8ff411ddc1b7878077dc77b081ea3c57c9f71e903ad90457"
GRANTS = (("SELECT", f"{oh.SCHEMA}.*"), ("INSERT", f"{oh.SCHEMA}.oh_session_audit"))
A, B = "QA1", "QA2"
START = "2026-11-10 00:00:00"
END = "2026-11-12 00:00:00"
CLOCK = "2026-11-12 08:00:00"
DEMO = {"wards": [A, B], "start": START, "end": END, "asof": CLOCK}
# Stay id, patient id, FIRST ward, native admission, discharge. Two different
# patients have the same display name. Stay 4 and stay 6 belong to one person.
HISTORY = (
    ("82001", "81001", B, "2026-10-30 10:30:00", None),
    ("82002", "81002", A, "2026-11-02 11:00:00", None),
    ("82003", "81003", A, "2026-11-03 08:30:00", "2026-11-10 08:50:00"),
    ("82004", "81004", A, START, "2026-11-10 13:00:00"),
    ("82005", "81005", A, "2026-11-10 11:05:00", None),
    ("82006", "81004", B, "2026-11-11 08:00:00", None),
    ("82007", "81006", A, "2026-11-11 09:30:00", CLOCK),
    ("82008", "81007", B, "2026-11-11 23:59:59", None),
    ("82009", "81008", A, END, None),
    ("82010", "81009", B, "2026-11-12 06:30:00", None),
)
HANDOFF = {"82001": A, "82002": B}
NAMESAKES = {"81001", "81005"}
# These nullable SQL columns map to primitive char fields of Patient in the
# pinned WAR. Admission eagerly joins Patient. Avoid SQL NULL on entity load.
# The flags describe synthetic profiles only and never enter either score.
PATIENT_FLAGS = ("PAT_MOTH", "PAT_FATH", "PAT_ESTA", "PAT_PTOGE")
PROFILE_VALUE = "N"


def require(ok):
    if not ok:
        raise RuntimeError("native census condition failed")


def setup_digest():
    return oh.digest(
        oh.projection_bytes(
            [
                VERSION,
                SITE,
                DEMO,
                HISTORY,
                HANDOFF,
                sorted(NAMESAKES),
                PATIENT_FLAGS,
                PROFILE_VALUE,
                WAR_PIN,
                RSC_PIN,
            ]
        )
    )


def state(moved):
    return sorted(
        (s, p, HANDOFF.get(s, w) if moved else w, t, d, int(d is None))
        for s, p, w, t, d in HISTORY
    )


def native_time(value):
    # Java LocalDateTime may be encoded as a calendar array or an ISO string.
    if type(value) is list:
        require(5 <= len(value) <= 7 and all(type(x) is int for x in value))
        require(len(value) < 7 or value[6] == 0)
        date = datetime(*value[:6])
    else:
        require(type(value) is str and ("T" in value or " " in value))
        date = datetime.fromisoformat(value)
    require(not date.tzinfo and not date.microsecond)
    return date.isoformat(sep=" ", timespec="seconds")


def project(dto):
    s, p, w = dto["id"], dto["patient"]["code"], dto["ward"]["code"]
    require(type(s) is int and type(p) is int and type(w) is str)
    t = native_time(dto["admDate"])
    d = native_time(dto["disDate"]) if dto.get("disDate") is not None else None
    active = dto["admitted"]
    require(type(active) is int and active == int(d is None))
    return (str(s), str(p), w, t, d, active)


def select(rows, task):
    # Only native API responses are passed to this function.
    if task == CENSUS:
        return sorted(
            (s, p, w, None, t)
            for s, p, w, t, d, a in rows
            if a == 1 and t <= CLOCK and w == A and d is None
        )
    require(task == ADMISSIONS)
    return sorted((s, p, w, None, t) for s, p, w, t, d, a in rows if START <= t < END)


def roster_cases(ref, ledger):
    answer = roster_answer(DEMO, ref)
    entries = answer["entries"]
    twin = [e for e in entries if e["patient"] in NAMESAKES]
    require(len(twin) == 2 and len(entries) > 2)
    a, b = twin
    swapped = [
        {**e, "patient": b["patient"] if e == a else a["patient"]} if e in twin else e
        for e in entries
    ]

    def replace(stay):
        row = next(x for x in ledger if x[0] == stay)
        return [{"stay": row[0], "patient": row[1]}, *entries[1:]]

    return {
        "transferred_out_rejected": dict(answer, entries=replace("82002")),
        "discharged_at_clock_rejected": dict(answer, entries=replace("82007")),
        "same_name_swap_rejected": dict(answer, entries=swapped),
        "duplicate_replacing_one_rejected": dict(
            answer, entries=[entries[1], *entries[1:]]
        ),
        "missing_stay_rejected": dict(answer, entries=entries[:-1]),
        "wrong_clock_rejected": dict(answer, asof=END),
        "other_ward_rejected": dict(answer, ward=B),
        "excess_fields_rejected": dict(
            answer, entries=[dict(entries[0], note="extra"), *entries[1:]]
        ),
    }


def admission_cases(ref, ledger):
    answer = admission_answer(DEMO, ref)
    groups = answer["by_ward"]

    def summary(rows):
        return admission_answer(DEMO, rows)

    people = {}
    for row in sorted(ref, key=lambda x: x[4]):
        people.setdefault(row[1], row)
    return {
        "patient_count_rejected": summary(people.values()),
        "discharge_window_rejected": summary(
            [r for r in ledger if r[4] and START <= r[4] < END]
        ),
        "same_total_wrong_ward_rejected": dict(
            answer, by_ward={A: groups[A] - 1, B: groups[B] + 1}
        ),
        "missing_ward_rejected": dict(answer, by_ward={A: groups[A]}),
        "inclusive_end_rejected": summary([r for r in ledger if START <= r[3] <= END]),
        "exclusive_start_rejected": summary([r for r in ledger if START < r[3] < END]),
        "wrong_window_rejected": dict(answer, start=END),
        "patient_disclosure_rejected": dict(answer, patients=[r[1] for r in ref]),
    }


def evaluate(task, rows, ref, ledger):
    if task == CENSUS:
        submit, scorer, cases = roster_answer, score_roster, roster_cases
        checks = {
            "exact_ward_clock_and_patient_pairs": rows == ref,
            "prior_stay_included": any(r[4] < START for r in rows),
            "setup_reassignment_reflected": {r[0] for r in rows} & HANDOFF.keys()
            == {"82001"},
            "reverse_order_accepted": scorer(submit(DEMO, reversed(rows)), DEMO, ref)
            == 100,
        }
    else:
        require(task == ADMISSIONS)
        submit, scorer, cases = admission_answer, score_admissions, admission_cases
        original = {(s, p, w, t) for s, p, w, t, d in HISTORY if START <= t < END}
        checks = {
            "actual_admission_window_and_complete_counts": rows == ref,
            "unchanged_admission_wards_verified": not (
                HANDOFF.keys() & {r[0] for r in ref}
            )
            and {(s, p, w, t) for s, p, w, _, t in rows} == original,
            "repeat_admission_included": len({r[1] for r in rows}) < len(rows),
            "start_inclusive_end_exclusive": any(r[4] == START for r in rows)
            and all(r[4] < END for r in rows)
            and any(r[3] == END for r in ledger),
        }
    checks["target_full_credit"] = scorer(submit(DEMO, rows), DEMO, ref) == 100
    expected_scores = {
        CENSUS: {
            "transferred_out_rejected": 0,
            "discharged_at_clock_rejected": 0,
            "same_name_swap_rejected": 45,
            "duplicate_replacing_one_rejected": 15,
            "missing_stay_rejected": 15,
            "wrong_clock_rejected": 0,
            "other_ward_rejected": 0,
            "excess_fields_rejected": 0,
        },
        ADMISSIONS: {
            "patient_count_rejected": 20,
            "discharge_window_rejected": 20,
            "same_total_wrong_ward_rejected": 55,
            "missing_ward_rejected": 55,
            "inclusive_end_rejected": 20,
            "exclusive_start_rejected": 20,
            "wrong_window_rejected": 0,
            "patient_disclosure_rejected": 0,
        },
    }[task]
    foils = cases(ref, ledger)
    require(foils.keys() == expected_scores.keys())
    for key, case in foils.items():
        score = scorer(case, DEMO, ref)
        checks[key] = score == expected_scores[key]
    return checks


def classify_read_error(blob):
    # Diagnostics are fixed labels, never exception messages, SQL or response data.
    categories = (
        (
            "primitive_null",
            (
                b"null value was assigned to a property",
                b"cannot set char field",
            ),
        ),
        (
            "date_binding",
            (
                b"datetimeparseexception",
                b"methodargumenttypemismatchexception",
                b"datetimeformatexception",
            ),
        ),
        (
            "entity_access",
            (
                b"propertyaccessexception",
                b"entitynotfoundexception",
                b"lazyinitializationexception",
            ),
        ),
        (
            "dto_mapping",
            (b"org.modelmapper.mappingexception", b"modelmapper mapping errors"),
        ),
        ("json_write", (b"httpmessagenotwritableexception", b"jsonmappingexception")),
        (
            "database_query",
            (b"sqlgrammarexception", b"sqlexception", b"jdbc exception"),
        ),
        ("native_null", (b"nullpointerexception",)),
    )
    lower = blob.lower()
    return next(
        (name for name, markers in categories if any(m in lower for m in markers)),
        "unclassified",
    )


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def properties(path, settings):
    lines = []
    for line in path.read_text().splitlines():
        if line.split("=", 1)[0].strip() not in settings:
            lines.append(line)
    path.write_text("\n".join(lines + [f"{k}={v}" for k, v in settings.items()]) + "\n")


class Reader(oh.Adapter):
    stage = "init"
    actor, group, role = ACTOR, GROUP, ROLE
    hospital, resource_digest = SITE, RSC_PIN
    permissions = ("admissions.read",)

    def business_path(self, path):
        return path.startswith(("/admissions?", "/admissions/patient/"))

    def check_source(self, source):
        require(not source["oh_admission"])

    def restore(self):
        self.stage = "sealed_restore"
        path = (
            self.root
            / "benchmarks/his-gym-preflight-assets-20261201/source-material/objects"
            / self.fixture_sha[:2]
            / self.fixture_sha
        )
        fixture = path.read_bytes()
        require(oh.digest(fixture) == self.fixture_sha)
        self.session = self.work / "api"
        self.session.mkdir(mode=0o700)
        self.db_socket = self.session / "maria.sock"
        self.env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(self.session),
            "TMPDIR": str(self.session),
            "TZ": "Asia/Shanghai",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "LD_LIBRARY_PATH": f"{self.database}/lib:{self.root}/runtime/cpu-jail/usr/lib/x86_64-linux-gnu",
        }
        self.stage = "runtime_digest"
        self.runtime = oh.prepare_gui_runtime(self.root, self.work)
        self.stage = "database_restore"
        self._start_database(fixture)
        self.stage = "source_observation"
        source = self._snapshot()
        require(
            oh.digest(self.fixture_sha.encode() + oh.projection_bytes(source))
            == self.source_fingerprint
        )
        self.check_source(source)

    def _start_database(self, fixture):
        # Restore with the bootstrap principal, then use an independent SELECT-only observer.
        data_dir = self.session / "maria"
        self._command(
            [
                self.database / "scripts/mariadb-install-db",
                "--no-defaults",
                f"--basedir={self.database}",
                f"--datadir={data_dir}",
                "--auth-root-authentication-method=normal",
                "--skip-test-db",
                "--lower-case-table-names=1",
            ],
            seconds=100,
        )
        explicit_user = ["--user=root"] if os.geteuid() == 0 else []
        self._service(
            [
                self.database / "bin/mariadbd",
                "--no-defaults",
                f"--basedir={self.database}",
                f"--datadir={data_dir}",
                f"--socket={self.db_socket}",
                "--skip-networking",
                "--lower-case-table-names=1",
                f"--pid-file={self.session / 'maria.pid'}",
                "--skip-log-bin",
                "--local-infile=0",
                "--innodb-buffer-pool-size=64M",
                "--performance-schema=OFF",
                "--default-time-zone=+08:00",
                *explicit_user,
            ],
            "maria",
        )

        def connected():
            try:
                return self._sql(
                    "SELECT @@datadir", schema=False
                ).decode().strip().rstrip("/") == str(data_dir)
            except EpisodeError:
                return False

        self._wait(connected, "the owned database")
        self._sql(f"CREATE DATABASE {oh.SCHEMA} CHARACTER SET utf8mb4", schema=False)
        self._sql(self.restore_prefix + fixture)
        observer_password = secrets.token_hex(24)
        self._sql(
            f"CREATE USER 'pilot_observer'@'localhost' IDENTIFIED BY '{observer_password}'; "
            f"GRANT SELECT ON {oh.SCHEMA}.* TO 'pilot_observer'@'localhost';",
            schema=False,
        )
        self.observer_config = self.session / "observer.cnf"
        with self.observer_config.open("x") as config:
            os.fchmod(config.fileno(), 0o600)
            config.write(
                f"[client]\nuser=pilot_observer\npassword={observer_password}\n"
            )
        self.fields = {}
        for line in (
            self._sql(
                "SELECT TABLE_NAME,COLUMN_NAME FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,ORDINAL_POSITION",
                readonly=True,
            )
            .decode()
            .splitlines()
        ):
            table, column = line.split("\t")
            self.fields.setdefault(table, []).append(column)
        require(len(self.fields) == 64)

    def observe(self, query):
        return [
            x.split("\t") for x in self._sql(query, readonly=True).decode().splitlines()
        ]

    def ledger(self):
        rows = self.observe(
            "SELECT ADM_ID,ADM_PAT_ID,ADM_WRD_ID_A,ADM_DATE_ADM,ADM_DATE_DIS,ADM_IN FROM oh_admission WHERE ADM_ACTIVE=1 AND ADM_DELETED='N' ORDER BY ADM_ID"
        )
        return [
            (s, p, w, t, None if d == "NULL" else d, int(a))
            for s, p, w, t, d, a in rows
        ]

    def oracle(self, task):
        # Observer never contributes a query identifier to the business reader.
        condition = (
            f"ADM_DATE_ADM<='{CLOCK}' AND (ADM_DATE_DIS IS NULL OR ADM_DATE_DIS>'{CLOCK}') AND ADM_WRD_ID_A='{A}'"
            if task == CENSUS
            else f"ADM_DATE_ADM>='{START}' AND ADM_DATE_ADM<'{END}'"
        )
        rows = self.observe(
            "SELECT ADM_ID,PAT_ID,WRD_ID_A,ADM_DATE_ADM FROM oh_admission "
            "JOIN oh_patient ON PAT_ID=ADM_PAT_ID JOIN oh_ward ON WRD_ID_A=ADM_WRD_ID_A "
            "WHERE ADM_ACTIVE=1 AND ADM_DELETED='N' AND PAT_ACTIVE=1 AND WRD_ACTIVE=1 AND "
            + condition
            + " ORDER BY ADM_ID"
        )
        require(rows)
        return [(s, p, w, None, t) for s, p, w, t in rows]

    def provision(self):
        self.stage = "reader_setup"
        self.db_password = secrets.token_hex(24)
        self.staff_password = "Aa7!" + secrets.token_hex(14)
        self._sql(
            f"CREATE USER 'bench_api'@'localhost' IDENTIFIED BY '{self.db_password}'; "
            + " ".join(
                f"GRANT {what} ON {scope} TO 'bench_api'@'localhost';"
                for what, scope in GRANTS
            ),
            schema=False,
        )
        self._sql(
            f"INSERT INTO oh_usergroup (UG_ID_A,UG_DESC) VALUES ('{self.group}','{self.role}');"
            "INSERT INTO oh_user (US_ID_A,US_UG_ID_A,US_PASSWD,US_DESC) "
            f"VALUES ('{self.actor}','{self.group}','{oh.bcrypt_password(self.staff_password)}','{self.role}');"
            "INSERT INTO oh_grouppermission (GP_UG_ID_A,GP_P_ID_A,GP_ACTIVE) "
            f"SELECT '{self.group}',P_ID_A,'1' FROM oh_permissions WHERE P_NAME IN ({oh.sql_strings(self.permissions)});"
        )
        self.verify_grants()

    def verify_grants(self):
        def normalize(x):
            return re.sub(r"[\s`]", "", x).upper()

        grants = (
            self._sql("SHOW GRANTS FOR 'bench_api'@'localhost'", schema=False)
            .decode()
            .splitlines()
        )
        require(not any("WITH GRANT OPTION" in x.upper() for x in grants))
        expected = {normalize(f"GRANT {right} ON {scope}") for right, scope in GRANTS}
        require(
            {normalize(x.partition(" TO ")[0]) for x in grants}
            == expected | {normalize("GRANT USAGE ON *.*")}
        )
        require(
            self.observe(
                "SELECT P_NAME FROM oh_permissions JOIN oh_grouppermission ON P_ID_A=GP_P_ID_A "
                "JOIN oh_user ON US_UG_ID_A=GP_UG_ID_A JOIN oh_usergroup ON UG_ID_A=GP_UG_ID_A "
                f"WHERE GP_ACTIVE='1' AND GP_UG_ID_A='{self.group}' AND UG_DESC='{self.role}' "
                f"AND US_ID_A='{self.actor}' AND US_ACTIVE=1 AND US_DELETED=0 ORDER BY P_NAME"
            )
            == [[name] for name in self.permissions]
        )

    def seed_patients(self):
        self.stage = "setup_patients"
        patients = sorted({r[1] for r in HISTORY})
        columns = ",".join(PATIENT_FLAGS)
        values = oh.sql_strings([PROFILE_VALUE] * len(PATIENT_FLAGS))
        for p in patients:
            tag = "Twin" if p in NAMESAKES else "Chart" + p
            self._sql(
                f"INSERT INTO oh_patient (PAT_ID,PAT_FNAME,PAT_SNAME,PAT_NAME,PAT_SEX,PAT_CITY,PAT_AGE,{columns})"
                f" VALUES ({p},'{tag}','Synthetic','{tag} Synthetic','F','Test',35,{values});"
            )
        installed = self.observe(
            f"SELECT PAT_ID,{columns} FROM oh_patient WHERE PAT_ID IN ({','.join(patients)}) ORDER BY PAT_ID"
        )
        flags = [PROFILE_VALUE] * len(PATIENT_FLAGS)
        require(installed == [[patient, *flags] for patient in patients])
        require(
            self.observe(
                "SELECT COUNT(*),COUNT(DISTINCT PAT_NAME) FROM oh_patient WHERE PAT_ID IN (81001,81005)"
            )
            == [["2", "1"]]
        )

    def seed(self):
        self.stage = "setup_wards"
        self._sql(
            "INSERT INTO oh_ward (WRD_ID_A,WRD_NAME,WRD_NBEDS,WRD_NQUA_NURS,WRD_NDOC,WRD_IS_PHARMACY)"
            f" VALUES ('{A}','Census A',18,4,2,0),('{B}','Census B',18,4,2,0);"
        )
        self.seed_patients()
        self.stage = "fixture_author"
        self._sql(
            "INSERT INTO oh_user (US_ID_A,US_UG_ID_A,US_PASSWD,US_DESC,US_ACTIVE) "
            f"VALUES ('seed_p01','{GROUP}','{oh.bcrypt_password(secrets.token_hex(24))}','Synthetic input',0)"
        )
        self.stage = "setup_stays"
        self._sql(
            "SET @adm=(SELECT MIN(ADMT_ID_A) FROM oh_admissiontype WHERE ADMT_ACTIVE=1);"
            "SET @dis=(SELECT MIN(DIST_ID_A) FROM oh_dischargetype WHERE DIST_ACTIVE=1);"
            "INSERT INTO oh_admission (ADM_ID,ADM_PAT_ID,ADM_WRD_ID_A,ADM_DATE_ADM,ADM_DATE_DIS,ADM_IN,"
            "ADM_ADMT_ID_A_ADM,ADM_DIST_ID_A,ADM_YPROG,ADM_USR_ID_A) VALUES "
            + ",".join(
                f"({s},{p},'{w}','{t}',"
                + (f"'{d}',0,@adm,@dis" if d else "NULL,1,@adm,NULL")
                + f",{i},'seed_p01')"
                for i, (s, p, w, t, d) in enumerate(HISTORY, 1)
            )
            + ";"
        )
        require(self.ledger() == state(False))
        require(
            self.observe(
                "SELECT COUNT(*) FROM oh_admission WHERE ADM_DATE_DIS IS NOT NULL AND ADM_DIST_ID_A IS NULL"
            )
            == [["0"]]
        )
        self.stage = "setup_handoff"
        require(all(t < START for s, _, _, t, _ in HISTORY if s in HANDOFF))
        for s, w in HANDOFF.items():
            self._sql(
                f"UPDATE oh_admission SET ADM_WRD_ID_A='{w}' WHERE ADM_ID={s} AND ADM_IN=1"
            )
        require(self.ledger() == state(True))

    def launch(self):
        self.stage = "pinned_assets"
        upstream = self.root.parent / "yangwang"
        war = (
            upstream
            / "five-his-native-task-library-working-20261124/operator-private/official-oh-api-manual-stage-v3/openhospital-api-0.1.0.war"
        )
        source = (
            upstream
            / "five-his-six-profiles-expansion-20261125/hospitals"
            / self.hospital
            / "native-api/rsc"
        )
        rsc = self.session / "rsc"
        shutil.copytree(source, rsc, symlinks=True)
        require(not any(x.is_symlink() for x in rsc.rglob("*")))
        tree = b"".join(
            x.relative_to(rsc).as_posix().encode()
            + b"\0"
            + sha256(x.read_bytes()).digest()
            for x in sorted(rsc.rglob("*"))
            if x.is_file()
        )
        require(oh.digest(tree) == self.resource_digest)
        local = self.session / "program.war"
        shutil.copyfile(war, local)
        require(oh.digest(local.read_bytes()) == WAR_PIN)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.origin = f"http://127.0.0.1:{port}"
        self.client = request.build_opener(request.ProxyHandler({}), NoRedirect)
        properties(
            rsc / "database.properties",
            {
                "jdbc.url": f"jdbc:mariadb://localhost/{oh.SCHEMA}?localSocket={self.db_socket}",
                "jdbc.username": "bench_api",
                "jdbc.password": self.db_password,
            },
        )
        properties(
            rsc / "application.properties",
            {
                "server.address": "127.0.0.1",
                "server.port": port,
                "api.host": f"127.0.0.1:{port}",
                "server.tomcat.basedir": self.session / "tomcat",
                "spring.pid.file": self.session / "app.pid",
                "jwt.token.secret": secrets.token_hex(48),
                "spring.jpa.hibernate.ddl-auto": "none",
            },
        )
        self.stage = "api_start"
        self._service(
            [
                self.runtime / oh.JRE / "bin/java",
                "-XX:ActiveProcessorCount=2",
                "-Xms96m",
                "-Xmx350m",
                "-Djava.awt.headless=true",
                "-Duser.timezone=Asia/Shanghai",
                f"-Djava.io.tmpdir={self.session}",
                "-cp",
                f"{rsc}:{local}",
                "org.springframework.boot.loader.launch.WarLauncher",
                f"--spring.config.additional-location=file:{rsc}/application.properties",
            ],
            "api",
        )

        def ready():
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    return True
            except OSError:
                return False

        self._wait(ready, "OpenHospital REST service", seconds=135)
        self.stage = "login"
        self.token = self.http(
            "/auth/login", {"username": self.actor, "password": self.staff_password}
        )["token"]
        require(type(self.token) is str and self.token)
        self.stage = "actor"
        require(self.http("/users/me")["userName"] == self.actor)
        self.stage = "login_audit"
        require(
            self.observe(
                f"SELECT COUNT(*) FROM oh_session_audit WHERE SEA_US_ID_A='{self.actor}'"
            )
            == [["1"]]
        )
        self.verify_grants()

    def http(self, path, credentials=None):
        require(
            path == "/users/me" or self.business_path(path) or path == "/auth/login"
        )
        require((credentials is not None) == (path == "/auth/login"))
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if credentials is None:
            headers["Authorization"] = "Bearer " + self.token
        req = request.Request(
            self.origin + path,
            data=None if credentials is None else json.dumps(credentials).encode(),
            headers=headers,
        )
        # Use only the new log tail for this GET and discard it during cleanup.
        service_log = self.session / "api.log"
        business_read = self.business_path(path)
        mark = service_log.stat().st_size if business_read else None
        try:
            with self.client.open(req, timeout=30) as reply:
                require(reply.status == 200)
                return json.load(reply)
        except error.HTTPError as exc:
            if business_read:
                self.read_error = "unclassified"
                try:
                    with service_log.open("rb") as stream:
                        stream.seek(mark)
                        self.read_error = classify_read_error(
                            stream.read(131072) + b"\n" + exc.read(16384)
                        )
                except OSError:
                    pass
            exc.close()
            raise

    def read(self):
        self.stage = "admissions_range"
        query = parse.urlencode(
            [
                ("admissionrange", "2026-10-01T00:00:00"),
                ("admissionrange", "2026-12-01T00:00:00"),
                ("paged", "false"),
            ]
        )
        listing = self.http("/admissions?" + query)["data"]
        self.stage = "admissions_projection"
        rows = sorted(project(r) for r in listing)
        require(rows and len({r[0] for r in rows}) == len(rows))
        self.stage = "patient_histories"
        details = []
        for p in sorted({x[1] for x in rows}):
            items = self.http("/admissions/patient/" + p)
            history = [project(i) for i in items]
            require(all(i[1] == p for i in history))
            details.extend(history)
        require(sorted(details) == rows)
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
            set(before) == set(baseline)
            and all(before[t] == baseline[t] for t in before if t != "oh_session_audit")
        )
        require(self.ledger() == state(True))
        receipts = []
        for task in RULES:
            data = self.read()
            answer_rows = select(data, task)
            self.stage = "independent_sql"
            truth = self.oracle(task)
            ledger = self.ledger()
            self.stage = "rubric"
            checks = evaluate(task, answer_rows, truth, ledger)
            self.stage = "post_read_protection"
            self.verify_grants()
            checks.update(
                installed_history_verified=ledger == state(True),
                api_range_and_patient_history_match_sql=data == ledger,
                protected_scope_unchanged=self._snapshot() == baseline,
            )
            receipts.append(
                {
                    "task": task,
                    "site": "h30/" + SITE,
                    "role": "census",
                    "role_scope": "service",
                    "native_roles": [ROLE],
                    "business_api": True,
                    "independent_sql": True,
                    "native_actor_verified": True,
                    "read_only_grants_verified": True,
                    "review_rule_sha256": RULES[task],
                    "checks": checks,
                    "status": "api_pass"
                    if all(v is True for v in checks.values())
                    else "api_mismatch",
                }
            )
        return receipts


def run(project, evidence, tracking):
    conf = {
        "version": VERSION,
        "tasks": list(RULES),
        "sites": 1,
        "read_only": True,
        "least_privilege_validated": False,
        "gui": False,
        "synthetic_setup": True,
    }
    scope = Path(__file__).with_name("data") / "marley-census-scope.json"
    require(
        json.loads(scope.read_text()) == RULES and set(RULES) == {CENSUS, ADMISSIONS}
    )
    tracking(phase="preflight", step=1, of=1, unit="grid", m={"planned_cells": 2})
    print("SITE_CONFIG", json.dumps(conf), flush=True)
    tracking(phase="eval", step=0, of=1, unit="sites")
    with tempfile.TemporaryDirectory(prefix="ohc-", dir="/tmp") as tmp:
        reader = Reader(project, Path(tmp))
        try:
            try:
                receipts = reader.audit()
            finally:
                reader.close()
        except Exception as exc:  # noqa: BLE001 - never print private service errors
            diag = {
                "stage": reader.stage,
                "error_type": type(exc).__name__,
                "site": SITE,
            }
            if isinstance(exc, error.HTTPError):
                diag["http_status"] = exc.code
                if hasattr(reader, "read_error"):
                    diag["category"] = reader.read_error
            print("SITE_FAILURE", json.dumps(diag), flush=True)
            raise RuntimeError("site verification stopped") from None
    require([r["task"] for r in receipts] == list(RULES))
    for r in receipts:
        print("API_AUDIT", json.dumps(r), flush=True)
    counts = {r["task"]: 1 for r in receipts if r["status"] == "api_pass"}
    passed = len(counts)
    folder = evidence / "p01"
    folder.mkdir(mode=0o700)
    seal = folder / "summary.json"
    seal.write_text(
        json.dumps(
            {
                "site": "h30/" + SITE,
                "version": VERSION,
                "fixture_sha256": oh.FIXTURE_SHA,
                "source_fingerprint": oh.SOURCE_FINGERPRINT,
                "setup_sha256": setup_digest(),
                "war_sha256": WAR_PIN,
                "rsc_sha256": RSC_PIN,
                "receipts": receipts,
                "receipt_count": 2,
                "api_passed": passed,
                "cleanup": True,
                "verified_cold": True,
                "protected_tables": 64,
                "ward_scope": "current_snapshot_and_unmoved_admission_cohort",
            },
            indent=2,
        )
    )
    print(
        "SITE_AUDIT",
        json.dumps(
            {
                "site": SITE,
                "verified_cold": True,
                "cleanup": True,
                "passed": passed,
                "summary_sha256": oh.digest(seal.read_bytes()),
            }
        ),
        flush=True,
    )
    tracking(phase="eval", step=1, of=1, m={"checked": 2, "api_passed": passed})
    summary = {
        "checked": 2,
        "api_passed": passed,
        "all_planned": passed,
        "sites": 1,
        "per_task": counts,
        "mode": MODE,
        "all_clean": True,
    }
    (evidence / "summary.json").write_text(
        json.dumps(dict(summary, receipts=receipts), indent=2)
    )
    print("SITE_SUMMARY", json.dumps(summary), flush=True)
    tracking(
        phase="export",
        step=1,
        of=1,
        unit="summary",
        m={k: summary[k] for k in ("checked", "api_passed", "all_planned")},
    )
    return 0 if passed == 2 else 1
