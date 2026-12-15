"""Doctor-to-doctor comparisons of the same signed-off observation group."""

from pathlib import Path

from hisgym.bundle import digest, require
from hisgym.rubric import fingerprint

from . import charts, visit_events
from . import observation_events as events
from .aligned import PRODUCTS as PRODUCTS
from .aligned import Cohort

VERSION, TASKS, VITAL = events.VERSION, events.TASKS, events.VITAL
WARD = ()
FOILS = {VITAL: charts.FOILS[VITAL]}
BASE = Path(__file__).parent


class ObservationCohort(Cohort):
    def lock(self, root):
        return fingerprint([super().lock(root), digest(Path(visit_events.__file__))])

    def adapter_pin(self, product):
        # The native observation readers extend both the clinic and visit drivers.
        paths = sorted(BASE.glob(f"visit_{product}*.py"))
        require(BASE / f"visit_{product}.py" in paths, "observation_base")
        return fingerprint([super().adapter_pin(product), {p.name: digest(p) for p in paths}])


_cohort = ObservationCohort("observations", "clinic", "observation", events)
selector = _cohort.selector
parse = _cohort.parse
pairs = _cohort.pairs
bind = _cohort.bind
reader = _cohort.reader
lock = _cohort.lock
adapter_pin = _cohort.adapter_pin
factory = _cohort.factory
receipt = _cohort.receipt
verify_pair = _cohort.verify_pair
