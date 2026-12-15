"""Joint validation of the two native admissions and occupancy contracts."""

import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from hisgym.rubric import fingerprint
from native_ext import inpatients as p
from native_ext import operations
from native_ext import paired_events as events

try:
    from pilot import runner
except ImportError as exc:
    if exc.name != "pilot":
        raise
    runner = None


def observed(profile, task):
    scope = events.scope(profile)
    rows = events.events(profile)
    if task == events.ROSTER:
        items = [
            dict(stay=x["stay"], patient=x["patient"])
            for x in rows
            if x["occupied"] and x["ward"] == scope["ward"]
        ]
        return dict(ward=scope["ward"], asof=scope["asof"], entries=items)
    counts = Counter(
        x["original"] for x in rows if x["admitted"] and scope["start"] <= x["admitted"] < scope["end"]
    )
    return dict(start=scope["start"], end=scope["end"], total=sum(counts.values()), by_ward=dict(counts))


class Reader:
    def __init__(self, root, work, task, profile):
        self.task, self.profile = task, profile

    def fingerprint(self):
        return "9" * 64

    def reset(self):
        pass

    def enter(self):
        pass

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def observe(self):
        return b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\0\x02\0\0\0\x02"

    def act(self, action):
        pass

    def reference(self, perform):
        perform({"type": "click", "x": 1, "y": 1})
        return observed(self.profile, self.task)

    def verify(self):
        return dict(
            records=observed(self.profile, self.task),
            events_sha256=events.witness(self.profile, events.events(self.profile)),
            tables=15,
            preserved=True,
            role=True,
            read_only=True,
        )

    def close(self):
        pass


def fake_driver():
    return SimpleNamespace(
        Reader=Reader, TASKS=p.TASKS, ROLE=events.ROLE, VERSION=events.VERSION, BASIS=events.BASIS
    )


class Checks(unittest.TestCase):
    def test_all_pair_definitions(self):
        grid = operations.names("inpatients")
        self.assertEqual(len(grid), 24)
        self.assertEqual(set(grid), {s for pair in p.pairs() for s in pair})
        with self.assertRaises(ValueError):
            p.parse("inpatients:openhospital-p01-admissions")
        for s in grid:
            product, profile, task = p.parse(s)
            info = operations.describe("inpatients", s)
            self.assertEqual(info["start"], events.START)
            self.assertEqual(info["task"], task)
            self.assertEqual(p.selector(product, profile, task), s)
            self.assertEqual(operations.foil_points("inpatients", s), p.FOILS[task])
            b = p.bind(s, fake_driver())
            verified = Reader(None, None, task, profile).verify()
            self.assertGreaterEqual(b.contrast(verified), 12)
            self.assertEqual(verified["events_sha256"], fingerprint(events.plan(profile)))
            for neg in (True, False):
                result = b.mark(b.reply(verified["records"], neg), verified)
                self.assertEqual(result["strict"], int(not neg))
                self.assertEqual(result["adjusted_points"], b.foil if neg else 100)

    def test_drift_does_not_pair(self):
        try:
            import hisgym.qualification as qualification
        except ModuleNotFoundError as exc:
            if exc.name != "hisgym.qualification":
                raise
            self.skipTest("package release only")
        left, right = p.pairs()[0]
        items = {
            s: dict(
                operations.describe("inpatients", s),
                family="inpatients",
                variant="default",
                stage="5" * 64,
                events_sha256="a" * 64,
                sql_digest="b" * 64,
            )
            for s in (left, right)
        }
        self.assertEqual(len(qualification.matches(items)), 1)
        for field in (
            "stage",
            "events_sha256",
            "sql_digest",
            "start",
            "task",
            "variant",
            "profile",
            "condition",
        ):
            changed = {left: items[left], right: dict(items[right], **{field: "2" * 64})}
            self.assertFalse(qualification.matches(changed), field)

    @unittest.skipUnless(runner, "needs the pinned pilot locally")
    def test_across_products_and_tamper(self):
        module = fake_driver()
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, "signal"):
            for a, b in p.pairs()[:2]:
                groups = []
                for name in (a, b):
                    results = []
                    for n, negative in enumerate((False, True, False)):
                        factory = p.factory(name, reference=True, driver=module)
                        dest = Path(tmp) / (name + str(n))
                        report = runner.bounded_episode(
                            factory,
                            None,
                            dest.with_suffix(".work"),
                            dest,
                            reference=True,
                            negative=negative,
                            max_steps=6,
                            time_limit=5,
                            expected_initial=None,
                            policy=None,
                        )
                        self.assertEqual(report["status"], "scored", report)
                        record = p.receipt(
                            dest, report, name, reference=True, negative=negative, driver=module
                        )
                        results.append(record)
                        (dest / "verifier.json").write_text(json.dumps(dict(record, events_sha256="0" * 64)))
                        with self.assertRaises(ValueError):
                            p.receipt(dest, report, name, reference=True, negative=negative, driver=module)
                    groups.append(results)
                self.assertEqual(p.verify_pair(*groups), groups[0][0]["stage"])
                for field in ("stage", "sql_digest", "events_sha256", "task", "basis", "score"):
                    altered = [*groups[1][:2], dict(groups[1][2], **{field: "other"})]
                    with self.assertRaises(ValueError):
                        p.verify_pair(groups[0], altered)
