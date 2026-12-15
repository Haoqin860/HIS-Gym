"""Provisional native outpatient reads in the six sealed GNU Health sites.

The site's original doctor is restricted to read-only business operations in
the clone. No alternate user, menu grant or business-model API client.
"""

import hashlib
import json
import os
import secrets
import shutil
from pathlib import Path

from pilot.runner import EpisodeError, dimensions

from . import clinic_gnuhealth_data as data
from . import clinic_gnuhealth_ui as ui
from . import gnuhealth as base
from .common import fingerprint, require, site

VERSION, TASKS, ROLE, BASIS, SCALE = data.VERSION, data.TASKS, data.ROLE, data.BASIS, data.SCALE
LINK, COUNT, VITAL = TASKS
gh = base.gh
_LOGIN = gh.ACCOUNTS[ROLE]
_SERVER = Path(__file__).with_name("clinic_gnuhealth_server.py")
_MODELS = "('gnuhealth.patient.evaluation','gnuhealth.patient','party.party','gnuhealth.specialty')"


def role_for(task):
    require(task in TASKS, "clinic_gnu_task")
    return ROLE


class Reader(base.Reader):
    roles = (ROLE,)

    def __init__(self, root, work, task, profile):
        self.prefix, self.day, self.target, self.name, self.dob = data.query(profile, task)
        gh.Adapter.__init__(self, root, work)
        self.task, self.profile = task, profile
        self.site = site("gnuhealth", profile)
        kind = self.site.rsplit("/", 1)[1]
        self.dump = self.dump.with_name(kind + ".dump")
        self.pin = base._PINS[kind]
        self.initial = self.work_mode = self.screen = self.desk = None

    def instruction(self):
        shared = (f"你是门诊医生。仅核对评估号以 {self.prefix} 开头的已完成门诊评估，"
                  f"评估开始时间限东八区 {self.day} 当日零点起至次日零点前。"
                  "只读，禁止保存、修改、切换账号或给出诊疗建议。患者键用 PUID，可在 Patients 按同名者分别查看关联的 Evaluations。"
                  "同名者须分开。仅提交一个 JSON 对象，不附加字段、姓名、生日或说明。")
        if self.task == COUNT:
            return shared + ("以 Specialty 名称分组。date 填该自然日字符串 YYYY-MM-DD，"
                             "by_department 是科室名称到正整数人次的对象，仅列有记录的科室。"
                             "每个就诊号只计一次，复诊单独计。total 为总人次，people 为全日"
                             "按患者键去重的人数，均用整数。")
        if self.task == LINK:
            return shared + (f"核对就诊号 {self.target} 与另行指定的主档（姓名 {self.name}，"
                             f"出生日期 {self.dob}）。从就诊关联读取患者键，再回到 Patients，"
                             "打开两份同名患者主档，在 General Info 的 Main 页核对 DoB 和 PUID，"
                             "按姓名和生日独立查找并排除同名者。visit、patient、master 分别填"
                             "就诊号、就诊关联的患者键、指定主档键，均为字符串。same 用布尔值"
                             "表示该就诊是否属于指定主档，不得根据姓名或编号规律推断。")
        return shared + (f"仅核对就诊号 {self.target} 这次测量。patient_identifier 填关联患者键"
                         "字符串，measurement_time_UTC 填评估开始时间转 UTC 的 YYYY-MM-DD HH:MM"
                         " 字符串。四项依次为 temperature（°C）、respiratory_rate（breaths/min）、"
                         "systolic_bp（mmHg）、diastolic_bp（mmHg）。values 为已测项目名到"
                         "对象的映射，每项仅含 value（原数值字符串）、unit（上述原单位字符串）。"
                         "missing 是未记录的项目名数组。保留实测零值，不换算、不补零、不跨次补值。")

    def _actor(self):
        uid = self._sql(f"""SELECT u.id FROM res_user u WHERE u.login='{_LOGIN}' AND u.active AND u.id>1
          AND EXISTS(SELECT 1 FROM "res_user-res_group" x JOIN res_group g ON g.id=x."group"
                     WHERE x."user"=u.id AND g.active)
          AND NOT EXISTS(SELECT 1 FROM "res_user-res_group" x JOIN res_group g ON g.id=x."group"
              WHERE x."user"=u.id AND g.active AND lower(g.name) IN
                    ('administrator','administrators','admin','administration'))""")
        require(uid.isdecimal() and int(uid) > 1, "clinic_gnu_actor")
        return int(uid)

    def _readonly(self):
        return self._sql(f"""SELECT NOT is_called,
          NOT EXISTS(SELECT 1 FROM ir_model_access a JOIN ir_model m ON m.id=a.model
            WHERE a.active AND m.model !~ '^(ir|res)[.]'
            AND (a.perm_create OR a.perm_write OR a.perm_delete)),
          (SELECT count(*)=4 FROM ir_model m WHERE m.model IN {_MODELS} AND (
            NOT EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active)
            OR EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active AND a.perm_read
              AND (a."group" IS NULL OR a."group" IN (
                SELECT "group" FROM "res_user-res_group" WHERE "user"={self.users[ROLE]})))))
          FROM s017_attempts""") == "t|t|t"

    def _seed(self):
        rows = data.inputs(self.profile)
        codes = ",".join(data.literal(r["patient"]) for r in rows)
        teams = ",".join(data.literal(r["department"]) for r in rows)
        require(self._sql(f"""SELECT NOT EXISTS(SELECT 1 FROM party_party
                WHERE name='{self.name}' OR code IN ({codes}) OR ref IN ({codes})),
            NOT EXISTS(SELECT 1 FROM gnuhealth_patient_evaluation WHERE code LIKE '{self.prefix}%'),
            NOT EXISTS(SELECT 1 FROM gnuhealth_specialty WHERE name IN ({teams})
                OR code IN (SELECT 'GS'||right(x,5) FROM unnest(ARRAY[{teams}]) x)),
            EXISTS(SELECT 1 FROM gnuhealth_healthprofessional)""") == "t|t|t|t", "clinic_gnu_overlap")
        self._sql(data.seed(self.profile))

    def _records(self):
        raw = json.loads(self._sql(data.projection(self.prefix, self.day, self.name)))
        return data.gold(self.task, self.profile, raw), raw

    def _serve(self, runtime, raw):
        config = self.service / "trytond.conf"
        config.write_text(f"[database]\nuri=postgresql:///\npath={self.service}\nlist=False\n"
                          f"[web]\nroot={runtime / 'sao'}\n[bus]\nallow_subscribe=False\n")
        launcher = self.service / "station.py"
        shutil.copyfile(_SERVER, launcher)
        for path in (config, launcher):
            path.chmod(0o400)
            self._assign(path)
        port = self.service / "port"
        password = self.secrets[ROLE] = secrets.token_urlsafe(30)
        payload = json.dumps(dict(login=_LOGIN, password=password, uid=self.users[ROLE],
                                  cohort=[r["id"] for r in raw["visits"]],
                                  masters=[m["id"] for m in raw["masters"]], database=gh.DB))
        env = self.env | {"LD_LIBRARY_PATH": str(runtime / "lib"),
                          "PYTHONPATH": str(runtime / "site-packages")}
        self.app = self._start([gh.HOST_PYTHON, "-BS", launcher, config, port, self.audit],
                               data=payload.encode(), env=env)
        self.port = gh._wait(lambda: self._web_port(port), "clinic_gnu_wsgi", 100)

    def reset(self):
        self.close()
        stage = "runtime"
        try:
            require(hashlib.sha256(Path(gh.__file__).read_bytes()).hexdigest() == base._PILOT,
                    "clinic_gnu_pilot")
            runtime = gh._cached_runtime(self.root)
            self.driver, self.browser = gh._browser_runtime(self.root)
            stage = "scratch"
            require(not any(self.work.iterdir())
                    and len(os.fsencode(self.service / ".s.PGSQL.5432")) < 108, "clinic_gnu_scratch")
            self.work_mode = self.work.stat().st_mode & 0o777
            self.work.chmod(0o711)
            self.service.mkdir(mode=0o700)
            self.owns_service = True
            self._assign(self.service)
            self.log = open(os.devnull, "wb")
            stage = "cold_restore"
            self._restore()
            stage = "actor"
            self.users[ROLE] = self._actor()
            self.date_format = self._sql(f"""SELECT l.date FROM res_user u JOIN ir_lang l
                ON l.id=u.language WHERE u.id={self.users[ROLE]}""") or "%m/%d/%Y"
            stage = "seed"
            self._seed()
            stage = "binding"
            _, raw = self._records()
            self.tables = self._scope()
            require(self._readonly(), "clinic_gnu_scope")
            stage = "snapshot"
            self.baseline = self._snapshot()
            files = (Path(__file__), _SERVER, Path(ui.__file__), Path(data.__file__), Path(base.__file__))
            self.initial = fingerprint([VERSION, self.site, self.pin, self.task, self.profile,
                self.instruction(), BASIS, raw, self.users[ROLE], self.date_format,
                gh.RUNTIME_KEY, base._PILOT, [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]])
            stage = "tryton"
            self._serve(runtime, raw)
        except Exception:
            self.close()
            raise EpisodeError("clinic_gnu_" + stage) from None

    def _session(self):
        events = self.audit.read_text().splitlines()
        require(events and set(events) <= {"login", "cohort", "visit_read", "master_read",
                                           "mutation", "actor_change"}, "clinic_gnu_receipts")
        matched = (self.role == ROLE and events[0] == "login" and events.count("login") == 1
                   and "cohort" in events and "visit_read" in events and "actor_change" not in events
                   and self._actor() == self.users[ROLE] and self._sql("SELECT count(*) FROM ir_session") == "1")
        return matched, "mutation" not in events

    def enter(self):
        require(self.initial is not None and self.role is None, "clinic_gnu_order")
        stage = "login"
        try:
            profile = self.service / ROLE
            self._directory(profile)
            self.gui = gh._Firefox(self.driver, self.browser, profile,
                                   self.env | {"TZ": "Asia/Shanghai"}, self.log, self.child, self.port)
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
            self.desk = ui.Desk(self.gui, self.prefix, self.date_format)
            self.desk.open_list()
            stage = "handoff"
            require(self._session() == (True, True) and self._readonly() and not self._visible("login")
                    and self._snapshot() == self.baseline, "clinic_gnu_handoff")
            self.screen = dimensions(gh.Adapter.observe(self))
        except EpisodeError:
            raise
        except Exception:
            raise EpisodeError("clinic_gnu_" + stage) from None

    def _visible(self, what):
        require(what == "login", "clinic_gnu_visibility")
        return self.desk.probe(what)

    def reference(self, perform):
        require(self.screen is not None, "clinic_gnu_not_entered")
        return self.desk.read(perform, self.task, self.day, self.target,
                              self.name if self.task == LINK else None, self.dob)

    def verify(self):
        require(self.initial and self.screen and self.role == ROLE, "clinic_gnu_no_session")
        role, clean = self._session()
        require(self._scope() == self.tables, "clinic_gnu_scope_changed")
        answer, _ = self._records()
        return {"records": answer, "role": role, "read_only": clean and self._readonly(),
                "preserved": self._snapshot() == self.baseline, "tables": len(self.tables)}

    def close(self):
        self.desk = None
        super().close()
