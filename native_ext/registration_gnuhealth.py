"""Count newly created GNU Health patient records with the site's existing doctor."""

import json
import secrets
import shutil
from pathlib import Path

from pilot.runner import EpisodeError, dimensions

from . import clinic_gnuhealth as clinic
from . import clinic_gnuhealth_data as data
from . import registration_events as events
from . import registration_gnuhealth_ui as ui
from .common import fingerprint, require

VERSION, TASKS, START, ROLE, BASIS = events.VERSION, events.TASKS, events.START, events.ROLE, events.BASIS
gh, _LOGIN = clinic.gh, clinic._LOGIN
_SERVER = Path(__file__).with_name("registration_gnuhealth_server.py")


def seed(profile, uid):
    require(type(uid) is int and uid > 1, "registration_actor")
    values = []
    for r in events.events(profile):
        values.append(
            "("
            + ",".join(
                map(
                    data.literal,
                    (
                        r["patient"],
                        r["name"],
                        r["birthday"],
                        r["gender"].lower(),
                        r["created"],
                        r["modified"],
                    ),
                )
            )
            + ")"
        )
    # The person exists before the patient. Only the latter's creation
    # time counts. Do not infer creation from the last edit.
    return f"""BEGIN;
    CREATE TEMP TABLE entrants(patient text,name text,dob date,gender text,opened timestamp,updated timestamp) ON COMMIT DROP;
    INSERT INTO entrants VALUES {",".join(values)};
    INSERT INTO party_party(code,ref,name,is_patient,is_person,active,gender,dob,create_date,create_uid)
       SELECT patient,patient,name,TRUE,TRUE,TRUE,gender,dob,opened-interval '30 days 8 hours',{uid}
       FROM entrants ORDER BY patient;
    INSERT INTO gnuhealth_patient(party,active,create_date,write_date,create_uid,write_uid)
       SELECT a.id,TRUE,e.opened-interval '8 hours',e.updated-interval '8 hours',{uid},{uid}
       FROM entrants e JOIN party_party a ON a.code=e.patient ORDER BY e.patient;
    DELETE FROM ir_session;
    UPDATE res_user SET password_hash=NULL,password_reset=NULL,password_reset_expire=NULL;
    UPDATE ir_model_access a SET perm_create=FALSE,perm_write=FALSE,perm_delete=FALSE
      FROM ir_model m WHERE m.id=a.model AND m.model !~ '^(ir|res)[.]';
    {data._LOCK}
    COMMIT;"""


def project(profile, rows):
    n = len(rows)
    require(
        n
        == len({r["id"] for r in rows})
        == len({r["party"] for r in rows})
        == len({r["patient"] for r in rows})
        and all(r["integrity"] is True for r in rows),
        "registration_integrity",
    )
    observed = [
        {k: r[k] for k in ("patient", "name", "birthday", "gender", "created", "modified")} for r in rows
    ]
    stamp = events.witness(profile, observed)
    q = events.query(events.PATIENT, profile)
    return stamp, dict(
        start=q["start"],
        through=q["through"],
        rows=[dict(patient=r["patient"], day=r["created"][:10], gender=r["gender"]) for r in rows],
    )


class Reader(clinic.Reader):
    def __init__(self, root, work, task, profile):
        super().__init__(root, work, clinic.COUNT, profile)
        require(ROLE == clinic.ROLE, "registration_actor")
        self.task = task
        self.query = events.query(task, profile)

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def _seed(self):
        codes = ",".join(data.literal(r["patient"]) for r in events.events(self.profile))
        require(
            self._sql(f"""SELECT count(*) FROM party_party WHERE name={data.literal(self.query["name"])}
                    OR code IN ({codes}) OR ref IN ({codes})""")
            == "0",
            "registration_collision",
        )
        self._sql(seed(self.profile, self.users[ROLE]))

    def _records(self):
        raw = json.loads(
            self._sql(f"""SELECT json_agg(x ORDER BY patient) FROM (
          SELECT p.id,a.id AS party,a.code AS patient,a.name,a.dob AS birthday,upper(a.gender) AS gender,
          a.code=a.ref AND p.active AND a.active AND a.is_patient AND a.is_person AND a.create_date<p.create_date AS integrity,
          to_char(p.create_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS created,
          to_char(p.write_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS modified
          FROM party_party a LEFT JOIN gnuhealth_patient p ON p.party=a.id
          WHERE a.name={data.literal(self.query["name"])}
        )x""")
        )
        self.seal, answer = project(self.profile, raw)
        return answer, raw

    def reset(self):
        super().reset()
        self.initial = fingerprint([VERSION, self.initial, self.seal])

    def _serve(self, runtime, raw):
        config = self.service / "trytond.conf"
        config.write_text(
            f"[database]\nuri=postgresql:///\npath={self.service}\nlist=False\n"
            f"[web]\nroot={runtime / 'sao'}\n[bus]\nallow_subscribe=False\n"
        )
        launcher = self.service / "station.py"
        shutil.copyfile(_SERVER, launcher)
        for path in (config, launcher):
            path.chmod(0o400)
            self._assign(path)
        port = self.service / "port"
        password = self.secrets[ROLE] = secrets.token_urlsafe(30)
        payload = json.dumps(
            dict(
                login=_LOGIN,
                password=password,
                uid=self.users[ROLE],
                cohort=[r["id"] for r in raw],
                masters=[m["party"] for m in raw],
                database=gh.DB,
            )
        )
        env = self.env | {
            "LD_LIBRARY_PATH": str(runtime / "lib"),
            "PYTHONPATH": str(runtime / "site-packages"),
        }
        self.app = self._start(
            [gh.HOST_PYTHON, "-BS", launcher, config, port, self.audit], data=payload.encode(), env=env
        )
        self.port = gh._wait(lambda: self._web_port(port), "clinic_gnu_wsgi", 100)

    def _session(self):
        events = self.audit.read_text().splitlines()
        require(
            events
            and set(events) <= {"login", "cohort", "patient_read", "master_read", "mutation", "actor_change"},
            "registration_receipts",
        )
        matched = (
            self.role == ROLE
            and events[0] == "login"
            and events.count("login") == 1
            and "cohort" in events
            and "patient_read" in events
            and "actor_change" not in events
            and self._actor() == self.users[ROLE]
            and self._sql("SELECT count(*) FROM ir_session") == "1"
        )
        return matched, "mutation" not in events

    def enter(self):
        require(self.initial is not None and self.role is None, "registration_order")
        stage = "login"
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
            # The reporting tree spreads date, specialty and state across 18 columns.
            self.gui.command("POST", "/window/rect", {"width": 1920, "height": 1050})
            send, click = self.gui.act, self.gui.click_on
            for selector, text in (("#database", gh.DB), ("#login", _LOGIN)):
                send(click(".login-dialog " + selector))
                send({"type": "type", "text": text})
            send(click(".login-dialog button[type='submit']"))
            send(click(".ask-dialog #ask-dialog-entry[type='password']"))
            send({"type": "type", "text": self.secrets.pop(ROLE)})
            send(click(".ask-dialog .modal-footer button.btn-primary"))
            click("#global-search-entry")
            self.role = ROLE
            stage = "list"
            self.desk = ui.Desk(self.gui, self.query, self.date_format, len(events.events(self.profile)))
            self.desk.open_list()
            stage = "handoff"
            require(
                self._session() == (True, True)
                and self._readonly()
                and not self._visible("login")
                and self._snapshot() == self.baseline,
                "registration_handoff",
            )
            self.screen = dimensions(gh.Adapter.observe(self))
        except EpisodeError:
            raise
        except Exception:
            raise EpisodeError("registration_" + stage) from None

    def reference(self, perform):
        require(self.screen, "registration_stage")
        return self.desk.read(perform)

    def verify(self):
        return dict(super().verify(), events_sha256=self.seal)
