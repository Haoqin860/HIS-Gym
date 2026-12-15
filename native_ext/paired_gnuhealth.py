"""GNU Health binding for the shared inpatient census and admissions contract.

Use the native ward reader for cold restore, scoped permissions, Sao navigation,
protected-state checks and both SQL reads. Only the verifier projects events.
The scripted reader still follows the same visible widgets as the policy.
"""

from . import paired_events as paired
from . import ward_gnuhealth as ward
from .common import fingerprint, require


VERSION, ROLE, BASIS = paired.VERSION, paired.ROLE, paired.BASIS
ROSTER, ADMISSIONS = TASKS = paired.TASKS
START = paired.START


def _projection(rows, scope):
    """Normalize the complete, already verified native SQL read, including decoys."""
    beds = [r[k] for r in rows for k in ("bed", "previous") if r[k] is not None]
    require(len(beds) == len(set(beds)), "ward_paired_bed_reuse")
    require(sum(r["state"] == "confirmed" for r in rows) == 1, "ward_paired_pending")
    observed = []
    for row in rows:
        pending = row["state"] == "confirmed"
        if pending:
            # GNU uses hospitalization_date for a planned admission too. The
            # other product has only a scheduled day and no reservation link.
            require(
                row["admitted"] == scope["start"][:10] + " 08:00:00"
                and row["bed"] and row["status"] == "reserved"
                and row["ward"] == row["original"] == scope["ward"]
                and row["previous"] is None and row["moved"] is None,
                "ward_paired_reservation",
            )
        observed.append(dict(
            stay=row["stay"], patient=row["patient"], title=row["title"], state=row["state"],
            admitted=None if pending else row["admitted"], scheduled=row["admitted"][:10],
            bed=None if pending else row["bed"], ward=None if pending else row["ward"],
            original=None if pending else row["original"], previous=row["previous"],
            moved=row["moved"], occupied=row["status"] == "occupied",
        ))
    return observed


class Reader(ward.Reader):
    """Bind the new public stage without modifying the original native station."""

    def __init__(self, root, work, task, profile):
        super().__init__(root, work, task, profile)
        require(self.roles == (ROLE,) and ward.TASKS == TASKS, "ward_paired_station")
        self._cohort_sha256 = self._events_sha256 = None

    def instruction(self):
        return paired.instruction(self.task, self.profile)

    def fingerprint(self):
        # The inherited initial hash already binds the SQL data, cold dump,
        # native actor, prompt, runtime and the versioned GNU reader sources.
        return fingerprint([VERSION, ROLE, START, BASIS, super().fingerprint()])

    def _records(self):
        scope = paired.scope(self.profile)
        require(self.query == scope, "ward_paired_scope")
        # The native projection checks every field, ID and transfer link.
        # Its second query independently covers the entire institution.
        answer, rows = super()._records()
        # The original SQL formats local timestamps to seconds. Reject hidden
        # subsecond offsets before comparing them to the shared event plan.
        series = scope["series"]
        exact = self._sql(f"""
            SELECT count(*), bool_and(
                r.hospitalization_date = date_trunc('second', r.hospitalization_date)
                AND (m.id IS NULL OR m.transfer_date = date_trunc('second', m.transfer_date))
            )
            FROM gnuhealth_inpatient_registration r
            LEFT JOIN gnuhealth_bed_transfer m ON m.registration=r.id
            WHERE r.name LIKE '{series}%'
        """)
        require(exact == f"{len(rows)}|t", "ward_paired_time_precision")
        self._events_sha256 = paired.witness(self.profile, _projection(rows, self.query))
        self._cohort_sha256 = fingerprint(sorted(r["stay"] for r in rows))
        return answer, rows

    def enter(self):
        super().enter()
        # Compare the visible registration list as a whole. No individual
        # registration, admission status or requested ward is selected here.
        shown = self.desk.probe("stays")
        require(type(shown) is list and all(type(r) is dict and type(r.get("key")) is str for r in shown)
                and fingerprint(sorted(r["key"] for r in shown)) == self._cohort_sha256,
                "ward_paired_visible_scope")

    def verify(self):
        # Never reuse a digest made during reset. The inherited verifier calls
        # _records again and keeps the three safety observations independent.
        self._events_sha256 = None
        checked = super().verify()
        require(self._events_sha256 is not None, "ward_paired_no_readback")
        return dict(checked, events_sha256=self._events_sha256)

    def close(self):
        self._cohort_sha256 = self._events_sha256 = None
        super().close()
