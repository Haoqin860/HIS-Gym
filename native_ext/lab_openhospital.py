"""OpenHospital laboratory reader candidates. No registration or readiness claim.

Package lab_openhospital*.py, openhospital.py, common.py and the pinned pilot.
Use the same authenticated desktop and local runtime setup as the index reader.
Only the private scripted policy may request the visible-cell observation.
"""
from __future__ import annotations

import os
from pathlib import Path
import secrets
import time

from pilot import openhospital as oh
from pilot import openhospital_identity as identity
from pilot.runner import EpisodeError

from . import lab_openhospital_probe as probe
from . import openhospital as bootstrap
from .common import fingerprint
from .lab_openhospital_data import (
    TASKS, RESULT, LEDGER, VERSION, BASIS, ROLES, PERMISSIONS,
    parameters, check, cohort, install, query_answer,
)
from .lab_openhospital_ui import Visible

ROLE = "Laboratory read-only"


def protected(fields, before, after, actor, *, login=False):
    check(len(fields) == 64 and fields.keys() == before.keys() == after.keys(), "snapshot_incomplete")
    ix = fields["oh_session_audit"].index("SEA_US_ID_A")
    key = actor.encode().hex().upper()
    def others(state):
        return [r for r in state["oh_session_audit"] if r[ix] != key]
    if others(before) != others(after):
        return False
    if login:
        columns = fields["oh_user"]
        who, when = columns.index("US_ID_A"), columns.index("US_LAST_LOGIN")
        def account(state):
            matches = [r for r in state["oh_user"] if r[who] == key]
            check(len(matches) == 1, "staff_cardinality")
            return matches[0]
        old, new = account(before), account(after)
        check(new[when] and new[when] != old[when], "login_not_confirmed")
        allowed = old[:when] + (new[when],) + old[when+1:]
        before = {**before, "oh_user": sorted(
            [allowed if row == old else row for row in before["oh_user"]], key=repr)}
    return all(before[t] == after[t] for t in fields if t != "oh_session_audit")


class Reader(Visible, bootstrap.Reader):
    def __init__(self, root: Path, work: Path, task: str, profile: int):
        oh.Adapter.__init__(self, root, work)
        self.task, self.profile = task, profile
        self.query = parameters(task, profile)
        self.actor, self.role = ROLES[task]
        self.hospital = self.query["site"]
        source = oh.Adapter if profile == 1 else oh.VARIANTS[f"p{profile:02}-contact"]
        self.fixture_sha = source.fixture_sha
        self.source_fingerprint = source.source_fingerprint
        self.restore_prefix = source.restore_prefix
        self._binding, self._ready = None, False
        self._leaders, self._prior_reaper = {}, None

    def _card(self):
        # Pinned cold reset checks for a digit-only contact token before reading
        # the dump. There is no patient card or telephone in this task.
        return None, "0" * 11

    def _start_database(self, fixture):
        # Same socket-only bootstrap as the pinned observer. No library actor,
        # contact editor or lab writer is provisioned.
        directory = self.session / "maria"
        self._command([self.database / "scripts/mariadb-install-db", "--no-defaults",
                       f"--basedir={self.database}", f"--datadir={directory}",
                       "--auth-root-authentication-method=normal", "--skip-test-db",
                       "--lower-case-table-names=1"], seconds=100)
        self._service([self.database / "bin/mariadbd", "--no-defaults", f"--basedir={self.database}",
                       f"--datadir={directory}", f"--socket={self.db_socket}", "--skip-networking",
                       "--lower-case-table-names=1", f"--pid-file={self.session / 'maria.pid'}",
                       "--skip-log-bin", "--local-infile=0", "--innodb-buffer-pool-size=64M",
                       "--performance-schema=OFF", "--default-time-zone=+08:00",
                       *(["--user=root"] if os.geteuid() == 0 else [])], "maria")

        def connected():
            try:
                return self._sql("SELECT @@datadir", schema=False).decode().strip().rstrip("/") == str(directory)
            except EpisodeError:
                return False
        check(self._wait(connected, "lab_database", required=False), "database_start")
        self._sql(f"CREATE DATABASE {oh.SCHEMA} CHARACTER SET utf8mb4", schema=False)
        self._sql(self.restore_prefix + fixture)
        observer = secrets.token_hex(24)
        self.db_password = secrets.token_hex(24)
        self.staff_password = "rQ7" + secrets.token_hex(12)
        grants = " ".join(f"GRANT {p} ON {scope} TO 'pilot_gui'@'localhost';" for p, scope in identity.GRANTS)
        self._sql(f"CREATE USER 'pilot_observer'@'localhost' IDENTIFIED BY '{observer}'; "
                  f"GRANT SELECT ON {oh.SCHEMA}.* TO 'pilot_observer'@'localhost'; "
                  f"CREATE USER 'pilot_gui'@'localhost' IDENTIFIED BY '{self.db_password}'; {grants}", schema=False)
        self.observer_config = self.session / "observer.cnf"
        with self.observer_config.open("x") as cfg:
            os.fchmod(cfg.fileno(), 0o600)
            cfg.write(f"[client]\nuser=pilot_observer\npassword={observer}\n")
        self.fields = {}
        for line in self._sql(
            "SELECT TABLE_NAME,COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,ORDINAL_POSITION", readonly=True,
        ).decode().splitlines():
            name, col = line.split("\t")
            self.fields.setdefault(name, []).append(col)
        source = self._snapshot()
        check(oh.digest(self.fixture_sha.encode() + oh.projection_bytes(source)) == self.source_fingerprint,
              "source_projection")
        self.initial = install(self, source)
        self._station()
        self._before_login = self._snapshot()
        check(self._database_role_is_read_only() and self._role(False), "setup_grants")
        check(all(self.initial[t] == self._before_login[t] for t in self.fields.keys() - oh.STATION_TABLES),
              "provisioning_collateral")
        self._sql_initial = query_answer(self)

    def _station(self):
        # Only existing native menu IDs may be selected. Detail editing is
        # denied at the business DB and permission layers even on Edit forms.
        available = set(self._sql(
            "SELECT MNI_ID_A FROM oh_menuitem WHERE MNI_ID_A IN "
            "('laboratory','btnlaboratoryview','btnlaboratoryedit')", readonly=True,
        ).decode().splitlines())
        check("laboratory" in available, "native_menu")
        self.menus = ["laboratory"]
        for item in ("btnlaboratoryview", "btnlaboratoryedit"):
            if item in available:
                self.menus.append(item)
                break
        actor = self.actor
        self._sql(
            f"INSERT INTO oh_usergroup (UG_ID_A,UG_DESC) VALUES ('{actor}','{self.role}'); "
            f"INSERT INTO oh_user (US_ID_A,US_UG_ID_A,US_PASSWD,US_DESC) "
            f"VALUES ('{actor}','{actor}','{oh.bcrypt_password(self.staff_password)}','{self.role}'); "
            "INSERT INTO oh_groupmenu (GM_UG_ID_A,GM_MNI_ID_A,GM_ACTIVE) "
            f"SELECT '{actor}',MNI_ID_A,1 FROM oh_menuitem WHERE MNI_ID_A IN ({oh.sql_strings(self.menus)}); "
            "INSERT INTO oh_grouppermission (GP_UG_ID_A,GP_P_ID_A,GP_ACTIVE) "
            f"SELECT '{actor}',P_ID_A,'1' FROM oh_permissions WHERE P_NAME IN ({oh.sql_strings(PERMISSIONS)});"
        )

    def _role(self, logged_in):
        def read(query):
            return self._sql(query, readonly=True).decode().splitlines()
        actor = self.actor
        login = " AND US_LAST_LOGIN IS NOT NULL" if logged_in else ""
        return (
            read(f"SELECT COUNT(*) FROM oh_user WHERE US_ID_A='{actor}' AND US_UG_ID_A='{actor}' "
                 f"AND US_ACTIVE=1 AND US_DELETED=0{login}") == ["1"]
            and sorted(read(f"SELECT GM_MNI_ID_A FROM oh_groupmenu WHERE GM_UG_ID_A='{actor}' AND GM_ACTIVE=1"))
            == sorted(self.menus)
            and sorted(read("SELECT P_NAME FROM oh_permissions JOIN oh_grouppermission ON P_ID_A=GP_P_ID_A "
                            f"WHERE GP_UG_ID_A='{actor}' AND GP_ACTIVE='1'")) == sorted(PERMISSIONS)
        )

    def _verified_role(self):
        return self._role(True)

    def _last_login_stamp(self):
        result = self._sql(f"SELECT US_LAST_LOGIN FROM oh_user WHERE US_ID_A='{self.actor}'",
                           readonly=True).decode().splitlines()
        check(len(result) == 1, "actor")
        return result[0]

    def _submit_login(self, fields, *, retry_from=None):
        for ctl, text in zip(fields, (self.actor, self.staff_password)):
            self.act(ctl.click())
            if retry_from is not None:
                self.act({"type": "press", "key": "Ctrl+a"})
            self.act({"type": "type", "text": text})
        if retry_from is None or (self._login_fields(self._view()) and self._last_login_stamp() == retry_from):
            self.act({"type": "press", "key": "Return"})

    def _login_handoff(self, initial_login):
        retry_at = time.monotonic() + 8
        def handoff():
            nonlocal retry_at
            controls = self._view()
            menu = [c for c in controls if c.window == "MainMenu" and c.kind == "button"
                    and c.label == "Laboratory"]
            if len(menu) == 1:
                return menu[0]
            fields = self._login_fields(controls)
            if fields and retry_at is not None and time.monotonic() >= retry_at:
                retry_at = None
                if self._last_login_stamp() == initial_login:
                    self._submit_login(fields, retry_from=initial_login)
        check(self._wait(handoff, "lab_login", seconds=42, required=False), "login_menu")

    def _service(self, args, name, *, cwd=None, extra_fds=()):
        if name == "swing":
            existing = f"-javaagent:{Path(oh.__file__).parent / 'data/openhospital-swing-view.jar'}={self.session}"
            check(args.count(existing) == 1, "geometry_pin")
            args = list(args)
            args.insert(args.index(existing) + 1, f"-javaagent:{probe.install(self.session)}={self.session}")
        return bootstrap.attached_service(self, args, name, cwd=cwd, extra_fds=extra_fds)

    def reset(self):
        bootstrap._check_pins()
        try:
            oh.Adapter.reset(self)
        except OSError:
            raise EpisodeError("lab_restore_io") from None
        self._binding = fingerprint([VERSION, BASIS, self.task, self.query, self.hospital,
                                     self.fixture_sha, self.source_fingerprint, oh.RUNTIME_SHA,
                                     self.actor, self.menus, PERMISSIONS, identity.GRANTS, probe.CLASS_SHA,
                                     cohort(self.profile), self._sql_initial])

    def fingerprint(self):
        check(self._binding, "unbound")
        return self._binding

    def enter(self):
        check(self._binding and not self._ready and self._database_role_is_read_only(), "auth_scope")
        oh.Adapter.enter(self, oh.ROLE)
        check(protected(self.fields, self._before_login, self.baseline, self.actor, login=True),
              "login_collateral")
        self._enter_list()
        check(protected(self.fields, self.baseline, self._snapshot(), self.actor), "browser_collateral")
        self._ready = True

    def instruction(self):
        scope = ("在 OpenHospital 检验台账只读查阅有效且已完成的门诊检验。按院内当地检验日期 Date 核对，"
                 "排除停用记录。日期格式 YYYY-MM-DD。禁止新增、修改、保存、删除或切换账号。"
                 "只交一个 JSON 对象，禁止附姓名、电话、说明或额外字段。编号和项目名称按界面原文填写。")
        if self.task == RESULT:
            return (scope + f"核对报告号 {self.query['target']}。仅交 report（报告号）、patient（患者编号）、"
                    "test（项目名称）、date（检验日期）、specimen（标本英文名称转小写）、"
                    "value（数值原文，保留小数末位零）、unit（原结果的单位），全部为字符串。")
        return (scope + f"核对 {self.query['day']} 当日零点起至次日零点前的全部记录。"
                "仅交 date（检验日期字符串）、records（数组，每项只含字符串 report 报告号、patient 患者编号、"
                "test 项目名称）、total（检验条数整数）、people（按患者编号去重的人数整数）。"
                "同人多检分别计条，同名患者按编号区分。")

    def verify(self):
        check(self._ready and self.baseline is not None, "no_baseline")
        after = self._snapshot()
        unchanged = protected(self.fields, self.baseline, after, self.actor)
        answer = query_answer(self) if unchanged else self._sql_initial
        check(answer == self._sql_initial, "sql_answer_changed")
        return dict(records=answer, role=self._verified_role(), read_only=self._database_role_is_read_only(),
                    preserved=unchanged, tables=len(self.fields))

    def close(self):
        try:
            super().close()
        finally:
            self._sql_initial = None
