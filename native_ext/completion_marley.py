"""Isolated Marley worker for the matched lab completion protocol."""

import re
import subprocess
import tempfile
from pathlib import Path

from pilot.runner import EpisodeError

from . import completion_events as events
from . import lab_marley as lab
from .common import fingerprint, require
from .completion_marley_worker import parameters

bootstrap = lab.bootstrap
VERSION, TASKS, ROLE, BASIS, START = events.VERSION, events.TASKS, events.ROLE, events.BASIS, events.START


def _command(root, case, sandbox):
    command = lab._command(root, case, sandbox)
    require(command[-1] == "/lab_marley_worker.py", "completion_marley_worker")
    for name in ("completion_events.py", "completion_marley_worker.py"):
        i = command.index("--")
        command[i:i] = ["--ro-bind", Path(__file__).with_name(name).resolve(strict=True), "/" + name]
    command[-1] = "/completion_marley_worker.py"
    return command


class Reader(lab.Reader):
    def __init__(self, root, work, task, profile):
        super().__init__(root, work, task, profile)
        self.query = parameters(task, profile)

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def reset(self):
        self.close()
        try:
            bootstrap.marley._check_work_directory(self.root, self.work)
            self.scratch = tempfile.TemporaryDirectory(prefix="completion-reader-", dir=self.work)
            sandbox = Path(self.scratch.name)
            self.process = subprocess.Popen(
                _command(self.root, self.case, sandbox),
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
                receipt["role"] == lab.ROLE
                and receipt["baseline"] == self.case.baseline_sha256
                and re.fullmatch("[0-9a-f]{64}", receipt["cohort"]),
                "lab_native_binding",
            )
            self.initial = fingerprint(
                [
                    VERSION,
                    BASIS,
                    self.task,
                    self.query,
                    self.case.hospital,
                    self.case.fixture_sha256,
                    bootstrap._PILOT,
                    receipt,
                ]
            )
        except Exception as exc:
            self.close()
            if isinstance(exc, EpisodeError):
                raise
            raise EpisodeError("lab_preflight") from None
