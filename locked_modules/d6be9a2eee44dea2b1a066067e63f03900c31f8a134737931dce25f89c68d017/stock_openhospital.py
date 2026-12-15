"""A disposable OpenHospital inventory station with two menu items and no staff write grants."""

from __future__ import annotations

import os
import secrets
import time
from pathlib import Path

from pilot import openhospital as oh
from pilot import openhospital_identity as identity
from pilot.runner import EpisodeError

from . import clinic_openhospital as clinic
from . import openhospital as bootstrap
from . import stock_events as events
from . import stock_openhospital_data as data
from . import stock_openhospital_probe as probe
from .clinic_openhospital_data import check_delta
from .common import fingerprint, site
from .stock_openhospital_data import check
from .stock_openhospital_ui import Visible, pharmacy

ROLE, VERSION, BASIS, TASKS, START = events.ROLE, events.VERSION, events.BASIS, events.TASKS, events.START


class Reader(Visible, clinic.Reader):
    def __init__(self, root: Path, work: Path, task: str, profile: int):
        oh.Adapter.__init__(self, root, work)
        self.task, self.profile = task, profile
        self.version = VERSION
        self.query = events.query(task, profile)
        self.role, self.permissions = "Inventory Reader", ()
        self.roles = (self.role,)
        self.actor = f"stp{profile:02}"
        self._leaders, self._prior_reaper = {}, None
        self.hospital = site("openhospital", profile)
        source = oh.Adapter if profile == 1 else oh.VARIANTS[f"p{profile:02}-contact"]
        self.fixture_sha = source.fixture_sha
        self.source_fingerprint = source.source_fingerprint
        self.restore_prefix = source.restore_prefix
        self._binding, self._ready = None, False
        self._reference_projection = None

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

        check(self._wait(connected, "stock_database", required=False), "database_start")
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
        self.initial = data.install(self, station)
        self._before_login = self.initial
        check(self._database_role_is_read_only() and self._role(False), "setup_grants")
        self._witness, self._sql_initial = data.observe(self)

    def _station(self, source):
        self.menus = ["pharmacy", "medicalstock"]
        seen = self._sql(
            "SELECT MNI_ID_A FROM oh_menuitem WHERE MNI_ID_A IN ('pharmacy','medicalstock')", readonly=True
        )
        check(sorted(seen.decode().splitlines()) == sorted(self.menus), "menu_missing")
        actor = self.actor
        self._sql(
            f"INSERT INTO oh_usergroup (UG_ID_A,UG_DESC) VALUES ('{actor}','{self.role}'); "
            "INSERT INTO oh_user (US_ID_A,US_UG_ID_A,US_PASSWD,US_DESC,US_ACTIVE) VALUES "
            f"('{actor}','{actor}','{oh.bcrypt_password(self.staff_password)}','{self.role}',1),"
            f"('stk_seed','{actor}','{oh.bcrypt_password(secrets.token_hex(24))}','Synthetic input',0); "
            "INSERT INTO oh_groupmenu (GM_UG_ID_A,GM_MNI_ID_A,GM_ACTIVE) "
            f"SELECT '{actor}',MNI_ID_A,1 FROM oh_menuitem WHERE MNI_ID_A IN ({oh.sql_strings(self.menus)}); "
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
                    {"US_ID_A": "stk_seed", "US_UG_ID_A": actor, "US_ACTIVE": "0"},
                ],
                "oh_groupmenu": [{"GM_UG_ID_A": actor, "GM_MNI_ID_A": m} for m in self.menus],
            },
        )
        return station

    def _login_handoff(self, initial_login):
        retry_at = time.monotonic() + 8

        def handoff():
            nonlocal retry_at
            controls = self._view()
            menu = pharmacy(controls)
            if menu:
                return menu
            fields = self._login_fields(controls)
            if fields and retry_at is not None and time.monotonic() >= retry_at:
                retry_at = None
                if self._last_login_stamp() == initial_login:
                    self._submit_login(fields, retry_from=initial_login)

        check(self._wait(handoff, "stock_login", seconds=42, required=False), "login_menu")

    def _service(self, args, name, *, cwd=None, extra_fds=()):
        if name == "swing":
            existing = (
                f"-javaagent:{Path(oh.__file__).parent / 'data/openhospital-swing-view.jar'}={self.session}"
            )
            check(args.count(existing) == 1, "geometry_pin")
            args = list(args)
            pos = args.index(existing)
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
                "stock_restore_io" if isinstance(exc, OSError) else "stock_restore_contract"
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
                self._witness,
                self._sql_initial,
            ]
        )

    def instruction(self):
        check(self._ready, "no_login")
        return events.instruction(self.task, self.profile)

    def verify(self):
        check(self._ready and self.baseline is not None, "no_baseline")
        state = self._snapshot()
        unchanged = clinic.protected(self.fields, self.baseline, state, self.actor)
        seal, answer = data.observe(self) if unchanged else (self._witness, self._sql_initial)
        check((seal, answer) == (self._witness, self._sql_initial), "sql_changed")
        if unchanged and self._reference_projection is not None:
            check(events.witness(self.profile, self._reference_projection) == seal, "visible_movements")
        return dict(
            records=answer,
            role=self._verified_role(),
            read_only=self._database_role_is_read_only(),
            preserved=unchanged,
            tables=len(self.fields),
            events_sha256=seal,
        )
