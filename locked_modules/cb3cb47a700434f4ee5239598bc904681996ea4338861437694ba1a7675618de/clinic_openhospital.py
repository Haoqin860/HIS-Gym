"""Private OPD GUI readers. Enter stops at MainMenu before any search or navigation."""

from __future__ import annotations

import os
import re
import secrets
import time
from pathlib import Path

from pilot import openhospital as oh
from pilot import openhospital_identity as identity
from pilot.runner import EpisodeError

from . import clinic_openhospital_probe as probe
from . import openhospital as bootstrap
from .clinic_openhospital_data import (
    BASIS,
    COUNTS,
    LINK,
    LINK_AUDIT,
    LINK_SETTING,
    LINK_VERSION,
    ROLE,
    ROLES,
    SCALE,
    TASKS,
    VERSION,
    check,
    check_delta,
    cohort,
    install,
    parameters,
    query_answer,
    role_for,
)
from .clinic_openhospital_ui import Visible, opd_button
from .common import fingerprint

__all__ = [
    "BASIS",
    "COUNTS",
    "LINK",
    "LINK_VERSION",
    "ROLE",
    "SCALE",
    "TASKS",
    "VERSION",
    "Reader",
    "role_for",
]

_EXTENDED_JAR = "data/openhospital_identity-swing-view.jar"


def _extended_settings(session):
    """Switch only the generated private settings, before starting the JVM."""
    path = session / "rsc/settings.properties"
    try:
        check(
            not session.is_symlink()
            and not path.parent.is_symlink()
            and not path.is_symlink()
            and path.is_file()
            and path.stat().st_nlink == 1,
            "extended_settings_path",
        )
        lines = path.read_text().splitlines()
        keys = [i for i, line in enumerate(lines) if re.match(r"^\s*PATIENTEXTENDED(?:\s|[:=]|$)", line)]
        check(len(keys) == 1 and lines[keys[0]] == "PATIENTEXTENDED=no", "extended_settings_source")
        lines[keys[0]] = LINK_SETTING
        path.write_text("\n".join(lines) + "\n")
        check(path.read_text().splitlines() == lines, "extended_settings_readback")
    except (OSError, UnicodeError):
        raise EpisodeError("opd_extended_settings_io") from None


def protected(fields, before, after, actor, *, login=False):
    check(len(fields) == 64 and fields.keys() == before.keys() == after.keys(), "snapshot_incomplete")
    ix = fields["oh_session_audit"].index("SEA_US_ID_A")
    key = actor.encode().hex().upper()

    def others(state):
        return [r for r in state["oh_session_audit"] if r[ix] != key]

    if others(before) != others(after):
        return False
    old_count, new_count = (sum(r[ix] == key for r in state["oh_session_audit"]) for state in (before, after))
    if (old_count, new_count) != ((0, 1) if login else (1, 1)):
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
        allowed = old[:when] + (new[when],) + old[when + 1 :]
        before = {
            **before,
            "oh_user": sorted([allowed if row == old else row for row in before["oh_user"]], key=repr),
        }
    return all(before[t] == after[t] for t in fields if t != "oh_session_audit")


class Reader(Visible, bootstrap.Reader):
    def __init__(self, root: Path, work: Path, task: str, profile: int):
        oh.Adapter.__init__(self, root, work)
        self.task, self.profile = task, profile
        self.version = LINK_VERSION if task == LINK else VERSION
        self.query = parameters(task, profile)
        self.role, self.permissions = ROLES[task]
        self.roles = (self.role,)
        self.actor = ("lk_" if task == LINK else "st_") + f"p{profile:02}"
        self._leaders, self._prior_reaper = {}, None
        self.hospital = self.query["site"]
        source = oh.Adapter if profile == 1 else oh.VARIANTS[f"p{profile:02}-contact"]
        self.fixture_sha = source.fixture_sha
        self.source_fingerprint = source.source_fingerprint
        self.restore_prefix = source.restore_prefix
        self._binding, self._ready = None, False
        self._reference_projection = None

    def _card(self):
        # Pinned cold reset checks for a digit-only contact token before reading
        # the dump. There is no patient card or telephone in this task.
        return None, "0" * 11

    def _start_database(self, fixture):
        # Socket-only bootstrap as in the pinned GUI observer.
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

        check(self._wait(connected, "opd_database", required=False), "database_start")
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
        with self.observer_config.open("x") as cfg:
            os.fchmod(cfg.fileno(), 0o600)
            cfg.write(f"[client]\nuser=pilot_observer\npassword={observer}\n")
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
            name, col = line.split("\t")
            self.fields.setdefault(name, []).append(col)
        source = self._snapshot()
        check(
            oh.digest(self.fixture_sha.encode() + oh.projection_bytes(source)) == self.source_fingerprint,
            "source_projection",
        )
        station = self._station(source)
        self.initial = install(self, station)
        self._before_login = self.initial
        check(self._database_role_is_read_only() and self._role(False), "setup_grants")
        self._sql_initial = query_answer(self)
        if self.task == LINK:
            check(self._sql_initial["same"], "seed_relation")

    def _station(self, source):
        def read(sql):
            return self._sql(sql, readonly=True).decode().splitlines()

        self.menus = ["opd"]
        if self.task == LINK:
            self.menus.extend(("admission", "btnadmedit"))
        available = read(
            "SELECT MNI_ID_A FROM oh_menuitem WHERE MNI_ID_A IN "
            "('opd','admission','btnadmedit','btnopdview','btnopdedit')"
        )
        check(set(self.menus) <= set(available), "menu_missing")
        # Open the existing detail dialog only if View is available or the
        # native menu uses Edit to inspect. Database and business writes stay denied.
        for key in ("btnopdview", "btnopdedit"):
            if key in available:
                self.menus.append(key)
                break
        ids = read(
            "SELECT P_ID_A FROM oh_permissions WHERE P_NAME IN (" + oh.sql_strings(self.permissions) + ")"
        )
        check(len(ids) == len(self.permissions), "missing_permission")
        actor = self.actor
        self._sql(
            f"INSERT INTO oh_usergroup (UG_ID_A,UG_DESC) VALUES ('{actor}','{self.role}'); "
            "INSERT INTO oh_user (US_ID_A,US_UG_ID_A,US_PASSWD,US_DESC,US_ACTIVE) VALUES "
            f"('{actor}','{actor}','{oh.bcrypt_password(self.staff_password)}','{self.role}',1),"
            f"('opd_seed','{actor}','{oh.bcrypt_password(secrets.token_hex(24))}','Synthetic input',0); "
            "INSERT INTO oh_groupmenu (GM_UG_ID_A,GM_MNI_ID_A,GM_ACTIVE) "
            f"SELECT '{actor}',MNI_ID_A,1 FROM oh_menuitem WHERE MNI_ID_A IN ({oh.sql_strings(self.menus)}); "
            "INSERT INTO oh_grouppermission (GP_UG_ID_A,GP_P_ID_A,GP_ACTIVE) "
            f"SELECT '{actor}',P_ID_A,'1' FROM oh_permissions WHERE P_NAME IN ({oh.sql_strings(self.permissions)});"
        )
        station = self._snapshot()
        check_delta(
            self.fields,
            source,
            station,
            {
                "oh_usergroup": [{"UG_ID_A": actor, "UG_DESC": self.role}],
                "oh_user": [
                    {"US_ID_A": actor, "US_UG_ID_A": actor, "US_ACTIVE": "1"},
                    {"US_ID_A": "opd_seed", "US_UG_ID_A": actor, "US_ACTIVE": "0"},
                ],
                "oh_groupmenu": [{"GM_UG_ID_A": actor, "GM_MNI_ID_A": m} for m in self.menus],
                "oh_grouppermission": [{"GP_UG_ID_A": actor, "GP_P_ID_A": p} for p in ids],
            },
        )
        return station

    def _role(self, logged_in):
        def read(query):
            return self._sql(query, readonly=True).decode().splitlines()

        actor = self.actor
        login = " AND US_LAST_LOGIN IS NOT NULL" if logged_in else ""
        return (
            read(
                f"SELECT COUNT(*) FROM oh_user WHERE US_ID_A='{actor}' AND US_UG_ID_A='{actor}' "
                f"AND US_ACTIVE=1 AND US_DELETED=0{login}"
            )
            == ["1"]
            and sorted(
                read(f"SELECT GM_MNI_ID_A FROM oh_groupmenu WHERE GM_UG_ID_A='{actor}' AND GM_ACTIVE=1")
            )
            == sorted(self.menus)
            and sorted(
                read(
                    "SELECT P_NAME FROM oh_permissions JOIN oh_grouppermission ON P_ID_A=GP_P_ID_A "
                    f"WHERE GP_UG_ID_A='{actor}' AND GP_ACTIVE='1'"
                )
            )
            == sorted(self.permissions)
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
        for ctl, text in zip(fields, (self.actor, self.staff_password)):
            self.act(ctl.click())
            if retry_from is not None:
                self.act({"type": "press", "key": "Ctrl+a"})
            self.act({"type": "type", "text": text})
        if retry_from is None or (
            self._login_fields(self._view()) and self._last_login_stamp() == retry_from
        ):
            self.act({"type": "press", "key": "Return"})

    def _login_handoff(self, initial_login):
        retry_at = time.monotonic() + 8

        def handoff():
            nonlocal retry_at
            controls = self._view()
            menu = opd_button(controls)
            if menu:
                return menu
            fields = self._login_fields(controls)
            if fields and retry_at is not None and time.monotonic() >= retry_at:
                retry_at = None
                if self._last_login_stamp() == initial_login:
                    self._submit_login(fields, retry_from=initial_login)

        check(self._wait(handoff, "opd_login", seconds=42, required=False), "login_menu")

    def _service(self, args, name, *, cwd=None, extra_fds=()):
        if name == "swing":
            existing = (
                f"-javaagent:{Path(oh.__file__).parent / 'data/openhospital-swing-view.jar'}={self.session}"
            )
            check(args.count(existing) == 1, "geometry_pin")
            args = list(args)
            pos = args.index(existing)
            if self.task == LINK:
                _extended_settings(self.session)
                args[pos] = f"-javaagent:{Path(oh.__file__).parent / _EXTENDED_JAR}={self.session}"
            args.insert(pos + 1, f"-javaagent:{probe.install(self.session)}={self.session}")
        return bootstrap.attached_service(self, args, name, cwd=cwd, extra_fds=extra_fds)

    def reset(self):
        try:
            bootstrap._check_pins()
            oh.Adapter.reset(self)
        except Exception as exc:
            self.close()
            if isinstance(exc, EpisodeError):
                raise
            raise EpisodeError(
                "opd_restore_io" if isinstance(exc, OSError) else "opd_restore_contract"
            ) from None
        self._binding = fingerprint(
            [
                self.version,
                BASIS,
                self.task,
                self.query,
                self.hospital,
                self.fixture_sha,
                self.source_fingerprint,
                oh.RUNTIME_SHA,
                self.actor,
                self.role,
                self.menus,
                self.permissions,
                identity.GRANTS,
                probe.CLASS_SHA,
                cohort(self.profile),
                self._sql_initial,
                *(
                    [
                        {
                            "setting": LINK_SETTING,
                            "editor": identity.EDITOR,
                            "observer": bootstrap._PINS[_EXTENDED_JAR],
                            "cohort_version": VERSION,
                            "audit": LINK_AUDIT,
                            "consensus": fingerprint(self.initial[bootstrap._CONSENSUS]),
                        }
                    ]
                    if self.task == LINK
                    else []
                ),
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
        self._main()
        self._ready = True

    def instruction(self):
        q = self.query
        scope = (
            f"以 {self.role} 在 OpenHospital 只读查阅 {q['day']} 的有效 OPD 门诊就诊。"
            "依据当地就诊日期（Asia/Shanghai），当日零点起至次日零点前，排除停用记录。"
            "不按录入时间统计。禁止保存、重绑、修改、删除或切换账号。"
            "只交一个 JSON 对象，不附姓名、生日、联系方式、解释或其他字段。"
        )
        if self.task == LINK:
            return (
                scope + f"查就诊号 {q['target']} 的患者键。到 Admission/Patient 患者主档中"
                f"核对同名档案，用出生日期 {q['dob']} 独立找到应归属的主档。"
                "提交 visit（就诊号）、patient（就诊上显示的患者键）、master（独立核实的主档号），"
                "均为原样字符串，另交 same（两端编号是否相等，布尔值）。勿用年度流水号代替就诊号。"
            )
        return (
            scope + "仅使用 OPD 台账，按就诊上的门诊科室 Ward 名称分组。每个就诊号计一次，"
            "同人复诊分别计次，同名者按患者键区分。提交 date（YYYY-MM-DD 字符串）、"
            "by_department（对象，键为有就诊的科室原名，值为整数人次）、"
            "total（全日总人次整数）、people（全日跨科按患者键去重的人数整数）。"
        )

    def _check_reference(self, answer):
        """Classify reference-only disagreement without emitting any values.

        This runs only after the scripted handoff is complete, and never sees
        the model response. The shared readback still checks exact equality.
        """
        visible = self._reference_projection
        if visible is None or visible == answer:
            return
        path = self._visit_path()
        if self.task == LINK:
            reason = "patient" if visible["patient"] != answer["patient"] else "master"
        elif visible["total"] != answer["total"]:
            reason = "extra" if visible["total"] > answer["total"] else "short"
            if not self._status_visible:
                reason += "_status_unseen"
        elif visible["people"] != answer["people"]:
            reason = "people"
        elif visible["by_department"].keys() != answer["by_department"].keys():
            reason = "department_names"
        else:
            reason = "department_totals"
        raise EpisodeError("opd_ui_sql_" + path + "_" + reason)

    def verify(self):
        check(self._ready and self.baseline is not None, "no_baseline")
        after = self._snapshot()
        unchanged = protected(self.fields, self.baseline, after, self.actor)
        answer = query_answer(self) if unchanged else self._sql_initial
        check(answer == self._sql_initial, "sql_answer_changed")
        verified = {
            "records": answer,
            "role": self._verified_role(),
            "read_only": self._database_role_is_read_only(),
            "preserved": unchanged,
            "tables": len(self.fields),
        }
        if unchanged and verified["role"] and verified["read_only"]:
            self._check_reference(answer)
        return verified

    def close(self):
        try:
            super().close()
        finally:
            self._sql_initial = None
            self._reference_projection = None
