"""Two independently witnessed native outpatient tasks for each hospital profile."""

from . import charts
from . import visit_events as events
from .aligned import PRODUCTS as PRODUCTS
from .aligned import Cohort

VERSION, TASKS = events.VERSION, events.TASKS
WARD = ()
FOILS = {task: charts.FOILS[task] for task in TASKS}

_cohort = Cohort("encounters", "clinic", "visit", events)
selector = _cohort.selector
parse = _cohort.parse
pairs = _cohort.pairs
lock = _cohort.lock
adapter_pin = _cohort.adapter_pin
reader = _cohort.reader
bind = _cohort.bind
factory = _cohort.factory
receipt = _cohort.receipt
verify_pair = _cohort.verify_pair
