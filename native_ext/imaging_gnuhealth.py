"""Isolated two-line imaging orders bound to the existing GNU Health doctor."""

from __future__ import annotations

import json
import secrets
import shutil

from . import imaging_events as events
from . import imaging_gnuhealth_ui as ui
from . import plan_gnuhealth as base
from .common import fingerprint, require

VERSION, ROLE, TASKS = events.VERSION, events.ROLE, events.TASKS
BASIS, START = events.BASIS, events.START
ward, gh = base.ward, base.gh
_SERVER = base._SERVER
REQUEST = "gnuhealth.imaging.test.request"
RESULT = "gnuhealth.imaging.test.result"
MODELS = (
    "gnuhealth.patient",
    "party.party",
    "gnuhealth.healthprofessional",
    "gnuhealth.imaging.test",
    REQUEST,
    RESULT,
)
_MODELS = "(" + ",".join(map(ward._literal, MODELS)) + ")"
_TABLES = {m.replace(".", "_") for m in MODELS} | {
    "gnuhealth_imaging_test_type",
    "ir_attachment",
    "product_template",
    "product_product",
}


def seed(p):
    material = events.plan(p)
    series = material["series"]
    cols = (
        "patient",
        "title",
        "order",
        "line",
        "study",
        "requester",
        "state",
        "ordered",
        "number",
        "reader",
        "text",
        "reported",
    )
    values = ward._values([tuple(r[k] for k in cols) for r in material["rows"]])
    return f"""BEGIN;
    CREATE TEMP TABLE film(k text,title text,ord text,part text,study text,sender text,state text,ordered timestamp,
      num text,reader text,note text,reported timestamp) ON COMMIT DROP;
    INSERT INTO film VALUES {values};
    INSERT INTO party_party(code,ref,name,is_person,is_patient,active,gender,dob)
      SELECT DISTINCT k,k,title,TRUE,TRUE,TRUE,'f',DATE '1980-01-01' FROM film ORDER BY k;
    INSERT INTO gnuhealth_patient(party,active)
      SELECT id,TRUE FROM party_party WHERE code IN (SELECT k FROM film) ORDER BY code;
    INSERT INTO party_party(code,ref,name,is_person,is_healthprof,active)
      SELECT a,a,a,TRUE,TRUE,TRUE FROM (SELECT sender AS a FROM film UNION SELECT reader FROM film) x
      WHERE a IS NOT NULL ORDER BY a;
    INSERT INTO gnuhealth_healthprofessional(party,institution,code,active)
      SELECT id,(SELECT min(id) FROM gnuhealth_institution),code,TRUE
      FROM party_party WHERE code IN (SELECT sender FROM film UNION SELECT reader FROM film) ORDER BY code;
    INSERT INTO product_template(name,code,default_uom,type,active)
      SELECT DISTINCT study,study,(SELECT min(id) FROM product_uom WHERE active),'service',TRUE FROM film ORDER BY study;
    INSERT INTO product_product(template,code,active)
      SELECT id,code,TRUE FROM product_template WHERE code IN (SELECT study FROM film) ORDER BY code;
    INSERT INTO gnuhealth_imaging_test_type(code,name) VALUES ('{series}-T','{series}-Category');
    INSERT INTO gnuhealth_imaging_test(code,name,product,test_type,active)
      SELECT p.code,p.code,p.id,t.id,TRUE FROM product_product p CROSS JOIN gnuhealth_imaging_test_type t
      WHERE t.code='{series}-T' AND p.code IN (SELECT study FROM film) ORDER BY p.code;
    INSERT INTO gnuhealth_imaging_test_request(patient,date,requested_test,doctor,state,request,request_line,urgent)
      SELECT p.id,f.ordered-interval '8 hours',s.id,d.id,f.state,f.ord,f.part,FALSE
      FROM film f JOIN party_party a ON a.code=f.k JOIN gnuhealth_patient p ON p.party=a.id
      JOIN gnuhealth_imaging_test s ON s.code=f.study JOIN gnuhealth_healthprofessional d ON d.code=f.sender
      ORDER BY f.part;
    INSERT INTO gnuhealth_imaging_test_result(patient,number,date,request_date,requested_test,request,"order",doctor,comment,report_style)
      SELECT r.patient,f.num,f.reported-interval '8 hours',r.date,r.requested_test,r.id,r.request,d.id,f.note,'no_images'
      FROM film f JOIN gnuhealth_imaging_test_request r ON r.request_line=f.part
      JOIN gnuhealth_healthprofessional d ON d.code=f.reader
      WHERE f.num IS NOT NULL ORDER BY f.num;
    DELETE FROM ir_session;
    UPDATE res_user SET password_hash=NULL,password_reset=NULL,password_reset_expire=NULL;
    UPDATE ir_model_access a SET perm_create=FALSE,perm_write=FALSE,perm_delete=FALSE
      FROM ir_model m WHERE m.id=a.model AND m.model !~ '^(ir|res)[.]';
    {ward.base._LOCK}
    CREATE TRIGGER imaging_files BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE ON public.ir_attachment
       FOR EACH STATEMENT EXECUTE FUNCTION s017_reject();
    COMMIT;"""


def projection(p, rows):
    require(type(rows) is list and len(rows) == 5, "imaging_population")
    for k, n in (("rid", 5), ("zid", 4), ("pid", 2), ("sid", 2)):
        ids = [r[k] for r in rows if r[k] is not None]
        require(
            all(type(x) is int and x > 0 for x in ids)
            and len(ids) == (4 if k == "zid" else 5)
            and len(set(ids)) == n,
            "imaging_ids",
        )
    require(
        all(
            r["valid"] is True and r["link"] is True and (r["state"] == "done") == bool(r["zid"])
            for r in rows
        ),
        "imaging_relation",
    )
    return events.witness(
        p,
        [
            {k: v for k, v in r.items() if k not in ("rid", "zid", "pid", "sid", "valid", "link")}
            for r in rows
        ],
    )


class Reader(base.Reader):
    roles, tasks = (ROLE,), TASKS
    desk_class = ui.Desk

    def __init__(self, root, work, task, profile):
        self.make_scope = lambda p: events.query(task, p)
        self.make_rows = lambda p: [r for r in events.plan(p)["rows"] if task == events.ORDER or r["number"]]
        super().__init__(root, work, task, profile)

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def _precheck(self):
        s = self.query["series"]
        for tab, col in (
            ("party_party", "code"),
            ("party_party", "ref"),
            ("gnuhealth_imaging_test_request", "request"),
            ("gnuhealth_imaging_test_result", "number"),
            ("gnuhealth_healthprofessional", "code"),
            ("gnuhealth_imaging_test", "code"),
            ("gnuhealth_imaging_test_type", "code"),
            ("product_template", "code"),
            ("product_product", "code"),
        ):
            require(
                self._sql(f"SELECT NOT EXISTS(SELECT 1 FROM {tab} WHERE {col} ILIKE '{s}-%')") == "t",
                "imaging_collision",
            )
        require(
            self._sql(
                "SELECT EXISTS(SELECT 1 FROM product_uom WHERE active),EXISTS(SELECT 1 FROM gnuhealth_institution)"
            )
            == "t|t",
            "imaging_directory",
        )

    def _seed_sql(self):
        return seed(self.profile)

    def _scope(self):
        names = super()._scope()
        require(
            "ir_attachment" not in names
            and self._sql("""SELECT count(*) FROM pg_trigger
           WHERE tgrelid='ir_attachment'::regclass AND tgname='imaging_files' AND tgenabled='O'
           AND tgtype=62 AND tgfoid='s017_reject()'::regprocedure""")
            == "1",
            "imaging_attachments",
        )
        return sorted([*names, "ir_attachment"])

    def _records(self):
        s = self.query["series"]
        raw = json.loads(
            self._sql(f"""SELECT json_agg(x ORDER BY line) FROM (
        SELECT r.id AS rid,z.id AS zid,r.patient AS pid,r.requested_test AS sid,
          a.ref AS patient,a.name AS title,r.request AS "order",r.request_line AS line,t.code AS study,
          h.code AS requester,r.state,
          to_char(r.date+interval '8 hours','YYYY-MM-DD HH24:MI') AS ordered,
          z.number,d.code AS reader,z.comment AS text,
          to_char(z.date+interval '8 hours','YYYY-MM-DD HH24:MI') AS reported,
          (p.active AND a.active AND a.is_patient AND a.is_person AND a.code=a.ref AND
           t.active AND t.code=t.name AND c.code='{s}-T' AND b.code=t.code AND b.active AND
           u.active AND u.code=t.code AND h.active AND v.active AND h.code=v.name AND NOT r.urgent
           AND r.date=date_trunc('minute',r.date)) AS valid,
          (CASE WHEN z.id IS NULL THEN r.state='requested'
             ELSE z.request=r.id AND z.patient=r.patient AND z.requested_test=t.id AND r.state='done'
              AND z."order"=r.request AND z.request_date=r.date AND z.date>r.date
              AND z.report_style='no_images' AND d.active AND w.active AND w.name=d.code
              AND z.date=date_trunc('minute',z.date) END) AS link
        FROM gnuhealth_imaging_test_request r FULL JOIN gnuhealth_imaging_test_result z ON z.request=r.id
        LEFT JOIN gnuhealth_patient p ON p.id=r.patient LEFT JOIN party_party a ON p.party=a.id
        LEFT JOIN gnuhealth_imaging_test t ON t.id=r.requested_test
        LEFT JOIN gnuhealth_imaging_test_type c ON c.id=t.test_type
        LEFT JOIN product_product b ON b.id=t.product LEFT JOIN product_template u ON u.id=b.template
        LEFT JOIN gnuhealth_healthprofessional h ON h.id=r.doctor LEFT JOIN party_party v ON v.id=h.party
        LEFT JOIN gnuhealth_healthprofessional d ON d.id=z.doctor LEFT JOIN party_party w ON w.id=d.party
        WHERE a.code LIKE '{s}-%' OR r.request LIKE '{s}-%' OR z.number LIKE '{s}-%' OR z."order" LIKE '{s}-%') x""")
        )
        self._witness = projection(self.profile, raw)
        order = self.query["order"]
        if self.task == events.ORDER:
            answer = json.loads(
                self._sql(f"""SELECT json_build_object('order',r.request,'patient',a.ref,
             'lines',json_agg(json_build_object('line',r.request_line,'study',t.name,'state',r.state) ORDER BY r.request_line))
             FROM gnuhealth_imaging_test_request r JOIN gnuhealth_patient p ON p.id=r.patient
             JOIN party_party a ON a.id=p.party JOIN gnuhealth_imaging_test t ON t.id=r.requested_test
             WHERE r.request='{order}' AND p.active AND t.active GROUP BY a.ref,r.request""")
            )
            rows = [{"id": r["rid"]} for r in raw]
        else:
            answer = json.loads(
                self._sql(f"""SELECT json_build_object('order',r.request,'patient',a.ref,'line',r.request_line,
              'study',t.code,'number',z.number,'reader',q.code,'text',z.comment,
              'ordered',to_char(r.date+interval '8 hours','YYYY-MM-DD HH24:MI'),
              'reported',to_char(z.date+interval '8 hours','YYYY-MM-DD HH24:MI'))
            FROM gnuhealth_imaging_test_result z JOIN gnuhealth_imaging_test_request r ON r.id=z.request
            AND z.patient=r.patient AND z.requested_test=r.requested_test AND z.request_date=r.date
            AND z."order"=r.request JOIN gnuhealth_patient p ON p.id=z.patient JOIN party_party a ON a.id=p.party
            JOIN gnuhealth_imaging_test t ON t.id=z.requested_test JOIN gnuhealth_healthprofessional q ON q.id=z.doctor
            WHERE r.request='{order}' AND a.ref='{self.query["patient"]}' AND t.code='{self.query["study"]}'
              AND r.state='done' AND t.active AND p.active""")
            )
            rows = [{"id": r["zid"]} for r in raw if r["zid"]]
        return answer, rows

    def reset(self):
        ward.Reader.reset(self)
        require(
            _TABLES <= set(self.tables) and self._sql("SELECT count(*) FROM ir_session") == "0",
            "imaging_scope",
        )
        self.initial = fingerprint([self.initial, VERSION, ui.PREPARATION, BASIS, self._witness])

    def reference(self, perform):
        require(self.screen is not None, "imaging_session")
        return self.desk.read(perform, self.query)

    def verify(self):
        self._witness = None
        result = ward.Reader.verify(self)
        require(self._witness, "imaging_sql")
        return dict(result, events_sha256=self._witness)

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
                model=REQUEST if self.task == events.ORDER else RESULT,
                cohort=sorted({r["id"] for r in rows}),
                database=gh.DB,
            )
        ).encode()
        env = self.env | {
            "LD_LIBRARY_PATH": str(runtime / "lib"),
            "PYTHONPATH": str(runtime / "site-packages"),
        }
        self.app = self._start([gh.HOST_PYTHON, "-BS", station, config, port, self.audit], data=data, env=env)
        self.port = gh._wait(lambda: self._web_port(port), "imaging_wsgi", 100)
