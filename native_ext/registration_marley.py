"""Confine the registration worker to the same disposable Physician profile as visits."""

from pathlib import Path

from . import clinic_marley as clinic
from . import registration_events as events
from . import visit_marley as visit
from .common import require

VERSION, BASIS, START, ROLE, TASKS = events.VERSION, events.BASIS, events.START, events.ROLE, events.TASKS
SCALE = clinic.SCALE


class Reader(visit.Reader):
    roles = (ROLE,)
    contract = events

    def __init__(self, root, work, task, profile):
        # Reuse the read-only Physician and mixed patient list.
        super().__init__(root, work, visit.COUNTS, profile)
        require(self.role == clinic.ROLE and ROLE == visit.ROLE, "registration_marley_role")
        self.query = events.query(task, profile)
        self.task = task

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def _launch(self, sandbox):
        cmd = visit._command(self.root, self.case, sandbox)
        require(cmd[-1] == "/visit_marley_worker.py", "registration_worker")
        for name in ("registration_events.py", "registration_marley_worker.py"):
            pos = cmd.index("--")
            cmd[pos:pos] = ["--ro-bind", Path(__file__).with_name(name).resolve(strict=True), "/" + name]
        cmd[-1] = "/registration_marley_worker.py"
        return cmd
