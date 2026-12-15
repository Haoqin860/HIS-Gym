"""Observe the shared outpatient episode in a scoped GNU Health installation."""

from datetime import datetime, timedelta

from . import clinic_gnuhealth as clinic
from . import visit_events as events
from .common import fingerprint, require

VERSION, BASIS, ROLE, TASKS, START = events.VERSION, events.BASIS, events.ROLE, events.TASKS, events.START


def _project(raw):
    # The base verifier already checks SQL ids, their referents, PUIDs, names,
    # start times, original units, status and cohort completeness. Only normalize
    # the intersection of fields that the two products can attest.
    observed = []
    for row in raw["visits"]:
        require(row["state"] in {"done", "in_progress"}, "clinic_visit_status")
        wall = datetime.strptime(row["stamp"], "%Y-%m-%d %H:%M:%S") + timedelta(hours=8)
        observed.append(
            dict(
                visit=row["visit"],
                patient=row["patient"],
                name=row["name"],
                dob=row["dob"],
                department=row["department"],
                stamp=wall.isoformat(" "),
                completed=row["state"] == "done",
            )
        )
    return observed


class Reader(clinic.Reader):
    roles = (ROLE,)

    def __init__(self, root, work, task, profile):
        super().__init__(root, work, task, profile)
        q = events.query(task, profile)
        require(
            clinic.role_for(task) == ROLE
            and self.prefix == q["prefix"]
            and self.day == q["day"]
            and self.target == q["target"]
            and (task != events.LINK or (self.name, self.dob) == (q["display"], q["dob"])),
            "clinic_visit_scope",
        )

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def _records(self):
        answer, raw = super()._records()
        exact = self._sql(f"""SELECT count(*),bool_and(e.evaluation_start = date_trunc('second', e.evaluation_start))
                             FROM gnuhealth_patient_evaluation e WHERE e.code LIKE '{self.prefix}%'""")
        require(exact == f"{len(raw['visits'])}|t", "clinic_visit_precision")
        self._event = events.witness(self.profile, _project(raw))
        self._queue = fingerprint(sorted(r["visit"] for r in raw["visits"]))
        return answer, raw

    def enter(self):
        super().enter()
        current = self.desk.probe("rows")
        require(
            current and fingerprint(sorted(r["visit"] for r in current)) == self._queue,
            "clinic_visit_handoff",
        )

    def verify(self):
        record = super().verify()
        return dict(record, events_sha256=self._event)
