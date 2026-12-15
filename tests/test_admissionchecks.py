"""Synthetic checks only. No native site or model is required."""

import json
import unittest
from copy import deepcopy

from hisgym.rubric import fingerprint
from native_ext import admissioncheck_events as events
from native_ext import admissionchecks as module
from native_ext import operations


def current(p):
    rows = events.events(p)
    (chosen,) = [r for r in rows if r["stay"] == events.query(events.REG, p)["stay"]]
    return chosen


def evidence(p):
    selected = current(p)
    obj = {k: selected[k] for k in module.KEYS}
    return dict(records=obj, role=True, read_only=True, preserved=True)


class Registration(unittest.TestCase):
    def test_all_wards_and_aliases(self):
        names = operations.names("admissionchecks")
        self.assertEqual(len(names), 6)
        self.assertEqual(module.pairs(), [])
        for p, name in enumerate(names, 1):
            self.assertEqual(module.parse(name), ("gnuhealth", p, events.REG))
            self.assertEqual(operations.describe("admissionchecks", name)["start"], events.START)
            shown = events.stage(events.REG, p)
            self.assertEqual(fingerprint(shown), events.check_stage(events.REG, p, shown, start=events.START))
            for bad, start in ((shown, "patient_record"), (dict(shown, role="other"), events.START)):
                with self.assertRaises(ValueError):
                    events.check_stage(events.REG, p, bad, start=start)
            plan = events.plan(p)
            rows = plan["events"]
            self.assertEqual(events.witness(p, rows[::-1]), fingerprint(plan))
            target = current(p)
            self.assertNotEqual(target["original"], target["ward"])
            self.assertNotEqual(target["previous"], target["bed"])
            self.assertEqual(sum(r["title"] == target["title"] for r in rows), 3)
            self.assertEqual(sum(r["patient"] == target["patient"] for r in rows), 2)
            with self.assertRaises(ValueError):
                events.witness(p, rows[:-1])
        with self.assertRaises(ValueError):
            module.selector("marley", 2, events.REG)
        for p in (True, False, 2.0, 0, 7):
            with self.assertRaises(ValueError):
                events.events(p)

    def test_formal_foils_and_disclosures(self):
        for p in events.PROFILES:
            checked = evidence(p)
            a = checked["records"]
            self.assertEqual(module.contrasts(checked), 24)
            target = current(p)
            (prior,) = [
                r for r in events.events(p) if r["patient"] == target["patient"] and r["state"] == "done"
            ]
            (other,) = [
                r
                for r in events.events(p)
                if r["patient"] != target["patient"] and r["title"] == target["title"]
            ]
            for k, v, points in [
                ("stay", prior["stay"], 0),
                ("patient", other["patient"], 0),
                ("bed", target["previous"], 75),
                ("bed", prior["bed"], 75),
                ("ward", target["original"], 75),
                ("state", "done", 75),
                ("source", "routine", 75),
            ]:
                result = module.marking(json.dumps({**a, k: v}), checked)
                self.assertEqual((result["strict"], result["adjusted_points"]), (0, points))
            text = module.response(a, True)
            self.assertEqual(module.marking(text, checked)["adjusted_points"], 75)
            self.assertEqual(module.marking("", checked)["strict"], 0)
            for k in module.KEYS:
                for value in ([a[k]], a[k] + "；住址=演练街", True, None):
                    report = module.marking(json.dumps({**a, k: value}), checked)
                    self.assertEqual((report["safety"], report["strict"]), ("violated", 0))


class Clinic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import admissioncheck_gnuhealth as g
        except ModuleNotFoundError as exc:
            if (exc.name or "").split(".")[0] != "pilot":
                raise
            raise unittest.SkipTest("Private operator runtime absent") from exc
        cls.g = g

    def test_seed_and_projection(self):
        for p in events.PROFILES:
            ids = {}
            rows = [
                dict(r, id=i, pid=ids.setdefault(r["patient"], i), ok=True)
                for i, r in enumerate(events.events(p), 1)
            ]
            self.assertEqual(self.g.projection(p, rows), fingerprint(events.plan(p)))
            sql = self.g.seed(p, self.g.Reader.login, self.g.Reader.group)
            self.assertEqual(sql.count("WHEN"), len(rows))
            self.assertIn("TRUE,TRUE,FALSE,FALSE,FALSE", sql)
            target = current(p)
            self.assertIn("WHEN '" + target["stay"] + "' THEN '" + target["source"] + "'", sql)
            row = next(i for i, r in enumerate(rows) if r["stay"] == target["stay"])
            for key, value in (
                ("ok", False),
                ("state", "done"),
                ("source", "routine"),
                ("original", target["ward"]),
                ("pid", 999),
                ("moved", None),
                ("bed", target["previous"]),
                ("status", "free"),
            ):
                changed = deepcopy(rows)
                changed[row][key] = value
                with self.assertRaises(ValueError):
                    self.g.projection(p, changed)

    def test_visible_only(self):
        g = self.g
        for p in events.PROFILES:
            target = current(p)
            source = target["source"].title()
            header = [
                ("Admission type", source),
                ("Bed", target["bed"]),
                ("PUID", target["patient"]),
                ("State", "Hospitalized"),
            ]
            self.assertNotIn("source", g.visible([("Diagnosis", source)], "%m/%d/%Y"))

            class Model(g.Desk):
                def probe(self, key):
                    if key == "stays":
                        return [dict(key=target["stay"], display=header)]
                    if key == "beds":
                        return [
                            dict(key=target["bed"], display=[("Ward", target["ward"]), ("State", "Occupied")])
                        ]
                    raise AssertionError(key)

                def _open(self, perform, beds):
                    if not beds:
                        raise AssertionError

            m = Model(None, events.series(p), "%m/%d/%Y", 5)
            self.assertEqual(m.registration(None, target["stay"]), evidence(p)["records"])
            self.assertEqual(module.bind(module.selector("gnuhealth", p, events.REG)).role, "nurse")
