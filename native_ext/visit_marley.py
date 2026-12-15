"""Matched outpatient handoff on a disposable native Marley clone."""

import re
import subprocess
import tempfile
from pathlib import Path

from pilot.runner import EpisodeError

from . import clinic_marley as clinic
from . import visit_events as events
from .common import fingerprint, require

VERSION, BASIS, ROLE, TASKS = events.VERSION, events.BASIS, events.ROLE, events.TASKS
LINK, COUNTS = TASKS
START = events.START


def _command(root, case, sandbox):
    cmd = clinic._command(root, case, sandbox)
    require(cmd[-1] == "/clinic_marley_worker.py", "visit_marley_bootstrap")
    for name in ("visit_events.py", "visit_marley_worker.py"):
        pos = cmd.index("--")
        cmd[pos:pos] = ["--ro-bind", Path(__file__).with_name(name).resolve(strict=True), "/" + name]
    cmd[-1] = "/visit_marley_worker.py"
    return cmd


class Reader(clinic.Reader):
    roles = (ROLE,)

    def __init__(self, root: Path, work: Path, task: str, profile: int):
        query = events.query(task, profile)
        super().__init__(root, work, task, profile)
        self.query = query

    def instruction(self):
        return events.instruction(self.task, self.profile)

    contract = events

    def _launch(self, sandbox):
        return _command(self.root, self.case, sandbox)

    def reset(self):
        events = self.contract
        self.close()
        try:
            clinic.bootstrap.marley._check_work_directory(self.root, self.work)
            self.scratch = tempfile.TemporaryDirectory(prefix="visit-marley-", dir=self.work)
            sandbox = Path(self.scratch.name)
            self.process = subprocess.Popen(
                self._launch(sandbox),
                cwd=sandbox,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                start_new_session=True,
            )
            receipt = self._call(
                "restore", timeout=180, case_key=self.case_key, profile=self.profile, task=self.task
            )
            require(
                receipt["role"] == clinic.ROLE
                and receipt["baseline"] == self.case.baseline_sha256
                and re.fullmatch("[0-9a-f]{64}", receipt["cohort"])
                and receipt["date_format"] == "yyyy-mm-dd"
                and receipt["events_sha256"]
                == events.witness(self.profile, events.events(self.profile)),
                "visit_marley_binding",
            )
            self.initial = fingerprint(
                [
                    events.VERSION,
                    events.BASIS,
                    events.START,
                    self.task,
                    events.stage(self.task, self.profile),
                    self.case.hospital,
                    self.case.fixture_sha256,
                    clinic.bootstrap._PILOT,
                    receipt,
                ]
            )
        except Exception as exc:
            self.close()
            if isinstance(exc, EpisodeError):
                raise
            raise EpisodeError("visit_marley_preflight") from None
