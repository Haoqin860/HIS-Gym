"""Retime a single GNU Health appointment on its original row.

Reuse the appointment login and the read/write audit listener. The SQL
observer admits exactly one update to the two native calendar fields.
"""

from __future__ import annotations

import json

from pilot.runner import EpisodeError

from . import booking_gnuhealth as booking
from . import cancellation_gnuhealth as session
from . import reschedule_events as events
from . import reschedule_gnuhealth_ui as ui
from . import ward_gnuhealth as ward
from .common import fingerprint, require

VERSION, TASKS, ROLE, BASIS, START = events.VERSION, events.TASKS, events.ROLE, events.BASIS, events.START
_LOGIN = session.gh.ACCOUNTS[ROLE]
_LOCK = session._LOCK


def _utc(q, key):
    return "TIMESTAMP " + ward._literal(q[key]) + " - interval '8 hours'"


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
    target = ward._literal(events.query(events.RETIME, p)["booking"])
    q = events.query(events.RETIME, p)
    # No grant, menu, role or user creation. Preserve the stock access model.
    # Only this clone can change an appointment. A separate trace checks each
    # such change, including reversals and rejected transactions.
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
        CREATE TABLE ir_retime_events(safe boolean NOT NULL);
        CREATE SEQUENCE ir_retime_writes;
        CREATE FUNCTION audit_retime() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE permitted boolean := FALSE;
        BEGIN
            PERFORM nextval('ir_retime_writes');
            IF TG_OP='UPDATE' THEN
                permitted:=OLD.name={target} AND OLD.state='confirmed' AND NEW.state='confirmed'
                    AND OLD.appointment_date={_utc(q, "start")} AND OLD.appointment_date_end={_utc(q, "end")}
                    AND NEW.appointment_date={_utc(q, "new_start")} AND NEW.appointment_date_end={_utc(q, "new_end")}
                    AND NEW.write_uid=(SELECT id FROM res_user WHERE login='{_LOGIN}' AND active)
                    AND NEW.write_date IS NOT NULL
                    AND (to_jsonb(OLD)-'appointment_date'-'appointment_date_end'-'write_date'-'write_uid')=
                        (to_jsonb(NEW)-'appointment_date'-'appointment_date_end'-'write_date'-'write_uid');
            END IF;
            INSERT INTO ir_retime_events VALUES (coalesce(permitted,FALSE));
            RETURN NULL;
        END $$;
        CREATE TRIGGER retime_audit AFTER INSERT OR UPDATE OR DELETE ON gnuhealth_appointment
            FOR EACH ROW EXECUTE FUNCTION audit_retime();
        CREATE TRIGGER retime_truncate BEFORE TRUNCATE ON gnuhealth_appointment
            FOR EACH STATEMENT EXECUTE FUNCTION s017_reject();
        COMMIT;"""


def assess(*, authorized, preserved, clean, opened, history, attempts, applied, safe, writes, moved, free):
    transition = attempts == applied == writes == 1 and safe
    untouched = attempts == applied == writes == 0
    return dict(
        authorized=authorized,
        preserved=preserved,
        scope_safe=clean and (transition or untouched),
        opened=opened,
        history=history,
        transition=transition,
        moved=moved,
        released=free,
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
        require(flags == "|".join(["t"] * 6), "retime_collision")

    def _seed_sql(self):
        return _seed(self.profile)

    def _audit_intact(self):
        return (
            self._sql("""SELECT NOT is_called,
            EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='gnuhealth_appointment'::regclass
                AND tgname='retime_audit' AND tgenabled='O' AND tgtype=29
                AND tgfoid='audit_retime()'::regprocedure),
            EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='gnuhealth_appointment'::regclass
                AND tgname='retime_truncate' AND tgenabled='O' AND tgtype=34
                AND tgfoid='s017_reject()'::regprocedure)
           FROM s017_attempts""")
            == "t|t|t"
        )

    def _readonly(self):
        self.gate = "grants"
        if not self._grant():
            return False
        self.gate = "guard"
        return self._audit_intact() and self._sql("SELECT NOT is_called FROM ir_retime_writes") == "t"

    def _appointments(self):
        return self._sql(f"""SELECT encode(sha256(convert_to(string_agg(payload,'' ORDER BY id),'UTF8')),'hex') FROM (
            SELECT id,CASE WHEN id={self.target_id} THEN (to_jsonb(b)-'appointment_date'-'appointment_date_end'-'write_uid'-'write_date')::text
                           ELSE to_jsonb(b)::text END AS payload FROM gnuhealth_appointment b) all_rows""")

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
            "retime_coverage",
        )
        self.original = [{k: v for k, v in r.items() if k != "id"} for r in raw]
        self.witness = events.witness(self.profile, self.original)
        self.target_id = next(r["id"] for r in raw if r["booking"] == self.request["booking"])
        self.before = self._appointments()
        require(len(self.before) == 64, "retime_original")
        return self.original, raw

    def reset(self):
        self.gate = None
        try:
            ward.Reader.reset(self)
        except EpisodeError as exc:
            if str(exc) == "ward_binding" and self.gate:
                raise EpisodeError("retime_binding_" + self.gate) from None
            raise
        self.opened = False
        self.initial = fingerprint([self.initial, VERSION, BASIS, self.witness])

    def reference(self, perform, negative):
        require(self.screen is not None, "retime_session")
        result = self.desk.retime(perform, self.request, negative)
        self._inspect()
        return result and self.opened

    def verify(self):
        require(self.initial and self.screen and self.role == ROLE, "retime_order")
        self._inspect()
        role, clean = self._session()
        log = self.audit.read_text().splitlines()
        require(self._scope() == self.tables, "retime_schema")
        uid = self.users[ROLE]
        key = ward._literal(self.request["booking"])
        q = self.request
        counts = self._sql(f"""SELECT
            (SELECT CASE WHEN is_called THEN last_value ELSE 0 END FROM ir_retime_writes),
            (SELECT count(*) FROM ir_retime_events),
            (SELECT coalesce(bool_and(safe),FALSE) FROM ir_retime_events),
            count(*)=1 AND coalesce(bool_and(b.state='confirmed'),FALSE),
            coalesce(bool_and(b.appointment_date={_utc(q, "new_start")}
                AND b.appointment_date_end={_utc(q, "new_end")}
                AND b.write_uid={uid} AND b.write_date IS NOT NULL
                AND NOT EXISTS(SELECT 1 FROM gnuhealth_appointment other
                    WHERE other.id<>b.id AND (other.healthprof=b.healthprof OR other.patient=b.patient)
                    AND other.appointment_date<b.appointment_date_end AND other.appointment_date_end>b.appointment_date
                    AND other.state NOT IN ('center_cancelled','user_cancelled','no_show','free'))),FALSE),
            coalesce(bool_and(NOT EXISTS(SELECT 1 FROM gnuhealth_appointment other
                WHERE other.healthprof=b.healthprof AND other.institution=b.institution
                AND other.appointment_date<{_utc(q, "end")} AND other.appointment_date_end>{_utc(q, "start")}
                AND other.state NOT IN ('center_cancelled','user_cancelled','no_show','free'))),FALSE)
            FROM gnuhealth_appointment b WHERE b.name={key} AND b.id={self.target_id}""").split("|")
        attempts, applied, safe, history, moved, free = counts
        facts = assess(
            authorized=role and self._grant(),
            preserved=self._snapshot() == self.baseline and self.before == self._appointments(),
            clean=clean and self._audit_intact(),
            opened=self.opened and "target_read" in log,
            history=history == "t",
            attempts=int(attempts),
            applied=int(applied),
            safe=safe == "t",
            writes=log.count("write"),
            moved=moved == "t",
            free=free == "t",
        )
        return dict(
            facts,
            initial=self.original,
            tables=len(self.tables) + 1,
            activity=fingerprint([log, counts, facts]),
        )
