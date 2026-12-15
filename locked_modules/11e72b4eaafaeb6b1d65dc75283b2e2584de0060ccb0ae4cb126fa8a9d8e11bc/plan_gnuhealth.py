"""Read-only Sao sessions for independent records, each on a disposable restore."""

import json
import secrets
import shutil
from pathlib import Path

from pilot.runner import EpisodeError

from . import plan_events as e
from . import plan_gnuhealth_ui as ui
from . import ward_gnuhealth as ward
from .common import fingerprint, require

gh = ward.gh
VERSION, BASIS, ROLE, TASKS, START = e.VERSION, e.BASIS, e.ROLE, e.TASKS, e.START
_SERVER = Path(__file__).with_name("location_gnuhealth_server.py")
_TABLES = {
    "gnuhealth_patient_medication",
    "gnuhealth_patient",
    "party_party",
    "gnuhealth_medicament",
    "product_product",
    "product_template",
}
_MODELS = "('gnuhealth.patient.medication','gnuhealth.patient','party.party','gnuhealth.medicament','product.product','product.template')"


def seed(p):
    # 7ee56c6, independent-plan subset. Same course rows, with Party Ref
    # copied from synthetic Party Code so Sao can display the PUID.
    n = e.ordinal(p)
    k = f"HBR{n}"
    return f"""BEGIN;
    INSERT INTO party_party(code,ref,name,is_patient,is_person,active)
        VALUES ('{k}-P1','{k}-P1','Synthetic Pair {k}',TRUE,TRUE,TRUE),
               ('{k}-P2','{k}-P2','Synthetic Pair {k}',TRUE,TRUE,TRUE);
    INSERT INTO gnuhealth_patient(party,active)
        SELECT id,TRUE FROM party_party WHERE code IN ('{k}-P1','{k}-P2');
    WITH plans(i,person,begins,ends,active_flag,freq) AS (
        VALUES (0,1,-20,-10,FALSE,24),(1,1,0,7,TRUE,{6 if n % 2 else 8}),(2,2,0,7,TRUE,12))
    INSERT INTO gnuhealth_patient_medication(patient,medicament,prescription,start_treatment,
        end_treatment,is_active,discontinued,course_completed,frequency,frequency_unit,frequency_prn,notes)
    SELECT p.id,m.id,NULL,base.ts+q.begins*INTERVAL '1 day',base.ts+q.ends*INTERVAL '1 day',
           q.active_flag,FALSE,NOT q.active_flag,q.freq,'hours',FALSE,'{k}-M'||q.i
    FROM plans q JOIN party_party a ON a.code='{k}-P'||q.person
    JOIN gnuhealth_patient p ON p.party=a.id
    CROSS JOIN (SELECT TIMESTAMP '2030-04-{12 + n} 01:00:00' AS ts) base
    CROSS JOIN (SELECT id FROM gnuhealth_medicament WHERE active AND NOT is_vaccine ORDER BY id LIMIT 1) m;
    DELETE FROM ir_session;
    UPDATE res_user SET password_hash=NULL,password_reset=NULL,password_reset_expire=NULL;
    UPDATE ir_model_access a SET perm_create=FALSE,perm_write=FALSE,perm_delete=FALSE
      FROM ir_model m WHERE m.id=a.model AND m.model !~ '^(ir|res)[.]';
    {ward.base._LOCK}
    COMMIT;"""


def projection(rows, p):
    require(
        type(rows) is list
        and len(rows) == 3
        and len({r["id"] for r in rows}) == 3
        and len({r["pid"] for r in rows}) == 2
        and len({r["drug_id"] for r in rows}) == 1
        and len({r["medicine"] for r in rows}) == 1
        and all(
            r["patient"] == r["puid"]
            and r["unique_product"] is True
            and r["title"] == e.query(e.PLAN, p)["title"]
            and r["canonical"] is True
            for r in rows
        ),
        "plan_links",
    )
    require(len({(r["pid"], r["patient"]) for r in rows}) == 2, "plan_master_keys")
    names = (
        "patient",
        "plan",
        "start",
        "end",
        "active",
        "completed",
        "discontinued",
        "prn",
        "linked",
        "frequency",
        "unit",
    )
    stamp = e.witness(p, [{k: r[k] for k in names} for r in rows])
    target = e.query(e.PLAN, p)["patient"]
    scope = [
        r
        for r in rows
        if r["patient"] == target and not r["linked"] and not r["prn"] and not r["discontinued"]
    ]
    (active,) = [r for r in scope if r["active"] and not r["completed"]]
    (old,) = [r for r in scope if not r["active"] and r["completed"]]
    answer = {k: active[k] for k in ("patient", "plan", "medicine", "start", "end", "frequency", "unit")}
    return dict(answer=answer, closed={k: old[k] for k in ("start", "end")}), stamp


class Reader(ward.Reader):
    roles, tasks = (ROLE,), TASKS
    login = gh.ACCOUNTS[ROLE]
    desk_class = ui.Desk
    make_rows = staticmethod(lambda p: e.plan(p)["rows"])
    make_scope = staticmethod(lambda p: e.query(e.PLAN, p))

    def instruction(self):
        return e.instruction(self.task, self.profile)

    def _precheck(self):
        k = self.query["series"]
        require(e.plan(self.profile)["site"] == self.site, "plan_site")
        require(
            self._sql(f"""SELECT NOT EXISTS(SELECT 1 FROM party_party
               WHERE name='Synthetic Pair {k}' OR code LIKE '{k}-%' OR ref LIKE '{k}-%'),
             NOT EXISTS(SELECT 1 FROM gnuhealth_patient_medication WHERE notes LIKE '{k}-%'),
             EXISTS(SELECT 1 FROM gnuhealth_medicament WHERE active AND NOT is_vaccine)""")
            == "t|t|t",
            "plan_preconditions",
        )

    def _seed_sql(self):
        return seed(self.profile)

    def _actor(self):
        uid = self._sql(f"""SELECT u.id FROM res_user u WHERE u.login='{self.login}' AND u.active AND u.id>1
          AND EXISTS(SELECT 1 FROM "res_user-res_group" x JOIN res_group g ON g.id=x."group"
                     WHERE x."user"=u.id AND g.active)
          AND NOT EXISTS(SELECT 1 FROM "res_user-res_group" x JOIN res_group g ON g.id=x."group"
              WHERE x."user"=u.id AND g.active AND lower(g.name) IN
                    ('administrator','administrators','admin','administration'))""")
        require(uid.isdecimal() and int(uid) > 1, "plan_actor")
        return int(uid)

    def _readonly(self):
        return (
            self._sql(f"""SELECT NOT is_called,
          NOT EXISTS(SELECT 1 FROM ir_model_access a JOIN ir_model m ON m.id=a.model
            WHERE a.active AND m.model !~ '^(ir|res)[.]'
            AND (a.perm_create OR a.perm_write OR a.perm_delete)),
          (SELECT count(*)=6 FROM ir_model m WHERE m.model IN {_MODELS} AND (
            NOT EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active)
            OR EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active AND a.perm_read
              AND (a."group" IS NULL OR a."group" IN (
                SELECT "group" FROM "res_user-res_group" WHERE "user"={self.users[ROLE]})))))
          FROM s017_attempts""")
            == "t|t|t"
        )

    def _records(self):
        k = self.query["series"]
        rows = json.loads(
            self._sql(f"""SELECT json_agg(r ORDER BY r.plan) FROM (
        SELECT x.id,x.notes AS plan,p.id AS pid,a.code AS patient,a.ref AS puid,a.name AS title,
            x.medicament AS drug_id,t.name AS medicine,
            (x.medicament=(SELECT min(id) FROM gnuhealth_medicament WHERE active AND NOT is_vaccine)) AS canonical,
            (SELECT count(*)=1 FROM gnuhealth_medicament s JOIN product_product z ON z.id=s.product
              JOIN product_template u ON u.id=z.template WHERE s.active AND u.name=t.name) AS unique_product,
            to_char(x.start_treatment+INTERVAL '8 hours','YYYY-MM-DD HH24:MI:SS') AS start,
            to_char(x.end_treatment+INTERVAL '8 hours','YYYY-MM-DD HH24:MI:SS') AS "end",
            x.is_active AS active,x.course_completed AS completed,x.discontinued,
            x.frequency_prn AS prn,x.prescription IS NOT NULL AS linked,x.frequency,x.frequency_unit AS unit
        FROM gnuhealth_patient_medication x JOIN gnuhealth_patient p ON p.id=x.patient AND p.active
        JOIN party_party a ON a.id=p.party AND a.active AND a.is_patient
        JOIN gnuhealth_medicament m ON m.id=x.medicament AND m.active AND NOT m.is_vaccine
        JOIN product_product z ON z.id=m.product JOIN product_template t ON t.id=z.template
        WHERE x.notes LIKE '{k}-%' OR a.code LIKE '{k}-%') r""")
        )
        answer, self._witness = projection(rows, self.profile)
        return answer, rows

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
                model="gnuhealth.patient.medication",
                cohort=sorted({r["id"] for r in rows}),
                database=gh.DB,
            )
        ).encode()
        env = self.env | {
            "LD_LIBRARY_PATH": str(runtime / "lib"),
            "PYTHONPATH": str(runtime / "site-packages"),
        }
        self.app = self._start([gh.HOST_PYTHON, "-BS", station, config, port, self.audit], data=data, env=env)
        self.port = gh._wait(lambda: self._web_port(port), "plan_wsgi", 100)

    def _list_diagnostics(self):
        # Fixed categories only. Preserve the original gate on all other failures.
        if self.role != ROLE or not self.audit.is_file():
            return
        events = self.audit.read_text().splitlines()
        if "login" not in events or "actor_change" in events:
            raise EpisodeError("gnu_plan_login")
        if "mutation" in events or not self._readonly():
            raise EpisodeError("gnu_plan_readonly")
        if self._sql("SELECT count(*) FROM ir_session") != "1":
            raise EpisodeError("gnu_plan_session_count")
        if self._snapshot() != self.baseline:
            raise EpisodeError("gnu_plan_protected")
        if "location_read" in events and "cohort" not in events:
            raise EpisodeError("gnu_plan_scope_read")

    def reset(self):
        super().reset()
        require(_TABLES <= set(self.tables), "plan_table_coverage")
        # Unlike the ward fixture, the plan fixture invalidates cold sessions.
        require(self._sql("SELECT count(*) FROM ir_session") == "0", "plan_stale_session")
        self.initial = fingerprint([self.initial, VERSION, BASIS, self._witness])

    def _session(self):
        log = self.audit.read_text().splitlines()
        require(
            log and set(log) <= {"login", "actor_change", "cohort", "location_read", "mutation"},
            "plan_receipts",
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

    def reference(self, perform):
        require(self.screen is not None, "plan_no_session")
        return self.desk.read(perform, e.query(self.task, self.profile))

    def verify(self):
        self._witness = None
        result = super().verify()
        require(self._witness, "plan_independent_sql")
        return dict(result, events_sha256=self._witness)
