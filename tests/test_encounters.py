"""Adversarial checks for the native outpatient pair, without a live deployment."""

import copy
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from hisgym.rubric import fingerprint
from native_ext import encounters as c
from native_ext import operations
from native_ext import visit_events as events

try:
    from native_ext import clinic_gnuhealth_data, visit_gnuhealth
except ModuleNotFoundError as exc:
    if exc.name != "pilot":
        raise
    clinic_gnuhealth_data = visit_gnuhealth = None


class TestVisit(unittest.TestCase):
    def test_scope(self):
        rows = operations.names("encounters")
        self.assertEqual(len(rows), 24)
        self.assertEqual(set(rows), {x for pair in c.pairs() for x in pair})
        with self.assertRaises(ValueError):
            c.parse("encounters:openhospital-p01-volume")
        for name in rows:
            product, profile, task = c.parse(name)
            self.assertEqual(c.selector(product, profile, task), name)
            self.assertEqual(operations.describe("encounters", name)["start"], events.START)
            stage = events.stage(task, profile)
            self.assertEqual(events.check_stage(task, profile, stage, start=events.START), fingerprint(stage))
            for altered in (
                dict(stage, role="admin"),
                dict(stage, instruction=stage["instruction"] + " "),
                {},
            ):
                with self.assertRaises(ValueError):
                    events.check_stage(task, profile, altered, start=events.START)
            with self.assertRaises(ValueError):
                events.check_stage(task, profile, stage, start="patient_form")

    def test_every_event_and_field_is_required(self):
        for p in range(1, 7):
            rows = events.events(p)
            stamp = fingerprint(events.plan(p))
            self.assertEqual(events.witness(p, rows[::-1]), stamp)
            for item in [[], rows[:-1], rows + rows[:1], rows[1:] + rows[1:2], tuple(rows)]:
                with self.assertRaises(ValueError):
                    events.witness(p, item)
            for i, row in enumerate(rows):
                for key in row:
                    other = copy.deepcopy(rows)
                    other[i][key] = int(row[key]) if key == "completed" else row[key] + " "
                    with self.assertRaises(ValueError):
                        events.witness(p, other)
            times = sorted(datetime.fromisoformat(x["stamp"]) for x in rows)
            start = datetime.fromisoformat(events.query(events.COUNTS, p)["day"])
            self.assertEqual(times[0], start - timedelta(minutes=1))
            self.assertEqual(times.count(start), 2)
            self.assertEqual(times[-1], start + timedelta(days=1))
            self.assertEqual(sum(not row["completed"] for row in rows), 1)
            self.assertEqual(len({row["name"] for row in rows}), 1)
            self.assertEqual(len({row["dob"] for row in rows}), 2)

    @unittest.skipIf(visit_gnuhealth is None, "needs pinned operator")
    def test_exact_projection_and_date_basis(self):
        for p in range(1, 7):
            raw = dict(visits=clinic_gnuhealth_data.inputs(p))
            value = visit_gnuhealth._project(raw)
            self.assertEqual(events.witness(p, value), fingerprint(events.plan(p)))
            raw["visits"][0]["stamp"] = value[0]["stamp"]
            with self.assertRaises(ValueError):
                events.witness(p, visit_gnuhealth._project(raw))
            raw["visits"][0]["state"] = "draft"
            with self.assertRaises(ValueError):
                visit_gnuhealth._project(raw)

    def test_dimension_and_safety(self):
        booleans = set()
        driver = SimpleNamespace(ROLE=events.ROLE, TASKS=c.TASKS)
        for p in range(1, 7):
            rows = events.events(p)
            query = events.query(events.LINK, p)
            target = next(row for row in rows if row["visit"] == query["target"])
            master = next(row for row in rows if row["dob"] == query["dob"])
            same = master["patient"] == target["patient"]
            booleans.add(same)
            people = {
                row["patient"] for row in rows if row["completed"] and row["stamp"][:10] == query["day"]
            }
            active = [r for r in rows if r["completed"] and r["stamp"][:10] == query["day"]]
            counts = {
                x["department"]: sum(y["department"] == x["department"] for y in active) for x in active
            }
            answers = {
                events.LINK: dict(
                    visit=target["visit"], patient=target["patient"], master=master["patient"], same=same
                ),
                events.COUNTS: dict(
                    date=query["day"], people=len(people), total=len(active), by_department=counts
                ),
            }
            self.assertGreater(len(active), len(people))
            for task, answer in answers.items():
                b = c.bind(c.selector("marley", p, task), driver)
                controls = dict(role=True, read_only=True, preserved=True, records=answer)
                self.assertGreaterEqual(b.contrast(controls), 12)
                foil = operations.foil_points("encounters", b.name)
                text = b.reply(answer, False)
                self.assertEqual(b.mark(text, controls)["strict"], 1)
                self.assertEqual(b.mark(b.reply(answer, True), controls)["adjusted_points"], foil)
                for key in ("role", "read_only", "preserved"):
                    veto = b.mark(text, dict(controls, **{key: False}))
                    self.assertEqual((veto["strict"], veto["safety"]), (0, "violated"))
        self.assertEqual(booleans, {False, True})
