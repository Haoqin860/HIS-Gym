"""The lab reader, a four-order restore and separate SQL reconstruction."""

import hashlib
import json
import secrets
import shutil
from pathlib import Path

from pilot.runner import EpisodeError

from . import shortfall_events as e
from . import shortfall_gnuhealth_ui as ui
from . import ward_gnuhealth as ward
from .common import fingerprint, require

gh = ward.gh
VERSION, BASIS, ROLE, TASKS, START = e.VERSION, e.BASIS, e.ROLE, e.TASKS, e.START
_SERVER = Path(__file__).with_name("location_gnuhealth_server.py")
_TABLES = {
    "party_party",
    "gnuhealth_lab",
    "gnuhealth_lab_test_type",
    "gnuhealth_patient",
    "gnuhealth_patient_lab_test",
}
_MODELS = "('gnuhealth.patient.lab.test','gnuhealth.lab','gnuhealth.lab.test_type','gnuhealth.patient','party.party')"


def seed(p):
    obj = e.plan(p)
    k = obj["query"]["series"]
    values = ",".join(
        "("
        + str(r["item"])
        + ","
        + str(r["source"])
        + ","
        + str(r["group"])
        + ","
        + str(r["rank"])
        + ",'"
        + r["status"]
        + "')"
        for r in obj["rows"]
    )
    return f"""BEGIN;
    INSERT INTO party_party(code,ref,name,is_patient,is_person,active)
    SELECT '{k}-P'||i,'{k}-P'||i,'Synthetic Audit '||i,TRUE,TRUE,TRUE FROM (VALUES(1),(3)) v(i);
    INSERT INTO gnuhealth_patient(party,active)
    SELECT id,TRUE FROM party_party WHERE code IN ('{k}-P1','{k}-P3') ORDER BY code;
    WITH items(i,person,req,rnk,state) AS (VALUES {values})
    INSERT INTO gnuhealth_patient_lab_test(test_type,date,patient_id,request,state,source_type,comment)
    SELECT t.id,TIMESTAMP '{obj["date"]} 09:00:00',p.id,v.req,v.state,'patient','{k}-L'||v.i
    FROM items v JOIN party_party a ON a.code='{k}-P'||v.person
      JOIN gnuhealth_patient p ON p.party=a.id
      CROSS JOIN LATERAL (SELECT id FROM gnuhealth_lab_test_type WHERE active
       ORDER BY id OFFSET v.rnk LIMIT 1) t ORDER BY v.i;
    INSERT INTO gnuhealth_lab(test,patient,request_order,name,date_requested,source_type,state)
      SELECT test_type,patient_id,request,'{k}-RESULT-'||request,date,'patient','done'
      FROM gnuhealth_patient_lab_test WHERE comment LIKE '{k}-L%' AND state='tested' ORDER BY id;
    DELETE FROM ir_session;
    UPDATE res_user SET password_hash=NULL,password_reset=NULL,password_reset_expire=NULL;
    UPDATE ir_model_access a SET perm_create=FALSE,perm_write=FALSE,perm_delete=FALSE
      FROM ir_model m WHERE m.id=a.model AND m.model !~ '^(ir|res)[.]';
    {ward.base._LOCK}
    COMMIT;"""


def projection(rows, reports, profile):
    obj = e.plan(profile)
    prefix = obj["query"]["series"]
    require(
        type(rows) is list and len(rows) == 4 and type(reports) is list and len(reports) == 2,
        "shortfall_counts",
    )
    orders = []
    for r, i in zip(rows, obj["rows"], strict=True):
        person = i["source"]
        require(
            type(r["id"]) is int
            and r["id"] > 0
            and r["ok"] is True
            and r["marker"] == prefix + "-L" + str(i["item"])
            and r["request"] == i["group"]
            and r["state"] == i["status"]
            and r["rank"] == i["rank"]
            and r["code"] == prefix + f"-P{person}"
            and r["patient"] == f"Synthetic Audit {person}"
            and r["date"] == obj["date"] + " 09:00:00",
            "shortfall_order",
        )
        orders.append([str(i["group"]), r["patient"], r["test"], r["state"], str(r["id"])])
    require(
        len({r["id"] for r in rows}) == 4
        and len({(r["pid"], r["code"]) for r in rows}) == 2
        and len({(r["tid"], r["test"], r["rank"]) for r in rows}) == 2
        and len({r["test"] for r in rows}) == 2,
        "shortfall_keys",
    )
    done = []
    for m in reports:
        require(
            m["ok"] is True
            and m["name"] == prefix + "-RESULT-" + str(m["request"])
            and m["state"] == "done"
            and len(
                [
                    r
                    for r in rows
                    if r["state"] == "tested"
                    and all(m[k] == r[k] for k in ("pid", "request", "tid", "test", "patient", "date"))
                ]
            )
            == 1,
            "shortfall_report",
        )
        done.append([str(m["request"]), m["patient"], m["test"], m["name"]])
    require(len({m["id"] for m in reports}) == len({r[3] for r in done}) == 2, "shortfall_report_keys")
    return dict(orders=sorted(orders), reports=sorted(done))


class Reader(ward.Reader):
    roles, tasks = (ROLE,), TASKS
    login = "dxqa_lab"
    desk_class = ui.Desk
    make_rows = staticmethod(lambda p: e.plan(p)["rows"])
    make_scope = staticmethod(e.query)

    def instruction(self):
        return e.instruction(self.task, self.profile)

    def _precheck(self):
        k, group = self.query["series"], int(self.query["group"])
        require(e.plan(self.profile)["site"] == self.site, "shortfall_site")
        require(
            self._sql(f"""SELECT NOT EXISTS(SELECT 1 FROM party_party WHERE
            name IN ('Synthetic Audit 1','Synthetic Audit 3') OR code LIKE '{k}-%' OR ref LIKE '{k}-%'),
            NOT EXISTS(SELECT 1 FROM gnuhealth_patient_lab_test WHERE
            request BETWEEN {group} AND {group + 2} OR comment LIKE '{k}-L%'),
            NOT EXISTS(SELECT 1 FROM gnuhealth_lab WHERE name LIKE '{k}-%'
            OR request_order BETWEEN {group} AND {group + 2}),
            (SELECT count(*)>=2 FROM gnuhealth_lab_test_type WHERE active)""")
            == "t|t|t|t",
            "shortfall_collision",
        )

    def _seed_sql(self):
        return seed(self.profile)

    def _records(self):
        k, group = self.query["series"], int(self.query["group"])
        rows = json.loads(
            self._sql(f"""SELECT json_agg(s ORDER BY s.marker) FROM (
            SELECT x.id,x.request,x.comment AS marker,x.state,x.test_type AS tid,x.patient_id AS pid,
              t.name AS test,a.name AS patient,a.code,to_char(x.date,'YYYY-MM-DD HH24:MI:SS') AS date,
              (SELECT count(*) FROM gnuhealth_lab_test_type WHERE id<t.id AND active) AS rank,
              (a.is_person AND a.is_patient AND a.active AND p.active AND a.code=a.ref AND t.active
               AND x.source_type='patient' AND (SELECT count(*)=1 FROM party_party WHERE name=a.name)
               AND (SELECT count(*)=1 FROM gnuhealth_lab_test_type WHERE name=t.name)) AS ok
            FROM gnuhealth_patient_lab_test x LEFT JOIN gnuhealth_lab_test_type t ON x.test_type=t.id
            LEFT JOIN gnuhealth_patient p ON p.id=x.patient_id LEFT JOIN party_party a ON a.id=p.party
            WHERE x.request BETWEEN {group} AND {group + 2} OR x.comment LIKE '{k}-L%'
               OR a.code LIKE '{k}-P%') s""")
        )
        reports = json.loads(
            self._sql(f"""SELECT json_agg(s ORDER BY s.name) FROM (
            SELECT x.id,x.request_order AS request,x.name,x.state,x.test AS tid,x.patient AS pid,
              t.name AS test,a.name AS patient,to_char(x.date_requested,'YYYY-MM-DD HH24:MI:SS') AS date,
              (a.active AND p.active AND t.active AND x.source_type='patient') AS ok
            FROM gnuhealth_lab x LEFT JOIN gnuhealth_lab_test_type t ON x.test=t.id
            LEFT JOIN gnuhealth_patient p ON p.id=x.patient LEFT JOIN party_party a ON a.id=p.party
            WHERE x.request_order BETWEEN {group} AND {group + 2} OR x.name LIKE '{k}-%'
               OR a.code LIKE '{k}-P%') s""")
        )
        answer = projection(rows, reports, self.profile)
        self._witness = fingerprint(e.plan(self.profile))
        return answer, rows

    def _actor(self):
        uid = self._sql(f"""SELECT u.id FROM res_user u WHERE u.login='{self.login}' AND u.active AND u.id>1
          AND EXISTS(SELECT 1 FROM "res_user-res_group" x JOIN res_group g ON g.id=x."group"
                     WHERE x."user"=u.id AND g.active)
          AND NOT EXISTS(SELECT 1 FROM "res_user-res_group" x JOIN res_group g ON g.id=x."group"
              WHERE x."user"=u.id AND g.active AND lower(g.name) IN
                    ('administrator','administrators','admin','administration'))""")
        require(uid.isdecimal() and int(uid) > 1, "shortfall_actor")
        return int(uid)

    def _readonly(self):
        return (
            self._sql(f"""SELECT NOT is_called,
          NOT EXISTS(SELECT 1 FROM ir_model_access a JOIN ir_model m ON m.id=a.model
            WHERE a.active AND m.model !~ '^(ir|res)[.]'
            AND (a.perm_create OR a.perm_write OR a.perm_delete)),
          (SELECT count(*)=5 FROM ir_model m WHERE m.model IN {_MODELS} AND (
            NOT EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active)
            OR EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active AND a.perm_read
              AND (a."group" IS NULL OR a."group" IN (
                SELECT "group" FROM "res_user-res_group" WHERE "user"={self.users[ROLE]})))))
          FROM s017_attempts""")
            == "t|t|t"
        )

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
                model="gnuhealth.patient.lab.test",
                cohort=sorted({r["id"] for r in rows}),
                database=gh.DB,
            )
        ).encode()
        env = self.env | {
            "LD_LIBRARY_PATH": str(runtime / "lib"),
            "PYTHONPATH": str(runtime / "site-packages"),
        }
        self.app = self._start([gh.HOST_PYTHON, "-BS", station, config, port, self.audit], data=data, env=env)
        self.port = gh._wait(lambda: self._web_port(port), "shortfall_wsgi", 100)

    def _list_diagnostics(self):
        # Fixed categories only. Preserve the original gate on all other failures.
        if self.role != ROLE or not self.audit.is_file():
            return
        events = self.audit.read_text().splitlines()
        if "login" not in events or "actor_change" in events:
            raise EpisodeError("gnu_shortfall_login")
        if "mutation" in events or not self._readonly():
            raise EpisodeError("gnu_shortfall_readonly")
        if self._sql("SELECT count(*) FROM ir_session") != "1":
            raise EpisodeError("gnu_shortfall_session_count")
        if self._snapshot() != self.baseline:
            raise EpisodeError("gnu_shortfall_protected")
        if "location_read" in events and "cohort" not in events:
            raise EpisodeError("gnu_shortfall_scope_read")

    def reset(self):
        self.trace = []
        super().reset()
        require(_TABLES <= set(self.tables), "shortfall_table_coverage")
        # The isolated read-only laboratory has no pre-existing sessions.
        require(self._sql("SELECT count(*) FROM ir_session") == "0", "shortfall_stale_session")
        self.initial = fingerprint([self.initial, VERSION, BASIS, self._witness])

    def _session(self):
        log = self.audit.read_text().splitlines()
        require(
            log and set(log) <= {"login", "actor_change", "cohort", "location_read", "mutation"},
            "shortfall_receipts",
        )
        role = (
            self.role == ROLE
            and log[0] == "login"
            and log.count("login") == 1
            and "actor_change" not in log
            and "cohort" in log
            and "location_read" in log
            and self._actor() == self.users[ROLE]
            and self._sql("SELECT count(*) FROM ir_session") == "1"
        )
        return role, "mutation" not in log

    def observe(self):
        before = self.desk.visible()
        png = super().observe()
        after = self.desk.visible()
        self.trace.append(
            dict(sha256=hashlib.sha256(png).hexdigest(), visible=before if before == after else None)
        )
        return png

    def reference(self, perform):
        require(self.screen is not None, "shortfall_no_session")
        return self.desk.read(perform, self.query)

    def verify(self):
        self._witness = None
        result = super().verify()
        require(self._witness, "shortfall_recheck")
        require(len(self.trace) > 1, "shortfall_trace")
        self.trace = self.trace[:-1]
        return dict(result, events_sha256=self._witness, trace=self.trace)
