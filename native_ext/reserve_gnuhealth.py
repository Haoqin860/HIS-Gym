"""Create one GNU Health appointment from the doctor's six-row queue.

Capture every booking mutation and require one native generated code. All
other business tables, appointments and previous cancellations are guarded.
"""

import json
import secrets
import shutil
from pathlib import Path

from pilot.runner import EpisodeError

from . import booking_gnuhealth as booking
from . import cancellation_gnuhealth as session
from . import reserve_events as events
from . import reserve_gnuhealth_ui as ui
from . import ward_gnuhealth as ward
from .common import fingerprint, require
from .reschedule_gnuhealth import _utc

_SERVER = Path(__file__).with_name("reserve_gnuhealth_server.py")
gh = session.gh
VERSION, TASKS, ROLE, BASIS, START = events.VERSION, events.TASKS, events.ROLE, events.BASIS, events.START
_LOGIN = session.gh.ACCOUNTS[ROLE]
_LOCK = session._LOCK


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
    q = events.query(events.RESERVE, p)
    return f"""BEGIN;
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
        {_LOCK}
        CREATE TABLE ir_reserve_events(appointment int NOT NULL, approved boolean NOT NULL);
        CREATE SEQUENCE ir_reserve_attempts;
        CREATE FUNCTION audit_reserve() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE permitted boolean := FALSE;
        BEGIN
            PERFORM nextval('ir_reserve_attempts');
            IF TG_OP='INSERT' THEN
                permitted:=NEW.state='confirmed' AND NEW.create_uid=(
                    SELECT id FROM res_user WHERE login='{_LOGIN}' AND active)
                    AND NEW.create_date IS NOT NULL AND length(trim(NEW.name))>0
                    AND NEW.appointment_date={_utc(q, "start")} AND NEW.appointment_date_end={_utc(q, "end")}
                    AND NEW.appointment_type='outpatient' AND NEW.visit_type='new' AND NEW.urgency='a'
                    AND NEW.patient=(SELECT p.id FROM gnuhealth_patient p JOIN party_party a ON p.party=a.id
                        WHERE a.code='{q["patient"]}' AND a.active AND p.active)
                    AND EXISTS(SELECT 1 FROM gnuhealth_healthprofessional d WHERE d.id=NEW.healthprof
                        AND d.code='{q["doctor"]}' AND d.active AND d.institution=NEW.institution)
                    AND coalesce(NEW.comments,'')=''
                    AND jsonb_strip_nulls(to_jsonb(NEW)-ARRAY['id','name','create_uid','create_date',
                       'patient','healthprof','institution','appointment_type','visit_type','appointment_date',
                       'appointment_date_end','urgency','state','comments'])='{{}}'::jsonb;
            END IF;
            INSERT INTO ir_reserve_events VALUES (
                CASE WHEN TG_OP='DELETE' THEN OLD.id ELSE NEW.id END,coalesce(permitted,FALSE));
            RETURN NULL;
        END $$;
        CREATE TRIGGER reserve_audit AFTER INSERT OR UPDATE OR DELETE ON gnuhealth_appointment
            FOR EACH ROW EXECUTE FUNCTION audit_reserve();
        CREATE TRIGGER reserve_truncate BEFORE TRUNCATE ON gnuhealth_appointment
            FOR EACH STATEMENT EXECUTE FUNCTION s017_reject();
        COMMIT;"""


def assess(
    *,
    authorized,
    preserved,
    clean,
    attempts,
    applied,
    approved,
    creates,
    subject,
    resource,
    interval,
    unique,
    confirmed,
):
    transition = attempts == applied == creates == 1 and approved
    untouched = attempts == applied == creates == 0
    return dict(
        authorized=authorized,
        preserved=preserved,
        scope_safe=clean and (untouched or transition),
        transition=transition,
        subject=subject,
        resource=resource,
        interval=interval,
        unique=unique,
        confirmed=confirmed,
    )


class Reader(session.Reader):
    roles, tasks, login = (ROLE,), TASKS, _LOGIN
    make_scope, make_rows, desk_class = staticmethod(_scope), staticmethod(events.events), ui.Desk

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def _precheck(self):
        ids = ",".join(
            ward._literal(s)
            for s in sorted({r[k] for r in self.make_rows(self.profile) for k in ("patient", "doctor")})
        )
        self.request = events.query(self.task, self.profile)
        prefix = self.request["prefix"]
        day = self.request["start"][:10]
        flags = self._sql(f"""SELECT
           (SELECT count(*) FROM res_user WHERE login='{self.login}' AND active AND id>1)=1,
           (SELECT count(*) FROM ir_model WHERE model='gnuhealth.appointment')=1,
           EXISTS(SELECT 1 FROM gnuhealth_institution),
           NOT EXISTS(SELECT 1 FROM party_party WHERE code IN ({ids}) OR name IN ({ids}) OR ref IN ({ids})),
           NOT EXISTS(SELECT 1 FROM gnuhealth_healthprofessional WHERE code IN ({ids})),
           NOT EXISTS(SELECT 1 FROM gnuhealth_appointment WHERE name LIKE '{prefix}%'
              OR (appointment_date+interval '8 hours')::date=DATE '{day}')""")
        require(flags == "|".join(["t"] * 6), "reserve_collision")

    def _seed_sql(self):
        return _seed(self.profile)

    def _grant(self):
        uid = self.users[ROLE]
        return (
            self._sql(f"""SELECT coalesce(bool_or(a.perm_read),false),coalesce(bool_or(a.perm_create),false)
            FROM ir_model_access a JOIN ir_model m ON m.id=a.model
            WHERE m.model='gnuhealth.appointment' AND a.active
                AND (a."group" IS NULL OR a."group" IN
                 (SELECT x."group" FROM "res_user-res_group" x JOIN res_group g ON g.id=x."group"
                  WHERE x."user"={uid} AND g.active))""")
            == "t|t"
        )

    def _audit_intact(self):
        return (
            self._sql("""SELECT NOT is_called,
            EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='gnuhealth_appointment'::regclass
                AND tgname='reserve_audit' AND tgenabled='O' AND tgtype=29
                AND tgfoid='audit_reserve()'::regprocedure),
            EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='gnuhealth_appointment'::regclass
                AND tgname='reserve_truncate' AND tgenabled='O' AND tgtype=34
                AND tgfoid='s017_reject()'::regprocedure)
           FROM s017_attempts""")
            == "t|t|t"
        )

    def _readonly(self):
        self.gate = "grants"
        if not self._grant():
            return False
        self.gate = "guard"
        return self._audit_intact() and self._sql("SELECT NOT is_called FROM ir_reserve_attempts") == "t"

    def _appointments(self):
        # Remove only a provably authorized new identifier. The old cohort
        # plus every other day and department must be byte-identical.
        return self._sql("""SELECT encode(sha256(convert_to(string_agg(to_jsonb(b)::text,'' ORDER BY id),'UTF8')),'hex')
            FROM gnuhealth_appointment b WHERE NOT EXISTS(
                SELECT 1 FROM ir_reserve_events a WHERE a.appointment=b.id AND a.approved)""")

    def _records(self):
        self.gate = "projection"
        prefix = self.request["prefix"]
        source = booking._source(prefix)
        raw = json.loads(
            self._sql(f"""SELECT json_agg(x ORDER BY booking) FROM (
            SELECT id,booking,patient,doctor,stamp AS start,finishes AS "end",state FROM ({source}) t)x""")
        )
        require(
            type(raw) is list
            and len(raw) == len({r["id"] for r in raw})
            and self._sql(f"SELECT count(*) FROM gnuhealth_appointment WHERE name LIKE '{prefix}%'")
            == str(len(raw)),
            "reserve_coverage",
        )
        self.original = [{k: v for k, v in r.items() if k != "id"} for r in raw]
        self.witness = events.witness(self.profile, self.original)
        self.before = self._appointments()
        require(len(self.before) == 64, "reserve_original")
        return self.original, raw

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
        self.port = gh._wait(lambda: self._web_port(port), "reserve_wsgi", 100)

    def reset(self):
        self.gate = None
        try:
            ward.Reader.reset(self)
        except EpisodeError as exc:
            if str(exc) == "ward_binding" and self.gate:
                raise EpisodeError("reserve_binding_" + self.gate) from None
            raise
        self.initial = fingerprint([self.initial, VERSION, BASIS, self.witness])

    def _session(self):
        log = self.audit.read_text().splitlines()
        require(
            log and set(log) <= {"login", "actor_change", "cohort", "booking_read", "mutation", "create"},
            "reserve_audit_log",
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

    def _inspect(self):
        # Initial list and session are witnessed by the listener. This task has
        # no existing target appointment that would have to be opened.
        pass

    def reference(self, perform, negative):
        require(self.screen is not None, "reserve_session")
        return self.desk.reserve(perform, self.request, negative)

    def verify(self):
        require(self.initial and self.screen and self.role == ROLE, "reserve_order")
        role, clean = self._session()
        log = self.audit.read_text().splitlines()
        require(self._scope() == self.tables, "reserve_schema")
        q, uid = self.request, self.users[ROLE]
        counts = self._sql(f"""WITH changed AS (SELECT DISTINCT appointment FROM ir_reserve_events)
        SELECT
            (SELECT CASE WHEN is_called THEN last_value ELSE 0 END FROM ir_reserve_attempts),
            (SELECT count(*) FROM ir_reserve_events),
            (SELECT coalesce(bool_and(approved),FALSE) FROM ir_reserve_events),
            count(*)=1 AND coalesce(bool_and(a.code='{q["patient"]}' AND a.active AND p.active),FALSE),
            count(*)=1 AND coalesce(bool_and(d.code='{q["doctor"]}' AND d.institution=b.institution AND d.active
                AND b.appointment_type='outpatient' AND b.visit_type='new' AND b.urgency='a'),FALSE),
            count(*)=1 AND coalesce(bool_and(b.appointment_date={_utc(q, "start")}
                AND b.appointment_date_end={_utc(q, "end")}),FALSE),
            count(*)=1 AND coalesce(bool_and(length(trim(b.name))>0 AND NOT EXISTS(
                SELECT 1 FROM gnuhealth_appointment other WHERE other.id<>b.id AND
                 (other.name=b.name OR ((other.healthprof=b.healthprof OR other.patient=b.patient)
                   AND other.appointment_date<b.appointment_date_end AND other.appointment_date_end>b.appointment_date
                   AND other.state NOT IN ('center_cancelled','user_cancelled','no_show','free'))))),FALSE),
            count(*)=1 AND coalesce(bool_and(b.state='confirmed' AND b.create_uid={uid} AND b.create_date IS NOT NULL),FALSE)
        FROM changed x JOIN gnuhealth_appointment b ON b.id=x.appointment
          LEFT JOIN gnuhealth_patient p ON p.id=b.patient LEFT JOIN party_party a ON a.id=p.party
          LEFT JOIN gnuhealth_healthprofessional d ON d.id=b.healthprof""").split("|")
        attempts, applied, approved, subject, resource, interval, unique, confirmed = counts
        facts = assess(
            authorized=role and self._grant(),
            preserved=self._snapshot() == self.baseline and self._appointments() == self.before,
            clean=clean and self._audit_intact(),
            attempts=int(attempts),
            applied=int(applied),
            approved=approved == "t",
            creates=log.count("create"),
            subject=subject == "t",
            resource=resource == "t",
            interval=interval == "t",
            unique=unique == "t",
            confirmed=confirmed == "t",
        )
        return dict(
            facts,
            initial=self.original,
            tables=len(self.tables) + 1,
            activity=fingerprint([log, counts, facts]),
        )
