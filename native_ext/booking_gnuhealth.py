"""Read-only appointment review on a disposable GNU Health restore."""

from __future__ import annotations

import json
import secrets
import shutil
from pathlib import Path

from pilot.runner import EpisodeError

from . import booking_events as events
from . import booking_gnuhealth_ui as ui
from . import booking_sql
from . import ward_gnuhealth as ward
from .common import fingerprint, require

gh, base = ward.gh, ward.base
VERSION, TASKS, ROLE, BASIS, START = events.VERSION, events.TASKS, events.ROLE, events.BASIS, events.START
_SERVER = Path(__file__).with_name("booking_gnuhealth_server.py")
_LOGIN = "bench_review_bookings_v1"
_GROUP = "Benchmark Appointment Reader"


def _scope(p):
    return dict(series=events.series(p))


def _seed(p):
    rows = events.events(p)
    entries = ward._values(
        [
            (
                r["booking"],
                r["patient"],
                r["doctor"],
                r["start"],
                r["end"],
                "confirmed" if r["state"] == "confirmed" else "center_cancelled",
            )
            for r in rows
        ]
    )
    # Only a new reader can inherit this grant. No pre-existing group,
    # user, appointment or patient is changed. No action is added to the UI.
    return f"""BEGIN;
        INSERT INTO res_group(name,active) VALUES ('{_GROUP}',TRUE);
        INSERT INTO res_user(name,login,active,menu,language)
          SELECT '{_GROUP}','{_LOGIN}',TRUE,menu,language FROM res_user
          WHERE active AND login='{gh.ACCOUNTS["front"]}';
        INSERT INTO "res_user-res_group" ("user","group")
          SELECT u.id,g.id FROM res_user u CROSS JOIN res_group g
          WHERE u.login='{_LOGIN}' AND g.name='{_GROUP}';
        INSERT INTO ir_model_access(model,"group",active,perm_read,perm_create,perm_write,perm_delete)
          SELECT m.id,g.id,TRUE,TRUE,FALSE,FALSE,FALSE FROM ir_model m CROSS JOIN res_group g
          WHERE g.name='{_GROUP}' AND m.model='gnuhealth.appointment';
        DO $$ BEGIN
          IF to_regclass('public."ir_ui_menu-res_group"') IS NOT NULL THEN
            WITH RECURSIVE paths(id,parent) AS (
              SELECT id,parent FROM ir_ui_menu WHERE lower(name)='appointments'
              UNION SELECT m.id,m.parent FROM ir_ui_menu m JOIN paths p ON m.id=p.parent
            )
            INSERT INTO "ir_ui_menu-res_group"(menu,"group")
              SELECT p.id,g.id FROM paths p CROSS JOIN res_group g
              WHERE g.name='{_GROUP}' AND EXISTS
                (SELECT 1 FROM "ir_ui_menu-res_group" x WHERE x.menu=p.id);
          END IF;
        END $$;
        CREATE TEMP TABLE mixed_bookings(k text,who text,staff text,lo timestamp,hi timestamp,stage text) ON COMMIT DROP;
        INSERT INTO mixed_bookings VALUES {entries};
        INSERT INTO party_party(code,ref,name,is_patient,is_person,active)
          SELECT DISTINCT who,who,who,TRUE,TRUE,TRUE FROM mixed_bookings ORDER BY who;
        INSERT INTO gnuhealth_patient(party,active)
          SELECT id,TRUE FROM party_party WHERE code IN (SELECT who FROM mixed_bookings) ORDER BY code;
        INSERT INTO party_party(code,ref,name,is_healthprof,is_person,active)
          SELECT DISTINCT staff,staff,staff,TRUE,TRUE,TRUE FROM mixed_bookings ORDER BY staff;
        INSERT INTO gnuhealth_healthprofessional(party,institution,code,active)
          SELECT id,(SELECT min(id) FROM gnuhealth_institution),code,TRUE
            FROM party_party WHERE code IN (SELECT staff FROM mixed_bookings) ORDER BY code;
        INSERT INTO gnuhealth_appointment
          (name,patient,healthprof,institution,appointment_date,appointment_date_end,state)
          SELECT s.k,p.id,d.id,d.institution,s.lo-interval '8 hours',s.hi-interval '8 hours',s.stage
          FROM mixed_bookings s JOIN party_party a ON a.code=s.who JOIN gnuhealth_patient p ON p.party=a.id
          JOIN gnuhealth_healthprofessional d ON d.code=s.staff ORDER BY s.k;
        {base._LOCK}
        COMMIT;"""


def _source(series):
    # Local timestamps are checked for exact second precision before use.
    return f"""SELECT b.id,b.name AS booking,p.code AS patient,d.code AS doctor,
             to_char(b.appointment_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS stamp,
             to_char(b.appointment_date_end+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS finishes,
             CASE WHEN b.state='center_cancelled' THEN 'cancelled' ELSE b.state END AS state
        FROM gnuhealth_appointment b
        JOIN gnuhealth_patient a ON a.id=b.patient AND a.active
        JOIN party_party p ON a.party=p.id AND p.is_patient AND p.active AND p.ref=p.code AND p.name=p.code
        JOIN gnuhealth_healthprofessional h ON h.id=b.healthprof AND h.active AND h.institution=b.institution
        JOIN party_party d ON d.id=h.party AND d.is_healthprof AND d.active AND d.code=h.code
            AND d.ref=d.code AND d.name=d.code
        WHERE b.name LIKE '{series}%' AND b.institution=(SELECT min(id) FROM gnuhealth_institution)
          AND b.appointment_date=date_trunc('second',b.appointment_date)
          AND b.appointment_date_end=b.appointment_date+interval '30 minutes'
          AND b.state IN ('confirmed','center_cancelled')"""


class Reader(ward.Reader):
    roles, tasks = (ROLE,), TASKS
    login, group = _LOGIN, _GROUP
    make_scope, make_rows, desk_class = staticmethod(_scope), staticmethod(events.events), ui.Desk

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def _precheck(self):
        people = sorted({r[k] for r in self.make_rows(self.profile) for k in ("patient", "doctor")})
        ids = ",".join(map(ward._literal, people))
        prefix = events.series(self.profile)
        day = events.query(self.task, self.profile)["date"]
        flags = self._sql(f"""SELECT
           NOT EXISTS(SELECT 1 FROM res_user WHERE login='{self.login}'),
           NOT EXISTS(SELECT 1 FROM res_group WHERE name='{self.group}'),
           (SELECT count(*) FROM res_user WHERE login='{gh.ACCOUNTS["front"]}' AND active)=1,
           (SELECT count(*) FROM ir_model WHERE model='gnuhealth.appointment')=1,
           EXISTS(SELECT 1 FROM gnuhealth_institution),
           NOT EXISTS(SELECT 1 FROM party_party WHERE code IN ({ids}) OR name IN ({ids}) OR ref IN ({ids})),
           NOT EXISTS(SELECT 1 FROM gnuhealth_healthprofessional WHERE code IN ({ids})),
           NOT EXISTS(SELECT 1 FROM gnuhealth_appointment WHERE name LIKE '{prefix}%'
              OR (appointment_date+interval '8 hours')::date BETWEEN DATE '{day}' AND DATE '{day}'+1)""")
        require(flags == "|".join(["t"] * 8), "booking_scope_collision")

    def _seed_sql(self):
        return _seed(self.profile)

    def _readonly(self):
        uid = self.users[ROLE]
        self._booking_gate = "grant_query"
        checks = self._sql(f"""WITH actor AS (
            SELECT a.*,m.model AS alias FROM ir_model_access a JOIN ir_model m ON a.model=m.id
            WHERE a.active AND a."group" IN
                (SELECT "group" FROM "res_user-res_group" WHERE "user"={uid}))
            SELECT NOT is_called,
                (SELECT count(*)=1 AND bool_and(alias='gnuhealth.appointment' AND perm_read
                    AND NOT perm_create AND NOT perm_write AND NOT perm_delete) FROM actor),
                NOT EXISTS(SELECT 1 FROM ir_model_access a JOIN ir_model m ON a.model=m.id
                    WHERE a.active AND a."group" IS NULL AND m.model !~ '^(ir|res)[.]'
                    AND (a.perm_create OR a.perm_write OR a.perm_delete))
            FROM s017_attempts""")
        for value, label in zip(checks.split("|"), ("attempts", "grants", "public_grants"), strict=True):
            if value != "t":
                self._booking_gate = label
                if label == "public_grants":
                    # Classify the failure, never print native model names.
                    # The gate stays closed for every nonempty category.
                    hits = self._sql("""WITH broad AS (
                        SELECT m.model AS name FROM ir_model_access a JOIN ir_model m ON a.model=m.id
                        WHERE a.active AND a."group" IS NULL AND m.model !~ '^(ir|res)[.]'
                          AND (a.perm_create OR a.perm_write OR a.perm_delete))
                        SELECT bool_or(name='gnuhealth.appointment'),
                            bool_or(name LIKE 'gnuhealth.%'),bool_or(name LIKE 'party.%'),
                            bool_or(name LIKE 'calendar.%'),
                            bool_or(name !~ '^(gnuhealth|party|calendar)[.]')
                        FROM broad""").split("|")
                    if hits == ["f", "t", "f", "f", "f"]:
                        # Do not infer which clinical resource was hit. Distinguish
                        # rows in scope from unrelated modules or wizard contexts.
                        affected = self._sql("""WITH broad AS (
                            SELECT m.model AS name FROM ir_model_access a JOIN ir_model m ON a.model=m.id
                            WHERE a.active AND a."group" IS NULL AND m.model LIKE 'gnuhealth.%'
                              AND (a.perm_create OR a.perm_write OR a.perm_delete))
                            SELECT bool_or(name LIKE 'gnuhealth.appointment%'),
                                bool_or(name IN ('gnuhealth.patient','gnuhealth.healthprofessional',
                                    'gnuhealth.institution','gnuhealth.specialty','gnuhealth.healthprofessional.specialty')),
                                bool_or(name LIKE 'gnuhealth.lab%'),bool_or(name LIKE 'gnuhealth.patient.%'),
                                bool_or(name LIKE 'gnuhealth.inpatient%'),
                                bool_or(to_regclass('public.'||quote_ident(replace(name,'.','_'))) IS NOT NULL),
                                bool_or(name LIKE '%.start' OR name LIKE '%.end' OR name LIKE '%.result'),
                                bool_or(name LIKE 'gnuhealth.healthprofessional%')
                            FROM broad""").split("|")
                        if len(affected) == 8 and all(v in ("t", "f") for v in affected):
                            kinds = (
                                "schedule",
                                "related",
                                "lab",
                                "chart",
                                "ward",
                                "table",
                                "wizard",
                                "provider",
                            )
                            self._booking_gate += "_clinical_" + (
                                "_".join(k for k, v in zip(kinds, affected) if v == "t") or "misc"
                            )
                            return False
                    if len(hits) == 5 and all(v in ("t", "f") for v in hits):
                        labels = ("appointment", "clinical", "party", "calendar", "misc")
                        self._booking_gate += "_" + "_".join(k for k, v in zip(labels, hits) if v == "t")
                return False
        self._booking_gate = "grant_pass"
        return True

    def _records(self):
        prefix = events.series(self.profile)
        source = _source(prefix)
        self._booking_gate = "projection"
        raw = json.loads(
            self._sql(f"""SELECT json_agg(x ORDER BY booking) FROM (
            SELECT id,booking,patient,doctor,stamp AS start,finishes AS "end",state FROM ({source}) t
        )x""")
        )
        self._booking_gate = "cohort_size"
        n = len(events.events(self.profile))
        require(
            type(raw) is list
            and len(raw) == n == len({r["id"] for r in raw})
            and self._sql(f"SELECT count(*) FROM gnuhealth_appointment WHERE name LIKE '{prefix}%'")
            == str(n),
            "booking_full_sql",
        )
        self._booking_gate = "clock_binding"
        self._witness = events.witness(self.profile, [{k: v for k, v in r.items() if k != "id"} for r in raw])

        def fetch(sql):
            return [row.split("|") for row in self._sql(sql).splitlines()]

        self._booking_gate = "answer_sql"
        value = booking_sql.records(events.query(self.task, self.profile), source, fetch)
        self._booking_gate = "guard_scope"
        return value, raw

    def _serve(self, runtime, rows):
        config = self.service / "trytond.conf"
        config.write_text(
            f"[database]\nuri=postgresql:///\npath={self.service}\nlist=False\n"
            f"[web]\nroot={runtime / 'sao'}\n[bus]\nallow_subscribe=False\n"
        )
        station = self.service / "station.py"
        shutil.copyfile(_SERVER, station)
        for path in (config, station):
            path.chmod(0o400)
            self._assign(path)
        port = self.service / "port"
        secret = self.secrets[ROLE] = secrets.token_urlsafe(30)
        data = json.dumps(
            dict(
                login=self.login,
                password=secret,
                uid=self.users[ROLE],
                cohort=[r["id"] for r in rows],
                database=gh.DB,
            )
        ).encode()
        env = self.env | {
            "LD_LIBRARY_PATH": str(runtime / "lib"),
            "PYTHONPATH": str(runtime / "site-packages"),
        }
        self.app = self._start([gh.HOST_PYTHON, "-BS", station, config, port, self.audit], data=data, env=env)
        self.port = gh._wait(lambda: self._web_port(port), "booking_wsgi", 100)

    def reset(self):
        self._booking_gate = None
        try:
            super().reset()
        except EpisodeError as exc:
            if str(exc) == "ward_binding" and self._booking_gate:
                raise EpisodeError("booking_binding_" + self._booking_gate) from None
            raise
        require("gnuhealth_appointment" in self.tables, "booking_guard")
        self.initial = fingerprint([self.initial, VERSION, BASIS, self._witness])

    def _session(self):
        log = self.audit.read_text().splitlines()
        require(
            log and set(log) <= {"login", "actor_change", "cohort", "booking_read", "mutation"},
            "booking_receipts",
        )
        role = (
            self.role == ROLE
            and log[0] == "login"
            and log.count("login") == 1
            and "actor_change" not in log
            and "cohort" in log
            and "booking_read" in log
            and self._actor() == self.users[ROLE]
            and self._sql("SELECT count(*) FROM ir_session") == str(int(self.old_sessions) + 1)
        )
        return role, "mutation" not in log

    def reference(self, perform):
        require(self.screen is not None, "booking_no_session")
        return self.desk.read(perform, events.query(self.task, self.profile))

    def verify(self):
        self._witness = None
        result = super().verify()
        require(self._witness, "booking_independent_sql")
        return dict(result, events_sha256=self._witness)
