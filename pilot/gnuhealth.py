"""Run DX GNU-COM-02-05 through the supported GNU Health Sao client."""
import base64
from datetime import datetime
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
import subprocess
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
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise GNUHealthError(f"GNU Health staged runtime digest differs: {name}")


def _check_local_links(root):
    for directory, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(directory) / name
            if path.is_symlink() and not path.resolve().is_relative_to(root):
                raise GNUHealthError("GNU Health staged runtime contains a link outside its scratch")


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

    def __init__(self, root: Path, work: Path):
        self.root = root.resolve()
        self.work = work.resolve()
        self.service = self.work / "gnu"
        dx = self.root.parent / "DX" / "24-hospitals" / "systems" / "gnuhealth"
        self.pg_bin = dx / "postgresql" / "bin"
        self.python = Path("/usr/bin/python3")
        self.package_source = dx / "his-50" / "venv" / "lib" / f"python{PYTHON_VERSION}" / "site-packages"
        self.sao_source = dx / "sao" / "package"
        self.packages = self.service / "site-packages"
        self.sao = self.service / "sao"
        self.lib = self.service / "lib"
        jail = self.root / "runtime" / "browser-jail"
        self.driver = jail / "usr" / "bin" / "geckodriver"
        self.browser = Path(os.environ.get("HIS_GYM_BROWSER", jail / "opt" / "firefox" / "firefox"))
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

    def _command(self, args, data=None, timeout=60, cwd=None):
        try:
            result = subprocess.run(
                args, input=data, cwd=self.service if cwd is None else cwd, env=self.env,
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

    def _stage_runtime(self):
        python_version = self._command([
            self.python, "-BS", "-c",
            "import sys; print('.'.join(map(str, sys.version_info[:2])))",
        ])
        if python_version != PYTHON_VERSION:
            raise GNUHealthError("GNU Health host Python version differs from the packaged ABI")
        copy = Path("/usr/bin/cp")
        # Copy the distribution packages only, including its module entry-point metadata.
        self._command([copy, "-RP", self.package_source, self.packages], timeout=180)
        _check_local_links(self.packages)
        _check_runtime(self.packages, PACKAGE_HASHES)

        self._directory(self.sao)
        self._command([copy, "-RP", "index.html", "package.json", "LICENSE", "COPYRIGHT",
                       "dist", "images", "locale", "sounds", self.sao],
                      timeout=35, cwd=self.sao_source)
        # The staged index links these assets into the sibling npm-runtime tree.
        vendor_root = (self.sao_source.parent / "npm-runtime" / "node_modules").resolve()
        for name in SAO_VENDOR:
            source = (self.sao_source / name).resolve(strict=True)
            if not (source.is_relative_to(vendor_root) or source.is_relative_to(self.sao_source)):
                raise GNUHealthError("GNU Health Sao vendor asset escaped its distribution")
        self._command([copy, "-L", "--parents", *SAO_VENDOR, self.sao],
                      timeout=35, cwd=self.sao_source)
        fonts = (self.sao_source / "bower_components/bootstrap/dist/fonts").resolve(strict=True)
        if not fonts.is_relative_to(vendor_root):
            raise GNUHealthError("GNU Health Sao fonts escaped its distribution")
        # The compiled Sao stylesheet uses the Bootstrap bower font path.
        self._command([copy, "-RP", fonts, self.sao / "bower_components/bootstrap/fonts"],
                      timeout=25)
        _check_local_links(self.sao)
        _check_runtime(self.sao, SAO_HASHES)

        self._directory(self.lib)
        self._command([copy, "-L", self.pg_bin.parent / "lib" / "libpq.so.5", self.lib], timeout=15)
        _check_runtime(self.lib, {"libpq.so.5": LIBPQ_HASH})

    def reset(self):
        self.close()
        self.work.chmod(0o711)
        for path in (self.dump, self.pg_bin / "initdb", self.python, self.sao_source / "index.html",
                     self.driver, self.browser):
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
            self._stage_runtime()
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
                            f"[web]\nroot={self.sao}\n[bus]\nallow_subscribe=False\n")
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
                "LD_LIBRARY_PATH": str(self.lib), "PYTHONPATH": str(self.packages),
                "PYTHONPYCACHEPREFIX": str(self.service / "bytecode"),
            }
            self.app = self._start([
                self.python, "-BS", launcher, conf, port, self.audit, str(TARGET), str(PATIENT),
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
        bindings = self._sql(f"SELECT count(*) FROM {TABLE} WHERE patient={PATIENT} "
                             f"AND id IN ({TARGET},{PRIOR})")
        if bindings != "2":
            raise GNUHealthError("GNU Health original patient or appointment is missing")
        self._sql(f"UPDATE {TABLE} SET state='no_show' WHERE id={PRIOR}; "
                  f"UPDATE {TABLE} SET state='confirmed', checked_in_date=NULL WHERE id={TARGET};")
        self._sql("DELETE FROM ir_session; UPDATE res_user "
                  "SET password_hash=NULL, password_reset=NULL, password_reset_expire=NULL")
        for role, login in ACCOUNTS.items():
            uid = self._sql(f"SELECT id FROM res_user WHERE login='{login}' AND active")
            if not uid.isdecimal():
                raise GNUHealthError("GNU Health original role unavailable")
            self.users[role] = int(uid)
            self.secrets[role] = secrets.token_urlsafe(30)
        if len(set(self.users.values())) != len(ACCOUNTS):
            raise GNUHealthError("GNU Health source roles must be distinct")

    def _snapshot(self):
        # Preserve every appointment field except the target's native transition
        # and associated audit stamps. Use full row equality across the read-only station.
        return json.loads(self._sql(f"""
            SELECT json_build_object(
                'target', (SELECT to_jsonb(a) FROM {TABLE} a WHERE id={TARGET}),
                'prior', (SELECT to_jsonb(a) FROM {TABLE} a WHERE id={PRIOR}),
                'protected', (SELECT md5(string_agg((CASE WHEN id={TARGET}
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
        self.gui.act(self.gui.click_on("#login-dialog #login"))
        self.gui.act({"type": "type", "text": ACCOUNTS[role]})
        self.gui.act({"type": "press", "key": "Enter"})
        self.gui.act(self.gui.click_on("input[type='password']"))
        self.gui.act({"type": "type", "text": self.secrets[role]})
        self.gui.act({"type": "press", "key": "Enter"})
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

    def reference(self, role, perform, negative):
        perform(self.gui.click_on("#global-search-entry"))
        perform({"type": "type", "text": "Appointments"})
        perform(self.gui.click_on(".global-search-text", "Appointments"))
        perform(self.gui.click_on("#tabs .tab-domain a", "All"))
        perform(self.gui.click_on("#tabs .filter-box input[placeholder='Search']"))
        perform({"type": "press", "key": "Control+a"})
        perform({"type": "type", "text": f"ID: {TARGET}"})
        perform({"type": "press", "key": "Enter"})
        if role == "front":
            label = "Miss Out" if negative else "Check In"
            perform(self.gui.click_on("#tabs tbody button", label))
        state = "No show" if negative else "Checked in"
        self.gui.click_on("#tabs tbody td", state)
        if role == "doctor":
            return f"预约{TARGET} | 患者{PATIENT} | {state}"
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
                self.initial["target"]["patient"] == PATIENT
                and self.initial["target"]["state"] == "confirmed"
                and self.initial["target"]["checked_in_date"] is None
                and self.initial["prior"]["patient"] == PATIENT
                and self.initial["prior"]["state"] == "no_show"
            ),
            "front_native_check_in_and_read": front_read,
            "sql_handoff_exact_original": bool(
                target.get("id") == TARGET and target.get("patient") == PATIENT
                and target.get("state") == "checked_in"
                and target.get("write_uid") == self.users["front"] and valid_stamp
                and prior.get("state") == "no_show" and prior.get("patient") == PATIENT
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
