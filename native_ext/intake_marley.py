"""Hand over a verified existing Marley patient number, without editing."""

import re
import subprocess
import tempfile
from pathlib import Path

from pilot.runner import EpisodeError

from . import intake_events as events
from . import marley as base
from .common import fingerprint, require
from .intakes import from_view

VERSION, BASIS, ROLE, TASKS, START = events.VERSION, events.BASIS, events.ROLE, events.TASKS, events.START
marley = base.marley


def _command(root, case, sandbox):
    cmd = base._command(root, case, sandbox)
    require(cmd[-1] == "/reader.py", "intake_worker")
    for f in ("intake_events.py", "intake_marley_worker.py"):
        pos = cmd.index("--")
        cmd[pos:pos] = ["--ro-bind", Path(__file__).with_name(f).resolve(strict=True), "/" + f]
    cmd[-1] = "/intake_marley_worker.py"
    return cmd


class Reader(base.Reader):
    def __init__(self, root, work, task, profile):
        super().__init__(root, work, profile, 1)
        self.task = task
        self.query = events.query(task, profile)
        self.inputs = events.events(profile)

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def reset(self):
        self.close()
        try:
            marley._check_work_directory(self.root, self.work)
            self.scratch = tempfile.TemporaryDirectory(prefix="reader-", dir=self.work)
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
            binding = self._call("restore", timeout=180, case_key=self.case_key, profile=self.profile)
            require(
                binding["baseline"] == self.case.baseline_sha256
                and re.fullmatch("[0-9a-f]{64}", binding["cohort"])
                and binding["proof"] == events.seal(events.plan(self.profile))
                and binding["date_style"] == "yyyy-mm-dd"
                and binding["role"] == "Benchmark Patient Reader",
                "marley_baseline",
            )
            self.initial = fingerprint(
                {
                    "product": "marley",
                    "hospital": self.case.hospital,
                    "profile": self.profile,
                    "version": VERSION,
                    "pilot": base._PILOT,
                    "source": self.case.fixture_sha256,
                    "inputs": self.inputs,
                    "native": binding,
                }
            )
        except Exception as error:
            self.close()
            if isinstance(error, EpisodeError):
                raise
            raise EpisodeError("marley_preflight_or_restore") from None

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
        return from_view(self.query, result)
