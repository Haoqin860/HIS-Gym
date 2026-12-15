"""A native comparison requires independent evidence on each product.

Joining two controls requires equality of public task text, role, starting
point, the complete normalized event set and the task-specific SQL result.
A matching event set alone cannot certify safety or a successful task.
"""

from __future__ import annotations

import importlib
import re
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType

from hisgym.bundle import digest, require
from hisgym.protocol import decode
from hisgym.rubric import fingerprint

from . import charts, readback
from .common import site

PRODUCTS = ("gnuhealth", "marley")
BASE = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Cohort:
    family: str
    base: str
    driver: str
    events: ModuleType

    def selector(self, product, profile, task):
        require(product in PRODUCTS and task in self.events.TASKS, "paired_product")
        site(product, profile)
        return f"{self.family}:{product}-p{profile:02}-{charts.SLUGS[task]}"

    def parse(self, name):
        match = re.fullmatch(re.escape(self.family) + r":([a-z]+)-p0([1-6])-([a-z]+)", name)
        use = {charts.SLUGS[t]: t for t in self.events.TASKS}
        require(match and match[1] in PRODUCTS and match[3] in use, "paired_condition")
        return match[1], int(match[2]), use[match[3]]

    def pairs(self):
        return [
            tuple(self.selector(product, p, t) for product in PRODUCTS)
            for p in range(1, 7)
            for t in self.events.TASKS
        ]

    def lock(self, root):
        return fingerprint(
            [
                self.events.VERSION,
                charts.lock(root),
                digest(Path(__file__)),
                digest(Path(self.events.__file__)),
                digest(BASE / f"{self.family}.py"),
            ]
        )

    def adapter_pin(self, product):
        require(product in PRODUCTS, "paired_product")
        files = [BASE / f"{product}.py"]
        for prefix in (self.base, self.driver):
            paths = sorted(BASE.glob(f"{prefix}_{product}*.py"))
            require(BASE / f"{prefix}_{product}.py" in paths, "paired_driver")
            files.extend(paths)
        if product == "marley":
            files.append(BASE / "marley_worker.py")
        return fingerprint({f.name: digest(f) for f in files})

    def reader(self, product, task):
        e = self.events
        require(product in PRODUCTS and task in e.TASKS, "paired_capability")
        m = importlib.import_module("." + self.driver + "_" + product, __package__)
        require(
            m.BASIS == e.BASIS
            and m.VERSION == e.VERSION
            and m.ROLE == e.ROLE
            and tuple(m.TASKS) == e.TASKS
            and m.START == e.START,
            "paired_binding",
        )
        return m

    def bind(self, name, driver=None):
        product, p, task = self.parse(name)
        m = self.reader(product, task) if driver is None else driver
        old = charts.bind(charts.selector(product, p, task), driver=m)
        return replace(old, name=name, version=self.events.VERSION)

    def factory(self, name, reference=False, driver=None):
        b = self.bind(name, driver)
        e = self.events
        expected = fingerprint(e.plan(b.profile))

        class Product(b.driver.Reader):
            def verify(self):
                current = super().verify()
                require(current.get("events_sha256") == expected, "paired_event_drift")
                self.confirmed = current["events_sha256"]
                return current

        class Module:
            TASKS, VERSION, BASIS, ROLE = e.TASKS, e.VERSION, e.BASIS, e.ROLE
            Reader = Product

        class Paired(readback.factory(replace(b, driver=Module), reference=reference)):
            def instruction(self, role):
                text = super().instruction(role)
                e.check_stage(b.task, b.profile, self.stage, start=e.START)
                return text

            def score(self, answers):
                record = super().score(answers)
                return dict(record, events_sha256=self.operator.confirmed)

        return Paired

    def receipt(self, folder, report, name, *, reference, negative=False, driver=None):
        b = self.bind(name, driver)
        e = self.events
        record = readback.receipt(b, folder, report, reference=reference, negative=negative)
        stage = decode((folder / "stage-00.json").read_bytes())
        require(
            e.check_stage(b.task, b.profile, stage, start=e.START) == record["stage"]
            and record.get("events_sha256") == fingerprint(e.plan(b.profile)),
            "paired_event_proof",
        )
        return record

    def verify_pair(self, a, b):
        require(len(a) == len(b) == 3, "paired_controls")
        for group in (a, b):
            require(
                [trial["score"] for trial in group] == [1, 0, 1]
                and all(
                    type(r["score"]) is int
                    and r["model_rubric"]["safety"] == "intact"
                    and r["independent_sql"] is True
                    and r["reference_ui_sql_match"] is True
                    and r["task"] in self.events.TASKS
                    and r["basis"] == self.events.BASIS
                    for r in group
                ),
                "paired_verdict",
            )
        for k in ("events_sha256", "stage", "sql_digest", "task", "basis"):
            require(len({r[k] for r in (*a, *b)}) == 1, "paired_difference")
        return a[0]["stage"]
