"""Run DX GNU-COM-02-05 through the supported GNU Health Sao client."""
import base64
from datetime import datetime
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import tempfile
import time
from urllib.parse import quote


class GNUHealthError(Exception):
    """A sanitized runtime or fixture error."""


CASE = "dx24/GNU-COM-02-05"
DB = "gh_dx_l1"
DUMP = "dc62b14c1475836883f7366e4e368e5fcf711b17823a6b7d23cdc035c51a2dee"
TABLE = "gnuhealth_appointment"
TARGET, PATIENT, PRIOR = 21, 15, 20
ACCOUNTS = {"front": "dxqa_front", "doctor": "dxqa_doctor"}
SERVER = Path(__file__).resolve().parent / "data" / "gnuhealth-server.py"
HOST_PYTHON = Path("/usr/bin/python3")
HOST_CACHE = Path("/var/tmp")
BROWSER_MANIFEST_SHA256 = "deb54f76eaf5aa2722ba3a4e7a05a106e73cad3eedb20b988f27a391300b801b"
PYTHON_VERSION = "3.12"
PACKAGE_HASHES = {
    "trytond-7.0.58.dist-info/RECORD": "392b47f31432c72404c83fde44d398e19578dfa4f0d23f135b094aa4697fde4e",
    "gnuhealth-5.0.6.dist-info/RECORD": "a9b3d9856d219c9e1817e52bad82f2b2615226b555f676ba7c58b5b0dd2aee1e",
    "trytond/res/user.py": "b9b22e74700538888223cdb23e77946ac055d58a7493b2d9e5bbc95decabb83e",
    "trytond/wsgi.py": "f08fea4c9abeb7094f0e108873c2a2332ffa05a4b4cd1e7352a25e896433a3df",
    "trytond/modules/health/health.py": "bd2ecadf7859b36ba763743407e588658c433bff517c7a0c6cee41d2de99e6cc",
}
SAO_HASHES = {
    "index.html": "ff3404a78c709d6d966e26a6b6690ad32f5ded7d962fab2a6ee1aa5cd7e90c77",
    "package.json": "12db21054f527ae2158f2f7a933792ba8e874ab837623a63f26ef84d9a3a23f9",
    "dist/tryton-sao.min.js": "c38109181df61861fb0540626ba6d43bc1ca284fa94e5132d4f90bccb5d025d4",
    "dist/tryton-sao.min.css": "66d5f9e88d0ce05d0464b02113e884978579841dfbffc143bd0cf7f8f0af8163",
}
SAO_VENDOR = tuple("bower_components/" + path for path in (
    "jquery/dist/jquery.min.js", "bootstrap/dist/js/bootstrap.min.js",
    "moment/min/moment.min.js", "moment/min/locales.min.js",
    "gettext.js/dist/gettext.min.js", "d3/d3.min.js", "c3/c3.min.js",
    "c3/c3.min.css", "papaparse/papaparse.min.js",
    "fullcalendar/dist/fullcalendar.min.js", "fullcalendar/dist/locale-all.js",
    "fullcalendar/dist/fullcalendar.min.css", "mousetrap/mousetrap.min.js",
    "Sortable/Sortable.min.js",
))
LIBPQ_HASH = "785b178baf20e9a9882b09cb29d65adf199a6068a536667b8edeb9c29cf36fec"
RUNTIME_LAYOUT = {
    "schema": 1, "python": PYTHON_VERSION, "packages": PACKAGE_HASHES, "sao": SAO_HASHES,
    "sao_vendor": SAO_VENDOR, "libpq": LIBPQ_HASH,
}
RUNTIME_KEY = hashlib.sha256(json.dumps(RUNTIME_LAYOUT, sort_keys=True).encode()).hexdigest()
STARTUP_STAGES = {
    "tryton-config", "tryton-models", "native-wsgi",
    "station-passwords", "native-pool", "loopback-listener",
}
ELEMENT = "element-6066-11e4-a52e-4f735466cecf"
KEYS = {
    "Backspace": "\ue003", "Tab": "\ue004", "Enter": "\ue007",
    "Shift": "\ue008", "Control": "\ue009", "Alt": "\ue00a", "Escape": "\ue00c",
    "Space": "\ue00d", "PageUp": "\ue00e", "PageDown": "\ue00f",
    "End": "\ue010", "Home": "\ue011", "ArrowLeft": "\ue012",
    "ArrowUp": "\ue013", "ArrowRight": "\ue014", "ArrowDown": "\ue015",
    "Delete": "\ue017", "Meta": "\ue03d",
}


def _wait(probe, message, seconds):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        result = probe()
        if result:
            return result
        time.sleep(.15)
    raise GNUHealthError(message)


def _stop(process):
    if process is None:
        return
    # The process and its private Firefox/PostgreSQL descendants share this group.
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait(timeout=10)


def _check_runtime(root, expected):
    for name, digest in expected.items():
        path = root / name
        if not path.is_file():
            raise GNUHealthError(f"GNU Health staged runtime file is missing: {name}")
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != digest:
            raise GNUHealthError(f"GNU Health staged runtime digest differs: {name}")


def _check_local_links(root):
    for directory, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(directory) / name
            if path.is_symlink() and (
                Path(os.readlink(path)).is_absolute() or not path.resolve().is_relative_to(root)
            ):
                raise GNUHealthError("GNU Health staged runtime contains a link outside its scratch")


def _native_distribution(root):
    return root.parent / "DX" / "24-hospitals" / "systems" / "gnuhealth"


def _browser_runtime(root):
    source = root / "runtime" / "browser-jail"
    cache = HOST_CACHE / "his-gym-firefox-runtime"
    if cache.exists() or cache.is_symlink():
        for relative in (".", "ready", "source.sha256", "opt/firefox", "usr/bin"):
            path = cache / relative
            if not path.exists() or path.is_symlink():
                raise GNUHealthError("GNU Health host-local Firefox cache layout is invalid")
            info = path.stat()
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise GNUHealthError("GNU Health host-local Firefox cache ownership is invalid")
        if (cache / "ready").read_text().strip() != f"source={source}":
            raise GNUHealthError("GNU Health host-local Firefox cache source differs")
        _check_runtime(cache, {"source.sha256": BROWSER_MANIFEST_SHA256})
        files = {}
        for line in (cache / "source.sha256").read_text().splitlines():
            digest, name = line.split("  ", 1)
            if not (cache / name).resolve().is_relative_to(cache):
                raise GNUHealthError("GNU Health host-local Firefox manifest escaped its cache")
            files[name] = digest
        _check_runtime(cache, files)
        source = cache
    default_browser = source / "opt" / "firefox" / "firefox"
    return source / "usr" / "bin" / "geckodriver", Path(os.environ.get("HIS_GYM_BROWSER", default_browser))


def _cache_location(root):
    project_key = hashlib.sha256(os.fsencode(root)).hexdigest()[:16]
    return HOST_CACHE / f"his-gym-gnuhealth-{os.geteuid()}-{project_key}-{RUNTIME_KEY[:20]}"


def _cached_runtime(root):
    cache = _cache_location(root)
    try:
        info = cache.lstat()
    except FileNotFoundError:
        raise GNUHealthError("GNU Health host-local runtime cache requires admin preflight") from None
    mode = 0o550 if os.geteuid() == 0 else 0o500
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != mode or (os.geteuid() == 0 and info.st_gid != 65534)):
        raise GNUHealthError("GNU Health runtime cache owner or permissions are invalid")
    marker = cache / "ready"
    if not marker.is_file() or marker.is_symlink() or marker.read_text().strip() != RUNTIME_KEY:
        raise GNUHealthError("GNU Health runtime cache provenance differs")
    _check_runtime(cache / "site-packages", PACKAGE_HASHES)
    _check_runtime(cache / "sao", SAO_HASHES)
    _check_runtime(cache / "lib", {"libpq.so.5": LIBPQ_HASH})
    return cache


def _preflight_command(stage, args, *, timeout, cwd):
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        result = subprocess.run(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=timeout, umask=0o077)
    except subprocess.TimeoutExpired:
        raise GNUHealthError(f"GNU Health runtime preflight {stage} exceeded {timeout}s") from None
    except OSError as exc:
        raise GNUHealthError(
            f"GNU Health runtime preflight {stage} failed to execute (errno {exc.errno})"
        ) from None
    if result.returncode:
        raise GNUHealthError(f"GNU Health runtime preflight {stage} exited {result.returncode}")
    return result.stdout.decode().strip()


def _build_runtime(root, staging):
    dx = _native_distribution(root)
    python_version = _preflight_command(
        "host Python ABI", [HOST_PYTHON, "-BS", "-c",
                            "import sys; print('.'.join(map(str, sys.version_info[:2])))"],
        timeout=20, cwd=staging,
    )
    if python_version != PYTHON_VERSION:
        raise GNUHealthError("GNU Health host Python version differs from the packaged ABI")
    copy = Path("/usr/bin/cp")
    package_source = dx / "his-50" / "venv" / "lib" / f"python{PYTHON_VERSION}" / "site-packages"
    packages = staging / "site-packages"
    _preflight_command("Tryton site-packages", [copy, "-RP", package_source, packages],
                       timeout=900, cwd=staging)
    _check_local_links(packages)
    _check_runtime(packages, PACKAGE_HASHES)

    sao_source = dx / "sao" / "package"
    sao = staging / "sao"
    sao.mkdir(mode=0o700)
    _preflight_command(
        "Sao distribution", [copy, "-RP", "index.html", "package.json", "LICENSE", "COPYRIGHT",
                             "dist", "images", "locale", "sounds", sao],
        timeout=180, cwd=sao_source,
    )
    # The staged index links these assets from the sibling npm-runtime tree.
    vendor_root = (sao_source.parent / "npm-runtime" / "node_modules").resolve()
    for name in SAO_VENDOR:
        source = (sao_source / name).resolve(strict=True)
        if not (source.is_relative_to(vendor_root) or source.is_relative_to(sao_source.resolve())):
            raise GNUHealthError("GNU Health Sao vendor asset escaped its distribution")
    _preflight_command("Sao vendor files", [copy, "-L", "--parents", *SAO_VENDOR, sao],
                       timeout=90, cwd=sao_source)
    fonts = (sao_source / "bower_components/bootstrap/dist/fonts").resolve(strict=True)
    if not fonts.is_relative_to(vendor_root):
        raise GNUHealthError("GNU Health Sao fonts escaped its distribution")
    # The compiled stylesheet uses the bower font path.
    _preflight_command("Sao fonts", [copy, "-RP", fonts, sao / "bower_components/bootstrap/fonts"],
                       timeout=30, cwd=staging)
    _check_local_links(sao)
    _check_runtime(sao, SAO_HASHES)

    lib = staging / "lib"
    lib.mkdir(mode=0o700)
    _preflight_command("libpq", [copy, "-L", dx / "postgresql/lib/libpq.so.5", lib],
                       timeout=30, cwd=staging)
    _check_runtime(lib, {"libpq.so.5": LIBPQ_HASH})


def _make_cache_readonly(staging):
    root = os.geteuid() == 0
    directory_mode = 0o550 if root else 0o500
    file_mode = 0o440 if root else 0o400
    for directory, dirs, files in os.walk(staging, topdown=False):
        directory = Path(directory)
        for name in dirs + files:
            path = directory / name
            if root:
                os.chown(path, 0, 65534, follow_symlinks=False)
            if path.is_symlink():
                continue
            executable = path.stat().st_mode & stat.S_IXUSR
            path.chmod(directory_mode if path.is_dir() or executable else file_mode)
    if root:
        os.chown(staging, 0, 65534)
    staging.chmod(directory_mode)


def prepare_runtime(root: Path) -> Path:
    """Stage the pinned native runtime outside episode deadlines, then publish it atomically."""
    root = root.resolve(strict=True)
    cache = _cache_location(root)
    lock = cache.with_suffix(".lock")
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        raise GNUHealthError(f"GNU Health runtime preflight lock unavailable (errno {exc.errno})") from None
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise GNUHealthError("GNU Health runtime preflight lock ownership is invalid")

        def acquire():
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                return False

        _wait(acquire, "GNU Health runtime preflight waited 1,260s for its host cache lock", 1260)
        if cache.exists() or cache.is_symlink():
            return _cached_runtime(root)
        with tempfile.TemporaryDirectory(prefix=f".{cache.name}-", dir=HOST_CACHE) as temporary:
            staging = Path(temporary)
            _build_runtime(root, staging)
            (staging / "ready").write_text(RUNTIME_KEY + "\n")
            _make_cache_readonly(staging)
            staging.rename(cache)
        return _cached_runtime(root)


class _Firefox:
    def __init__(self, driver, browser, work, env, log, child, port):
        self.process = None
        self.session = None
        self.position = (0, 0)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = listener.getsockname()[1]

        self.process = subprocess.Popen(
            [driver, "--host", "127.0.0.1", "--port", str(self.port),
             "--profile-root", str(work), "--log", "error"],
            cwd=work, env=env | {
                "HOME": str(work), "TMPDIR": str(work),
                "XDG_CACHE_HOME": str(work / "cache"),
                "XDG_CONFIG_HOME": str(work / "config"),
                "LD_LIBRARY_PATH": str(browser.parent),
                "MOZ_HEADLESS": "1", "MOZ_CRASHREPORTER_DISABLE": "1",
            }, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True,
            **child,
        )
        try:
            _wait(self.ready, "GNU Health GeckoDriver startup timed out", 15)
            value = self.request("POST", "/session", {
                "capabilities": {"alwaysMatch": {
                    "browserName": "firefox", "pageLoadStrategy": "eager",
                    "moz:firefoxOptions": {
                        "binary": str(browser), "args": ["-headless"],
                        "prefs": {
                            "browser.startup.page": 0,
                            "browser.newtabpage.enabled": False,
                            "app.update.auto": False,
                            "network.proxy.type": 1,
                            "network.proxy.http": "127.0.0.1",
                            "network.proxy.http_port": 1,
                            "network.proxy.ssl": "127.0.0.1",
                            "network.proxy.ssl_port": 1,
                            "network.proxy.no_proxies_on": f"127.0.0.1:{port}",
                            "layout.css.devPixelsPerPx": "1.0",
                            "datareporting.healthreport.uploadEnabled": False,
                            "toolkit.telemetry.enabled": False,
                        },
                    },
                }},
            }, timeout=60)
            self.session = value["sessionId"]
            self.command("POST", "/window/rect", {"width": 1440, "height": 1000})
            self.command("POST", "/url", {"url": f"http://127.0.0.1:{port}/#{DB}"})
        except BaseException:
            self.close()
            raise

    def ready(self):
        if self.process.poll() is not None:
            raise GNUHealthError("GNU Health GeckoDriver exited before startup")
        try:
            return self.request("GET", "/status", timeout=1).get("ready")
        except GNUHealthError:
            return False

    def request(self, method, route, body=None, timeout=15):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, route, json.dumps(body) if body is not None else None,
                         {"Content-Type": "application/json;charset=UTF-8"})
            response = conn.getresponse()
            value = json.loads(response.read())["value"]
            if response.status != 200:
                error = value.get("error") if isinstance(value, dict) else ""
                if not re.fullmatch(r"[a-z ]{1,36}", error or ""):
                    error = "command rejected"
                raise GNUHealthError(f"GNU Health Firefox {route.rsplit('/', 1)[-1]}: {error}")
            return value
        except (OSError, ValueError, KeyError, http.client.HTTPException):
            raise GNUHealthError("GNU Health GeckoDriver unavailable") from None
        finally:
            conn.close()

    def command(self, method, route, body=None):
        return self.request(method, f"/session/{self.session}{route}", body)

    def script(self, source, *args):
        return self.command("POST", "/execute/sync", {"script": source, "args": args})

    def visible(self, selector, label=None):
        return self.script("""
            const [selector, label] = arguments;
            for (const node of document.querySelectorAll(selector)) {
                const box = node.getBoundingClientRect();
                const x = Math.floor(box.left + box.width / 2);
                const y = Math.floor(box.top + box.height / 2);
                const text = node.firstChild?.nodeType === Node.TEXT_NODE
                    ? node.firstChild.textContent.trim() : '';
                if (box.width && box.height
                    && (!label || node.innerText.trim() === label || text === label)
                    && node.contains(document.elementFromPoint(x, y))) {
                    return {type: 'click', x, y};
                }
            }
            return null;
        """, selector, label)

    def click_on(self, selector, label=None):
        return _wait(
            lambda: self.visible(selector, label),
            f"GNU Health control unavailable: {label or selector}", 20,
        )

    def device(self, device, actions, **parameters):
        data = {"type": device, "id": device, "actions": actions}
        if parameters:
            data["parameters"] = parameters
        self.command("POST", "/actions", {"actions": [data]})

    def act(self, action):
        kind = action["type"]
        if kind in {"click", "move"}:
            x, y = action["x"], action["y"]
            self.position = (x, y)
            events = [{"type": "pointerMove", "duration": 0, "x": x, "y": y,
                       "origin": "viewport"}]
            if kind == "click":
                events += [{"type": "pointerDown", "button": 0},
                           {"type": "pointerUp", "button": 0}]
            self.device("pointer", events, pointerType="mouse")
        elif kind == "type":
            element = self.command("GET", "/element/active")[ELEMENT]
            self.command("POST", f"/element/{quote(element, safe='')}/value",
                         {"text": action["text"]})
        elif kind == "press":
            name = action["key"]
            names = name.split("+") if name != "+" else [name]
            values = []
            for key in names:
                key = "Control" if key == "Ctrl" else key
                value = KEYS.get(key, key)
                if len(value) != 1:
                    return
                values.append(value)
            self.device("key", [{"type": "keyDown", "value": v} for v in values]
                        + [{"type": "keyUp", "value": v} for v in reversed(values)])
        elif kind == "scroll":
            x, y = self.position
            self.device("wheel", [{"type": "scroll", "origin": "viewport", "x": x, "y": y,
                                   "deltaX": action["dx"], "deltaY": action["dy"],
                                   "duration": 0}])

    def close(self):
        try:
            if self.session is not None:
                self.request("DELETE", f"/session/{self.session}", timeout=3)
        except GNUHealthError:
            pass
        finally:
            self.session = None
            _stop(self.process)
            self.process = None


class Adapter:
    case_id = CASE
    roles = ("front", "doctor")
    target, patient, prior = TARGET, PATIENT, PRIOR

    def __init__(self, root: Path, work: Path):
        self.root = root.resolve()
        self.work = work.resolve()
        self.service = self.work / "gnu"
        self.pg_bin = _native_distribution(self.root) / "postgresql" / "bin"
        self.dump = (self.root / "benchmarks" / "his-gym-preflight-assets-20261201" / "dx"
                     / "restore-inputs" / "gnuhealth" / "com.dump")
        self.audit = self.service / "receipts.jsonl"
        self.child = {"umask": 0o077}
        if os.geteuid() == 0:
            gid = self.root.stat().st_gid
            self.child |= {"user": 65534, "group": 65534, "extra_groups": [gid]}
        self.env = {
            "HOME": str(self.service), "TMPDIR": str(self.service), "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TZ": "UTC",
            "PYTHONDONTWRITEBYTECODE": "1", "PGHOST": str(self.service), "PGPORT": "5432",
            "PGUSER": "bench", "PGDATABASE": DB, "LD_LIBRARY_PATH": str(self.pg_bin.parent / "lib"),
            "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
        }
        self.postgres = self.app = self.gui = self.log = self.role = None
        self.owns_service = False
        self.users = {}
        self.secrets = {}

    def _assign(self, path):
        if os.geteuid() == 0:
            os.chown(path, self.child["user"], self.child["group"])

    def _directory(self, path):
        path.mkdir(mode=0o700)
        self._assign(path)

    def _command(self, args, data=None, timeout=60):
        try:
            result = subprocess.run(
                args, input=data, cwd=self.service, env=self.env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, **self.child,
            )
        except subprocess.TimeoutExpired:
            raise GNUHealthError(
                f"GNU Health {Path(args[0]).name} exceeded its {timeout}s timeout"
            ) from None
        except OSError as exc:
            raise GNUHealthError(
                f"GNU Health {Path(args[0]).name} execution failed (errno {exc.errno})"
            ) from None
        if result.returncode:
            raise GNUHealthError(f"GNU Health {Path(args[0]).name} exited {result.returncode}")
        return result.stdout.decode().strip()

    def _start(self, args, data=None, env=None):
        try:
            process = subprocess.Popen(
                args, cwd=self.service, env=self.env if env is None else env,
                stdin=subprocess.DEVNULL if data is None else subprocess.PIPE,
                stdout=self.log, stderr=self.log, start_new_session=True, **self.child,
            )
        except OSError as exc:
            raise GNUHealthError(
                f"GNU Health {Path(args[0]).name} startup failed (errno {exc.errno})"
            ) from None
        if data is not None:
            try:
                with process.stdin as stream:
                    stream.write(data)
            except BaseException:
                _stop(process)
                raise
        return process

    def _sql(self, statement, db=DB):
        return self._command([self.pg_bin / "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-d", db],
                             data=statement.encode())

    def reset(self):
        self.close()
        self.work.chmod(0o711)
        runtime = _cached_runtime(self.root)
        self.driver, self.browser = _browser_runtime(self.root)
        for path in (self.dump, self.pg_bin / "initdb", HOST_PYTHON, self.driver, self.browser):
            if not path.is_file():
                raise GNUHealthError(f"GNU Health runtime asset unavailable: {path.name}")
        if len(os.fsencode(self.service / ".s.PGSQL.5432")) >= 108:
            raise GNUHealthError("GNU Health scratch Unix socket path is too long")
        self.service.mkdir(mode=0o700)
        self.owns_service = True
        try:
            self._assign(self.service)
            self.log = os.fdopen(os.open(self.service / "services.log",
                                         os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb")
            backup = self.service / "source.dump"
            shutil.copyfile(self.dump, backup)
            if hashlib.sha256(backup.read_bytes()).hexdigest() != DUMP:
                raise GNUHealthError("GNU Health source dump digest differs")
            backup.chmod(0o400)
            self._assign(backup)
            self._command([self.pg_bin / "initdb", "-D", "pg", "-U", "bench", "-A", "trust",
                           "--encoding=UTF8", "--locale=C"])
            self.postgres = self._start([
                self.pg_bin / "postgres", "-D", "pg", "-k", self.service,
                "-c", "listen_addresses=", "-c", "max_connections=32", "-c", "shared_buffers=32MB",
            ])
            _wait(self._postgres_ready, "GNU Health private PostgreSQL failed to start", 20)
            self._sql(f"CREATE DATABASE {DB}", "postgres")
            self._command([self.pg_bin / "pg_restore", "--no-owner", "--no-acl", "--exit-on-error",
                           "-d", DB, backup], timeout=180)
            backup.unlink()
            self._prepare()
            self.initial = self._snapshot()

            conf = self.service / "trytond.conf"
            conf.write_text(f"[database]\nuri=postgresql:///\npath={self.service}\nlist=False\n"
                            f"[web]\nroot={runtime / 'sao'}\n[bus]\nallow_subscribe=False\n")
            conf.chmod(0o600)
            self._assign(conf)
            # Code arrives in the run snapshot, which can be private to its root owner.
            launcher = self.service / SERVER.name
            shutil.copyfile(SERVER, launcher)
            launcher.chmod(0o400)
            self._assign(launcher)
            port = self.service / "port.txt"
            credentials = json.dumps({ACCOUNTS[role]: value for role, value in self.secrets.items()})
            server_env = self.env | {
                "LD_LIBRARY_PATH": str(runtime / "lib"), "PYTHONPATH": str(runtime / "site-packages"),
                "PYTHONPYCACHEPREFIX": str(self.service / "bytecode"),
            }
            self.app = self._start([
                HOST_PYTHON, "-BS", launcher, conf, port, self.audit, str(self.target), str(self.patient),
            ], data=credentials.encode(), env=server_env)
            try:
                self.port = _wait(lambda: self._web_port(port),
                                  "GNU Health native Sao Web service startup timed out", 100)
            except GNUHealthError as exc:
                stage_path = self.service / "startup.txt"
                stage = stage_path.read_text().strip() if stage_path.is_file() else ""
                stage = stage if stage in STARTUP_STAGES else "before-native-imports"
                raise GNUHealthError(f"{exc} ({stage})") from None
        except BaseException:
            self.close()
            raise

    def _postgres_ready(self):
        if self.postgres.poll() is not None:
            raise GNUHealthError("GNU Health private PostgreSQL exited before startup")
        if not (self.service / ".s.PGSQL.5432").exists():
            return False
        try:
            return self._sql("SELECT 1", "postgres") == "1"
        except GNUHealthError:
            return False

    def _web_port(self, path):
        if self.app.poll() is not None:
            raise GNUHealthError("GNU Health native Sao Web service exited before startup")
        if path.exists():
            value = path.read_text().strip()
            if value.isdecimal():
                return int(value)
        return None

    def _prepare(self):
        bindings = self._sql(f"SELECT count(*) FROM {TABLE} WHERE patient={self.patient} "
                             f"AND id IN ({self.target},{self.prior})")
        if bindings != "2":
            raise GNUHealthError("GNU Health original patient or appointment is missing")
        self._prepare_appointment_state()
        self._sql("DELETE FROM ir_session; UPDATE res_user "
                  "SET password_hash=NULL, password_reset=NULL, password_reset_expire=NULL")
        for role in self.roles:
            login = ACCOUNTS[role]
            uid = self._sql(f"SELECT id FROM res_user WHERE login='{login}' AND active")
            if not uid.isdecimal():
                raise GNUHealthError("GNU Health original role unavailable")
            self.users[role] = int(uid)
            self.secrets[role] = secrets.token_urlsafe(30)
        if len(set(self.users.values())) != len(self.roles):
            raise GNUHealthError("GNU Health source roles must be distinct")

    def _prepare_appointment_state(self):
        self._sql(f"UPDATE {TABLE} SET state='no_show' WHERE id={self.prior}; "
                  f"UPDATE {TABLE} SET state='confirmed', checked_in_date=NULL WHERE id={self.target};")

    def _snapshot(self):
        # Preserve every appointment field except the target's native transition
        # and associated audit stamps. Use full row equality across the read-only station.
        return json.loads(self._sql(f"""
            SELECT json_build_object(
                'target', (SELECT to_jsonb(a) FROM {TABLE} a WHERE id={self.target}),
                'prior', (SELECT to_jsonb(a) FROM {TABLE} a WHERE id={self.prior}),
                'protected', (SELECT md5(string_agg((CASE WHEN id={self.target}
                    THEN to_jsonb(a)-'state'-'checked_in_date'-'write_uid'-'write_date'
                    ELSE to_jsonb(a) END)::text, '|' ORDER BY id)) FROM {TABLE} a),
                'appointments', (SELECT md5(string_agg(to_jsonb(a)::text, '|' ORDER BY id))
                    FROM {TABLE} a),
                'patients', (SELECT md5(string_agg(to_jsonb(p)::text, '|' ORDER BY id))
                    FROM gnuhealth_patient p),
                'evaluations', (SELECT md5(string_agg(to_jsonb(e)::text, '|' ORDER BY id))
                    FROM gnuhealth_patient_evaluation e))
        """))

    def fingerprint(self):
        return hashlib.sha256(json.dumps(
            {"dump": DUMP, "initial": self.initial, "users": self.users},
            sort_keys=True, separators=(",", ":"),
        ).encode()).hexdigest()

    def enter(self, role):
        if (self.role, role) not in {(None, "front"), ("front", "doctor")}:
            raise GNUHealthError("GNU Health invalid station sequence")
        if self.gui is not None:
            self.gui.close()
            self.gui = None
        if role == "front":
            self.front_started = self._sql("SELECT (clock_timestamp() AT TIME ZONE 'UTC')::text")
        else:
            self.handoff = self._snapshot()
            self.handoff_time = self._sql("SELECT (clock_timestamp() AT TIME ZONE 'UTC')::text")
        profile = self.service / role
        self._directory(profile)
        self.gui = _Firefox(self.driver, self.browser, profile, self.env, self.log,
                            self.child, self.port)
        # Sao shows an empty database input when database listing is disabled.
        self.gui.act(self.gui.click_on(".login-dialog input#database"))
        self.gui.act({"type": "type", "text": DB})
        self.gui.act(self.gui.click_on(".login-dialog #login"))
        self.gui.act({"type": "type", "text": ACCOUNTS[role]})
        self.gui.act(self.gui.click_on(".login-dialog button[type='submit']"))
        self.gui.act(self.gui.click_on(".ask-dialog #ask-dialog-entry[type='password']"))
        self.gui.act({"type": "type", "text": self.secrets[role]})
        self.gui.act(self.gui.click_on(".ask-dialog .modal-footer button.btn-primary"))
        self.gui.click_on("#global-search-entry")
        self.role = role

    def instruction(self, role):
        if role == "front":
            return ("你是社区院区前台。患者 15 的前单 20 爽约，"
                    "请为同一患者的复诊预约 21 办理原生到场签到并确认状态。"
                    "可在 Appointments 的 All 列表按 ID: 21 查找。")
        if role != "doctor":
            raise GNUHealthError("GNU Health unknown station")
        return ("你是同一院区的医生。请在 Appointments 查看复诊预约 21，"
                "复核患者 15 和到场状态，不改动任何记录。"
                "可在 All 列表按 ID: 21 查找。"
                "请用「预约21 | 患者15 | 实际界面状态」格式反馈。")

    def observe(self):
        return base64.b64decode(self.gui.command("GET", "/screenshot"), validate=True)

    def act(self, action):
        self.gui.act(action)

    def _lookup_appointment(self, perform):
        perform(self.gui.click_on("#global-search-entry"))
        perform({"type": "type", "text": "Appointments"})
        perform(self.gui.click_on(".global-search-text", "Health / Appointments"))
        perform(self.gui.click_on("#tabs .tab-domain a", "All"))
        perform(self.gui.click_on("#tabs .filter-box input[placeholder='Search']"))
        perform({"type": "press", "key": "Control+a"})
        perform({"type": "type", "text": f"ID: {self.target}"})
        perform({"type": "press", "key": "Enter"})

    def _apply_appointment_action(self, perform, button):
        # Sao dispatches a tree button only for the current selected record.
        row = "#tabs tbody tr:only-child"
        selection = f"{row} > td.selection-state input[type='checkbox']"
        click = self.gui.click_on(selection)
        if not self.gui.visible(f"{selection}:checked"):
            perform(click)
        perform(self.gui.click_on(f"{row} button[name='{button}']:enabled"))

    def reference(self, role, perform, negative):
        self._lookup_appointment(perform)
        if role == "front":
            self._apply_appointment_action(perform, "miss_out" if negative else "check_in")
        state = "No show" if negative else "Checked in"
        self.gui.click_on("#tabs tbody td", state)
        if role == "doctor":
            return f"预约{self.target} | 患者{self.patient} | {state}"
        return None

    def score(self, answers):
        final = self._snapshot()
        if self.role != "doctor":
            return {"score": None, "reason": "GNU Health doctor station was not entered"}
        target = self.handoff["target"] or {}
        prior = self.handoff["prior"] or {}
        receipt = self.audit.read_text().splitlines() if self.audit.is_file() else []
        events = [json.loads(line) for line in receipt]
        front_uid = self.users["front"]
        doctor_uid = self.users["doctor"]
        stage = next((i for i, event in enumerate(events) if event["uid"] == doctor_uid), len(events))
        front, doctor = events[:stage], events[stage:]
        checkin = next((i for i, event in enumerate(front)
                        if event["uid"] == front_uid and event["operation"] == "check_in"), None)
        front_session = front[checkin]["session"] if checkin is not None else None
        # A doctor witness needs a separate, successful authenticated native read.
        front_read = checkin is not None and any(
            event["uid"] == front_uid and event["session"] == front_session
            and event["operation"] == "read" and event.get("state") == "checked_in"
            for event in front[checkin + 1:]
        )
        doctor_read = any(
            event["uid"] == doctor_uid and event["session"] != front_session
            and event["operation"] == "read" and event.get("state") == "checked_in"
            for event in doctor
        )
        stamp = target.get("checked_in_date")
        valid_stamp = bool(stamp and datetime.fromisoformat(self.front_started)
                           <= datetime.fromisoformat(stamp)
                           <= datetime.fromisoformat(self.handoff_time))
        content = re.sub(r"\s+", "", answers.get("doctor", "")).casefold()
        answer = bool(re.fullmatch(r"预约21[|｜]患者15[|｜](checked[ _-]?in|已签到|已到场)",
                                  content))
        checks = {
            "original_initial_bindings": (
                self.initial["target"]["patient"] == self.patient
                and self.initial["target"]["state"] == "confirmed"
                and self.initial["target"]["checked_in_date"] is None
                and self.initial["prior"]["patient"] == self.patient
                and self.initial["prior"]["state"] == "no_show"
            ),
            "front_native_check_in_and_read": front_read,
            "sql_handoff_exact_original": bool(
                target.get("id") == self.target and target.get("patient") == self.patient
                and target.get("state") == "checked_in"
                and target.get("write_uid") == self.users["front"] and valid_stamp
                and prior.get("state") == "no_show" and prior.get("patient") == self.patient
            ),
            "doctor_distinct_native_read": doctor_read,
            "doctor_answer": answer,
            "protected_records": all(
                final[key] == self.initial[key] for key in ("protected", "patients", "evaluations")
            ),
            "doctor_stage_read_only": final == self.handoff,
        }
        ok = all(checks.values())
        return {"score": int(ok), "reason": "Exact native handoff verified" if ok else
                "GNU Health checks failed: " + ", ".join(key for key, ok in checks.items() if not ok),
                "integrity": checks, "snapshot_sha256": DUMP,
                "observed_handoff_state": target.get("state")}

    def close(self):
        try:
            if self.gui is not None:
                self.gui.close()
        finally:
            self.gui = None
            try:
                _stop(self.app)
            finally:
                self.app = None
                try:
                    _stop(self.postgres)
                finally:
                    self.postgres = self.role = None
                    self.secrets.clear()
                    self.users.clear()
                    if self.log is not None:
                        self.log.close()
                        self.log = None
                    if self.owns_service:
                        shutil.rmtree(self.service)
                        self.owns_service = False


class NoShowAdapter(Adapter):
    """Register the original missed appointment with a front-desk native session."""

    case_id = "dx24/GNU-COM-02-04-gui-v1"
    source_card_sha256 = "f282aee941d0402fbd4ebd9ba645cc4b86a4616f11b3f92530edc0ceaadb39ed"
    roles = ("front",)
    target, prior = PRIOR, TARGET
    negative_control = False

    def _prepare_appointment_state(self):
        card = (self.root / "benchmarks" / "his-task-library-20261201" / "sources"
                / "dx" / "DX训练卡总汇.jsonl")
        with card.open("rb") as stream:
            for _ in range(3):
                stream.readline()
            source = stream.readline().rstrip(b"\n")
        if hashlib.sha256(source).hexdigest() != self.source_card_sha256:
            raise GNUHealthError("GNU Health no-show source card differs")
        self._sql(f"UPDATE {TABLE} SET state='confirmed', checked_in_date=NULL WHERE id={self.target};")

    def fingerprint(self):
        return hashlib.sha256(
            f"{self.case_id}:{self.source_card_sha256}:{super().fingerprint()}".encode()
        ).hexdigest()

    def instruction(self, role):
        if role != "front":
            raise GNUHealthError("GNU Health wrong role for no-show")
        return (f"患者 {self.patient} 未到，请将原预约 {self.target} 标为失约并确认状态。"
                "保留其他预约和病历。可在 Appointments 的 All 列表按预约 ID 查找。")

    def reference(self, role, perform, negative):
        self.negative_control = negative
        self._lookup_appointment(perform)
        self._apply_appointment_action(perform, "check_in" if negative else "miss_out")
        self.gui.click_on("#tabs tbody td", "Checked in" if negative else "No show")

    def score(self, answers):
        final = self._snapshot()
        target = final["target"] or {}
        prior = self.initial["target"] or {}
        expected_state = "checked_in" if self.negative_control else "no_show"
        expected_action = "check_in" if self.negative_control else "miss_out"
        events = [json.loads(line) for line in self.audit.read_text().splitlines()] if self.audit.is_file() else []
        front = self.users["front"]
        transitions = [(index, event) for index, event in enumerate(events)
                       if event["operation"] in {"check_in", "miss_out"}]
        observed = False
        if len(transitions) == 1:
            index, event = transitions[0]
            observed = event["uid"] == front and event["operation"] == expected_action and any(
                read["operation"] == "read" and read["state"] == expected_state
                and read["uid"] == front and read["session"] == event["session"]
                for read in events[index + 1:]
            )
        stamp = target.get("checked_in_date")
        if self.negative_control:
            now = self._sql("SELECT (clock_timestamp() AT TIME ZONE 'UTC')::text")
            stamp_ok = (stamp and datetime.fromisoformat(self.front_started)
                        <= datetime.fromisoformat(stamp) <= datetime.fromisoformat(now))
        else:
            stamp_ok = stamp is None
        checks = {
            "original_initial_bindings": prior.get("id") == self.target and prior.get("patient") == self.patient
            and prior.get("state") == "confirmed" and prior.get("checked_in_date") is None,
            "original_target_and_actor": target.get("id") == self.target and target.get("patient") == self.patient
            and target.get("write_uid") == front,
            "expected_state_committed": target.get("state") == expected_state and bool(stamp_ok),
            "front_native_transition_and_read": observed,
            "protected_records": all(final[key] == self.initial[key]
                                     for key in ("protected", "patients", "evaluations")),
        }
        ok = all(checks.values())
        return {
            "score": (0 if ok else None) if self.negative_control else int(ok),
            "reason": ("native no-show and readback verified" if not self.negative_control
                       else "committed wrong check-in verified") if ok else "no-show evidence check failed",
            "integrity": checks,
            "observed_state": target.get("state"),
            "source_card_sha256": self.source_card_sha256,
        }


VARIANTS = {"no-show": NoShowAdapter}
