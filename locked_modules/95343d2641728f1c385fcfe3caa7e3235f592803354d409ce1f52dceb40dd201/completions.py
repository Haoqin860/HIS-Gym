"""Matched lab completion with the same verifier and near misses as laboratory."""

from dataclasses import replace
from pathlib import Path

from hisgym.bundle import digest, require
from hisgym.rubric import fingerprint

from . import completion_events as events
from . import laboratory
from .aligned import PRODUCTS as PRODUCTS
from .aligned import Cohort

VERSION, TASKS, WARD = events.VERSION, events.TASKS, ()
RESULT, LEDGER = TASKS
FOILS = {RESULT: 75, LEDGER: 80}


class CompletionCohort(Cohort):
    def lock(self, root):
        return fingerprint([super().lock(root), digest(Path(laboratory.__file__))])

    def selector(self, product, profile, task):
        require(product in PRODUCTS, "completion_product")
        return laboratory.selector(product, profile, task).replace("laboratory:", "completions:", 1)

    def parse(self, name):
        require(name.startswith("completions:"), "completion_name")
        product, p, t = laboratory.parse(name.replace("completions:", "laboratory:", 1))
        require(product in PRODUCTS, "completion_product")
        return product, p, t

    def bind(self, name, driver=None):
        product, p, t = self.parse(name)
        m = self.reader(product, t) if driver is None else driver
        return replace(
            laboratory.bind(laboratory.selector(product, p, t), driver=m), name=name, version=VERSION
        )


_cohort = CompletionCohort("completions", "lab", "completion", events)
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
