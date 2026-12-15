"""Pre-calibration Swing readers for the two OpenHospital inpatient handoffs."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from pilot import openhospital as oh
from pilot import openhospital_identity as identity
from pilot.runner import EpisodeError

from . import openhospital as bootstrap
from . import ward_openhospital_probe as probe
from .common import fingerprint, site
from .ward_openhospital_data import (
    ADMISSIONS,
    BASIS,
    ROLE,
    ROSTER,
    TASKS,
    VERSION,
    check,
    cohort,
    install,
    parameters,
    query_answer,
)
from .ward_openhospital_ui import Visible

__all__ = ["ADMISSIONS", "BASIS", "ROLE", "ROSTER", "TASKS", "VERSION", "Reader"]
PERMISSIONS = ("admissions.read",)
# Admission/Patient is the native browser. No Add/Edit/Discharge/Transfer actions.
HISTORY_MENUS = ("btnadmhistory", "btnadmhist", "btnadmlist")


def protected(fields, before, after, actor, *, login=False):
    check(len(fields) == 64 and fields.keys() == before.keys() == after.keys(), "snapshot")
    key = actor.encode().hex().upper()
    audit = "oh_session_audit"
    index = fields[audit].index("SEA_US_ID_A")

    def others(state):
        return [r for r in state[audit] if r[index] != key]

    if others(before) != others(after):
        return False
    if login:
        columns = fields["oh_user"]
        uid, stamp = columns.index("US_ID_A"), columns.index("US_LAST_LOGIN")

        def account(snapshot):
            found = [r for r in snapshot["oh_user"] if r[uid] == key]
            check(len(found) == 1, "login_account")
            return found[0]

        old, new = account(before), account(after)
        check(new[stamp] and new[stamp] != old[stamp], "login_stamp")
        permitted = old[:stamp] + (new[stamp],) + old[stamp + 1 :]
        users = sorted((permitted if r == old else r for r in before["oh_user"]), key=repr)
        before = {**before, "oh_user": users}
    return all(before[t] == after[t] for t in fields if t != audit)


class Reader(Visible, bootstrap.Reader):
    roles = (ROLE,)

    def __init__(self, root: Path, work: Path, task: str, profile: int):
        oh.Adapter.__init__(self, root, work)
        self.query = parameters(task, profile)
        self.profile, self.task = profile, task
        # Only cardinality gates are exposed to the UI. Never supply the
        # reference policy with an identifier or answer from the observer.
        _, people, stays, _ = cohort(profile)
        self._people, self._stays = len(people), len(stays)
        self.actor = f"census_p{profile:02}"
        self.hospital = site("openhospital", profile)
        source = oh.Adapter if profile == 1 else oh.VARIANTS[f"p{profile:02}-contact"]
        self.fixture_sha = source.fixture_sha
        self.source_fingerprint = source.source_fingerprint
        self.restore_prefix = source.restore_prefix
        self._binding, self._ready = None, False
        self._prior_reaper, self._leaders = None, {}

    def _card(self):
        # The upstream cold reset validates the format of an unused contact
        # token. Never read a contact card, normalize a patient or edit a chart.
        return None, "0" * 11

    def _start_database(self, fixture):
        directory = self.session / "maria"
        self._command(
            [
                self.database / "scripts/mariadb-install-db",
                "--no-defaults",
                f"--basedir={self.database}",
                f"--datadir={directory}",
                "--auth-root-authentication-method=normal",
                "--skip-test-db",
                "--lower-case-table-names=1",
            ],
            seconds=100,
        )
        self._service(
            [
                self.database / "bin/mariadbd",
                "--no-defaults",
                f"--basedir={self.database}",
                f"--datadir={directory}",
                f"--socket={self.db_socket}",
                "--skip-networking",
                "--lower-case-table-names=1",
                f"--pid-file={self.session / 'maria.pid'}",
                "--skip-log-bin",
                "--local-infile=0",
                "--innodb-buffer-pool-size=64M",
                "--performance-schema=OFF",
                "--default-time-zone=+08:00",
                *(["--user=root"] if os.geteuid() == 0 else []),
            ],
            "maria",
        )

        def connected():
            try:
                return self._sql("SELECT @@datadir", schema=False).decode().strip().rstrip("/") == str(
                    directory
                )
            except EpisodeError:
                return False

        check(self._wait(connected, "ward_database", required=False), "database_start")
        self._sql(f"CREATE DATABASE {oh.SCHEMA} CHARACTER SET utf8mb4", schema=False)
        self._sql(self.restore_prefix + fixture)
        observer = secrets.token_hex(24)
        self.db_password = secrets.token_hex(24)
        self.staff_password = "rQ7" + secrets.token_hex(12)
        grants = " ".join(f"GRANT {p} ON {scope} TO 'pilot_gui'@'localhost';" for p, scope in identity.GRANTS)
        self._sql(
            f"CREATE USER 'pilot_observer'@'localhost' IDENTIFIED BY '{observer}'; "
            f"GRANT SELECT ON {oh.SCHEMA}.* TO 'pilot_observer'@'localhost'; "
            f"CREATE USER 'pilot_gui'@'localhost' IDENTIFIED BY '{self.db_password}'; {grants}",
            schema=False,
        )
        self.observer_config = self.session / "observer.cnf"
        with self.observer_config.open("x") as config:
            os.fchmod(config.fileno(), 0o600)
            config.write(f"[client]\nuser=pilot_observer\npassword={observer}\n")
        self.fields = {}
        for line in (
            self._sql(
                "SELECT TABLE_NAME,COLUMN_NAME FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,ORDINAL_POSITION",
                readonly=True,
            )
            .decode()
            .splitlines()
        ):
            table, column = line.split("\t")
            self.fields.setdefault(table, []).append(column)
        source = self._snapshot()
        check(
            len(self.fields) == 64
            and oh.digest(self.fixture_sha.encode() + oh.projection_bytes(source)) == self.source_fingerprint,
            "source_projection",
        )
        self._station()
        station = self._snapshot()
        self._check_station_delta(source, station)
        check(self._database_role_is_read_only() and self._role(False), "station_grants")
        self.initial = install(self, station)
        self._before_login = self.initial
        self._sql_initial = query_answer(self)

    def _station(self):
        optional = (
            self._sql(
                f"SELECT MNI_ID_A FROM oh_menuitem WHERE MNI_ID_A IN ({oh.sql_strings(HISTORY_MENUS)})",
                readonly=True,
            )
            .decode()
            .splitlines()
        )
        self.menus = ("admission",) + tuple(x for x in HISTORY_MENUS if x in optional)[:1]
        actor = self.actor
        self._sql(
            f"INSERT INTO oh_usergroup (UG_ID_A,UG_DESC) VALUES ('{actor}','{ROLE}'); "
            f"INSERT INTO oh_user (US_ID_A,US_UG_ID_A,US_PASSWD,US_DESC) "
            f"VALUES ('{actor}','{actor}','{oh.bcrypt_password(self.staff_password)}','{ROLE}'); "
            "INSERT INTO oh_groupmenu (GM_UG_ID_A,GM_MNI_ID_A,GM_ACTIVE) "
            f"SELECT '{actor}',MNI_ID_A,1 FROM oh_menuitem WHERE MNI_ID_A IN ({oh.sql_strings(self.menus)}); "
            "INSERT INTO oh_grouppermission (GP_UG_ID_A,GP_P_ID_A,GP_ACTIVE) "
            f"SELECT '{actor}',P_ID_A,'1' FROM oh_permissions WHERE P_NAME IN ({oh.sql_strings(PERMISSIONS)});"
        )

    def _check_station_delta(self, source, current):
        expected = {
            "oh_usergroup": ("UG_ID_A", 1),
            "oh_user": ("US_ID_A", 1),
            "oh_groupmenu": ("GM_UG_ID_A", len(self.menus)),
            "oh_grouppermission": ("GP_UG_ID_A", len(PERMISSIONS)),
        }
        key = self.actor.encode().hex().upper()
        for table, columns in self.fields.items():
            rows = current[table]
            if table in expected:
                name, n = expected[table]
                index = columns.index(name)
                rows = [r for r in rows if r[index] != key]
                check(len(current[table]) == len(rows) + n, "station_count")
            check(source[table] == rows, "station_collateral")

    def _role(self, logged_in):
        def read(sql):
            return self._sql(sql, readonly=True).decode().splitlines()

        actor = self.actor
        login = " AND US_LAST_LOGIN IS NOT NULL" if logged_in else ""
        return (
            read(
                "SELECT COUNT(*) FROM oh_user JOIN oh_usergroup ON US_UG_ID_A=UG_ID_A "
                f"WHERE US_ID_A='{actor}' AND UG_ID_A='{actor}' AND UG_DESC='{ROLE}' "
                f"AND US_ACTIVE=1 AND US_DELETED=0{login}"
            )
            == ["1"]
            and sorted(read(f"SELECT GM_MNI_ID_A FROM oh_groupmenu WHERE GM_UG_ID_A='{actor}' AND GM_ACTIVE=1"))
            == sorted(self.menus)
            and sorted(
                read(
                    "SELECT P_NAME FROM oh_permissions JOIN oh_grouppermission ON P_ID_A=GP_P_ID_A "
                    f"WHERE GP_UG_ID_A='{actor}' AND GP_ACTIVE='1'"
                )
            )
            == sorted(PERMISSIONS)
        )

    def _verified_role(self):
        return self._role(True)

    def _last_login_stamp(self):
        result = (
            self._sql(f"SELECT US_LAST_LOGIN FROM oh_user WHERE US_ID_A='{self.actor}'", readonly=True)
            .decode()
            .splitlines()
        )
        check(len(result) == 1, "actor")
        return result[0]

    def _submit_login(self, fields, *, retry_from=None):
        for ctl, value in zip(fields, (self.actor, self.staff_password), strict=True):
            self.act(ctl.click())
            if retry_from is not None:
                self.act({"type": "press", "key": "Ctrl+a"})
            self.act({"type": "type", "text": value})
        if retry_from is None or (self._login_fields(self._view()) and self._last_login_stamp() == retry_from):
            self.act({"type": "press", "key": "Return"})

    def _service(self, args, name, *, cwd=None, extra_fds=()):
        if name == "swing":
            existing = (
                f"-javaagent:{Path(oh.__file__).parent / 'data/openhospital-swing-view.jar'}={self.session}"
            )
            check(args.count(existing) == 1, "geometry_pin")
            args = list(args)
            args.insert(args.index(existing) + 1, f"-javaagent:{probe.install(self.session)}={self.session}")
        # Retain the sandbox's process ownership, cleanup and pinned login controls.
        return bootstrap.attached_service(self, args, name, cwd=cwd, extra_fds=extra_fds)

    def reset(self):
        try:
            bootstrap._check_pins()
            oh.Adapter.reset(self)
        except OSError:
            raise EpisodeError("ward_oh_restore_io") from None
        self._binding = fingerprint(
            [
                VERSION,
                BASIS,
                self.task,
                self.query,
                self.hospital,
                self.fixture_sha,
                self.source_fingerprint,
                oh.RUNTIME_SHA,
                self.actor,
                ROLE,
                self.menus,
                PERMISSIONS,
                identity.GRANTS,
                probe.CLASS_SHA,
                cohort(self.profile),
                self._sql_initial,
            ]
        )

    def fingerprint(self):
        check(self._binding, "unbound")
        return self._binding

    def enter(self):
        check(self._binding and not self._ready and self._database_role_is_read_only(), "auth_scope")
        oh.Adapter.enter(self, oh.ROLE)
        check(
            protected(self.fields, self._before_login, self.baseline, self.actor, login=True),
            "login_collateral",
        )
        self._enter_list()
        check(protected(self.fields, self.baseline, self._snapshot(), self.actor), "browser_collateral")
        self._ready = True

    def instruction(self):
        common = (
            "仅在 OpenHospital 只读查阅有效住院登记，院内时间为东八区，时间字符串按 "
            "YYYY-MM-DD HH:MM:SS 原样提交。病区名称即病区代码。禁止修改、保存、出入院操作或切换账号。"
            "仅交一个 JSON 对象，不附姓名、电话、解释或其他字段。"
        )
        if self.task == ROSTER:
            return common + (
                f"请核对病区 {self.query['ward']} 在 {self.query['asof']} 冻结时点的在院名册。"
                "按当前病区，含早前入院及已转入者，排除已转出及截至此刻已出院者。"
                "ward 填病区代码字符串，asof 填统计时点，entries 为数组，每次在院登记一项，"
                "仅含 stay（住院登记号字符串）和 patient（患者档案号字符串），同名者按编号区分。"
            )
        return common + (
            f"请汇总全院从 {self.query['start']}（含）至 {self.query['end']}（不含）"
            "按实际入院时间统计的住院人次。同人再入院分别计次，已出院也计入。"
            "按入院时病区归组，窗口内入院登记均未转区。start、end 分别填起止时刻，"
            "total 填全院入院总人次整数，by_ward 为以有入院的病区代码为键、人次整数为值的对象。"
            "不得附患者或登记明细。"
        )

    def verify(self):
        check(self._ready and self.baseline is not None, "no_baseline")
        unchanged = protected(self.fields, self.baseline, self._snapshot(), self.actor)
        answer = query_answer(self) if unchanged else self._sql_initial
        check(answer == self._sql_initial, "oracle_changed")
        return {
            "records": answer,
            "tables": len(self.fields),
            "role": self._verified_role(),
            "read_only": self._database_role_is_read_only(),
            "preserved": unchanged,
        }

    def close(self):
        try:
            super().close()
        finally:
            self._sql_initial = None
