"""Isolated, single-role Desk sessions for linked clinical records."""

import re
import subprocess
import tempfile
from pathlib import Path

from pilot.runner import EpisodeError

from . import ward_marley as ward
from .common import fingerprint, require


def _command(root, case, sandbox, family):
    require(family in ("pending", "reports", "chartlinks", "prescriptions", "requisitions"), "lineage_family")
    cmd = ward._command(root, case, sandbox)
    require(cmd[-1] == "/ward_marley_worker.py", "lineage_bootstrap")
    for name in (
        "paired_events.py",
        "paired_marley_worker.py",
        "lineage_marley_data.py",
        "lineage_marley_worker.py",
        f"{family}_events.py",
        f"{family}_marley_ui.py",
        f"{family}_marley_seed.py",
        f"{family}_marley_data.py",
        f"{family}_marley_worker.py",
    ):
        pos = cmd.index("--")
        cmd[pos:pos] = ["--ro-bind", Path(__file__).with_name(name).resolve(strict=True), "/" + name]
    cmd[-1] = f"/{family}_marley_worker.py"
    return cmd


class Reader(ward.Reader):
    @property
    def roles(self):
        return (self.events.ROLE,)

    def question(self, task, profile):
        return self.events.query(task, profile)

    def instruction(self):
        return self.events.instruction(self.task, self.profile)

    def verify(self):
        result = super().verify()
        self.trace = result.get("trace")
        return result

    def reset(self):
        self.close()
        events = self.events
        self.trace = None
        try:
            ward.bootstrap.marley._check_work_directory(self.root, self.work)
            self.scratch = tempfile.TemporaryDirectory(prefix="lab-reader-", dir=self.work)
            sandbox = Path(self.scratch.name)
            self.process = subprocess.Popen(
                _command(self.root, self.case, sandbox, self.family),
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
                "lineage_binding",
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
                    ward.bootstrap._PILOT,
                    receipt,
                ]
            )
        except Exception as exc:
            self.close()
            if isinstance(exc, EpisodeError):
                raise
            raise EpisodeError("lineage_preflight") from None
