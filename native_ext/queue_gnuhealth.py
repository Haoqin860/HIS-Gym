"""GNU Health. Original doctor in a disposable, business-read-only database."""

from __future__ import annotations

import json

from pilot.runner import EpisodeError, dimensions

from . import clinic_gnuhealth as clinic
from . import clinic_gnuhealth_data as data
from . import queue_events as events
from . import queue_gnuhealth_ui as ui
from .common import require

VERSION, ROLE, BASIS, TASKS = events.VERSION, events.ROLE, events.BASIS, events.TASKS
START = events.START
gh = clinic.gh


def seed(p):
    rows = events.events(p)
    values = []
    for r in rows:
        stage = {"checked_in": "checked_in", "closed": "done", "confirmed": "confirmed"}[r["queue"]]
        values.append(
            "("
            + ",".join(
                data.literal(v)
                for v in (
                    r["booking"],
                    r["patient"],
                    r["name"],
                    r["dob"],
                    r["doctor"],
                    stage,
                    r["booked"],
                    r["visit"],
                    r["started"],
                )
            )
            + ")"
        )
    return f"""BEGIN;
    CREATE TEMP TABLE start_queue(k text, who text, display text, dob date, staff text, stage text,
                    booked timestamp,visit text,started timestamp) ON COMMIT DROP;
    INSERT INTO start_queue VALUES {",".join(values)};
    INSERT INTO party_party(code,ref,name,is_patient,is_person,active,gender,dob)
       SELECT DISTINCT who,who,display,TRUE,TRUE,TRUE,'f',dob FROM start_queue ORDER BY who;
    INSERT INTO gnuhealth_patient(party,active)
       SELECT id,TRUE FROM party_party WHERE code IN (SELECT who FROM start_queue) ORDER BY code;
    INSERT INTO party_party(code,ref,name,is_healthprof,is_person,active)
       SELECT DISTINCT staff,staff,staff,TRUE,TRUE,TRUE FROM start_queue ORDER BY staff;
    INSERT INTO gnuhealth_healthprofessional(party,institution,code,active)
       SELECT id,(SELECT min(id) FROM gnuhealth_institution),code,TRUE
       FROM party_party WHERE code IN (SELECT staff FROM start_queue) ORDER BY code;
    INSERT INTO gnuhealth_appointment(name,patient,healthprof,institution,appointment_date,appointment_date_end,
                                      state,checked_in_date,appointment_type)
       SELECT s.k,p.id,d.id,d.institution,s.booked-interval '8 hours',s.booked-interval '7 hours 30 minutes',
          s.stage,CASE WHEN s.stage!='confirmed' THEN s.booked-interval '8 hours 4 minutes' END,'outpatient'
       FROM start_queue s JOIN party_party a ON a.code=s.who JOIN gnuhealth_patient p ON p.party=a.id
       JOIN gnuhealth_healthprofessional d ON d.code=s.staff ORDER BY s.k;
    INSERT INTO gnuhealth_patient_evaluation(code,patient,appointment,healthprof,institution,evaluation_start,
             evaluation_type,state,evaluation_endtime,signed_by,discharge_reason)
       SELECT s.visit,b.patient,b.id,b.healthprof,b.institution,s.started-interval '8 hours','outpatient',
          CASE WHEN s.stage='done' THEN 'done' ELSE 'in_progress' END,
          CASE WHEN s.stage='done' THEN s.started-interval '7 hours 40 minutes' END,
          CASE WHEN s.stage='done' THEN b.healthprof END,'home'
       FROM start_queue s JOIN gnuhealth_appointment b ON b.name=s.k WHERE s.visit IS NOT NULL ORDER BY s.visit;
    DELETE FROM ir_session;
    UPDATE res_user SET password_hash=NULL,password_reset=NULL,password_reset_expire=NULL;
    UPDATE ir_model_access a SET perm_create=FALSE,perm_write=FALSE,perm_delete=FALSE
         FROM ir_model m WHERE m.id=a.model AND m.model !~ '^(ir|res)[.]';
    {data._LOCK}
    COMMIT;"""


def project(series):
    return f"""SELECT json_agg(t ORDER BY t.booking) FROM (
       SELECT b.id AS aid,b.patient AS pid,b.healthprof AS did,a.id AS party,e.id AS eid,
         b.name AS booking,a.ref AS patient,a.name,to_char(a.dob,'YYYY-MM-DD') AS dob,d.code AS doctor,
         CASE b.state WHEN 'done' THEN 'closed' ELSE b.state END AS queue,
         to_char(b.appointment_date+interval '8 hours','YYYY-MM-DD HH24:MI') AS booked,
         e.code AS visit,to_char(e.evaluation_start+interval '8 hours','YYYY-MM-DD HH24:MI') AS started,
         CASE e.state WHEN 'in_progress' THEN 'open' WHEN 'done' THEN 'closed' ELSE e.state END AS state,
         (b.appointment_type='outpatient' AND b.appointment_date=date_trunc('minute',b.appointment_date)
          AND b.appointment_date_end=b.appointment_date+interval '30 minutes'
          AND ((b.state='confirmed' AND b.checked_in_date IS NULL)
            OR (b.state IN ('checked_in','done') AND b.checked_in_date=b.appointment_date-interval '4 minutes'))
          AND b.institution=d.institution AND p.active AND a.code=a.ref AND a.active AND d.active
          AND (e.id IS NULL OR (e.appointment=b.id AND e.patient=b.patient AND e.healthprof=d.id
             AND e.institution=b.institution AND e.evaluation_type='outpatient'
             AND e.evaluation_start=date_trunc('minute',e.evaluation_start) AND e.evaluation_start>b.appointment_date
             AND ((e.state='done' AND e.signed_by=b.healthprof AND e.evaluation_endtime=e.evaluation_start+interval '20 minutes')
               OR (e.state='in_progress' AND e.signed_by IS NULL AND e.evaluation_endtime IS NULL)))))
         AS valid
       FROM gnuhealth_appointment b JOIN gnuhealth_patient p ON b.patient=p.id
       JOIN party_party a ON p.party=a.id JOIN gnuhealth_healthprofessional d ON d.id=b.healthprof
       LEFT JOIN gnuhealth_patient_evaluation e ON e.appointment=b.id
       WHERE b.name LIKE '{series}%') t"""


def witness(p, rows):
    native = {"pid", "party", "aid", "eid", "did", "valid"}
    require(
        len(rows) == 8
        and all(r["valid"] is True for r in rows)
        and len({r["aid"] for r in rows}) == 8
        and len({r["eid"] for r in rows if r["eid"]}) == 6
        and all((r["eid"] is None) == (r["visit"] is None) for r in rows)
        and len({(r["pid"], r["patient"], r["party"]) for r in rows}) == 2
        and len({(r["did"], r["doctor"]) for r in rows}) == 3,
        "queue_native_links",
    )
    return events.witness(p, [{k: v for k, v in r.items() if k not in native} for r in rows])


class Reader(clinic.Reader):
    roles = (ROLE,)

    def __init__(self, root, work, task, profile):
        super().__init__(root, work, data.LINK, profile)
        self.query = events.query(task, profile)
        self.task, self.prefix = task, self.query["prefix"]
        self.seen = False

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def _seed(self):
        group = events.events(self.profile)
        ids = ",".join(sorted({data.literal(r[k]) for k in ("patient", "doctor") for r in group}))
        require(
            self._sql(f"""SELECT
            NOT EXISTS(SELECT 1 FROM party_party WHERE code IN ({ids}) OR ref IN ({ids})
                 OR name={data.literal(group[0]["name"])}),
            NOT EXISTS(SELECT 1 FROM gnuhealth_healthprofessional WHERE code IN ({ids})),
            NOT EXISTS(SELECT 1 FROM gnuhealth_appointment WHERE name LIKE '{self.query["series"]}%'),
            NOT EXISTS(SELECT 1 FROM gnuhealth_patient_evaluation WHERE code LIKE '{self.prefix}%'),
            EXISTS(SELECT 1 FROM gnuhealth_institution)""")
            == "t|t|t|t|t",
            "queue_collision",
        )
        self._sql(seed(self.profile))

    def _readonly(self):
        uid = self.users[ROLE]
        return (
            super()._readonly()
            and self._sql(f"""SELECT EXISTS(
           SELECT 1 FROM ir_model m WHERE m.model='gnuhealth.appointment' AND (
             NOT EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active)
             OR EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active AND a.perm_read
                AND (a."group" IS NULL OR a."group" IN (
                   SELECT "group" FROM "res_user-res_group" WHERE "user"={uid})))))""")
            == "t"
        )

    def _records(self):
        rows = json.loads(self._sql(project(self.query["series"])))
        self.event = witness(self.profile, rows)
        require(
            self._sql(f"""SELECT count(*) FROM gnuhealth_patient_evaluation
                   WHERE code LIKE '{self.prefix}%'""")
            == "6",
            "queue_complete",
        )
        # A separate reverse join is the sole answer source.
        expected = json.loads(
            self._sql(f"""SELECT json_build_object('booking',b.name,'queue',b.state,
                   'patient',a.ref,'visit',e.code,'backlink',linked.name,
                   'started',to_char(e.evaluation_start+interval '8 hours','YYYY-MM-DD HH24:MI'),
                   'state',CASE WHEN e.state='in_progress' THEN 'open' END)
            FROM gnuhealth_patient_evaluation e JOIN gnuhealth_appointment linked ON e.appointment=linked.id
            JOIN gnuhealth_appointment b ON e.appointment=b.id AND e.patient=b.patient
            JOIN gnuhealth_patient p ON p.id=e.patient JOIN party_party a ON a.id=p.party
            WHERE b.name='{self.query["booking"]}' AND b.state='checked_in' AND e.state='in_progress'
              AND e.evaluation_endtime IS NULL""")
        )
        visits = [dict(id=i) for i in sorted(r["eid"] for r in rows if r["eid"])]
        masters = [dict(id=i) for i in sorted({r["party"] for r in rows})]
        return expected, dict(visits=visits, masters=masters, rows=rows)

    def _session(self):
        log = self.audit.read_text().splitlines()
        require(
            log and set(log) <= {"login", "cohort", "master_read", "visit_read", "actor_change", "mutation"},
            "queue_actor_log",
        )
        valid = (
            self.role == ROLE
            and log[0] == "login"
            and log.count("login") == 1
            and "actor_change" not in log
            and self._actor() == self.users[ROLE]
            and self._sql("SELECT count(*) FROM ir_session") == "1"
        )
        return valid, "mutation" not in log

    def enter(self):
        require(self.initial is not None and self.role is None, "queue_order")
        phase = "login"
        try:
            profile = self.service / ROLE
            self._directory(profile)
            self.gui = gh._Firefox(
                self.driver,
                self.browser,
                profile,
                self.env | {"TZ": "Asia/Shanghai"},
                self.log,
                self.child,
                self.port,
            )
            self.gui.command("POST", "/window/rect", {"width": 1920, "height": 1050})
            send, click = self.gui.act, self.gui.click_on
            for selector, text in (("#database", gh.DB), ("#login", clinic._LOGIN)):
                send(click(".login-dialog " + selector))
                send(dict(type="type", text=text))
            send(click(".login-dialog button[type='submit']"))
            send(click(".ask-dialog #ask-dialog-entry[type='password']"))
            send(dict(type="type", text=self.secrets.pop(ROLE)))
            send(click(".ask-dialog .modal-footer button.btn-primary"))
            click("#global-search-entry")
            self.role = ROLE
            phase = "queue"
            self.seen = False
            self.desk = ui.Desk(self.gui, self.query, self.date_format)
            self.desk.open_list()
            require(
                self._session() == (True, True)
                and self._readonly()
                and not self._visible("login")
                and self._snapshot() == self.baseline,
                "queue_handoff",
            )
            self.screen = dimensions(gh.Adapter.observe(self))
        except EpisodeError:
            raise
        except Exception:
            raise EpisodeError("queue_gnu_" + phase) from None

    def observe(self):
        image = super().observe()
        if not self.seen and self.desk.active_booking() == self.query["booking"]:
            self.seen = True
        return image

    def reference(self, perform):
        return dict(expected=self.desk.read_link(perform), opened=True, current=True)

    def verify(self):
        proof = super().verify()
        expected = proof["records"]
        at_target = (
            self.seen
            and "visit_read" in self.audit.read_text().splitlines()
            and self.desk.active_visit() == expected["visit"]
        )
        return dict(
            proof,
            records=dict(expected=expected, opened=self.seen, current=at_target),
            events_sha256=self.event,
        )
