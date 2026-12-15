"""Submit one verified stock draft on a disposable native Marley clone."""

import re
import subprocess
import tempfile
from pathlib import Path

from pilot.runner import EpisodeError

from . import posting_events as events
from . import ward_marley as ward
from .common import fingerprint, require

VERSION, BASIS, ROLE, TASKS = events.VERSION, events.BASIS, events.ROLE, events.TASKS
REVIEWER = "Stock User"
START = events.START


def _command(root, case, sandbox):
    cmd = ward._command(root, case, sandbox)
    require(cmd[-1] == "/ward_marley_worker.py", "posting_marley_bootstrap")
    for name in (
        "paired_events.py",
        "paired_marley_worker.py",
        "posting_events.py",
        "posting_marley_worker.py",
        "posting_marley_ui.py",
        "posting_marley_data.py",
    ):
        pos = cmd.index("--")
        cmd[pos:pos] = ["--ro-bind", Path(__file__).with_name(name).resolve(strict=True), "/" + name]
    cmd[-1] = "/posting_marley_worker.py"
    return cmd


class Reader(ward.Reader):
    roles = (ROLE,)

    question = staticmethod(events.query)

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def reset(self):
        self.close()
        try:
            ward.bootstrap.marley._check_work_directory(self.root, self.work)
            self.scratch = tempfile.TemporaryDirectory(prefix="stock-submit-marley-", dir=self.work)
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
                receipt["role"] == REVIEWER
                and receipt["baseline"] == self.case.baseline_sha256
                and re.fullmatch("[0-9a-f]{64}", receipt["cohort"])
                and receipt["events_sha256"] == events.witness(self.profile, events.events(self.profile)),
                "posting_marley_binding",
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
            raise EpisodeError("posting_marley_preflight") from None

    def reference(self, perform, negative):
        self.reference_mode = True
        acted = opened = False
        for _ in range(100):
            step = self._call("next")
            if step.get("reviewed"):
                require(acted and not opened, "posting_open_once")
                if negative:
                    return True
                opened = True
            elif "records" in step:
                require(opened and step["records"] is True, "posting_gui_state")
                return True
            else:
                perform(step["action"])
                acted = True
        raise EpisodeError("posting_navigation_limit")

    def verify(self):
        data = self._call("verify")
        if getattr(self, "reference_mode", False) and data.get("cause"):
            label = data["cause"]
            if label not in {
                "identity",
                "scope",
                "ledger",
                "stock",
                "other",
                "role",
                "finance",
                "audit",
                "batch",
                "document",
                "detail",
                "source",
                "source_batch",
                "target",
                "target_batch",
                "movement",
                "bundle",
                "link",
                "protected",
                "no_effect",
                "quantity",
            }:
                label = "other"
            raise EpisodeError("posting_effect_" + label)
        return data["facts"]
