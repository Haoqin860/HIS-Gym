"""Provisional GNU Health lab stations. Independent of the S017 case definitions.

Reuses the sealed pilot, cold restore, immutable SQL guards and teardown. Only
the original non-admin laboratory login gets a transient credential. This
checks a read-only business scope, not global least privilege. The independent
scorer must require the GUI controls before registering any case.
"""

import hashlib
import json
import os
import re
import secrets
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

from pilot.runner import EpisodeError, checked_action, dimensions

from . import gnuhealth as base
from . import lab_gnuhealth_ui as ui
from .common import fingerprint, require, site

gh = base.gh
VERSION = "gnu-lab-sao-v1"
RESULT, LEDGER = TASKS = ("UT-FE43FF30FF65", "UT-3D2646F1D192")
BASIS = ("GNU Health · 原生检验岗（副本内只读）· 患者来源、已完成的检验报告 · "
         "按分析时间 date_analysis 的东八区自然日归属，含当日零点、不含次日零点")
ROLE = "lab"
# Same station naming convention as the historical native role probes.
_LOGIN = "dxqa_" + ROLE
_TABLES = {"gnuhealth_lab", "gnuhealth_lab_test_type", "gnuhealth_patient", "party_party"}
_SERVER = Path(__file__).with_name("lab_gnuhealth_server.py")


def _query(profile):
    require(type(profile) is int and 1 <= profile <= 6, "lab_profile")
    day = date(2030, 4, 12 + profile).isoformat()
    prefix = "GL" + fingerprint([VERSION, profile, "series"])[:4].upper()
    reports = [prefix + fingerprint([VERSION, profile, i])[:4].upper() for i in range(6)]
    require(len(set(reports)) == 6, "lab_keys")
    return prefix, day, reports


def _input(profile):
    """Native identifiers are independent of names, ordering, status and dates."""
    prefix, day, reports = _query(profile)
    codes = ["PX" + fingerprint([VERSION, profile, "party", i])[:6].upper() for i in range(2)]
    tests = ["Assay " + fingerprint([VERSION, profile, "test", i])[:4].upper() for i in range(2)]
    require(len(set(codes)) == len(set(tests)) == 2, "lab_pair")
    start = datetime.fromisoformat(day)
    n = 10 + profile
    samples = [
        (0, 0, -1, "whole blood", f"{n}.30 AU/mL", "done"),
        (0, 0, 0, "plasma", f"{n}.20 AU/mL", "done"),
        (0, 1, 60, "serum", f"{n}.20 AU/L", "done"),
        (1, 0, 90, "plasma", f"{n}.10 AU/mL", "done"),
        (0, 0, 1440, "plasma", f"{n}.40 AU/mL", "done"),
        (1, 1, 180, "serum", None, "draft"),
    ]
    return [dict(report=report, patient=codes[p], test=tests[t], specimen=specimen,
                 analysis=(start + timedelta(minutes=minute)).isoformat(" "),
                 result=result, state=state)
            for report, (p, t, minute, specimen, result, state) in zip(reports, samples, strict=True)]


def _literal(value):
    if value is None:
        return "NULL"
    require(type(value) is str and re.fullmatch(r"[A-Za-z0-9 ./:-]+", value), "lab_fixture_shape")
    return "'" + value + "'"


def _seed(profile):
    # Match f83ed22's native lab text storage and lab directory product binding.
    # No task answers or policy values are accepted at this setup boundary.
    rows = _input(profile)
    values = ",".join("(" + ",".join(map(_literal, r.values())) + ")" for r in rows)
    return f"""BEGIN;
    CREATE TEMP TABLE specimens(report text,patient text,test text,specimen text,
       analysis timestamp,result text,state text) ON COMMIT DROP;
    INSERT INTO specimens VALUES {values};
    INSERT INTO party_party(code,ref,name,is_patient,is_person,active,gender,dob)
       SELECT patient,patient,'Case Twin',TRUE,TRUE,TRUE,'f',DATE '1985-04-11'
       FROM (SELECT DISTINCT patient FROM specimens) p ORDER BY patient;
    INSERT INTO gnuhealth_patient(party,active)
       SELECT id,TRUE FROM party_party WHERE code IN (SELECT patient FROM specimens) ORDER BY code;
    WITH service AS (SELECT product_id FROM gnuhealth_lab_test_type
        WHERE active AND product_id IS NOT NULL ORDER BY id LIMIT 1)
    INSERT INTO gnuhealth_lab_test_type(name,code,active,category,product_id,report_style)
       SELECT t.test,'QA' || right(t.test,4),TRUE,'others',s.product_id,'tbl_h_r_u_nr'
       FROM (SELECT DISTINCT test FROM specimens) t CROSS JOIN service s ORDER BY t.test;
    INSERT INTO gnuhealth_lab(name,test,patient,source_type,date_requested,date_analysis,
                             state,done_by,done_date,specimen_type,results)
       SELECT q.report,d.id,p.id,'patient',q.analysis-interval '10 hours',q.analysis-interval '8 hours',
          q.state,CASE WHEN q.state='done' THEN (SELECT min(id) FROM gnuhealth_healthprofessional) END,
          CASE WHEN q.state='done' THEN q.analysis-interval '8 hours'+interval '1 minute' END,
          q.specimen,q.result
       FROM specimens q JOIN gnuhealth_lab_test_type d ON d.name=q.test AND d.active
       JOIN party_party a ON a.code=q.patient JOIN gnuhealth_patient p ON p.party=a.id
       ORDER BY q.report;
    DELETE FROM ir_session;
    UPDATE res_user SET password_hash=NULL,password_reset=NULL,password_reset_expire=NULL;
    UPDATE ir_model_access a SET perm_create=FALSE,perm_write=FALSE,perm_delete=FALSE
       FROM ir_model m WHERE m.id=a.model AND m.model !~ '^(ir|res)[.]';
    {base._LOCK}
    COMMIT;"""


def _audit_rows(rows, profile):
    expected = {r["report"]: r for r in _input(profile)}
    require(isinstance(rows, list) and len(rows) == 6 and
            {r["report"] for r in rows} == set(expected), "lab_record_count")
    for r in rows:
        require(all(r[k] == v for k, v in expected[r["report"]].items()) and
                r["puid"] == r["patient"] and r["source"] == "patient" and r["person"] == "Case Twin" and r["valid"] is True,
                "lab_record_binding")
        require(datetime.fromisoformat(r["analysis"]) - datetime.fromisoformat(r["requested"])
                == timedelta(hours=2), "lab_request_date")
    for key, attr, count in (("id", "report", 6), ("pid", "patient", 2), ("tid", "test", 2)):
        require(all(type(r[key]) is int and r[key] > 0 for r in rows) and
                len({r[key] for r in rows}) == len({(r[key], r[attr]) for r in rows}) == count,
                "lab_record_links")


def _gold(task, day, selected):
    """Use the SQL selected records, with a separate literal-result parser."""
    if task == RESULT:
        require(len(selected) == 1, "lab_sql_result_count")
        r = selected[0]
        m = re.fullmatch(r"([0-9]+[.][0-9]{2}) (AU/mL|AU/L)", r["result"] or "")
        require(m, "lab_sql_unit")
        return {**{k: r[k] for k in ("report", "patient", "test", "specimen")},
                "date": r["analysis"][:10], "value": m[1], "unit": m[2]}
    rows = [{k: r[k] for k in ("report", "patient", "test")} for r in selected]
    people = len({r["pid"] for r in selected})
    require(len(rows) == len({r["report"] for r in rows}) == 3 and people == 2, "lab_sql_ledger")
    return dict(date=day, records=sorted(rows, key=lambda r: r["report"]), total=len(rows), people=people)


def _instruction(task, prefix, day, target):
    shared = (f"你是检验台账核对员。仅核对报告号以 {prefix} 开头的患者检验，禁止编辑、签署、"
              "切换账号或提供医学建议。按东八区分析时间，不按申请或签署时间。"
              "只认完成状态，排除草稿。patient 使用患者主档界面 PUID（本批与 Party Code 一致），禁止返回姓名、电话。"
              "test 填检验项目名称，report 填完整报告号。只交一个 JSON 对象，不加其他字段。")
    if task == RESULT:
        return shared + (f"查阅报告 {target}。七个字段均用字符串，包含 report、patient、test、"
                         "date（分析日 YYYY-MM-DD）、specimen（英文标本类型小写）、"
                         "value（原文数值，保留小数末位）、unit（原文单位，大小写不变，不换算）。")
    return shared + (f"汇总分析日 {day} 当天的台账，含当日零点，不含次日零点。"
                     "date 填分析日字符串 YYYY-MM-DD，records 是明细数组，每项仅含字符串 report、"
                     "patient、test。total 填报告条数，people 填按患者标识去重的人数，均为整数。"
                     "同一人多份报告分别列出，同名者按各自标识区分。")


class Reader(base.Reader):
    roles = (ROLE,)

    def __init__(self, root: Path, work: Path, task: str, profile: int):
        require(task in TASKS, "lab_task")
        gh.Adapter.__init__(self, root, work)
        self.profile, self.task = profile, task
        self.site = site("gnuhealth", profile)
        kind = self.site.rsplit("/", 1)[1]
        self.dump = self.dump.with_name(kind + ".dump")
        self.pin = base._PINS[kind]
        self.prefix, self.day, reports = _query(profile)
        self.target = reports[1] if task == RESULT else None
        self.initial = self.work_mode = self.screen = None

    def instruction(self):
        return _instruction(self.task, self.prefix, self.day, self.target)

    def _actor(self):
        uid = self._sql(f"""SELECT u.id FROM res_user u WHERE u.login='{_LOGIN}' AND u.active AND u.id>1
            AND EXISTS (SELECT 1 FROM "res_user-res_group" x JOIN res_group g ON g.id=x."group"
                        WHERE x."user"=u.id AND g.active)
            AND NOT EXISTS (SELECT 1 FROM "res_user-res_group" x JOIN res_group g ON g.id=x."group"
                WHERE x."user"=u.id AND g.active AND lower(g.name) IN
                    ('administrator','administrators','admin','administration'))""")
        require(uid.isdecimal() and int(uid) > 1, "lab_actor")
        return int(uid)

    def _readonly(self):
        return self._sql(f"""SELECT NOT is_called,
          NOT EXISTS(SELECT 1 FROM ir_model_access a JOIN ir_model m ON m.id=a.model
            WHERE a.active AND m.model !~ '^(ir|res)[.]'
            AND (a.perm_create OR a.perm_write OR a.perm_delete)),
          EXISTS(SELECT 1 FROM ir_model m WHERE m.model='gnuhealth.lab' AND (
            NOT EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active)
            OR EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active AND a.perm_read
              AND (a."group" IS NULL OR a."group" IN (
                SELECT "group" FROM "res_user-res_group" WHERE "user"={self.users['lab']})))))
          FROM s017_attempts""") == "t|t|t"

    def _records(self):
        predicate = (f"l.name='{self.target}'" if self.task == RESULT else
                     f"(l.date_analysis+interval '8 hours')::date=DATE '{self.day}'")
        rows = json.loads(self._sql(f"""SELECT json_agg(q ORDER BY q.report) FROM (
            SELECT l.id,p.id AS pid,d.id AS tid,a.name AS person,l.name AS report,
            a.code AS patient,a.ref AS puid,d.name AS test,l.specimen_type AS specimen,l.results AS result,
            l.state,l.source_type AS source,(d.active AND a.is_person AND a.is_patient AND
            a.active AND p.active AND ((l.state='done' AND l.done_by IS NOT NULL AND l.done_date IS NOT NULL)
                OR (l.state='draft' AND l.done_by IS NULL AND l.done_date IS NULL))) AS valid,
            to_char(l.date_analysis+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS analysis,
            to_char(l.date_requested+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS requested,
            (l.state='done' AND l.source_type='patient' AND {predicate}) AS included
            FROM gnuhealth_lab l JOIN gnuhealth_patient p ON p.id=l.patient
            JOIN party_party a ON a.id=p.party JOIN gnuhealth_lab_test_type d ON d.id=l.test
            WHERE l.name LIKE '{self.prefix}%') q"""))
        _audit_rows(rows, self.profile)
        return _gold(self.task, self.day, [r for r in rows if r["included"] is True]), rows

    def _serve(self, runtime, rows):
        config = self.service / "trytond.conf"
        config.write_text(f"[database]\nuri=postgresql:///\npath={self.service}\nlist=False\n"
                          f"[web]\nroot={runtime / 'sao'}\n[bus]\nallow_subscribe=False\n")
        launcher = self.service / "station.py"
        shutil.copyfile(_SERVER, launcher)
        for path in (config, launcher):
            path.chmod(0o400)
            self._assign(path)
        port = self.service / "port"
        password = self.secrets["lab"] = secrets.token_urlsafe(30)
        data = json.dumps(dict(login=_LOGIN, password=password, uid=self.users["lab"],
                               cohort=[r["id"] for r in rows], database=gh.DB))
        env = self.env | {"LD_LIBRARY_PATH": str(runtime / "lib"),
                          "PYTHONPATH": str(runtime / "site-packages")}
        self.app = self._start([gh.HOST_PYTHON, "-BS", launcher, config, port, self.audit],
                               data=data.encode(), env=env)
        self.port = gh._wait(lambda: self._web_port(port), "lab_wsgi", 100)

    def reset(self):
        self.close()
        stage = "runtime"
        try:
            require(hashlib.sha256(Path(gh.__file__).read_bytes()).hexdigest() == base._PILOT,
                    "lab_pilot")
            runtime = gh._cached_runtime(self.root)
            self.driver, self.browser = gh._browser_runtime(self.root)
            stage = "scratch"
            require(not any(self.work.iterdir())
                    and len(os.fsencode(self.service / ".s.PGSQL.5432")) < 108, "lab_scratch")
            self.work_mode = self.work.stat().st_mode & 0o777
            self.work.chmod(0o711)
            self.service.mkdir(mode=0o700)
            self.owns_service = True
            self._assign(self.service)
            self.log = open(os.devnull, "wb")
            stage = "cold_restore"
            self._restore()
            stage = "actor"
            self.users["lab"] = self._actor()
            self.date_format = self._sql(f"""SELECT l.date FROM res_user u JOIN ir_lang l
                ON l.id=u.language WHERE u.id={self.users['lab']}""") or "%m/%d/%Y"
            stage = "seed"
            rows = _input(self.profile)
            codes = ",".join(_literal(r["patient"]) for r in rows)
            tests = ",".join(_literal(r["test"]) for r in rows)
            require(self._sql(f"""SELECT NOT EXISTS(SELECT 1 FROM party_party WHERE code IN ({codes}) OR ref IN ({codes})),
               NOT EXISTS(SELECT 1 FROM gnuhealth_lab WHERE name LIKE '{self.prefix}%'),
               NOT EXISTS(SELECT 1 FROM gnuhealth_lab_test_type WHERE name IN ({tests})),
               EXISTS(SELECT 1 FROM gnuhealth_healthprofessional)""") == "t|t|t|t", "lab_overlap")
            self._sql(_seed(self.profile))
            stage = "binding"
            _, rows = self._records()
            self.tables = self._scope()
            require(_TABLES <= set(self.tables) and self._readonly(), "lab_read_scope")
            stage = "snapshot"
            self.baseline = self._snapshot()
            files = (Path(__file__), _SERVER, Path(ui.__file__), Path(base.__file__))
            self.initial = fingerprint([VERSION, self.site, self.pin, self.task, self.profile,
                self.instruction(), BASIS, rows, self.users["lab"], self.date_format,
                gh.RUNTIME_KEY, base._PILOT, [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]])
            stage = "tryton"
            self._serve(runtime, rows)
        except Exception:
            self.close()
            raise EpisodeError("lab_" + stage) from None

    def _session(self):
        events = self.audit.read_text().splitlines()
        require(events and set(events) <= {"login", "cohort", "lab_read", "mutation", "actor_change"},
                "lab_receipts")
        matched = (self.role == "lab" and events[0] == "login" and events.count("login") == 1
                   and "cohort" in events and "lab_read" in events and "actor_change" not in events
                   and self._actor() == self.users["lab"] and self._sql("SELECT count(*) FROM ir_session") == "1")
        return matched, "mutation" not in events

    def _control(self, selector, stage):
        """Wait through Sao dialog transitions without submitting twice."""
        previous = None

        def stable():
            nonlocal previous
            point = self.gui.visible(selector)
            if point and previous == point:
                return point
            previous = point

        return ui._wait(stable, "lab_" + stage, 20)

    def _login(self):
        send = self.gui.act
        for key, value, gate in (("database", gh.DB, "login_database"), ("login", _LOGIN, "login_actor")):
            send(self._control(".login-dialog #" + key, gate))
            send({"type": "type", "text": value})
        send(self._control(".login-dialog button[type='submit']", "login_submit"))
        send(self._control(".ask-dialog #ask-dialog-entry[type='password']", "login_prompt"))
        send({"type": "type", "text": self.secrets.pop("lab")})
        send(self._control(".ask-dialog .modal-footer button.btn-primary", "login_confirm"))
        self._control("#global-search-entry", "login_ready")
        self.role = "lab"

    def enter(self):
        require(self.initial is not None and self.role is None, "lab_order")
        stage = "login"
        try:
            profile = self.service / "lab"
            self._directory(profile)
            self.gui = gh._Firefox(self.driver, self.browser, profile,
                                   self.env | {"TZ": "Asia/Shanghai"}, self.log, self.child, self.port)
            self._login()
            # Resize only on the authenticated desktop, before either
            # policy or reference takes over. Reacquire all coordinates.
            stage = "desktop"
            self.gui.command("POST", "/window/rect", {"width": 2160, "height": 1200})
            self._control("#global-search-entry", "desktop_ready")
            stage = "list"
            self.desk = ui.Desk(self.gui, self.prefix, self.date_format)
            self.desk.open_list()
            stage = "handoff"
            require(not self._visible("login") and self._session() == (True, True) and self._readonly() and
                    self._snapshot() == self.baseline, "lab_handoff")
            self.screen = dimensions(gh.Adapter.observe(self))
        except EpisodeError:
            raise
        except Exception:
            raise EpisodeError("lab_" + stage) from None

    def _visible(self, what):
        require(what == "login", "lab_visibility")
        return self.desk.probe(what)

    def act(self, action):
        # The pinned keyboard mapper ignores named function keys. Send a
        # normal WebDriver F2 key pair for Sao's Open Record shortcut.
        # Both the reference and the policy use the same checked input path.
        if action == {"type": "press", "key": "F2"}:
            require(self.screen is not None, "lab_not_entered")
            checked_action(action, *self.screen)
            self.gui.device("key", [{"type": kind, "value": "\ue032"}
                                    for kind in ("keyDown", "keyUp")])
        else:
            super().act(action)

    def reference(self, perform):
        require(self.screen is not None, "lab_not_entered")
        return self.desk.read(perform, self.target, self.day)

    def verify(self):
        require(self.initial and self.screen and self.role == "lab", "lab_no_session")
        role, clean = self._session()
        require(self._scope() == self.tables, "lab_scope_changed")
        answer, _ = self._records()
        return {"records": answer, "role": role, "read_only": clean and self._readonly(),
                "preserved": self._snapshot() == self.baseline, "tables": len(self.tables)}

    def close(self):
        self.desk = None
        super().close()
