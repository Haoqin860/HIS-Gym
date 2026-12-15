"""Matched inpatient handoff on a disposable native Marley clone."""
from pathlib import Path
import re
import subprocess
import tempfile

from pilot.runner import EpisodeError
from . import paired_events as events, ward_marley as ward
from .common import fingerprint, require

VERSION, BASIS, ROLE, TASKS = events.VERSION, events.BASIS, events.ROLE, events.TASKS
ROSTER, ADMISSIONS = TASKS
START = events.START


def _command(root, case, sandbox):
    cmd = ward._command(root, case, sandbox)
    require(cmd[-1] == "/ward_marley_worker.py", "paired_marley_bootstrap")
    for name in ("paired_events.py", "paired_marley_worker.py"):
        pos = cmd.index("--")
        cmd[pos:pos] = ["--ro-bind", Path(__file__).with_name(name).resolve(strict=True), "/" + name]
    cmd[-1] = "/paired_marley_worker.py"
    return cmd


class Reader(ward.Reader):
    roles = (ROLE,)

    def __init__(self, root: Path, work: Path, task: str, profile: int):
        query = events.query(task, profile)
        super().__init__(root, work, task, profile)
        self.query = query

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def reset(self):
        self.close()
        try:
            ward.bootstrap.marley._check_work_directory(self.root, self.work)
            self.scratch = tempfile.TemporaryDirectory(prefix="paired-marley-", dir=self.work)
            sandbox = Path(self.scratch.name)
            self.process = subprocess.Popen(
                _command(self.root, self.case, sandbox), cwd=sandbox, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                start_new_session=True,
            )
            receipt = self._call("restore", timeout=180, case_key=self.case_key,
                                 profile=self.profile, task=self.task)
            require(receipt["role"] == ward.ROLE and receipt["baseline"] == self.case.baseline_sha256
                    and re.fullmatch("[0-9a-f]{64}", receipt["cohort"])
                    and receipt["events_sha256"] == events.witness(self.profile, events.events(self.profile)),
                    "paired_marley_binding")
            self.initial = fingerprint([VERSION, BASIS, START, self.task, events.stage(self.task, self.profile),
                                        self.case.hospital, self.case.fixture_sha256,
                                        ward.bootstrap._PILOT, receipt])
        except Exception as exc:
            self.close()
            if isinstance(exc, EpisodeError):
                raise
            raise EpisodeError("paired_marley_preflight") from None
