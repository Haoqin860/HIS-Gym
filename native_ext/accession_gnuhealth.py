"""A read-only GNU lab session with a separately queried six-report history."""

import hashlib
import json
import re

from . import accession_events as e
from . import accession_gnuhealth_ui as ui
from . import lab_gnuhealth as lab
from . import ward_gnuhealth as ward
from .common import fingerprint, require

VERSION, BASIS, ROLE, TASKS, START = e.VERSION, e.BASIS, e.ROLE, e.TASKS, e.START


def seed(p):
    obj = e.plan(p)
    rows = []
    for r in obj["records"]:
        result = " | ".join(" ".join(x) for x in r["results"])
        data = [r[k] for k in ("report", "request", "patient", "test", "ordered", "analysis", "finished")] + [
            result
        ]
        require(all(re.fullmatch(r"[A-Za-z0-9| ./:-]+", x) for x in data), "origin_input")
        rows.append("(" + ",".join("'" + s + "'" for s in data) + ")")
    return f"""BEGIN;
    CREATE TEMP TABLE specimens(report text,req integer,patient text,test text,ordered timestamp,analysis timestamp,
           finished timestamp,result text) ON COMMIT DROP;
    INSERT INTO specimens VALUES {",".join(rows)};
    INSERT INTO party_party(code,ref,name,is_patient,is_person,active,gender,dob)
      SELECT patient,patient,'Case Twin',TRUE,TRUE,TRUE,'f',DATE '1985-04-11'
      FROM (SELECT DISTINCT patient FROM specimens) p ORDER BY patient;
    INSERT INTO gnuhealth_patient(party,active)
      SELECT id,TRUE FROM party_party WHERE code IN (SELECT patient FROM specimens) ORDER BY code;
    WITH service AS (SELECT product_id FROM gnuhealth_lab_test_type WHERE active AND product_id IS NOT NULL ORDER BY id LIMIT 1)
    INSERT INTO gnuhealth_lab_test_type(name,code,active,category,product_id,report_style)
      SELECT t.test,'QA'||right(t.test,4),TRUE,'others',s.product_id,'tbl_h_r_u_nr'
      FROM (SELECT DISTINCT test FROM specimens) t CROSS JOIN service s ORDER BY t.test;
    INSERT INTO gnuhealth_patient_lab_test(test_type,date,patient_id,request,state,source_type)
      SELECT t.id,x.ordered-interval '8 hours',p.id,x.req,'tested','patient'
      FROM specimens x JOIN gnuhealth_lab_test_type t ON t.name=x.test AND t.active
      JOIN party_party a ON a.code=x.patient JOIN gnuhealth_patient p ON p.party=a.id ORDER BY x.req;
    INSERT INTO gnuhealth_lab(name,request_order,test,patient,source_type,date_requested,date_analysis,state,done_by,done_date,specimen_type,results)
      SELECT x.report,x.req,t.id,p.id,'patient',x.ordered-interval '8 hours',x.analysis-interval '8 hours','done',
        (SELECT min(id) FROM gnuhealth_healthprofessional),x.finished-interval '8 hours','plasma',x.result
      FROM specimens x JOIN gnuhealth_lab_test_type t ON t.name=x.test AND t.active
      JOIN party_party a ON a.code=x.patient JOIN gnuhealth_patient p ON p.party=a.id ORDER BY x.report;
    DELETE FROM ir_session;
    UPDATE res_user SET password_hash=NULL,password_reset=NULL,password_reset_expire=NULL;
    UPDATE ir_model_access a SET perm_create=FALSE,perm_write=FALSE,perm_delete=FALSE
      FROM ir_model m WHERE m.id=a.model AND m.model !~ '^(ir|res)[.]';
    {ward.base._LOCK}
    COMMIT;"""


def projection(rows, p):
    obj = e.plan(p)
    require(
        type(rows) is list
        and len(rows) == 6
        and len({v["id"] for v in rows}) == 6
        and len({v["oid"] for v in rows}) == 6,
        "origin_history",
    )
    recovered = []
    for row in rows:
        require(
            row["linked"] is True
            and row["status"] == "done"
            and row["progress"] == "tested"
            and row["title"] == obj["title"]
            and row["request_date"] == row["ordered"]
            and row["ordered"] < row["analysis"] < row["finished"],
            "origin_linked",
        )
        record = {
            k: row[k] for k in ("report", "patient", "test", "request", "ordered", "analysis", "finished")
        }
        record["results"] = [a.split(" ") for a in row["result"].split(" | ")]
        recovered.append(record)
    require(
        sorted(recovered, key=lambda x: x["report"]) == sorted(obj["records"], key=lambda x: x["report"]),
        "origin_install",
    )
    ordered = e.query(p)["report"]
    (r,) = [r for r in recovered if r["report"] == ordered]
    return dict(
        report=r["report"],
        patient=r["patient"],
        request=r["request"],
        state="Done",
        request_state="Tested",
        results=r["results"],
        finished_at=r["finished"],
    )


class Reader(ward.Reader):
    login = lab._LOGIN
    roles, tasks = (ROLE,), TASKS
    make_scope = staticmethod(e.query)
    make_rows = staticmethod(lambda p: e.plan(p)["records"])
    desk_class = ui.Desk
    _actor = lab.Reader._actor
    _session = lab.Reader._session
    _serve = lab.Reader._serve

    def instruction(self):
        return e.instruction(self.task, self.profile)

    def _precheck(self):
        obj = e.plan(self.profile)
        k = obj["series"]
        require(obj["site"] == self.site, "origin_site")
        numbers = ",".join(x["request"] for x in obj["records"])
        people = ",".join(lab._literal(x["patient"]) for x in obj["records"])
        tests = ",".join(lab._literal(x["test"]) for x in obj["records"])
        codes = ",".join(lab._literal("QA" + x["test"][-4:]) for x in obj["records"])
        require(
            self._sql(f"""SELECT
        NOT EXISTS(SELECT 1 FROM party_party WHERE code IN ({people}) OR ref IN ({people})),
        NOT EXISTS(SELECT 1 FROM gnuhealth_lab WHERE name LIKE '{k}%' OR request_order IN ({numbers})),
        NOT EXISTS(SELECT 1 FROM gnuhealth_patient_lab_test WHERE request IN ({numbers})),
        NOT EXISTS(SELECT 1 FROM gnuhealth_lab_test_type WHERE name IN ({tests}) OR code IN ({codes})),
        EXISTS(SELECT 1 FROM gnuhealth_lab_test_type WHERE active AND product_id IS NOT NULL),
        EXISTS(SELECT 1 FROM gnuhealth_healthprofessional)""")
            == "t|t|t|t|t|t",
            "origin_collision",
        )

    def _seed_sql(self):
        return seed(self.profile)

    def _readonly(self):
        return (
            lab.Reader._readonly(self)
            and self._sql(f"""SELECT EXISTS(
         SELECT 1 FROM ir_model m WHERE m.model='gnuhealth.patient.lab.test' AND (
            NOT EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active)
            OR EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active AND a.perm_read
            AND (a."group" IS NULL OR a."group" IN (
               SELECT "group" FROM "res_user-res_group" WHERE "user"={self.users[ROLE]})))))""")
            == "t"
        )

    def _records(self):
        series = self.query["series"]
        numbers = ",".join(x["request"] for x in e.plan(self.profile)["records"])
        rows = json.loads(
            self._sql(f"""SELECT json_agg(s ORDER BY s.report) FROM (
          SELECT m.id,q.id AS oid,m.name AS report,a.name AS title,a.code AS patient,t.name AS test,
            m.request_order::text AS request,m.state AS status,q.state AS progress,m.results AS result,
            to_char(m.date_requested+INTERVAL '8 hours','YYYY-MM-DD HH24:MI:SS') AS ordered,
            to_char(q.date+INTERVAL '8 hours','YYYY-MM-DD HH24:MI:SS') AS request_date,
            to_char(m.date_analysis+INTERVAL '8 hours','YYYY-MM-DD HH24:MI:SS') AS analysis,
            to_char(m.done_date+INTERVAL '8 hours','YYYY-MM-DD HH24:MI:SS') AS finished,
            (q.patient_id=m.patient AND q.test_type=m.test AND t.active AND p.active
             AND a.active AND a.is_patient AND a.is_person AND a.code=a.ref AND m.source_type='patient'
             AND q.source_type='patient' AND m.done_by IS NOT NULL AND m.validated_by IS NULL
             AND m.validation_date IS NULL AND m.date_requested=q.date
             AND (SELECT count(*)=1 FROM party_party WHERE code=a.code OR ref=a.code)
             AND (SELECT count(*)=1 FROM gnuhealth_lab_test_type WHERE name=t.name)) AS linked
          FROM gnuhealth_lab m FULL JOIN gnuhealth_patient_lab_test q ON q.request=m.request_order
          LEFT JOIN gnuhealth_patient p ON p.id=m.patient
          LEFT JOIN party_party a ON a.id=p.party LEFT JOIN gnuhealth_lab_test_type t ON t.id=m.test
          WHERE m.name LIKE '{series}%' OR m.request_order IN ({numbers}) OR q.request IN ({numbers})) s""")
        )
        answer = projection(rows, self.profile)
        self._witness = fingerprint(e.plan(self.profile))
        return answer, rows

    def reset(self):
        self.trace = []
        super().reset()
        require(
            lab._TABLES | {"gnuhealth_patient_lab_test"} <= set(self.tables)
            and self._sql("SELECT count(*) FROM ir_session") == "0",
            "origin_reset",
        )
        self.initial = fingerprint([self.initial, VERSION, BASIS, self._witness])

    def _list_diagnostics(self):
        return None

    def observe(self):
        before = self.desk.order_ids()
        png = super().observe()
        after = self.desk.order_ids()
        self.trace.append(
            dict(sha256=hashlib.sha256(png).hexdigest(), visible=before if before == after else None)
        )
        return png

    def reference(self, perform):
        require(self.screen is not None, "origin_session")
        return self.desk.read(perform, self.query["report"])

    def verify(self):
        self._witness = None
        data = super().verify()
        require(self._witness and len(self.trace) > 1, "origin_regrade")
        self.trace = self.trace[:-1]
        return dict(data, trace=self.trace, events_sha256=self._witness)
