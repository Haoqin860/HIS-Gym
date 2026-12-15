"""Scoped Nursing User at a native, disposable, unselected inpatient work list."""

import re
import subprocess
import tempfile
from pathlib import Path

from pilot.runner import EpisodeError

from . import occupancy_events as events
from . import ward_marley as ward
from .common import fingerprint, require

VERSION, BASIS, ROLE, TASKS = events.VERSION, events.BASIS, events.ROLE, events.TASKS
REVIEWER = "Nursing User"
START = events.START


def _command(root, case, sandbox):
    cmd = ward._command(root, case, sandbox)
    require(cmd[-1] == "/ward_marley_worker.py", "occupancy_marley_bootstrap")
    for name in (
        "occupancy_events.py",
        "occupancy_marley_data.py",
        "occupancy_marley_ui.py",
        "occupancy_marley_worker.py",
    ):
        pos = cmd.index("--")
        cmd[pos:pos] = ["--ro-bind", Path(__file__).with_name(name).resolve(strict=True), "/" + name]
    cmd[-1] = "/occupancy_marley_worker.py"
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
            self.scratch = tempfile.TemporaryDirectory(prefix="nursing-marley-", dir=self.work)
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
                "occupancy_marley_binding",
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
            raise EpisodeError("occupancy_marley_preflight") from None

    def reference(self, perform, negative):
        self.reference_mode = True
        acted = opened = False
        for _ in range(100):
            step = self._call("next")
            if step.get("reviewed"):
                require(acted and not opened, "occupancy_open_once")
                if negative:
                    return True
                opened = True
            elif "records" in step:
                require(opened and step["records"] is True, "occupancy_gui_state")
                return True
            else:
                perform(step["action"])
                acted = True
        raise EpisodeError("occupancy_navigation_limit")

    def verify(self):
        data = self._call("verify")
        if getattr(self, "reference_mode", False) and not all(
            data["facts"][k] for k in ("preserved", "scope_safe")
        ):
            code = data.get("cause", "other")
            if code not in (
                "actor",
                "receipt",
                "auth",
                "history",
                "links",
                "order",
                "bed",
                "patient",
                "new_row",
                "other_record",
                "audit",
                "trigger",
                "outside",
                "other",
                "clock",
                "side",
                "unchanged",
            ):
                code = "other"
            raise EpisodeError("occupancy_changed_" + code)
        return data["facts"]
