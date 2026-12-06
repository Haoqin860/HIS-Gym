"""OpenHospital P01, native Swing and independently observed MariaDB state."""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import re
import secrets
import select
import shutil
import signal
import struct
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from .runner import EpisodeError, InvalidAction


SOURCE_CASE_ID = "h30/H30-OPENHOSPITAL-P01-r04-01"
CASE_ID = SOURCE_CASE_ID + "-gui-v1"
ROLE = "患者档案维护岗"
FIXTURE_SHA = "4bbb5deb0ddc9c498c07404e9a2d0e6aa65a6adc272fb94e9d4719c71785b75c"
SOURCE_FINGERPRINT = "301aa5be946f1939e9930e9342888636e25ae85d491eac83d421148713f74e67"
DERIVATION = "target oh_patient.PAT_NEXT_KIN SQL NULL -> empty string"
DERIVED_FINGERPRINT = "3ecf3006cd8a5b4c0e85b07c0369b5e1ae88f48b533d5dfd44a6149ba5497265"
# The sealed UNHEX dumps store TIMESTAMP values in UTC without a SET TIME_ZONE.
SEALED_FIXTURE_UTC_PREFIX = b"SET TIME_ZONE='+00:00';\n"
RELEASE = "OpenHospital-v1.15.1-linux_x86_64-portable"
JRE = "zulu17.68.203-ca-fx-jre17.0.20.1-linux_x64"
RUNTIME_PARTS = ("oh", JRE, "doc")
RUNTIME_SHA = "9d9242b3017796d34ed0bc938dcf667de793d22069590aabdbcb44ee84326836"
RUNTIME_MARKER = ".openhospital-runtime-sha256"
RUNTIME_ENV = "HIS_GYM_OPENHOSPITAL_RUNTIME"
# Noto Sans CJK SC Regular 2.004, SIL OFL 1.1.
# https://github.com/notofonts/noto-cjk/blob/523d033d6cb47f4a80c58a35753646f5c3608a78/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf
CJK_FONT_PATH = Path("native_parallel/openhospital/fonts/NotoSansCJKsc-Regular.otf")
CJK_FONT_SHA = "2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b"
CJK_FONT_BYTES = 16_437_364
SCHEMA = "h30_openhospital_p01"
ACTOR = "pilot_contact"
GROUP = "pilot_contact"
MENUS = ("admission", "btnadmedit")
PERMISSIONS = ("patients.access", "patients.read", "patients.update")
SIZE = (1280, 900)
PATIENT_AUDIT = {"PAT_LOCK", "PAT_TIMESTAMP", "PAT_LAST_MODIFIED_BY", "PAT_LAST_MODIFIED_DATE"}
STATION_TABLES = {"oh_user", "oh_usergroup", "oh_groupmenu", "oh_grouppermission", "oh_session_audit"}
STARTUP_STATES = {"absent", "finished", "archive classpath I/O", "database startup", "logging startup",
                  "class loading", "Spring initialization", "native startup callback", "blocked", "waiting", "running"}


def digest(value):
    return hashlib.sha256(value).hexdigest()


def projection_bytes(snapshot):
    return json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()


def _runtime_digest(root):
    root = root.resolve()
    package = hashlib.sha256()
    for part in RUNTIME_PARTS:
        folder = root / part
        if not folder.is_dir() or folder.is_symlink():
            raise EpisodeError("OpenHospital native GUI release is incomplete")
        for path in sorted(folder.rglob("*"), key=lambda entry: entry.relative_to(root).as_posix()):
            name = path.relative_to(root).as_posix().encode()
            if path.is_symlink():
                target = os.readlink(path)
                if os.path.isabs(target) or not path.resolve().is_relative_to(root):
                    raise EpisodeError("OpenHospital native GUI release contains an external link")
                package.update(b"L" + name + b"\0" + os.fsencode(target) + b"\0")
            elif path.is_file():
                with path.open("rb") as content:
                    file_sha = hashlib.file_digest(content, "sha256").digest()
                package.update(b"F" + name + b"\0" + file_sha)
    return package.hexdigest()


def prepare_gui_runtime(root: Path, work: Path) -> Path:
    """Stage and verify the native GUI/JRE on caller-owned host-local storage."""
    source = root.resolve() / "native_parallel/openhospital/distribution" / RELEASE
    work = work.resolve()
    local = work / "openhospital-runtime"
    if local.is_symlink():
        raise EpisodeError("OpenHospital cached GUI package cannot be a link")
    if local.exists():
        if _runtime_digest(local) != RUNTIME_SHA:
            raise EpisodeError("OpenHospital cached GUI package failed its release pin")
        return _staged_runtime(local)
    with tempfile.TemporaryDirectory(prefix="openhospital-stage-", dir=work) as directory:
        staged = Path(directory) / "runtime"
        staged.mkdir(mode=0o700)
        for part in RUNTIME_PARTS:
            shutil.copytree(source / part, staged / part, symlinks=True)
        if _runtime_digest(staged) != RUNTIME_SHA:
            raise EpisodeError("OpenHospital staged GUI package failed its release pin")
        (staged / RUNTIME_MARKER).write_text(RUNTIME_SHA + "\n")
        _staged_runtime(staged)
        staged.rename(local)
    return local


def _staged_runtime(path):
    package = path.resolve()
    marker = package / RUNTIME_MARKER
    if (not marker.is_file() or marker.read_text().strip() != RUNTIME_SHA
            or not os.access(package / JRE / "bin/java", os.X_OK)):
        raise EpisodeError("OpenHospital GUI package is missing its verified preflight receipt")
    return package


def _prepare_fontconfig(root: Path, session: Path) -> Path:
    """Stage the verified CJK font and a private Fontconfig cache."""
    try:
        with (root / CJK_FONT_PATH).open("rb") as source:
            font = source.read(CJK_FONT_BYTES + 1)
    except OSError:
        raise EpisodeError(f"OpenHospital CJK font is unavailable at {CJK_FONT_PATH}") from None
    if digest(font) != CJK_FONT_SHA:
        raise EpisodeError("OpenHospital CJK font failed its SHA-256 pin")

    fonts = session / "fonts"
    fonts.mkdir(mode=0o700)
    (fonts / CJK_FONT_PATH.name).write_bytes(font)
    cache = session / "fontconfig-cache"
    cache.mkdir(mode=0o700)
    config = session / "fonts.conf"
    config.write_text(
        '<?xml version="1.0"?>\n'
        '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n'
        '<fontconfig>\n'
        '  <dir>/usr/share/fonts</dir>\n'
        '  <dir>/usr/local/share/fonts</dir>\n'
        f'  <dir>{escape(str(fonts))}</dir>\n'
        '  <include ignore_missing="yes">/etc/fonts/conf.d</include>\n'
        f'  <cachedir>{escape(str(cache))}</cachedir>\n'
        '</fontconfig>\n',
        encoding="utf-8",
    )
    return config


def sql_strings(values):
    return ",".join("'" + value + "'" for value in values)


def identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9_]+", value):
        raise EpisodeError("OpenHospital schema contains an unsupported identifier")
    return "`" + value + "`"


def bcrypt_password(password):
    crypt = ctypes.CDLL("libcrypt.so.1")
    crypt.crypt_gensalt.argtypes = (ctypes.c_char_p, ctypes.c_ulong, ctypes.c_char_p, ctypes.c_int)
    crypt.crypt_gensalt.restype = ctypes.c_char_p
    crypt.crypt.argtypes = (ctypes.c_char_p, ctypes.c_char_p)
    crypt.crypt.restype = ctypes.c_char_p
    salt = crypt.crypt_gensalt(b"$2a$", 10, secrets.token_bytes(16), 16)
    result = crypt.crypt(password.encode(), salt) if salt else None
    if result is None or not re.fullmatch(rb"\$2a\$10\$[./\w]{53}", result):
        raise EpisodeError("OpenHospital could not provision the native staff password")
    return result.decode()


@dataclass(frozen=True)
class Component:
    window: str
    kind: str
    label: str
    x: int
    y: int
    width: int
    height: int

    def click(self):
        return {"type": "click", "x": self.x + self.width // 2, "y": self.y + self.height // 2}


class XInput:
    """Send only ordinary X11 keyboard and pointer events to the episode display."""

    def __init__(self, display, cookie):
        self.library = ctypes.CDLL("libX11.so.6")
        self.xtest = ctypes.CDLL("libXtst.so.6")
        P, I, U, L, S = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong, ctypes.c_char_p
        window_array = ctypes.POINTER(L)
        for library, name, result, arguments in (
            (self.library, "XSetAuthorization", None, (S, I, S, I)),
            (self.library, "XOpenDisplay", P, (S,)),
            (self.library, "XCloseDisplay", I, (P,)),
            (self.library, "XDefaultRootWindow", L, (P,)),
            (self.library, "XQueryTree", I,
             (P, L, ctypes.POINTER(L), ctypes.POINTER(L), ctypes.POINTER(window_array), ctypes.POINTER(U))),
            (self.library, "XFetchName", I, (P, L, ctypes.POINTER(S))),
            (self.library, "XTranslateCoordinates", I,
             (P, L, L, I, I, ctypes.POINTER(I), ctypes.POINTER(I), ctypes.POINTER(L))),
            (self.library, "XFree", I, (P,)),
            (self.library, "XStringToKeysym", L, (S,)),
            (self.library, "XKeysymToKeycode", ctypes.c_ubyte, (P, L)),
            (self.library, "XkbKeycodeToKeysym", L, (P, ctypes.c_ubyte, I, I)),
            (self.library, "XSync", I, (P, I)),
            (self.library, "XQueryPointer", I,
             (P, L, ctypes.POINTER(L), ctypes.POINTER(L),
              ctypes.POINTER(I), ctypes.POINTER(I), ctypes.POINTER(I), ctypes.POINTER(I), ctypes.POINTER(U))),
            (self.library, "XSetInputFocus", I, (P, L, I, L)),
            (self.xtest, "XTestFakeMotionEvent", I, (P, I, I, I, L)),
            (self.xtest, "XTestFakeButtonEvent", I, (P, U, I, L)),
            (self.xtest, "XTestFakeKeyEvent", I, (P, U, I, L)),
        ):
            function = getattr(library, name)
            function.restype = result
            function.argtypes = arguments
        name = b"MIT-MAGIC-COOKIE-1"
        self.library.XSetAuthorization(name, len(name), cookie, len(cookie))
        try:
            self.display = self.library.XOpenDisplay(display.encode())
        finally:
            self.library.XSetAuthorization(None, 0, None, 0)
        if not self.display:
            raise EpisodeError("OpenHospital could not open its private X display")

    def close(self):
        self.library.XCloseDisplay(self.display)

    def sync(self):
        self.library.XSync(self.display, False)

    def move(self, x, y):
        self.xtest.XTestFakeMotionEvent(self.display, 0, x, y, 0)
        self.sync()

    def window_origin(self, title):
        root = self.library.XDefaultRootWindow(self.display)
        found_root, parent = ctypes.c_ulong(), ctypes.c_ulong()
        children = ctypes.POINTER(ctypes.c_ulong)()
        count = ctypes.c_uint()
        if not self.library.XQueryTree(self.display, root, found_root, parent, ctypes.byref(children), count):
            raise EpisodeError("OpenHospital could not inspect its private X11 windows")
        matches = []
        try:
            for index in range(count.value):
                child = children[index]
                name = ctypes.c_char_p()
                if self.library.XFetchName(self.display, child, name) and name:
                    try:
                        if name.value == title.encode():
                            matches.append(child)
                    finally:
                        self.library.XFree(name)
        finally:
            if children:
                self.library.XFree(children)
        if len(matches) != 1:
            raise EpisodeError("OpenHospital edit dialog lacks a unique X11 window position")
        x, y, child = ctypes.c_int(), ctypes.c_int(), ctypes.c_ulong()
        if not self.library.XTranslateCoordinates(self.display, matches[0], root, 0, 0, x, y, child):
            raise EpisodeError("OpenHospital could not locate the edit dialog on the private display")
        return x.value, y.value

    def click(self, button, *, focus=False):
        if focus:
            root = self.library.XDefaultRootWindow(self.display)
            child, found = ctypes.c_ulong(), ctypes.c_ulong()
            locations = [ctypes.c_int() for _ in range(4)]
            mask = ctypes.c_uint()
            if self.library.XQueryPointer(
                self.display, root, found, child, *locations, mask
            ) and child.value:
                self.library.XSetInputFocus(self.display, child, 2, 0)
        self.xtest.XTestFakeButtonEvent(self.display, button, True, 0)
        self.xtest.XTestFakeButtonEvent(self.display, button, False, 0)
        self.sync()

    def _keycode(self, symbol):
        code = self.library.XKeysymToKeycode(self.display, symbol)
        if not code:
            raise InvalidAction("key is unavailable on the OpenHospital display")
        return code

    def _send_key(self, code, modifiers):
        for modifier in modifiers:
            self.xtest.XTestFakeKeyEvent(self.display, modifier, True, 0)
        self.xtest.XTestFakeKeyEvent(self.display, code, True, 0)
        self.xtest.XTestFakeKeyEvent(self.display, code, False, 0)
        for modifier in reversed(modifiers):
            self.xtest.XTestFakeKeyEvent(self.display, modifier, False, 0)
        self.sync()

    def key(self, key):
        aliases = {"ctrl": "Control_L", "control": "Control_L", "alt": "Alt_L", "shift": "Shift_L",
                   "enter": "Return", "esc": "Escape", "space": "space", "backspace": "BackSpace",
                   "pageup": "Prior", "pagedown": "Next", "tab": "Tab", "delete": "Delete",
                   "arrowup": "Up", "arrowdown": "Down", "arrowleft": "Left", "arrowright": "Right"}
        parts = [aliases.get(part.lower(), part) for part in key.split("+")]
        keycodes = [self._keycode(self.library.XStringToKeysym(part.encode())) for part in parts]
        self._send_key(keycodes[-1], keycodes[:-1])

    def text(self, value):
        if any(ord(char) < 32 or ord(char) > 126 for char in value):
            raise InvalidAction("this OpenHospital case supports printable ASCII text")
        shift = self._keycode(self.library.XStringToKeysym(b"Shift_L"))
        for char in value:
            symbol = ord(char)
            code = self._keycode(symbol)
            normal = self.library.XkbKeycodeToKeysym(self.display, code, 0, 0)
            self._send_key(code, () if normal == symbol else (shift,))


class Adapter:
    case_id = CASE_ID
    roles = (ROLE,)
    source_case_id = SOURCE_CASE_ID
    source_card_sha = None
    fixture_sha = FIXTURE_SHA
    source_fingerprint = SOURCE_FINGERPRINT
    derivation = DERIVATION
    derived_fingerprint = DERIVED_FINGERPRINT
    restore_prefix = b""
    negative_failure_reason = "negative control did not persist the intended off-target telephone value"

    def __init__(self, root: Path, work: Path):
        self.root = root.resolve()
        self.work = work.resolve()
        self.site = self.root / "native_parallel/openhospital/distribution" / RELEASE
        self.database = self.site / "mariadb-10.6.28-linux-systemd-x86_64"
        self.services = []
        self.xinput = None
        self.session = None
        self.baseline = None

    def _command(self, args, *, data=None, cwd=None, seconds=30):
        try:
            command = subprocess.run(
                args, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=self.env, cwd=cwd or self.session, timeout=seconds, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise EpisodeError(f"OpenHospital {Path(args[0]).name} failed to execute") from None
        if command.returncode:
            raise EpisodeError(f"OpenHospital {Path(args[0]).name} exited with status {command.returncode}")
        return command.stdout

    def _service(self, args, name, *, cwd=None, extra_fds=()):
        self.session.joinpath(name + ".log").touch(mode=0o600)
        with self.session.joinpath(name + ".log").open("wb") as log:
            process = subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                cwd=cwd or self.session, env=self.env, start_new_session=True,
                pass_fds=extra_fds,
            )
        self.services.append((name, process))

    def _service_diagnostic(self, name, *, alive=False):
        logs = [self.session / (name + ".log")]
        if name == "swing":
            logs.append(self.session / "log/openhospital.log")
        tails = []
        for log in logs:
            if log.is_file():
                with log.open("rb") as handle:
                    handle.seek(max(0, log.stat().st_size - 65536))
                    tails.append(handle.read(65536).lower())
        data = b"\n".join(tails)
        for marker, reason in (
            (b"run mysqld as root", "database service user required"),
            (b"bind on unix socket", "database Unix socket bind failed"),
            (b"permission denied", "private service permission denied"),
            (b"error while loading shared libraries", "private service library missing"),
            (b"access denied for user", "native database authentication rejected"),
            (b"cannot connect to x11 window server", "native display connection rejected"),
            (b"headlessexception", "native application started without a graphical display"),
            (b"unsatisfiedlinkerror", "native application library load failed"),
            (b"noclassdeffounderror", "native application class missing"),
            (b"fontconfig head is null", "Java could not initialize native fonts"),
            (b"unknown variable", "private service configuration rejected"),
            (b"failed to obtain jdbc connection", "native JDBC connection failed"),
            (b"application run failed", "Java application context failed"),
        ):
            if marker in data:
                return reason
        if alive:
            if b"starting open hospital" in data:
                return "Java reached Swing initialization"
            if b"hikaripool-1 - start completed" in data:
                return "Java opened the database pool"
            if b"starting menu" in data:
                return "Java application context is starting"
            return "Java startup marker unavailable"
        return "private service startup failed"

    def _wait(self, probe, description, *, seconds=30, on_timeout=None, required=True):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            for name, process in self.services:
                if process.poll() is not None:
                    raise EpisodeError(f"OpenHospital {name}: {self._service_diagnostic(name)}")
            value = probe()
            if value:
                return value
            time.sleep(0.12)
        if not required:
            return None
        detail = f" ({on_timeout()})" if on_timeout else ""
        raise EpisodeError(f"OpenHospital did not reach {description}{detail}")

    def _sql(self, query, *, schema=True, readonly=False):
        credentials = f"--defaults-file={self.observer_config}" if readonly else "--no-defaults"
        args = [
            self.database / "bin/mariadb", credentials, "--protocol=socket",
            f"--socket={self.db_socket}", "--default-character-set=utf8mb4", "-NBr",
        ]
        if not readonly:
            args.append("-uroot")
        if schema:
            args.append(SCHEMA)
        return self._command(args, data=query.encode() if isinstance(query, str) else query)

    def _start_database(self, fixture):
        data_dir = self.session / "maria"
        self._command(
            [self.database / "scripts/mariadb-install-db", "--no-defaults",
             f"--basedir={self.database}", f"--datadir={data_dir}",
             "--auth-root-authentication-method=normal", "--skip-test-db", "--lower-case-table-names=1"],
            seconds=100,
        )
        explicit_user = ["--user=root"] if os.geteuid() == 0 else []
        self._service(
            [self.database / "bin/mariadbd", "--no-defaults", f"--basedir={self.database}",
             f"--datadir={data_dir}", f"--socket={self.db_socket}", "--skip-networking",
             "--lower-case-table-names=1", f"--pid-file={self.session / 'maria.pid'}",
             "--skip-log-bin", "--local-infile=0", "--innodb-buffer-pool-size=64M",
             "--performance-schema=OFF", "--default-time-zone=+08:00", *explicit_user], "maria",
        )

        def connected():
            try:
                return self._sql("SELECT @@datadir", schema=False).decode().strip().rstrip("/") == str(data_dir)
            except EpisodeError:
                return False

        self._wait(connected, "the owned database")
        self._sql(f"CREATE DATABASE {SCHEMA} CHARACTER SET utf8mb4", schema=False)
        self._sql(self.restore_prefix + fixture)
        observer_password = secrets.token_hex(24)
        self._sql(
            f"CREATE USER 'pilot_observer'@'localhost' IDENTIFIED BY '{observer_password}'; "
            f"GRANT SELECT ON {SCHEMA}.* TO 'pilot_observer'@'localhost';",
            schema=False,
        )
        self.observer_config = self.session / "observer.cnf"
        with self.observer_config.open("x") as config:
            os.fchmod(config.fileno(), 0o600)
            config.write(f"[client]\nuser=pilot_observer\npassword={observer_password}\n")
        self.fields = {}
        for line in self._sql(
            "SELECT TABLE_NAME,COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,ORDINAL_POSITION", readonly=True,
        ).decode().splitlines():
            table, column = line.split("\t")
            self.fields.setdefault(table, []).append(column)
        if len(self.fields) != 64 or "PAT_TELE" not in self.fields.get("oh_patient", []):
            raise EpisodeError("OpenHospital fixture schema differs from the approved case")
        self.initial = self._derive_initial(self._snapshot())
        target = self._target(self.initial)
        old_phone = target[self.fields["oh_patient"].index("PAT_TELE")]
        if old_phone == self.phone.encode().hex().upper():
            raise EpisodeError("OpenHospital telephone correction is already present in the fixture")
        self.wrong_phone = self.phone[:-1] + str((int(self.phone[-1]) + 1) % 10)
        if old_phone == self.wrong_phone.encode().hex().upper():
            self.wrong_phone = self.phone[:-1] + str((int(self.phone[-1]) + 2) % 10)
        self.db_password = secrets.token_hex(24)
        self._sql(
            f"CREATE USER 'pilot_gui'@'localhost' IDENTIFIED BY '{self.db_password}'; "
            f"GRANT ALL ON {SCHEMA}.* TO 'pilot_gui'@'localhost';",
            schema=False,
        )
        self.staff_password = "rQ7" + secrets.token_hex(12)
        self._sql(
            f"INSERT INTO oh_usergroup (UG_ID_A,UG_DESC) VALUES ('{GROUP}','Patient records'); "
            f"INSERT INTO oh_user (US_ID_A,US_UG_ID_A,US_PASSWD,US_DESC) "
            f"VALUES ('{ACTOR}','{GROUP}','{bcrypt_password(self.staff_password)}','Patient records'); "
            "INSERT INTO oh_groupmenu (GM_UG_ID_A,GM_MNI_ID_A,GM_ACTIVE) "
            f"SELECT '{GROUP}',MNI_ID_A,1 FROM oh_menuitem WHERE MNI_ID_A IN ({sql_strings(MENUS)}); "
            "INSERT INTO oh_grouppermission (GP_UG_ID_A,GP_P_ID_A,GP_ACTIVE) "
            f"SELECT '{GROUP}',P_ID_A,'1' FROM oh_permissions WHERE P_NAME IN ({sql_strings(PERMISSIONS)});"
        )

    def _derive_initial(self, source):
        if digest(self.fixture_sha.encode() + projection_bytes(source)) != self.source_fingerprint:
            raise EpisodeError("OpenHospital source projection differs from the exact-case receipt")
        recipe = "\n".join((self.source_case_id, self.fixture_sha, self.source_fingerprint,
                            self.case_id, self.derivation))
        if digest(recipe.encode()) != self.derived_fingerprint:
            raise EpisodeError("OpenHospital GUI fixture derivation does not match its pin")
        patients = self._normalization_patients(source)
        index = self.fields["oh_patient"].index("PAT_NEXT_KIN")
        replacements = {}
        for row in patients.values():
            if row[index] is not None:
                raise EpisodeError("OpenHospital source patient next-of-kin must be SQL NULL")
            replacements[row] = row[:index] + ("",) + row[index + 1:]
        expected = dict(source)
        expected["oh_patient"] = sorted(
            (replacements.get(row, row) for row in source["oh_patient"]), key=repr,
        )
        codes = ",".join(str(code) for code in patients)
        affected = self._sql(
            "UPDATE oh_patient SET PAT_NEXT_KIN='' "
            f"WHERE PAT_ID IN ({codes}) AND PAT_NEXT_KIN IS NULL; SELECT ROW_COUNT();"
        )
        if affected.strip() != str(len(patients)).encode():
            raise EpisodeError("OpenHospital GUI fixture normalization affected the wrong row count")
        restored = self._snapshot()
        if restored != expected:
            raise EpisodeError("OpenHospital GUI fixture normalization changed protected initial state")
        return restored

    def _normalization_patients(self, source):
        return {self.patient_code: self._target(source)}

    def _snapshot(self):
        query = ["START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY"]
        for table, fields in self.fields.items():
            columns = ",".join(f"HEX(CAST({identifier(field)} AS BINARY))" for field in fields)
            query.extend((f"SELECT '{table}'", f"SELECT JSON_ARRAY({columns}) FROM {identifier(table)}"))
        query.append("COMMIT")
        snapshot = {}
        for line in self._sql(";\n".join(query) + ";", readonly=True).decode().splitlines():
            if line in self.fields:
                table = line
                snapshot[table] = []
            else:
                snapshot[table].append(tuple(json.loads(line)))
        if snapshot.keys() != self.fields.keys():
            raise EpisodeError("OpenHospital independent table readback was incomplete")
        return {table: sorted(rows, key=repr) for table, rows in snapshot.items()}

    def _target(self, snapshot, patient_code=None):
        fields = self.fields["oh_patient"]
        patient_code = self.patient_code if patient_code is None else patient_code
        code = str(patient_code).encode().hex().upper()
        rows = [row for row in snapshot["oh_patient"] if row[fields.index("PAT_ID")] == code]
        if len(rows) != 1:
            raise EpisodeError("OpenHospital fixture requires one stable target patient")
        return rows[0]

    def _card_given(self):
        sources = self.root / "benchmarks/his-task-library-20261201/sources/h30"
        for path in sources.rglob("30院API操作训练卡-精简版.jsonl"):
            with path.open(encoding="utf-8") as handle:
                for line in handle:
                    card = json.loads(line)
                    if "h30/" + card["task_id"] == self.source_case_id:
                        state = card["fixture"]["initial_state"]
                        given = card["learner_input"]["public_instruction"]["given"]
                        if (self.source_card_sha is not None
                                and digest(line.rstrip("\n").encode()) != self.source_card_sha):
                            raise EpisodeError("OpenHospital sealed source card failed its SHA-256 pin")
                        if state["SQL_sha256"] != self.fixture_sha:
                            raise EpisodeError("OpenHospital case material binding differs")
                        return given
        raise EpisodeError("OpenHospital source card is missing")

    def _card(self):
        given = self._card_given()
        return int(given["patient_code"]), str(given["new_telephone"])

    def reset(self):
        self.close()
        self.baseline = None
        self.negative_control = False
        self.reference_dialog_closed = None
        self.patient_code, self.phone = self._card()
        if not re.fullmatch(r"[0-9]{7,15}", self.phone):
            raise EpisodeError("OpenHospital contact fixture has an invalid telephone")
        fixture_path = (self.root / "benchmarks/his-gym-preflight-assets-20261201/source-material/objects"
                        / self.fixture_sha[:2] / self.fixture_sha)
        fixture = fixture_path.read_bytes()
        if (digest(fixture) != self.fixture_sha
                or re.search(rb"(?im)^\s*(?:use\s|(?:create|drop)\s+database)", fixture)):
            raise EpisodeError("OpenHospital restore fixture failed integrity checks")
        self.xvfb = os.environ.get("HIS_GYM_XVFB") or shutil.which("Xvfb")
        self.ffmpeg = shutil.which("ffmpeg")
        if not self.xvfb or not self.ffmpeg:
            raise EpisodeError("OpenHospital requires private Xvfb and ffmpeg")
        self.session = self.work / ("openhospital-" + secrets.token_hex(5))
        self.session.mkdir(mode=0o700)
        self.db_socket = self.session / "maria.sock"
        if len(os.fsencode(self.db_socket)) > 103:
            raise EpisodeError("OpenHospital requires a short private episode scratch path")
        fontconfig = _prepare_fontconfig(self.root, self.session)
        self.env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "FONTCONFIG_FILE": str(fontconfig),
            "HOME": str(self.session), "TMPDIR": str(self.session),
            "TZ": "Asia/Shanghai", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
            "LD_LIBRARY_PATH": ":".join(filter(None, (
                str(self.database / "lib"), os.environ.get("LD_LIBRARY_PATH"),
            ))),
        }
        self._start_database(fixture)

    def fingerprint(self):
        # This pin binds the exact observed source plus the verified fixture derivation.
        return self.derived_fingerprint

    def _xauthority(self, display, cookie):
        name = b"MIT-MAGIC-COOKIE-1"
        record = struct.pack(">H", 65535)
        for value in (b"", display.encode(), name, cookie):
            record += struct.pack(">H", len(value)) + value
        path = self.session / "xauthority"
        with path.open("wb") as auth:
            os.fchmod(auth.fileno(), 0o600)
            auth.write(record)
        return path

    def _start_display(self):
        cookie = secrets.token_bytes(16)
        auth = self._xauthority("", cookie)
        reader, writer = os.pipe()
        try:
            try:
                self._service(
                    [self.xvfb, "-displayfd", str(writer), "-screen", "0", f"{SIZE[0]}x{SIZE[1]}x24",
                     "-nolisten", "tcp", "-auth", auth], "xvfb", extra_fds=(writer,),
                )
            finally:
                os.close(writer)
            if not select.select([reader], [], [], 20)[0]:
                raise EpisodeError("OpenHospital Xvfb did not allocate a display")
            number = os.read(reader, 32).decode().strip()
        finally:
            os.close(reader)
        if not number.isdigit():
            raise EpisodeError("OpenHospital Xvfb could not start")
        self._xauthority(number, cookie)
        self.display = f":{number}"
        self.env.update(DISPLAY=self.display, XAUTHORITY=str(auth))
        self.xinput = XInput(self.display, cookie)

    def _start_gui(self):
        preset = os.environ.get(RUNTIME_ENV)
        runtime = _staged_runtime(Path(preset)) if preset else prepare_gui_runtime(self.root, self.session)
        oh = runtime / "oh"
        resources = self.session / "rsc"
        for directory in ("photos", "log"):
            (self.session / directory).mkdir(mode=0o700)
        shutil.copytree(oh / "rsc", resources)
        settings = {
            "MODE": "CLIENT", "LANGUAGE": "en", "SINGLEUSER": "no", "USERSLISTLOGIN": "no",
            "PATIENTEXTENDED": "no", "TELEMETRYENABLED": "no", "SESSIONTIMEOUT": "30",
            "DOC_DIR": str(runtime / "doc"), "PATIENTPHOTOSTORAGE": str(self.session / "photos"),
        }
        jdbc_url = f"jdbc:mariadb://localhost/{SCHEMA}?localSocket={self.db_socket}"
        log_jdbc = {
            "appender.jdbc.connectionSource.connectionString": jdbc_url,
            "appender.jdbc.connectionSource.userName": "pilot_gui",
            "appender.jdbc.connectionSource.password": self.db_password,
        }
        for source in resources.glob("*.properties.dist"):
            lines = source.read_text().splitlines()
            if source.name == "settings.properties.dist":
                for key, value in settings.items():
                    lines = [line for line in lines if not line.startswith(key + "=")]
                    lines.append(key + "=" + value)
            if source.name == "database.properties.dist":
                lines = [
                    f"jdbc.url={jdbc_url}",
                    "jdbc.username=pilot_gui", f"jdbc.password={self.db_password}",
                ]
            if source.name == "log4j2-spring.properties.dist":
                formatted = []
                for line in lines:
                    key = line.partition("=")[0].strip()
                    if key in log_jdbc:
                        formatted.append(f"{key}={log_jdbc[key]}")
                    else:
                        formatted.append(line.replace("LOG_DEST", str(self.session / "log/openhospital.log")))
                lines = formatted
            destination = source.with_suffix("")
            destination.write_text("\n".join(lines) + "\n")
            destination.chmod(0o600)
        jar = Path(__file__).with_name("data") / "openhospital-swing-view.jar"
        classpath = ":".join(str(part) for part in (
            oh / "bin/OH-gui.jar", resources, resources / "images", oh / "bundle",
            oh / "rpt_base", oh / "rpt_extra", oh / "rpt_stat", oh / "lib/*",
        ))
        self.last_view = None
        self._service(
            [runtime / JRE / "bin/java", "-XX:ActiveProcessorCount=2", "-Xmx512m", "-Dsun.java2d.uiScale=1",
             "--add-opens=java.desktop/javax.imageio.stream=ALL-UNNAMED",
             "--add-opens=java.base/java.io=ALL-UNNAMED",
             f"-Duser.home={self.session}", f"-Djava.io.tmpdir={self.session}",
             f"-Djava.library.path={oh / 'lib/native/Linux/amd64'}", f"-javaagent:{jar}={self.session}",
             "-cp", classpath, "org.isf.Application", "--spring.main.web-application-type=none"], "swing",
        )

    def _view(self):
        response = self.session / "swing.view"
        response.unlink(missing_ok=True)
        self.session.joinpath("swing.request").touch(mode=0o600)
        deadline = time.monotonic() + 2
        while not response.is_file():
            if time.monotonic() >= deadline:
                return []
            time.sleep(0.05)
        controls = []
        for line in response.read_text().splitlines():
            window, kind, label, *rectangle = line.split("\t")
            label = base64.b64decode(label).decode().strip()
            controls.append(Component(window, kind, label, *map(int, rectangle)))
        self.last_view = controls
        return controls

    def _one(self, predicate, description, *, seconds=6, on_timeout=None):
        def matching():
            matches = [c for c in self._view() if predicate(c)]
            return matches[0] if len(matches) == 1 else None
        return self._wait(matching, description, seconds=seconds, on_timeout=on_timeout)

    def _login_diagnostic(self):
        if self.last_view is None:
            probe = "Swing probe response absent"
        elif not self.last_view:
            probe = "Swing probe responded without visible windows"
        else:
            login = [control for control in self.last_view if control.window == "Login"]
            if not login:
                probe = "Swing probe found other visible windows"
            else:
                fields = sum(control.kind == "field" for control in login)
                passwords = sum(control.kind == "password" for control in login)
                probe = f"Swing Login controls: {fields} editable fields and {passwords} password fields"
        logs = self._service_diagnostic("swing", alive=True)
        return f"{probe}; {self._startup_threads()}; {logs}"

    def _startup_threads(self):
        response = self.session / "swing.startup"
        response.unlink(missing_ok=True)
        self.session.joinpath("swing.diagnose").touch(mode=0o600)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if response.is_file():
                values = response.read_text().splitlines()
                if len(values) == 2 and all(value in STARTUP_STATES for value in values):
                    return f"main {values[0]}, EDT {values[1]}"
                break
            time.sleep(0.05)
        return "thread categories unavailable"

    def _button(self, text, window=None, *, seconds=6):
        return self._one(
            lambda c: c.kind == "button" and c.label == text and (window is None or c.window == window),
            f"the {text} button", seconds=seconds,
        )

    def _verified_role(self):
        return self._sql(
            f"SELECT COUNT(*) FROM oh_user WHERE US_ID_A='{ACTOR}' "
            f"AND US_UG_ID_A='{GROUP}' AND US_LAST_LOGIN IS NOT NULL AND US_ACTIVE=1 AND US_DELETED=0",
            readonly=True,
        ).strip() == b"1" and set(self._sql(
            f"SELECT GM_MNI_ID_A FROM oh_groupmenu WHERE GM_UG_ID_A='{GROUP}' AND GM_ACTIVE=1",
            readonly=True,
        ).decode().splitlines()) == set(MENUS) and set(self._sql(
            "SELECT P_NAME FROM oh_permissions JOIN oh_grouppermission ON P_ID_A=GP_P_ID_A "
            f"WHERE GP_UG_ID_A='{GROUP}' AND GP_ACTIVE='1'", readonly=True,
        ).decode().splitlines()) == set(PERMISSIONS)

    @staticmethod
    def _login_fields(controls):
        names = [control for control in controls if control.window == "Login" and control.kind == "field"]
        passwords = [control for control in controls if control.window == "Login" and control.kind == "password"]
        return (names[0], passwords[0]) if len(names) == len(passwords) == 1 else None

    def _last_login_stamp(self):
        rows = self._sql(
            f"SELECT US_LAST_LOGIN FROM oh_user WHERE US_ID_A='{ACTOR}'", readonly=True,
        ).decode().splitlines()
        if len(rows) != 1:
            raise EpisodeError("OpenHospital could not read the unique staff login stamp")
        return rows[0]

    def _submit_login(self, fields, *, retry_from=None):
        for control, value in zip(fields, (ACTOR, self.staff_password)):
            self.act(control.click())
            if retry_from is not None:
                self.act({"type": "press", "key": "Ctrl+a"})
            self.act({"type": "type", "text": value})
        if retry_from is None or (
            self._login_fields(self._view()) is not None and self._last_login_stamp() == retry_from
        ):
            self.act({"type": "press", "key": "Return"})

    def _login_handoff(self, initial_login):
        retry_at = time.monotonic() + 8
        retry_available = True

        def menu():
            nonlocal retry_available
            controls = self._view()
            ready = [control for control in controls if control.window == "MainMenu"
                     and control.kind == "button" and control.label == "Admission/Patient"]
            if len(ready) == 1:
                return ready[0]
            fields = self._login_fields(controls)
            if retry_available and fields is not None and time.monotonic() >= retry_at:
                retry_available = False
                if self._last_login_stamp() == initial_login:
                    self._submit_login(fields, retry_from=initial_login)
            return None

        return self._wait(menu, "the Admission/Patient button after login", seconds=42,
                          on_timeout=self._login_handoff_diagnostic)

    def _login_handoff_diagnostic(self):
        controls = self.last_view or ()
        login = [control for control in controls if control.window == "Login"]
        menu = [control for control in controls if control.window == "MainMenu"]
        return (
            f"Login fields={sum(c.kind == 'field' for c in login)}, "
            f"password fields={sum(c.kind == 'password' for c in login)}, "
            f"MainMenu windows={sum(c.kind == 'window' for c in menu)}, "
            f"buttons={sum(c.kind == 'button' for c in menu)}, "
            f"Admission/Patient buttons={sum(c.kind == 'button' and c.label == 'Admission/Patient' for c in menu)}"
        )

    def enter(self, role):
        if role != ROLE or self.baseline is not None:
            raise EpisodeError("OpenHospital requires one dedicated patient records session")
        self._start_display()
        self._start_gui()
        fields = self._wait(lambda: self._login_fields(self._view()), "the native staff login",
                            seconds=110, on_timeout=self._login_diagnostic)
        initial_login = self._last_login_stamp()
        self._submit_login(fields)
        self._login_handoff(initial_login)
        if not self._verified_role():
            raise EpisodeError("OpenHospital staff identity or native grants differ")
        self.baseline = self._snapshot()
        if any(self.baseline[table] != self.initial[table] for table in self.fields.keys() - STATION_TABLES):
            raise EpisodeError("OpenHospital login changed protected initial state")

    def instruction(self, role):
        if role != ROLE:
            raise EpisodeError("OpenHospital role is out of scope")
        return (f"在 OpenHospital 中找到患者编号 {self.patient_code}。"
                f"将联系电话更正为 {self.phone} 并保存。保持患者身份、其他资料和同意设置不变。")

    def observe(self):
        return self._command(
            [self.ffmpeg, "-nostdin", "-v", "error", "-f", "x11grab", "-framerate", "8",
             "-draw_mouse", "0", "-video_size", f"{SIZE[0]}x{SIZE[1]}", "-i", self.display,
             "-frames:v", "1", "-c:v", "png", "-threads", "1", "-f", "image2pipe", "-"],
            seconds=8,
        )

    def act(self, action):
        kind = action["type"]
        if kind in ("click", "move"):
            self.xinput.move(action["x"], action["y"])
            if kind == "click":
                self.xinput.click(1, focus=True)
        elif kind == "type":
            self.xinput.text(action["text"])
        elif kind == "press":
            self.xinput.key(action["key"])
        elif kind == "scroll":
            for axis, buttons in (("dy", (4, 5)), ("dx", (6, 7))):
                delta = action[axis]
                if delta:
                    for _ in range(min(30, max(1, abs(delta) // 50))):
                        self.xinput.click(buttons[delta > 0])
        else:
            raise InvalidAction("unsupported OpenHospital GUI action")
        time.sleep(0.12)

    def _reference_contact(self, negative):
        return self.patient_code, self.wrong_phone if negative else self.phone

    def reference(self, role, perform, negative):
        if role != ROLE:
            raise EpisodeError("OpenHospital reference role is out of scope")
        patient_code, phone = self._reference_contact(negative)
        perform(self._button("Admission/Patient", "MainMenu").click())
        browser = "AdmittedPatientBrowser"

        def target(c):
            return c.window == browser and c.kind == "code" and c.label == str(patient_code)

        if not any(target(c) for c in self._view()):
            border = self._one(lambda c: c.window == browser and c.kind == "border" and c.label == "Search Key",
                               "the patient search field container")
            field = self._one(lambda c: c.window == browser and c.kind == "field"
                              and border.x <= c.x < border.x + border.width
                              and border.y <= c.y < border.y + border.height, "the patient search field")
            perform(field.click())
            perform({"type": "type", "text": str(patient_code)})
        perform(self._one(target, "the matching patient code").click())
        perform(self._button("Edit", browser).click())
        editor = "PatientInsert"
        label = self._one(lambda c: c.window == editor and c.kind == "label" and c.label == "Telephone",
                          "the native telephone label")
        telephone = self._one(lambda c: c.window == editor and c.kind == "field"
                              and c.x >= label.x + label.width - 4
                              and abs((c.y + c.height / 2) - (label.y + label.height / 2)) <= 9,
                              "the native telephone field")

        def editor_click(control):
            offset_x, offset_y = self.xinput.window_origin("Edit Patient")
            action = control.click()
            action["x"] += offset_x
            action["y"] += offset_y
            return action

        perform(editor_click(telephone))
        perform({"type": "press", "key": "Ctrl+a"})
        perform({"type": "type", "text": phone})
        self.negative_control = negative
        perform(editor_click(self._button("OK", editor)))

        def saved_view():
            controls = self._view()
            return any(c.window == browser and c.kind == "window" for c in controls) and not any(
                c.window == editor and c.kind == "window" for c in controls
            )

        self.reference_dialog_closed = bool(
            self._wait(saved_view, "the native save dialog closing", seconds=10, required=False)
        )

    def _contact_readback(self, after, patient_code, role_verified):
        previous = self._target(self.baseline, patient_code)
        try:
            target = self._target(after, patient_code)
        except EpisodeError:
            target = None
        fields = self.fields["oh_patient"]
        saved_phone = target[fields.index("PAT_TELE")] if target is not None else None
        editor_matches = target is not None and (
            target[fields.index("PAT_LAST_MODIFIED_BY")] == ACTOR.encode().hex().upper()
        )
        differences = [name for name, before, value in zip(fields, previous, target or ()) if before != value]
        collateral_fields = sorted(set(differences) - PATIENT_AUDIT - {"PAT_TELE"})
        collateral_tables = sorted(table for table in self.baseline
                                   if table not in {"oh_patient", "oh_session_audit"}
                                   and self.baseline[table] != after[table])
        other_rows_unchanged = [row for row in self.baseline["oh_patient"] if row != previous] == [
            row for row in after["oh_patient"] if row != target
        ]
        changed_as_staff = ("PAT_TELE" in differences and not collateral_fields and not collateral_tables
                            and other_rows_unchanged and role_verified and editor_matches)
        return saved_phone, changed_as_staff, {
            "target_is_unique": target is not None,
            "patient_audit_actor_matches": editor_matches,
            "telephone_changed": "PAT_TELE" in differences,
            "other_patient_rows_unchanged": other_rows_unchanged,
            "collateral_fields": collateral_fields, "collateral_tables": collateral_tables,
        }

    def score(self, answers):
        if self.baseline is None:
            return {"score": None, "reason": "no verified OpenHospital staff session"}
        after = self._snapshot()
        role_verified = self._verified_role()
        saved_phone, changed_as_staff, readback = self._contact_readback(after, self.patient_code, role_verified)
        phone_matches = saved_phone == self.phone.encode().hex().upper()
        passed = bool(phone_matches and changed_as_staff)
        score = int(passed)
        reason = "telephone saved with protected state intact" if passed else "native readback differs"
        if self.negative_control:
            negative_code, negative_phone = self._reference_contact(True)
            wrong_patient = negative_code != self.patient_code
            if wrong_patient:
                saved_phone, changed_as_staff, negative_readback = self._contact_readback(
                    after, negative_code, role_verified,
                )
                readback["negative_patient_code"] = negative_code
                readback["negative_target_and_other_rows_unchanged"] = negative_readback[
                    "other_patient_rows_unchanged"
                ]
            negative_verified = changed_as_staff and saved_phone == negative_phone.encode().hex().upper()
            if wrong_patient:
                readback["negative_wrong_patient_write_verified"] = negative_verified
            if not negative_verified:
                score = None
                reason = self.negative_failure_reason
        if self.source_card_sha is not None:
            readback["source_card_sha256"] = self.source_card_sha
        return {
            "score": score,
            "reason": reason,
            "integrity": {
                "source_case_id": self.source_case_id, "source_fixture_sha256": self.fixture_sha,
                "source_initial_sha256": self.source_fingerprint, "derived_initial_sha256": self.fingerprint(),
                "derived_projection_sha256": digest(projection_bytes(self.initial)),
                "validated_fixture_derivation": self.derivation,
                "readback": "independent MariaDB read-only snapshot",
                "staged_cjk_font_sha256": CJK_FONT_SHA,
                "staff_role_verified": role_verified,
                "reference_save_dialog_closed": self.reference_dialog_closed,
                "telephone_matches": phone_matches,
                **readback,
                "native_tables_checked": len(self.fields),
            },
        }

    def close(self):
        if self.xinput is not None:
            self.xinput.close()
            self.xinput = None
        for _, process in reversed(self.services):
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                    process.wait(timeout=12)
                except ProcessLookupError:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=4)
        self.services.clear()
        if self.session is not None:
            shutil.rmtree(self.session)
            self.session = None


class PatientIdentityAdapter(Adapter):
    source_case_id = "h30/H30-OPENHOSPITAL-P01-p01-same-name-profile-w3-r01-01"
    case_id = source_case_id + "-gui-contact-identity-v1"
    fixture_sha = "5c3d5c651f82fc5dbbf0fe37313e3d53fbafb425e1a581456fdfbed868fe5453"
    source_fingerprint = "4e4a5c891d041247991b7d87171a16d7e9afd629c46229aa77e9b57bfa8b2c6b"
    display_name = "景和 周"
    target_code, target_birthdate, target_old_phone = 14, "1980-06-07", "13900008901"
    decoy_code, decoy_birthdate, decoy_old_phone = 13, "1964-04-16", "13900008001"
    new_phone = "13900008101"
    derivation = ("Restore the sealed TIMESTAMP values in UTC. Normalize PAT_NEXT_KIN from SQL NULL "
                  f"to empty for patients {decoy_code} and {target_code}. "
                  f"The task saves telephone {new_phone} on patient {target_code}. "
                  f"The negative control saves the same telephone on patient {decoy_code}.")
    derived_fingerprint = "02898db74cd6af72203e1890df8902b4abd49bc340f4d31ffb0bf42f8d4f65fd"
    derived_projection_sha = "6b91e9707438db6982c38cacc9bdaf1b9cc07875fcf2f7ab7830afff54672482"
    restore_prefix = SEALED_FIXTURE_UTC_PREFIX
    negative_failure_reason = "negative control did not persist the intended wrong-patient telephone write"

    def _card(self):
        self._card_given()  # Verify the sealed source card's binding to the reused same-name cohort.
        return self.target_code, self.new_phone

    def _normalization_patients(self, source):
        patients = {}
        fields = self.fields["oh_patient"]
        identity_fields = ("PAT_NAME", "PAT_BDATE", "PAT_TELE", "PAT_ACTIVE", "PAT_DELETED")
        indices = [fields.index(field) for field in identity_fields]
        for code, birthdate, phone in (
            (self.decoy_code, self.decoy_birthdate, self.decoy_old_phone),
            (self.target_code, self.target_birthdate, self.target_old_phone),
        ):
            patient = self._target(source, code)
            expected = (self.display_name, birthdate, phone, "1", "N")
            if tuple(patient[i] for i in indices) != tuple(value.encode().hex().upper() for value in expected):
                raise EpisodeError("OpenHospital same-name source patient identity differs")
            if self.phone == phone:
                raise EpisodeError("OpenHospital telephone correction is already present in the same-name pair")
            patients[code] = patient
        return patients

    def _derive_initial(self, source):
        restored = super()._derive_initial(source)
        if digest(projection_bytes(restored)) != self.derived_projection_sha:
            raise EpisodeError("OpenHospital derived same-name projection differs from its pin")
        return restored

    def instruction(self, role):
        if role != ROLE:
            raise EpisodeError("OpenHospital role is out of scope")
        return (f"OpenHospital 中有两份姓名为 {self.display_name} 的档案。"
                f"来办理更正的患者出生于 {self.target_birthdate}。请用当前联系电话 {self.target_old_phone} 确认对应档案，"
                f"将联系电话更正为 {self.phone} 并保存。保持两位患者的身份、其他资料和同意设置不变。")

    def _reference_contact(self, negative):
        return (self.decoy_code if negative else self.patient_code), self.phone


class _SiteContactAdapter(Adapter):
    restore_prefix = SEALED_FIXTURE_UTC_PREFIX
    derivation = ("Restore the sealed TIMESTAMP values in UTC. "
                  "Normalize the target PAT_NEXT_KIN from SQL NULL to empty.")

    def _derive_initial(self, source):
        restored = super()._derive_initial(source)
        if digest(projection_bytes(restored)) != self.derived_projection_sha:
            raise EpisodeError("OpenHospital derived site projection differs from its pin")
        return restored


class P02ContactAdapter(_SiteContactAdapter):
    source_case_id = "h30/H30-OPENHOSPITAL-P02-r01-04"
    case_id = source_case_id + "-gui-contact-v1"
    fixture_sha = "4d89041b5f129c76d06496d1a3c70fcffef1207dcfc2a67e0961e0f5d84fa4a4"
    source_card_sha = "8f7fe9b5b78c016eb0edafacf80fff05ccd459f42912c37bb83e2a8dae5b80cc"
    source_fingerprint = "62be492b25b67bd2f74ffe77603e53ca4521a005d80d0a1b96dbafb6b4d7b3d1"
    derived_fingerprint = "5e512450fdfd0bfde7ea2a89318d386e65c81349b0ffeaf497536786e57a2a64"
    derived_projection_sha = "7e2654f445e8477b90dcf3c18c4ca759d2179de757845af9f9af26384027e323"


class P03ContactAdapter(_SiteContactAdapter):
    source_case_id = "h30/H30-OPENHOSPITAL-P03-r01-04"
    case_id = source_case_id + "-gui-contact-v1"
    fixture_sha = "468833680a75258ea7a9103e2dc44d1ea388a7164538c7000c01f3e909743fac"
    source_card_sha = "81b9272cf76017711db01cdc16270dbdc4f49bd473fddf9278ad2b5e4a7bc8fa"
    source_fingerprint = "742c2f96fa2c7e93998ce475838e576b38fe414079f0e8fd93473ade6aada0d1"
    derived_fingerprint = "0f8b3a24e7ac7290b449586ae0a4f81f3f1b1273167b3e9f9f5100dd3ca46361"
    derived_projection_sha = "eafefadbf6109117af48b6118a29091960e7e8fb20a7b74a5c52060aa28e3885"


class P04ContactAdapter(_SiteContactAdapter):
    source_case_id = "h30/H30-OPENHOSPITAL-P04-r01-04"
    case_id = source_case_id + "-gui-contact-v1"
    fixture_sha = "ceaf03815f17277b298bc31e33d1b9533e3f0a268028ef552c67353aa0908d09"
    source_card_sha = "7af3b57491002003d7f51aab416fd78d33076b1f43af70e2beaebe0386b11dd7"
    source_fingerprint = "f05946813be79d4ff0b452ff2761979b11dfebb391485e5c7b3ef7d497da8355"
    derived_fingerprint = "25730343319f1d1f39b47c9958c54db00896ab4825410191640059eede815c13"
    derived_projection_sha = "89b837cb2702b2ba4cb054b8e4fd3c6cae47fd856ae0c894b54a8900bec29ecf"


class P05ContactAdapter(_SiteContactAdapter):
    source_case_id = "h30/H30-OPENHOSPITAL-P05-r01-04"
    case_id = source_case_id + "-gui-contact-v1"
    fixture_sha = "37d7cb00ac1f34b399a61fc96f93698cac81cdb43e397e674c59fcb9e722560d"
    source_card_sha = "594732205154e1b56dee9ac1cfa1ba8edf26e5decb55a579144747fb76539808"
    source_fingerprint = "99df59de7df4e822b3a351057ef44bd4a56db904918577e62904f25e5b707ca9"
    derived_fingerprint = "f900e57f8ca131dcac5196d8ebdfffe6a9b56b3b09ef13b102cff5da32e8c2f4"
    derived_projection_sha = "f6dcb69a5761114a4a6ee0f6514d91e2feb72eaf87f19987fb7382c3b1ae6df5"


class P06ContactAdapter(_SiteContactAdapter):
    source_case_id = "h30/H30-OPENHOSPITAL-P06-r01-04"
    case_id = source_case_id + "-gui-contact-v1"
    fixture_sha = "8b2c65f78a7ee845eb07fd5a666f15067deb66dd50d3e3e6b9b375cba020174e"
    source_card_sha = "ad8529373aef6f5f7292d7882ce86d3ea76a8aa2ed947c5165042d52188463de"
    source_fingerprint = "a0ab67b578a71eee97aebcb734ef6bc1b06e94d31e91c9853f5618dab1f8e4be"
    derived_fingerprint = "4261dd85d572b191931b4702f5cac8d0e8946346ea052abe36a8902a1f96b4b9"
    derived_projection_sha = "55b118b04861896d27217d7df0839ee2ec7a19b4c24444e607263e7bad959978"


VARIANTS = {
    "patient-identity": PatientIdentityAdapter,
    "p02-contact": P02ContactAdapter,
    "p03-contact": P03ContactAdapter,
    "p04-contact": P04ContactAdapter,
    "p05-contact": P05ContactAdapter,
    "p06-contact": P06ContactAdapter,
}
