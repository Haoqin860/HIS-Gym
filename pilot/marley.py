"""Native Marley contact correction on the source card's disposable cold restore."""

import base64
import hashlib
import importlib.util
import json
import os
import re
import secrets
import select
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path


WORKER_SHA = "578b9d77936a4eb5ebfd0e9bf13795c1446b6ab7306ed071080492956d96c0a7"
APP_CACHE_SHA = "c902a22c88a8faf6568ebf3f2b2ed1d12b888541ba928f63ac2ecc0d1abab843"
ENGINE_CACHE_SHA = "880af890ea7229474b2bd3b1fd8c3a5b0e850e94dbb4ac6664175e617d353951"
LOCAL_BROWSER = Path("/var/tmp/his-gym-firefox-runtime")
BROWSER_MANIFEST_SHA = "deb54f76eaf5aa2722ba3a4e7a05a106e73cad3eedb20b988f27a391300b801b"
CJK_FONT = Path("native_parallel/openhospital/fonts/NotoSansCJKsc-Regular.otf")
CJK_FONT_BYTES = 16_437_364
CJK_FONT_SHA = "2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b"
GUI_REVISION = "cjk-v1"
SCORE_REVISION = "native-commit-settle-6s-v1"
SCORE_SETTLE_SECONDS = 6
ACTOR_ROLE = "HISGym identity"
DESK_SETUP_APPS = ("frappe", "erpnext")
WRONG_MOBILE = "13900001997"  # Legacy synthetic negative control.
ORIGIN = "http://127.0.0.1:8000"
MOBILE = '[data-fieldname="mobile"] input'
SAVE = ".page-actions .primary-action"
PROTECTED_TABLES = (
    "tabPatient Appointment", "tabPatient Encounter", "tabInpatient Record",
    "tabSales Invoice", "tabStock Entry", "tabStock Ledger Entry", "tabClinical Note",
    "tabHas Role", "tabCustom DocPerm", "tabEmail Queue", "tabSMS Log",
)
NATIVE_PHASES = (
    "restore", "site setup", "redis startup", "station role bootstrap", "desk startup",
    "firefox session startup", "scoped GUI login", "patient form load", "baseline SQL readback",
)


@dataclass(frozen=True)
class _ContactCase:
    hospital: str
    source_id: str
    source_line: int
    site: str
    card_sha256: str
    fixture_sha256: str
    baseline_sha256: str

    @property
    def case_id(self):
        return f"h30/{self.source_id}"

    @property
    def actor(self):
        return f"hisgym.{self.hospital.lower()}.identity@example.invalid"


# Original compact cards and the matching sealed native restore and station receipts.
_CONTACT_CASES = {
    "p01-contact": _ContactCase(
        hospital="H30-MARLEY-P01", source_id="H30-MARLEY-P01-g01-phone-r03",
        source_line=249, site="jiangwan-p01.localhost",
        card_sha256="31db5a10b899059df5d25e659fa9035c6f9943bbbc9c31893af50e042b229434",
        fixture_sha256="c0790dbfe66056e352199a11f68dd7a118c2957822915eb7b27acbe7ed3f30a3",
        baseline_sha256="191fe7e93eeaa9c959f209dd855b838fdb0a7d90086178be541316d0a41534fb",
    ),
    "p02-contact": _ContactCase(
        hospital="H30-MARLEY-P02", source_id="H30-MARLEY-P02-g01-phone-r02",
        source_line=288, site="jiangwan-p02.localhost",
        card_sha256="ec4dd072c75185a39df756187d2b60075d75b36f5b7f4cbdecaba3a34101c77b",
        fixture_sha256="553b435fbeb27563c821cb47740290e2cd5169e40ad85637b07b37d0d3c1a989",
        baseline_sha256="d9c0c8c29d0295c6e8448938e83061f2f8e2128151fa593bc5c0009e9c8f7dd6",
    ),
    "p03-contact": _ContactCase(
        hospital="H30-MARLEY-P03", source_id="H30-MARLEY-P03-g01-phone-r02",
        source_line=292, site="jiangwan-p03.localhost",
        card_sha256="cafd3247e706881cf57052c7bb1958af52bb108b6a74f659fbeb24106b5dbd72",
        fixture_sha256="dc123eaddd0a490c9cf9aebef15baab86efb4c173350584a45d6cc95d9467912",
        baseline_sha256="5903c6a51c9b7ad00cf5736df73aa25a6b15786b006b2ceaaf3a487b5db42c51",
    ),
    "p04-contact": _ContactCase(
        hospital="H30-MARLEY-P04", source_id="H30-MARLEY-P04-g01-phone-r02",
        source_line=296, site="jiangwan-p04.localhost",
        card_sha256="dd2df2f124145c0fc5286ea1871d23eb1ee4ffbbe32f2abc430d4d31fd37b39e",
        fixture_sha256="b7bea9f6b613728deb6473215525a83721557be6e0f0a7310420ea303511fb61",
        baseline_sha256="180a0e83b32135005a750e696e99cf443a57a859833f3cf47c8aa2f76910f07c",
    ),
    "p05-contact": _ContactCase(
        hospital="H30-MARLEY-P05", source_id="H30-MARLEY-P05-g01-phone-r02",
        source_line=300, site="jiangwan-p05.localhost",
        card_sha256="aa1ff92caed6b86f4f54068ba9bfa1bc6a57e5ca4b630511caf9faec7fa6b325",
        fixture_sha256="e5780a99a4bb15fda991b614ea15d30968ec94a3c2b4bf37794edca5aff11a29",
        baseline_sha256="eb31b0972552291ff97906b2dcb143ad8d7f9e9f0fcab145edb9ee2874fd8c16",
    ),
    "p06-contact": _ContactCase(
        hospital="H30-MARLEY-P06", source_id="H30-MARLEY-P06-g01-phone-r02",
        source_line=304, site="jiangwan-p06.localhost",
        card_sha256="4a2b18657e9ea53df32c20637cbac3d49222932ae2b801dd70c2f77b2a0607b8",
        fixture_sha256="bd8337691da455ca4980e9cd9ab60a113c1c0714ff24cfd5ccaeba3007522de1",
        baseline_sha256="849b15ece6cf3c5bf9bcb94aa6b7019eba9ada6dce7223e823e43205a13e5810",
    ),
}


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _require(value, reason):
    if not value:
        raise RuntimeError(reason)


def _wait(probe, reason, timeout=25):
    expires = time.monotonic() + timeout
    while time.monotonic() < expires:
        value = probe()
        if value:
            return value
        time.sleep(0.15)
    raise TimeoutError(reason)


def _send(stream, value):
    stream.write(json.dumps(value, ensure_ascii=True) + "\n")
    stream.flush()


def _check_work_directory(root, work):
    info = work.lstat()
    uid = os.geteuid()
    _require(
        stat.S_ISDIR(info.st_mode) and info.st_uid == uid and stat.S_IMODE(info.st_mode) == 0o700,
        "Marley episode scratch must be an owned 0700 directory",
    )
    if work.resolve().is_relative_to(root):
        return
    batch = work.parent
    _require(
        batch.parent.resolve() == Path("/tmp").resolve()
        and re.fullmatch(r"hisg\.[A-Za-z0-9_-]+", batch.name),
        "Marley temporary episode scratch must be under a /tmp/hisg.* directory",
    )
    parent = batch.lstat()
    # The shared launcher gives other sandbox users traversal through this parent.
    # The actor's episode and database directories are private to the launch uid.
    _require(
        stat.S_ISDIR(parent.st_mode) and parent.st_uid == uid
        and stat.S_IMODE(parent.st_mode) in {0o700, 0o711},
        "Marley temporary scratch parent is not controlled by the launch uid",
    )


def _cached_runtime(marker, expected, sources):
    """Reuse the legacy private cache only with its known provenance."""
    if not marker.is_file():
        return sources
    receipt = json.loads(marker.read_bytes())
    cache = Path(receipt["path"])
    _require(
        cache.parent == Path("/tmp") and re.fullmatch(r"qh-marley-runtime-[A-Za-z0-9_-]+", cache.name),
        "Marley runtime cache location is invalid",
    )
    try:
        info = cache.lstat()
    except FileNotFoundError:
        return sources
    _require(
        stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
        and stat.S_IMODE(info.st_mode) == 0o700
        and receipt["sources"] == {key: str(value) for key, value in sources.items()}
        and receipt["manifest_sha256"] == expected
        and json.loads((cache / "READY.json").read_bytes()) == receipt
        and _file_sha(cache / "file-digests.json") == expected,
        "Marley runtime cache provenance mismatch",
    )
    return {key: cache / key for key in sources}


def _native_phase(work):
    try:
        phase = (work / "native-phase").read_text().strip()
    except OSError:
        phase = ""
    return phase if phase in NATIVE_PHASES else "restore"


def _browser_runtime(root):
    """Prefer an operator-staged, verified copy of the original browser package."""
    from .runner import EpisodeError

    local = LOCAL_BROWSER
    try:
        info = local.lstat()
    except FileNotFoundError:
        return root / "runtime/browser-jail"
    if not (stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022):
        raise EpisodeError("Marley local browser package is not root-controlled")
    files = set()
    for path in local.rglob("*"):
        info = path.lstat()
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise EpisodeError("Marley local browser package contains an untrusted path")
        if stat.S_ISREG(info.st_mode):
            files.add(path.relative_to(local).as_posix())
        elif not stat.S_ISDIR(info.st_mode):
            raise EpisodeError("Marley local browser package contains a nonregular path")
    manifest = "source.sha256"
    if manifest not in files:
        raise EpisodeError("Marley local browser manifest is missing")
    raw = (local / manifest).read_bytes()
    if _sha(raw) != BROWSER_MANIFEST_SHA:
        raise EpisodeError("Marley local browser manifest pin mismatch")
    fields = [line.split("  ", 1) for line in raw.decode("utf-8").splitlines()]
    if {name for _, name in fields} != files - {manifest, "ready"}:
        raise EpisodeError("Marley local browser inventory differs from its manifest")
    if any(_file_sha(local / name) != digest for digest, name in fields):
        raise EpisodeError("Marley local browser files differ from their manifest")
    return local


def _stage_cjk_font(root, sandbox):
    try:
        with (root / CJK_FONT).open("rb") as source:
            font = source.read(CJK_FONT_BYTES + 1)
    except OSError:
        raise RuntimeError("Marley contact CJK font is unavailable") from None
    _require(len(font) == CJK_FONT_BYTES and _sha(font) == CJK_FONT_SHA,
             "Marley contact CJK font checksum mismatch")
    fonts = sandbox / "fonts"
    fonts.mkdir(mode=0o700)
    (fonts / CJK_FONT.name).write_bytes(font)
    (sandbox / "fonts.conf").write_text(
        '<?xml version="1.0"?>\n'
        '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n'
        '<fontconfig>\n'
        '  <dir>/usr/share/fonts</dir>\n'
        '  <dir>/usr/local/share/fonts</dir>\n'
        '  <include ignore_missing="yes">/etc/fonts/conf.d</include>\n'
        '  <cachedir>/tmp/fontconfig</cachedir>\n'
        '</fontconfig>\n',
        encoding="utf-8",
    )


class Adapter:
    case_key = "p01-contact"
    case_id = _CONTACT_CASES[case_key].case_id + "-" + GUI_REVISION
    roles = ("identity",)

    def __init__(self, root: Path, work: Path):
        self.case = _CONTACT_CASES[self.case_key]
        self.root = root.resolve()
        self.work = work.absolute()
        self.process = self.scratch = None
        self.initial = None
        self.target = self.expected = None
        self.entered = False

    def reset(self):
        self.close()
        _check_work_directory(self.root, self.work)
        case = self.case
        sibling = self.root.parent / "yangwang"
        release = sibling / "five-his-six-profiles-expansion-20261125"
        cold = (release / "runtime/marley-w2/operator-private/fixtures" / case.hospital
                / "g01-existing-blank-uid-native-v2/native.sql.gz")
        cards = (release / "exports/api-training-cards-compact-20261128T122944Z"
                 / "30院API操作训练卡-精简版.jsonl")
        with cards.open("rb") as stream:
            for index, line in enumerate(stream, start=1):
                if index == case.source_line:
                    line = line.rstrip(b"\r\n")
                    break
            else:
                raise RuntimeError("Marley source card is missing")
        _require(_sha(line) == case.card_sha256 and _file_sha(cold) == case.fixture_sha256,
                 "Marley source pin mismatch")
        card = json.loads(line)
        given = card["learner_input"]["public_instruction"]["given"]
        step = card["api_workflow"]["steps"][0]
        self.target, self.expected = given["patient_id"], given["new_mobile"]
        _require(
            card["task_id"] == case.source_id and card["hospital_id"] == case.hospital
            and re.fullmatch(r"[A-Za-z0-9_.-]+", self.target)
            and isinstance(self.expected, str) and self.expected.isascii() and self.expected.isdecimal()
            and step["method"] == "PUT"
            and urllib.parse.unquote(step["path"]) == f"/api/resource/Patient/{self.target}"
            and step["body"]["mobile"] == self.expected,
            "Marley public order does not match the source operation",
        )
        site = release / "hospitals" / case.hospital / "bench/sites" / case.site / "site_config.json"
        preflight = self.root / "benchmarks/his-gym-preflight-20261201/h30"
        legacy = preflight / "native_mysql_worker.py"
        _require(_file_sha(legacy) == WORKER_SHA, "Marley native worker pin mismatch")
        template = sibling / "marley-hospitals/h01"
        apps = sibling / "five-his-marley-task-rebind-20261120/executors/marley-task-v1/bench/apps"
        runtime = preflight / "marley"
        app_runtime = _cached_runtime(runtime / "cache-location-private.json", APP_CACHE_SHA, {
            "apps": apps,
            "deps": template / "bench/env/lib/python3.12/site-packages",
        })
        engine_runtime = _cached_runtime(runtime / "engine-location-private.json", ENGINE_CACHE_SHA, {
            "engine": self.root / "runtime/cpu-jail/usr",
            "redis": template / "runtime/redis-server",
        })
        assets = template / "bench/sites/assets"
        browser = _browser_runtime(self.root)
        bwrap = sibling / "his-remote-desktop-20261116/runtime/usr/bin/bwrap"
        mounts = {
            **{Path(path): path for path in ("/usr", "/etc", "/lib", "/lib64", "/proc")},
            engine_runtime["engine"]: "/engine",
            cold: "/cold/input.gz",
            legacy: "/native_mysql_worker.py",
            Path(__file__).resolve(): "/pilot_marley.py",
            app_runtime["apps"]: "/apps",
            assets: "/assets",
            app_runtime["deps"]: "/deps",
            engine_runtime["redis"]: "/runtime/redis-server",
            browser / "opt/firefox": "/opt/firefox",
            browser / "usr/bin/geckodriver": "/driver/geckodriver",
        }
        for app in ("frappe", "erpnext", "healthcare"):
            public = (assets / app).resolve(strict=True)
            _require(public.is_relative_to(template.resolve()), "Marley asset path escaped its installation")
            mounts[public] = str(public)

        self.scratch = tempfile.TemporaryDirectory(prefix="marley-", dir=self.work)
        sandbox = Path(self.scratch.name)
        (sandbox / "private.json").write_text('{"family":"marley"}', encoding="utf-8")
        command = [bwrap, "--unshare-user", "--unshare-net", "--unshare-pid", "--unshare-ipc",
                   "--unshare-uts", "--new-session", "--die-with-parent", "--uid", "65534",
                   "--gid", "65534", "--cap-drop", "ALL", "--clearenv",
                   "--setenv", "LANG", "C.UTF-8", "--setenv", "PYTHONDONTWRITEBYTECODE", "1"]
        for source, dest in mounts.items():
            command.extend(("--ro-bind", source, dest))
        command.extend(("--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin",
                        "--dev", "/dev", "--tmpfs", "/dev/shm", "--tmpfs", "/tmp",
                        "--ro-bind", sandbox / "fonts", "/usr/local/share/fonts",
                        "--bind", sandbox, "/work", "--chdir", "/work", "--",
                        "/usr/bin/python3", "-Bu", "/pilot_marley.py"))
        try:
            _stage_cjk_font(self.root, sandbox)
            self.process = subprocess.Popen(
                command, cwd=sandbox, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8", start_new_session=True,
            )
            self.initial = self._call(
                "restore", timeout=180, case_key=self.case_key, target=self.target, expected=self.expected,
                encryption_key=json.loads(site.read_bytes())["encryption_key"],
            )
            _require(self.initial == case.baseline_sha256, "Marley cold database fingerprint mismatch")
        except Exception:
            self.close()
            raise

    def _call(self, operation, timeout=50, **data):
        from .runner import EpisodeError

        process = self.process
        _require(process is not None and process.poll() is None, "Marley sandbox is unavailable")
        _send(process.stdin, {"operation": operation, **data})
        if not select.select([process.stdout], [], [], timeout)[0]:
            stage = _native_phase(Path(self.scratch.name))
            raise EpisodeError(f"Marley sandbox timed out during {operation} ({stage})")
        line = process.stdout.readline()
        _require(line, f"Marley sandbox exited during {operation}")
        reply = json.loads(line)
        if "error" in reply:
            raise EpisodeError(reply["error"])
        return reply["value"]

    def fingerprint(self):
        _require(self.initial is not None, "Marley baseline has not been restored")
        return self.initial

    def enter(self, role):
        self._check_role(role)
        _require(not self.entered, "Marley identity stage already entered")
        self._call("enter", timeout=110)
        self.entered = True

    def instruction(self, role):
        self._check_role(role)
        return (
            f"请在当前打开的患者档案核对编号 {self.target}，只将 Mobile（手机号码）"
            f"改为 {self.expected} 并保存。保留该患者的其余资料。"
        )

    def observe(self):
        return base64.b64decode(self._call("observe"), validate=True)

    def act(self, action):
        self._call("act", action=action)

    def reference(self, role, perform, negative):
        self._check_role(role)
        for _ in range(8):
            x, y, dy = self._call("field")
            if dy == 0:
                break
            perform({"type": "scroll", "dx": 0, "dy": dy})
        else:
            raise RuntimeError("Marley Mobile field did not enter the viewport")
        perform({"type": "click", "x": x, "y": y})
        perform({"type": "press", "key": "Control+a"})
        written = WRONG_MOBILE if negative else self.expected
        perform({"type": "type", "text": written})
        perform({"type": "press", "key": "Tab"})
        x, y, dy = self._call("save")
        if dy:
            perform({"type": "scroll", "dx": 0, "dy": dy})
            x, y, dy = self._call("save")
        _require(dy == 0, "Marley Save button did not enter the viewport")
        perform({"type": "click", "x": x, "y": y})
        self._call("confirm_reference", negative=negative, written=written)

    def score(self, answers):
        # Frappe can commit after the last screenshot. Apply one fixed observation
        # window to every episode before the first final SQL query.
        started = time.monotonic()
        time.sleep(SCORE_SETTLE_SECONDS)
        waited = time.monotonic() - started
        result = self._call("score")
        result["provenance"].update(
            score_revision=SCORE_REVISION, observation_delay_seconds=SCORE_SETTLE_SECONDS,
            observed_delay_seconds=round(waited, 3),
        )
        return result

    def _check_role(self, role):
        if role not in self.roles:
            raise ValueError("Unknown Marley pilot role")

    def close(self):
        process, self.process = self.process, None
        try:
            if process is not None:
                if process.stdin:
                    process.stdin.close()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait(timeout=8)
        finally:
            if process is not None and process.stdout:
                process.stdout.close()
            if self.scratch is not None:
                self.scratch.cleanup()
                self.scratch = None
            self.initial = None
            self.entered = False


class _P02Contact(Adapter):
    case_key = "p02-contact"
    case_id = _CONTACT_CASES[case_key].case_id + "-" + GUI_REVISION


class _P03Contact(Adapter):
    case_key = "p03-contact"
    case_id = _CONTACT_CASES[case_key].case_id + "-" + GUI_REVISION


class _P04Contact(Adapter):
    case_key = "p04-contact"
    case_id = _CONTACT_CASES[case_key].case_id + "-" + GUI_REVISION


class _P05Contact(Adapter):
    case_key = "p05-contact"
    case_id = _CONTACT_CASES[case_key].case_id + "-" + GUI_REVISION


class _P06Contact(Adapter):
    case_key = "p06-contact"
    case_id = _CONTACT_CASES[case_key].case_id + "-" + GUI_REVISION


VARIANTS = {
    factory.case_key: factory
    for factory in (_P02Contact, _P03Contact, _P04Contact, _P05Contact, _P06Contact)
}


class _Firefox:
    """An episode-local WebDriver. Only pointer and keyboard events are exposed to policy."""

    KEYS = {
        "backspace": "\ue003", "tab": "\ue004", "enter": "\ue007",
        "shift": "\ue008", "ctrl": "\ue009", "control": "\ue009",
        "alt": "\ue00a", "esc": "\ue00c", "escape": "\ue00c",
        "space": "\ue00d", "pageup": "\ue00e", "pagedown": "\ue00f",
        "end": "\ue010", "home": "\ue011", "arrowleft": "\ue012",
        "arrowup": "\ue013", "arrowright": "\ue014", "arrowdown": "\ue015",
        "left": "\ue012", "up": "\ue013", "right": "\ue014", "down": "\ue015",
        "delete": "\ue017",
    }
    ELEMENT = "element-6066-11e4-a52e-4f735466cecf"
    ERROR_CODES = {
        "element not interactable", "invalid argument", "invalid session id", "javascript error",
        "move target out of bounds", "no such element", "no such window", "script timeout",
        "session not created", "stale element reference", "timeout", "unknown error",
        "unsupported operation",
    }

    def __init__(self, base, env):
        self.url = "http://127.0.0.1:4444"
        self.path = ""
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        startup_log = base.W / "gecko-startup.log"
        with startup_log.open("wb") as output:
            self.process = subprocess.Popen(
                ["/driver/geckodriver", "--host", "127.0.0.1", "--port", "4444",
                 "--profile-root", "/tmp", "--log", "info"],
                # The episode mounts procfs read-only. Use Gecko's fallback
                # for unavailable nested user namespaces with seccomp still on.
                env={**env, "LD_LIBRARY_PATH": "/opt/firefox", "MOZ_HEADLESS": "1",
                     "MOZ_CRASHREPORTER_DISABLE": "1", "MOZ_CRASHREPORTER_NO_REPORT": "1",
                     "MOZ_ASSUME_USER_NS": "0", "XDG_CACHE_HOME": "/tmp/cache"},
                cwd=base.W, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            )
        base.children.append(self.process)
        try:
            self._start_session()
        except (RuntimeError, TimeoutError, urllib.error.URLError) as error:
            reason = str(error) if isinstance(error, RuntimeError) and str(error).startswith(
                "Marley browser "
            ) else f"Marley browser startup failed ({type(error).__name__})"
            category = self._startup_category(startup_log)
            raise RuntimeError(f"{reason} (Gecko diagnostic {category})") from None
        finally:
            startup_log.unlink(missing_ok=True)

    def _start_session(self):
        def ready():
            _require(self.process.poll() is None, "Marley browser driver exited")
            try:
                return self.command("/status").get("ready")
            except urllib.error.URLError:
                return False

        _wait(ready, "Marley browser driver did not start", timeout=15)
        session = self.command("/session", {"capabilities": {"alwaysMatch": {
            "browserName": "firefox", "moz:firefoxOptions": {
                "binary": "/opt/firefox/firefox", "args": ["-headless"],
                "prefs": {"layout.css.devPixelsPerPx": "1.0", "signon.rememberSignons": False},
            },
        }}})
        self.path = "/session/" + session["sessionId"]
        self.command("/timeouts", {"pageLoad": 20000, "script": 20000, "implicit": 0})
        self.command("/window/rect", {"width": 1280, "height": 900})

    @staticmethod
    def _startup_category(path):
        with path.open("rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, size - 8192))
            text = stream.read().lower()
        for markers, label in (
            ((b"/proc/self/uid_map", b"/proc/self/gid_map"), "nested user namespace mapping"),
            ((b"can't mount proc", b"pid namespace", b"cannot open /proc"), "procfs"),
            ((b"libnss", b"couldn't load xpcom", b"could not load xpcom", b"shared libraries"), "runtime library"),
            ((b"no space left", b"read-only file system", b"profile is missing"), "profile storage"),
            ((b"segmentation fault", b"exceptionhandler", b"crash reporter"), "process crash"),
            ((b"cancreateusernamespace", b"sandbox: ", b"seccomp"), "content sandbox"),
            ((b"marionette enabled", b"marionette watching", b"listening on port"), "Marionette initialized"),
        ):
            if any(marker in text for marker in markers):
                return label
        return "unclassified"

    def command(self, path, data=None):
        request = urllib.request.Request(
            self.url + self.path + path,
            data=None if data is None else json.dumps(data).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with self.http.open(request, timeout=35) as reply:
                return json.load(reply)["value"]
        except urllib.error.HTTPError as error:
            raise RuntimeError(self._safe_failure(path, error)) from None

    @classmethod
    def _safe_failure(cls, path, error):
        try:
            payload = json.load(error)["value"]
            code, message = payload.get("error"), str(payload.get("message", "")).lower()
        except (ValueError, KeyError, AttributeError, TypeError):
            code, message = None, ""
        code = code if isinstance(code, str) and code in cls.ERROR_CODES else "unclassified"
        operation = "session creation" if path == "/session" else "command"
        if path == "/session":
            for needle, label in (
                ("process unexpectedly closed", "browser process exited"),
                ("failed to decode response from marionette", "Marionette transport closed"),
                ("connection refused", "Marionette connection refused"),
                ("permission denied", "access denied by runtime"),
                ("timed out", "startup timed out"),
            ):
                if needle in message:
                    code = f"{code}, {label}"
                    break
        return f"Marley browser {operation} failed (HTTP {error.code}, {code})"

    def evaluate(self, script, *args):
        return self.command("/execute/sync", {"script": script, "args": list(args)})

    def open(self, path):
        self.command("/url", {"url": ORIGIN + path})

    def hitbox(self, selector, timeout=20):
        script = """
            for (const el of document.querySelectorAll(arguments[0])) {
                const r = el.getBoundingClientRect();
                if (!r.width || !r.height || el.disabled) continue;
                const x = Math.round(r.left + r.width/2), y = Math.round(r.top + r.height/2);
                const node = document.elementFromPoint(x, y);
                if (node && el.contains(node) && y > 60) return [x, y, 0];
                if (y < 165) return [0, 0, -480];
                if (y >= innerHeight - 15) return [0, 0, 480];
            }
            return null;
        """
        return _wait(lambda: self.evaluate(script, selector), "Marley form control was unavailable", timeout)

    def act(self, action):
        kind = action["type"]
        if kind == "type":
            target = self.command("/element/active")[self.ELEMENT]
            self.command(f"/element/{target}/value", {"text": action["text"]})
            return
        if kind == "press":
            keys = [self.KEYS.get(key.lower(), key.lower()) for key in action["key"].split("+")]
            _require(keys and all(len(key) == 1 for key in keys), "Unsupported Marley browser key")
            events = [{"type": "keyDown", "value": key} for key in keys]
            events.extend({"type": "keyUp", "value": key} for key in reversed(keys))
            inputs = {"type": "key", "id": "keyboard", "actions": events}
        elif kind == "scroll":
            width, height = self.evaluate("return [innerWidth, innerHeight]")
            inputs = {"type": "wheel", "id": "scroll", "actions": [{
                "type": "scroll", "origin": "viewport", "duration": 120,
                "x": width * 2 // 3, "y": height // 2,
                "deltaX": action["dx"], "deltaY": action["dy"],
            }]}
        else:
            _require(kind in {"click", "move"}, "Unsupported Marley browser action")
            events = [{"type": "pointerMove", "origin": "viewport", "duration": 0,
                       "x": action["x"], "y": action["y"]}]
            if kind == "click":
                events.extend([{"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}])
            inputs = {"type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"}, "actions": events}
        self.command("/actions", {"actions": [inputs]})
        time.sleep(0.12)

    def login(self, actor, password):
        self.open("/login")
        for selector, text in (("#login_email", actor), ("#login_password", password)):
            x, y, dy = self.hitbox(selector)
            _require(dy == 0, "Marley login form was outside its viewport")
            self.act({"type": "click", "x": x, "y": y})
            self.act({"type": "type", "text": text})
        x, y, dy = self.hitbox(".btn-login[type=submit]")
        _require(dy == 0, "Marley login button was outside its viewport")
        self.act({"type": "click", "x": x, "y": y})
        _wait(lambda: urllib.parse.urlsplit(self.command("/url")).path.startswith("/app"),
              "Marley browser login did not reach native Desk", timeout=50)
        cookies = {cookie["name"]: cookie["value"] for cookie in self.command("/cookie")}
        sid = cookies.get("sid")
        _require(sid and sid != "Guest", "Marley login provided no native session")
        headers = {"Cookie": f"sid={sid}", "Accept": "application/json"}
        identity = urllib.request.Request(ORIGIN + "/api/method/frappe.auth.get_logged_user", headers=headers)
        with self.http.open(identity, timeout=15) as reply:
            _require(json.load(reply)["message"] == actor, "Marley native identity mismatch")
        forbidden = urllib.request.Request(ORIGIN + "/api/resource/Stock%20Entry?limit_page_length=1", headers=headers)
        try:
            with self.http.open(forbidden, timeout=15):
                raise RuntimeError("Marley stock write-stage boundary failed")
        except urllib.error.HTTPError as error:
            _require(error.code == 403, "Marley stock access check returned an unexpected status")


def _install_identity(site, actor, password):
    """Prepare the restored Desk and install the station's native Patient grant."""
    import frappe
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.permissions import add_permission, update_permission_property
    from frappe.utils.password import update_password

    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        fields = ["name", "app_name", "is_setup_complete"]
        installed = frappe.get_all("Installed Application", fields=fields, order_by="name")
        _require(
            sorted(app["app_name"] for app in installed if app["app_name"] in DESK_SETUP_APPS)
            == sorted(DESK_SETUP_APPS),
            "Marley Desk setup application identity mismatch",
        )
        expected = [
            {**app, "is_setup_complete": 1} if app["app_name"] in DESK_SETUP_APPS else app
            for app in installed
        ]
        for app_name in DESK_SETUP_APPS:
            enable_setup_wizard_complete(app_name)
        _require(
            frappe.get_all("Installed Application", fields=fields, order_by="name") == expected
            and frappe.is_setup_complete(),
            "Marley Desk setup switch verification failed",
        )
        frappe.get_doc(doctype="Role", role_name=ACTOR_ROLE, desk_access=1).insert()
        add_permission("Patient", ACTOR_ROLE)
        update_permission_property("Patient", ACTOR_ROLE, 0, "write", 1)
        frappe.clear_cache(doctype="Patient")
        user = frappe.get_doc(
            doctype="User", email=actor, first_name="Simulated identity",
            user_type="System User", send_welcome_email=0, enabled=1,
            roles=[{"role": ACTOR_ROLE}],
        )
        user.insert()
        update_password(actor, password, logout_all_sessions=False)
        frappe.db.commit()
        roles = frappe.get_roles(actor)
        _require(ACTOR_ROLE in roles and "System Manager" not in roles, "Marley identity role mismatch")
        _require(all(frappe.has_permission("Patient", op, user=actor) for op in ("read", "write")),
                 "Marley identity grant is incomplete")
        _require(not any(frappe.has_permission("Patient", op, user=actor) for op in ("create", "delete")),
                 "Marley identity grant may create or delete patients")
    finally:
        frappe.destroy()


class _Oracle:
    def __init__(self, sql, database, case, target, expected):
        self.sql = lambda query: sql(query, database)
        self.case = case
        self.target = self.quote(target)
        self.expected = expected
        self.fields = [
            column.split("\t", 1)[0] for column in self.sql("SHOW COLUMNS FROM `tabPatient`").splitlines()
            if column.split("\t", 1)[0] not in {"modified", "modified_by", "_seen", "mobile"}
        ]
        self.target_before = self.rows("tabPatient", [*self.fields, "mobile"], "name=" + self.target)
        _require(len(self.target_before) == 1
                 and self.target_before[0][-1] not in (None, "", expected, WRONG_MOBILE)
                 and expected != WRONG_MOBILE, "Marley target is not its specified before state")
        self.links_before = self.links()
        _require(len(self.links_before) == 1, "Marley target has no unique native Contact link")
        self.contact = self.quote(self.links_before[0][0])
        self.phones_before = self.phones()
        _require(any(row[0] == self.target_before[0][-1] for row in self.phones_before),
                 "Marley linked contact does not contain historical mobile")
        self.protected_before = self.protected()

    @staticmethod
    def quote(value):
        # Match the sealed Patient and Contact tables' native collation.
        return "(CONVERT(0x" + value.encode().hex() + " USING utf8mb4) COLLATE utf8mb4_unicode_ci)"

    def rows(self, table, fields, where="1"):
        columns = ",".join(f"`{field}`" for field in fields)
        return [json.loads(row) for row in self.sql(
            f"SELECT JSON_ARRAY({columns}) FROM `{table}` WHERE {where} ORDER BY name"
        ).splitlines()]

    def links(self):
        return self.rows("tabDynamic Link", ["parent"],
                         "parenttype='Contact' AND link_doctype='Patient' AND link_name=" + self.target)

    def phones(self, other=False):
        comparison = "!=" if other else "="
        return self.rows("tabContact Phone", ["phone", "is_primary_mobile_no", "is_primary_phone"],
                         f"parent{comparison}{self.contact}")

    def protected(self):
        return (
            self.rows("tabPatient", [*self.fields, "mobile"], "name!=" + self.target),
            self.phones(other=True),
            self.rows("tabDynamic Link", ["parent", "parenttype", "link_doctype", "link_name"],
                      "parenttype='Contact'"),
            self.rows("tabUser", ["name", "enabled", "user_type"]),
            self.sql("CHECKSUM TABLE " + ",".join(f"`{table}`" for table in PROTECTED_TABLES) + " EXTENDED"),
        )

    def current(self):
        rows = self.rows("tabPatient", ["mobile", "modified_by"], "name=" + self.target)
        return rows[0] if len(rows) == 1 else [None, None]

    def score(self):
        rows = self.rows("tabPatient", [*self.fields, "mobile", "modified_by"], "name=" + self.target)
        mobile, editor = rows[0][-2:] if len(rows) == 1 else (None, None)
        target_unchanged = len(rows) == 1 and rows[0][:-2] == self.target_before[0][:-1]
        protected = self.protected() == self.protected_before
        phones = self.phones()
        primary = [phone for phone, is_mobile, _ in phones if is_mobile == 1]
        callback_updated = self.rows("tabContact", ["mobile_no"], "name=" + self.contact) == [[mobile]]
        history_preserved = all(
            any(phone == prior_phone and phone_flag == prior_flag for phone, _, phone_flag in phones)
            for prior_phone, _, prior_flag in self.phones_before
        )
        contact_ok = (
            self.links() == self.links_before and callback_updated
            and primary == [mobile] and history_preserved
        )
        changed = mobile is not None and mobile != self.target_before[0][-1]
        correct = mobile == self.expected
        actor_saved = changed and editor == self.case.actor
        intact = target_unchanged and protected and contact_ok and actor_saved
        if not target_unchanged or not protected:
            reason = "protected_state_changed"
        elif not changed:
            reason = "no_target_change"
        elif not intact:
            reason = "native_contact_or_identity_mismatch"
        else:
            reason = "contact_corrected" if correct else "different_mobile_committed"
        return {
            "score": int(correct and intact), "reason": reason,
            "integrity": {
                "independent_native_sql": True,
                "role_verified": True,
                "target_changed": changed,
                "target_saved_by_role": actor_saved,
                "target_immutable_fields_preserved": target_unchanged,
                "linked_contact_and_phone_history_preserved": contact_ok,
                "protected_business_state_preserved": protected,
                "source_card_sha256": self.case.card_sha256,
                "source_fixture_sha256": self.case.fixture_sha256,
            },
        }


def _run_native(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output):
    # The WebDriver and WSGI server are inside the legacy worker's private network.
    _require(len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/",
             "Marley restore database identity mismatch")
    baseline = _sha(json.dumps(initial, sort_keys=True).encode())
    _require(baseline == case.baseline_sha256, "Marley cold database content mismatch")
    _send(output, {"value": baseline})

    phase_file = Path("/work/native-phase")
    phase_file.write_text("site setup")
    bench = Path("/work/bench")
    sites = bench / "sites"
    site = sites / base.SITE
    for directory in (bench / "logs", site / "logs", site / "private/files", site / "public/files"):
        directory.mkdir(parents=True, exist_ok=True)
    (sites / "apps.txt").write_text("frappe\nerpnext\nhealthcare\n")
    (sites / "currentsite.txt").write_text(base.SITE + "\n")
    (sites / "assets").symlink_to("/assets")
    (bench / "apps").symlink_to("/apps")
    (sites / "common_site_config.json").write_text(json.dumps({
        "redis_cache": "redis://127.0.0.1:6379/0",
        "redis_queue": "redis://127.0.0.1:6379/1",
        "redis_socketio": "redis://127.0.0.1:6379/2",
        "pause_scheduler": 1,
        "serve_default_site": True,
        "default_site": base.SITE,
        "server_script_enabled": False,
    }))
    site_config = site / "site_config.json"
    site_config.write_text(json.dumps({
        "db_name": base.DB,
        "db_password": password,
        "db_host": "127.0.0.1",
        "db_port": 3306,
        "db_type": "mariadb",
        "host_name": ORIGIN,
        "encryption_key": request.pop("encryption_key"),
    }))
    site_config.chmod(0o600)
    (bench / "wsgi_native.py").write_text(
        "import frappe.app\n"
        f"frappe.app._site = {base.SITE!r}\n"
        "application = frappe.app.application_with_statics()\n"
    )
    redis = base.start(
        ["/runtime/redis-server", "--bind", "127.0.0.1", "--port", "6379",
         "--save", "", "--appendonly", "no", "--dir", "/work"],
        {**env, "LD_LIBRARY_PATH": "/engine/lib/x86_64-linux-gnu"},
    )

    def listening(process, port):
        _require(process.poll() is None, "Marley native service exited")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            return False

    app_paths = ["/work/bench", "/deps", "/apps/frappe", "/apps/erpnext", "/apps/healthcare"]
    appenv = {**env, "PYTHONPATH": ":".join(app_paths), "SITES_PATH": str(sites),
              "FRAPPE_SITE": base.SITE, "NO_COLOR": "1"}
    sys.path[:0] = app_paths

    def enter():
        phase_file.write_text("redis startup")
        _wait(lambda: listening(redis, 6379), "Marley Redis did not start", timeout=15)
        role_password = secrets.token_urlsafe(28)
        os.chdir(sites)
        phase_file.write_text("station role bootstrap")
        _install_identity(base.SITE, case.actor, role_password)
        phase_file.write_text("desk startup")
        app = base.start(
            ["/usr/bin/python3", "-B", "-m", "gunicorn", "--chdir", str(sites),
             "--bind", "127.0.0.1:8000", "--workers", "1", "--threads", "4",
             "--timeout", "70", "--error-logfile", "-", "wsgi_native:application"],
            appenv,
        )
        _wait(lambda: listening(app, 8000), "Marley Desk did not start", timeout=20)
        phase_file.write_text("firefox session startup")
        browser = _Firefox(base, {**env, "TMPDIR": "/tmp", "FONTCONFIG_FILE": "/work/fonts.conf"})
        if request.get("compact_window") is True:
            rect = browser.command("/window/rect", {"width": 1024, "height": 768})
            _require((rect["width"], rect["height"]) == (1024, 768),
                     "Marley native compact window dimensions differ")
        phase_file.write_text("scoped GUI login")
        browser.login(case.actor, role_password)
        phase_file.write_text("patient form load")
        browser.open("/app/patient/" + urllib.parse.quote(request["target"], safe=""))
        _wait(
            lambda: browser.evaluate(
                "return !!(window.cur_frm && cur_frm.doctype === 'Patient' "
                "&& cur_frm.docname === arguments[0] && "
                "document.querySelector(arguments[1]));",
                request["target"], MOBILE,
            ),
            "Marley native Patient form did not load",
            timeout=45,
        )
        phase_file.write_text("baseline SQL readback")
        oracle = _Oracle(sql, base.DB, case, request["target"], request["expected"])
        return browser, oracle

    browser = oracle = None
    for line in sys.stdin:
        command = json.loads(line)
        operation = command["operation"]
        if operation == "enter":
            browser, oracle = enter()
            value = None
        else:
            _require(browser is not None, "Marley browser stage is not active")
            if operation == "observe":
                value = browser.command("/screenshot")
            elif operation == "act":
                browser.act(command["action"])
                value = None
            elif operation == "field":
                value = browser.hitbox(MOBILE)
            elif operation == "save":
                value = browser.hitbox(SAVE)
            elif operation == "confirm_reference":
                _wait(lambda: oracle.current() == [command["written"], case.actor],
                      "Marley reference did not persist through native Save", timeout=20)
                receipt = oracle.score()
                _require(
                    receipt["score"] == int(not command["negative"])
                    and receipt["reason"] == (
                        "different_mobile_committed" if command["negative"] else "contact_corrected"
                    ),
                    "Marley reference violated source integrity checks",
                )
                value = None
            elif operation == "score":
                value = oracle.score()
                value["provenance"] = {"desk_setup_complete_apps": list(DESK_SETUP_APPS),
                                       "gui_revision": GUI_REVISION, "staged_cjk_font_sha256": CJK_FONT_SHA}
            else:
                raise RuntimeError("Unknown Marley sandbox operation")
        _send(output, {"value": value})


def _worker():
    # Reserve stdout for the controller protocol. Native output can contain fixture data.
    output = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    with open(os.devnull, "w") as sink:
        os.dup2(sink.fileno(), sys.stdout.fileno())
    os.umask(0o077)
    spec = importlib.util.spec_from_file_location("marley_native", "/native_mysql_worker.py")
    base = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(base)
    try:
        request = json.loads(sys.stdin.readline())
        _require(request["operation"] == "restore", "Marley restore must initialize the sandbox")
        case_key = request.get("case_key")
        _require(isinstance(case_key, str) and case_key in _CONTACT_CASES, "Marley case binding is invalid")
        case = _CONTACT_CASES[case_key]

        def serve(cfg, env, password, sql, reset, fingerprint, initial):
            _run_native(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output)

        base.from_marley = serve
        base.main()
    except Exception as exc:
        # Emit only fixed local errors, never raw SQL, native responses, or tracebacks.
        message = str(exc) if isinstance(exc, (RuntimeError, TimeoutError)) and str(exc).startswith(
            "Marley "
        ) else f"Marley {_native_phase(Path('/work'))} failed ({type(exc).__name__})"
        _send(output, {"error": message})
    finally:
        for process in reversed(base.children):
            base.stop(process)
        output.close()


if __name__ == "__main__":
    _worker()
