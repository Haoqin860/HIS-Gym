"""A synthetic ward measurement entry on the pinned OpenHospital Swing release."""

import os
import re
import secrets
from pathlib import Path

from pilot import openhospital as oh
from pilot import openhospital_identity as identity
from pilot.runner import EpisodeError

from . import measurement_events as events
from . import measurement_openhospital_data as data
from . import measurement_openhospital_probe as probe
from . import openhospital as bootstrap
from . import ward_openhospital as ward
from .common import fingerprint, site
from .measurement_openhospital_data import check
from .measurement_openhospital_ui import Visible

VERSION, ROLE, START, BASIS, TASKS = events.VERSION, events.ROLE, events.START, events.BASIS, events.TASKS
WORKER = "Measurement Recorder"
# The v1.15.1 reset migration (step 98) supersedes the earlier singular
# catalog names. Keep their exact read / insertion scope and fail closed.
PERMISSIONS = ("admissions.read", "examinations.read", "examinations.create")
GRANTS = (*identity.GRANTS, ("INSERT", f"{oh.SCHEMA}.{data.TABLE}"))


class Reader(Visible, ward.Reader):
    roles = (ROLE,)

    def __init__(self, root: Path, work: Path, task: str, profile: int):
        oh.Adapter.__init__(self, root, work)
        self.task, self.profile = task, profile
        self.query = events.query(task, profile)
        self._people = len(events.plan(profile)["charts"])
        self.actor = f"obs_p{profile:02}"
        self.hospital = site("openhospital", profile)
        source = oh.Adapter if profile == 1 else oh.VARIANTS[f"p{profile:02}-contact"]
        self.fixture_sha = source.fixture_sha
        self.source_fingerprint = source.source_fingerprint
        self.restore_prefix = source.restore_prefix
        self._binding, self._ready = None, False
        self._prior_reaper, self._leaders = None, {}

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
        grants = " ".join(f"GRANT {p} ON {scope} TO 'pilot_gui'@'localhost';" for p, scope in GRANTS)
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
        check(self._least_grants() and self._role(False), "station_grants")

        self.initial = data.install(self, station)
        self._before_login = self.initial
        self._cohort = data.inventory(self.fields, self.initial, self.profile)

    def _least_grants(self):
        def normalize(text):
            return re.sub(r"[\s`]", "", text).upper()

        actual = self._sql("SHOW GRANTS FOR 'pilot_gui'@'localhost'", schema=False).decode().splitlines()
        expected = {normalize(f"GRANT {permission} ON {scope}") for permission, scope in GRANTS}
        expected.add(normalize("GRANT USAGE ON *.*"))
        return (
            not any("WITH GRANT OPTION" in row.upper() for row in actual)
            and {normalize(row.partition(" TO ")[0]) for row in actual} == expected
        )

    def _station(self):
        self.menus = ("admission", "btnadmexamination")
        actor = self.actor
        self._sql(
            f"INSERT INTO oh_usergroup (UG_ID_A,UG_DESC) VALUES ('{actor}','{WORKER}'); "
            f"INSERT INTO oh_user (US_ID_A,US_UG_ID_A,US_PASSWD,US_DESC) "
            f"VALUES ('{actor}','{actor}','{oh.bcrypt_password(self.staff_password)}','{WORKER}'); "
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
                check(len(current[table]) == len(rows) + n, "station_count_" + table.removeprefix("oh_"))
            check(source[table] == rows, "station_collateral")

    def _role(self, logged_in):
        def read(sql):
            return self._sql(sql, readonly=True).decode().splitlines()

        actor = self.actor
        login = " AND US_LAST_LOGIN IS NOT NULL" if logged_in else ""
        return (
            read(
                "SELECT COUNT(*) FROM oh_user JOIN oh_usergroup ON US_UG_ID_A=UG_ID_A "
                f"WHERE US_ID_A='{actor}' AND UG_ID_A='{actor}' AND UG_DESC='{WORKER}' "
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
            == sorted(PERMISSIONS)
        )

    def _service(self, args, name, *, cwd=None, extra_fds=()):
        if name == "swing":
            # The admission table observer, shared with the census reader,
            # and this dialog observer expose only rendered Swing values.
            existing = (
                f"-javaagent:{Path(oh.__file__).parent / 'data/openhospital-swing-view.jar'}={self.session}"
            )
            check(args.count(existing) == 1, "geometry_pin")
            args = list(args)
            args.insert(args.index(existing) + 1, f"-javaagent:{probe.install(self.session)}={self.session}")
        return super()._service(args, name, cwd=cwd, extra_fds=extra_fds)

    def reset(self):
        try:
            bootstrap._check_pins()
            oh.Adapter.reset(self)
        except OSError:
            raise EpisodeError("measurement_io") from None
        self._binding = fingerprint(
            [
                VERSION,
                BASIS,
                self.task,
                self.hospital,
                self.fixture_sha,
                self.source_fingerprint,
                oh.RUNTIME_SHA,
                self.actor,
                ROLE,
                WORKER,
                PERMISSIONS,
                GRANTS,
                self.menus,
                probe.CLASS_SHA,
                ward.probe.CLASS_SHA,
                self._cohort,
            ]
        )

    def enter(self):
        check(self._binding and not self._ready and self._least_grants(), "auth_scope")
        oh.Adapter.enter(self, oh.ROLE)
        check(
            ward.protected(self.fields, self._before_login, self.baseline, self.actor, login=True),
            "login_collateral",
        )
        self._enter_list()
        check(ward.protected(self.fields, self.baseline, self._snapshot(), self.actor), "browser_collateral")
        check(self._cohort == data.inventory(self.fields, self.baseline, self.profile), "handoff_changed")
        self._ready = True

    def instruction(self):
        check(self._ready, "no_actor")
        return events.instruction(self.task, self.profile)

    def verify(self):
        check(self._ready and self.baseline is not None, "no_baseline")
        state = self._snapshot()
        scope = self._verified_role() and self._least_grants()
        stable = ward.protected(
            self.fields, self.baseline, {**state, data.TABLE: self.baseline[data.TABLE]}, self.actor
        )
        return data.verify(self, state, scope, stable)
