"""Create and confirm a single new appointment on a disposable native Marley clone."""

import re
import subprocess
import tempfile
from pathlib import Path

from pilot.runner import EpisodeError

from . import reserve_events as events
from . import ward_marley as ward
from .common import fingerprint, require

VERSION, BASIS, ROLE, TASKS = events.VERSION, events.BASIS, events.ROLE, events.TASKS
REVIEWER = "Physician"
PREPARATION = "desk-reserve-v1"
START = events.START


def _command(root, case, sandbox):
    cmd = ward._command(root, case, sandbox)
    require(cmd[-1] == "/ward_marley_worker.py", "reserve_marley_bootstrap")
    for name in (
        "paired_events.py",
        "paired_marley_worker.py",
        "booking_events.py",
        "booking_observation.py",
        "booking_sql.py",
        "booking_marley_worker.py",
        "cancellation_events.py",
        "cancellation_marley_worker.py",
        "reschedule_events.py",
        "reschedule_marley_worker.py",
        "reserve_events.py",
        "reserve_marley_worker.py",
    ):
        pos = cmd.index("--")
        cmd[pos:pos] = ["--ro-bind", Path(__file__).with_name(name).resolve(strict=True), "/" + name]
    cmd[-1] = "/reserve_marley_worker.py"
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
            self.scratch = tempfile.TemporaryDirectory(prefix="reserve-marley-", dir=self.work)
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
                and receipt["preparation"] == PREPARATION
                and receipt["baseline"] == self.case.baseline_sha256
                and re.fullmatch("[0-9a-f]{64}", receipt["cohort"])
                and receipt["events_sha256"] == events.witness(self.profile, events.events(self.profile)),
                "reserve_marley_binding",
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
            raise EpisodeError("reserve_marley_preflight") from None

    def reference(self, perform, negative):
        self.reference_mode = True
        acted = opened = False
        for _ in range(100):
            step = self._call("next")
            if step.get("reviewed"):
                require(acted and not opened, "reserve_open_once")
                if negative:
                    return True
                opened = True
            elif "records" in step:
                require(opened and step["records"] is True, "reserve_gui_state")
                return True
            else:
                perform(step["action"])
                acted = True
        raise EpisodeError("reserve_navigation_limit")

    def verify(self):
        data = self._call("verify")
        if getattr(self, "reference_mode", False) and (
            not data["facts"]["preserved"] or not data["facts"]["scope_safe"]
        ):
            label = data.get("cause", "other")
            if label not in (
                "appointment calendar people event communication share settings grants optional seen multiple "
                "mail principal ledger billing contact records trace link index other"
            ).split() and not (
                type(label) is str
                and re.fullmatch(
                    r"trace_(?:subject_)?(?:resource_)?(?:interval_)?(?:unique_)?(?:state_)?(?:counts_)?(?:none|[sephlcbriatduox]{1,48})",
                    label,
                )
            ):
                label = "other"
            raise EpisodeError("reserve_changed_" + label)
        return data["facts"]
