"""Isolated, single-role Desk sessions for N02 missing reports."""

import re
import subprocess
import tempfile
from pathlib import Path

from pilot.runner import EpisodeError

from . import pending_events as events
from . import ward_marley as ward
from .common import fingerprint, require

VERSION, BASIS, TASKS = events.VERSION, events.BASIS, events.TASKS
ROLE = events.ROLE
START = events.START


def _command(root, case, sandbox):
    cmd = ward._command(root, case, sandbox)
    require(cmd[-1] == "/ward_marley_worker.py", "pending_marley_bootstrap")
    for name in (
        "paired_events.py",
        "paired_marley_worker.py",
        "pending_events.py",
        "pending_marley_ui.py",
        "pending_marley_seed.py",
        "pending_marley_data.py",
        "pending_marley_worker.py",
    ):
        pos = cmd.index("--")
        cmd[pos:pos] = ["--ro-bind", Path(__file__).with_name(name).resolve(strict=True), "/" + name]
    cmd[-1] = "/pending_marley_worker.py"
    return cmd


class Reader(ward.Reader):
    @property
    def roles(self):
        return (ROLE,)

    question = staticmethod(events.query)

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def verify(self):
        result = super().verify()
        self.trace = result["trace"]
        return result

    def reset(self):
        self.close()
        self.trace = None
        try:
            ward.bootstrap.marley._check_work_directory(self.root, self.work)
            self.scratch = tempfile.TemporaryDirectory(prefix="pending-reader-", dir=self.work)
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
                receipt["role"] == events.GRANT
                and receipt["baseline"] == self.case.baseline_sha256
                and re.fullmatch("[0-9a-f]{64}", receipt["cohort"])
                and receipt["events_sha256"] == fingerprint(events.plan(self.profile)),
                "pending_marley_binding",
            )
            self.initial = fingerprint(
                [
                    VERSION,
                    BASIS,
                    START,
                    self.task,
                    events.stage(self.task, self.profile),
                    self.case.hospital,
                    self.case.fixture_sha256,
                    ward.bootstrap._PILOT,
                    receipt,
                ]
            )
        except Exception as exc:
            self.close()
            if isinstance(exc, EpisodeError):
                raise
            raise EpisodeError("pending_marley_preflight") from None
