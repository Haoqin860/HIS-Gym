"""S017 v3. A private Desk session on one sealed Marley hospital per episode."""
from pathlib import Path
import re
import subprocess
import tempfile

from pilot import marley, marley_note
from pilot.runner import EpisodeError, checked_action, dimensions
from .common import VERSION, fingerprint, fixture, require, validate_pair

_PILOT = "c9441ef704477b4f67f4da7a207cd259acb86ae586df10eb0234c3c39ff85893"
_NOTE = "a5b471eefae5302fd3b174994e07b8e63d5f683ff2fb886131eab2f7f0fc79e8"


# The pinned runner retains only the exception class on teardown failure.
class MarleyShutdownAckError(EpisodeError):
    pass


class MarleyWorkerExitError(EpisodeError):
    pass


class MarleyScratchError(EpisodeError):
    pass


def _command(root, case, sandbox):
    """Preserve the pinned pilot's mount restrictions and cache validation."""
    sibling = root.parent / "yangwang"
    release = sibling / "five-his-six-profiles-expansion-20261125"
    cold = (release / "runtime/marley-w2/operator-private/fixtures" / case.hospital
            / "g01-existing-blank-uid-native-v2/native.sql.gz")
    preflight = root / "benchmarks/his-gym-preflight-20261201/h30"
    legacy = preflight / "native_mysql_worker.py"
    pilot = Path(marley.__file__).resolve()
    for source, expected in ((pilot, _PILOT), (Path(marley_note.__file__), _NOTE),
                             (legacy, marley.WORKER_SHA), (cold, case.fixture_sha256)):
        require(marley._file_sha(source) == expected, "marley_source_pin")
    template = sibling / "marley-hospitals/h01"
    runtime = preflight / "marley"
    app = marley._cached_runtime(runtime / "cache-location-private.json", marley.APP_CACHE_SHA, {
        "apps": sibling / "five-his-marley-task-rebind-20261120/executors/marley-task-v1/bench/apps",
        "deps": template / "bench/env/lib/python3.12/site-packages",
    })
    engine = marley._cached_runtime(runtime / "engine-location-private.json", marley.ENGINE_CACHE_SHA, {
        "engine": root / "runtime/cpu-jail/usr", "redis": template / "runtime/redis-server",
    })
    assets = template / "bench/sites/assets"
    browser = marley._browser_runtime(root)
    marley_note._stage_cjk_font(root, sandbox)
    mounts = {
        **{Path(path): path for path in ("/usr", "/etc", "/lib", "/lib64", "/proc")},
        engine["engine"]: "/engine", engine["redis"]: "/runtime/redis-server",
        cold: "/cold/input.gz", legacy: "/native_mysql_worker.py", pilot: "/pilot_marley.py",
        Path(__file__).with_name("marley_worker.py").resolve(): "/reader.py",
        app["apps"]: "/apps", assets: "/assets", app["deps"]: "/deps",
        browser / "opt/firefox": "/opt/firefox", browser / "usr/bin/geckodriver": "/driver/geckodriver",
        sandbox / "fonts": "/usr/local/share/fonts",
    }
    for name in ("frappe", "erpnext", "healthcare"):
        public = (assets / name).resolve(strict=True)
        require(public.is_relative_to(template.resolve()), "marley_asset_scope")
        mounts[public] = str(public)

    (sandbox / "private.json").write_text('{"family":"marley"}', encoding="utf-8")
    cmd = [sibling / "his-remote-desktop-20261116/runtime/usr/bin/bwrap",
           "--unshare-user", "--unshare-net", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
           "--new-session", "--die-with-parent", "--uid", "65534", "--gid", "65534",
           "--cap-drop", "ALL", "--clearenv", "--setenv", "LANG", "C.UTF-8",
           "--setenv", "PYTHONDONTWRITEBYTECODE", "1"]
    for source, dest in mounts.items():
        cmd.extend(("--ro-bind", source, dest))
    cmd.extend(("--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin",
                "--dev", "/dev", "--tmpfs", "/dev/shm", "--tmpfs", "/tmp",
                "--bind", sandbox, "/work", "--chdir", "/work", "--",
                "/usr/bin/python3", "-Bu", "/reader.py"))
    return cmd


class Reader:
    _call = marley.Adapter._call
    fingerprint = marley.Adapter.fingerprint

    def __init__(self, root: Path, work: Path, profile: int, pattern: int):
        self.inputs = fixture(profile, pattern)
        self.profile, self.pattern = profile, pattern
        self.case_key = f"p{profile:02}-contact"
        self.case = marley._CONTACT_CASES[self.case_key]
        self.root, self.work = root.resolve(), work.absolute()
        self.process = self.scratch = self.initial = self.screen = None
        self.entered = False
        self._cleanup_error = None

    def reset(self):
        self.close()
        try:
            marley._check_work_directory(self.root, self.work)
            self.scratch = tempfile.TemporaryDirectory(prefix="reader-", dir=self.work)
            sandbox = Path(self.scratch.name)
            self.process = subprocess.Popen(
                _command(self.root, self.case, sandbox), cwd=sandbox, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                start_new_session=True,
            )
            binding = self._call("restore", timeout=180, case_key=self.case_key, inputs=self.inputs)
            require(binding["baseline"] == self.case.baseline_sha256
                    and re.fullmatch("[0-9a-f]{64}", binding["cohort"])
                    and binding["date_style"] == "yyyy-mm-dd"
                    and binding["role"] == "Benchmark Patient Reader", "marley_baseline")
            self.initial = fingerprint({
                "product": "marley", "hospital": self.case.hospital, "profile": self.profile,
                "version": VERSION, "adapter": "s017-v4-iso", "pilot": _PILOT, "pattern": self.pattern,
                "source": self.case.fixture_sha256, "inputs": self.inputs, "native": binding,
            })
        except Exception as error:
            self.close()
            if isinstance(error, EpisodeError):
                raise
            raise EpisodeError("marley_preflight_or_restore") from None

    def enter(self):
        require(self.initial is not None and not self.entered, "marley_session_order")
        self._call("enter", timeout=145)
        self.entered = True

    def observe(self):
        require(self.entered, "marley_no_session")
        png = marley.Adapter.observe(self)
        self.screen = dimensions(png)
        return png

    def act(self, action):
        if self.screen is None:
            self.observe()
        self._call("act", action=checked_action(action, *self.screen))

    def reference(self, perform):
        """Each action passes through the parent's screenshot and budget accounting."""
        result = []
        for index in range(2):
            perform(self._call("row", index=index))
            for _ in range(20):
                step = self._call("visible")
                if "record" in step:
                    result.append(step["record"])
                    break
                perform(step["action"])
            else:
                raise EpisodeError("marley_form_unreadable")
            if not index:
                perform(self._call("back"))
        return validate_pair(result)

    def verify(self):
        return self._call("verify")

    def close(self):
        if self._cleanup_error is not None:
            raise self._cleanup_error("marley_cleanup_unverified")
        process = self.process
        directory = Path(self.scratch.name) if self.scratch is not None else None
        acknowledged = process is None or self.initial is None
        if not acknowledged:
            try:
                acknowledged = self._call("close", timeout=25) is True
            except Exception:
                # Still reap the launcher and clean its private mount.
                pass
        self.screen = None
        try:
            marley.Adapter.close(self)
        except Exception:
            self._cleanup_error = MarleyWorkerExitError
        if process is not None and process.returncode != 0:
            self._cleanup_error = MarleyWorkerExitError
        if directory is not None:
            try:
                directory.lstat()
            except FileNotFoundError:
                pass
            except OSError:
                self._cleanup_error = MarleyScratchError
            else:
                self._cleanup_error = MarleyScratchError
        if not acknowledged and self._cleanup_error is None:
            self._cleanup_error = MarleyShutdownAckError
        if self._cleanup_error is not None:
            raise self._cleanup_error("marley_cleanup_unverified")
