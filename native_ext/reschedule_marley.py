"""Single original appointment reschedule on a disposable native Marley clone."""

import re
import subprocess
import tempfile
from pathlib import Path

from pilot.runner import EpisodeError

from . import reschedule_events as events
from . import ward_marley as ward
from .common import fingerprint, require

VERSION, BASIS, ROLE, TASKS = events.VERSION, events.BASIS, events.ROLE, events.TASKS
REVIEWER = "Physician"
PREPARATION = "desk-retime-master-v2"
START = events.START


def _command(root, case, sandbox):
    cmd = ward._command(root, case, sandbox)
    require(cmd[-1] == "/ward_marley_worker.py", "retime_marley_bootstrap")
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
    ):
        pos = cmd.index("--")
        cmd[pos:pos] = ["--ro-bind", Path(__file__).with_name(name).resolve(strict=True), "/" + name]
    cmd[-1] = "/reschedule_marley_worker.py"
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
            self.scratch = tempfile.TemporaryDirectory(prefix="cancel-marley-", dir=self.work)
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
                "retime_marley_binding",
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
            raise EpisodeError("retime_marley_preflight") from None

    def reference(self, perform, negative):
        self.reference_mode = True
        acted = opened = False
        for _ in range(100):
            step = self._call("next")
            if step.get("reviewed"):
                require(acted and not opened, "retime_open_once")
                if negative:
                    return True
                opened = True
            elif "records" in step:
                require(opened and step["records"] is True, "retime_gui_state")
                return True
            else:
                perform(step["action"])
                acted = True
        raise EpisodeError("retime_navigation_limit")

    def verify(self):
        data = self._call("verify")
        if getattr(self, "reference_mode", False) and data["facts"]["preserved"] is not True:
            label = data.get("cause", "other")
            if (
                label
                not in (
                    "scope cardinality identity other_status patient doctor time clock title other_write comments "
                    "assign likes tags invoice event appointment patient_table doctor_table calendar fee visit customer department user "
                    "access share mail sms membership billing request procedure seen multiple sex age fullname kind "
                    "arrival duration dept clinician room company bill amount payment queue"
                ).split()
            ):
                label = "other"
            raise EpisodeError("retime_changed_" + label)
        return data["facts"]
