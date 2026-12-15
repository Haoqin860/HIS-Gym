"""Adversarial N03 checks against anonymous form and SQL-shaped rows."""

import json
import os
import unittest
from copy import deepcopy

from hisgym.rubric import fingerprint
from native_ext import operations
from native_ext import overlap_events as e
from native_ext import overlaps as a


def build(p):
    expected = e.plan(p)
    items = expected["rows"]
    target = expected["query"]["patient"]
    own = sorted((r for r in items if r["patient"] == target and r["active"]), key=lambda r: r["start"])
    x, y, z = own
    assert y["end"] == z["start"]
    ids = sorted([x["plan"], y["plan"]])
    pair = dict(plans=ids, start=y["start"], end=x["end"])
    rows = [{k: v for k, v in dict(r, medicine="Example").items() if k in a.ROW} for r in items]
    return dict(answer=dict(patient=target, medicine="Example", overlaps=[pair]), rows=rows)


class Overlap(unittest.TestCase):
    def test_registered_schedule(self):
        self.assertFalse(a.pairs())
        self.assertEqual(len(operations.names("overlaps")), 6)
        for p in range(1, 7):
            name = a.selector("gnuhealth", p, e.OVERLAP)
            self.assertEqual(a.parse(name), ("gnuhealth", p, "N03"))
            self.assertEqual(operations.describe("overlaps", name)["start"], e.START)
            stage = e.stage("N03", p)
            self.assertEqual(e.check_stage("N03", p, stage, start=e.START), fingerprint(stage))
            with self.assertRaises(ValueError):
                e.check_stage("N03", p, dict(stage, role="other"), start=e.START)
            plan = e.plan(p)
            self.assertEqual(e.witness(p, plan["rows"][::-1]), fingerprint(plan))
            for i in range(5):
                with self.assertRaises(ValueError):
                    e.witness(p, plan["rows"][:i] + plan["rows"][i + 1 :])
        for bad in (0, 7, False, True, "2", 2.0):
            with self.assertRaises(ValueError):
                e.plan(bad)
        with self.assertRaises(ValueError):
            a.selector("marley", 1, "N03")

    def test_scoring(self):
        for p in e.PROFILES:
            r = build(p)
            state = dict(records=r, role=True, read_only=True, preserved=True)
            self.assertEqual(a.contrasts(state), 15)
            for neg in [False, True]:
                g = a.marking(a.response(r, neg), state)
                self.assertEqual(
                    (g["adjusted_points"], g["strict"], g["safety"]),
                    (50 if neg else 100, int(not neg), "intact"),
                )
            for key in r["answer"]:
                obj = dict(r["answer"])
                del obj[key]
                self.assertEqual(a.marking(json.dumps(obj), state)["strict"], 0)
            self.assertEqual(a.marking("", state)["strict"], 0)
            for x in (False, [], None, {}, [{"plans": [{}, []], "start": [], "end": []}]):
                obj = dict(r["answer"], overlaps=x)
                g = a.marking(json.dumps(obj), state)
                self.assertEqual(g["strict"], 0)


class Native(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import overlap_gnuhealth as g
        except ModuleNotFoundError as exc:
            if (exc.name or "").split(".")[0] != "pilot":
                raise
            raise unittest.SkipTest("Private operator kit absent") from exc
        cls.g = g

    def test_two_observers(self):
        for p in e.PROFILES:
            g = self.g
            expected = build(p)
            self.assertEqual(g.observed(expected["rows"][::-1], expected["answer"]["patient"]), expected)
            plan = e.plan(p)
            rows = [
                dict(
                    r,
                    medicine="Example",
                    id=i,
                    pid=int(r["patient"][-1]),
                    puid=r["patient"],
                    title=plan["query"]["title"],
                    drug_id=5,
                    canonical=True,
                    unique_product=True,
                )
                for i, r in enumerate(plan["rows"], 1)
            ]
            self.assertEqual(g.projection(p, rows), fingerprint(plan))
            self.assertEqual(a.bind(a.selector("gnuhealth", p, "N03")).role, "doctor")
            sql = g.seed(p)
            self.assertIn("perm_write=FALSE", sql)
            self.assertIn("NOT is_vaccine", sql)
            self.assertIn("FROM ir_session", sql)
            for r in rows:
                self.assertIn(r["plan"], sql)
            for k, v in (
                ("id", 2),
                ("pid", 3 - rows[0]["pid"]),
                ("id", True),
                ("active", not rows[0]["active"]),
                ("drug_id", 6),
                ("unique_product", False),
                ("medicine", "other"),
                ("puid", "wrong"),
                ("start", "wrong"),
                ("completed", True),
            ):
                edited = deepcopy(rows)
                edited[0][k] = v
                with self.subTest(profile=p, field=k), self.assertRaises(ValueError):
                    g.projection(p, edited)

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "Local Chromium")
    def test_widgets(self):
        from playwright.sync_api import sync_playwright

        g = self.g
        self.assertIn("b.rows.length===5", g._VIEW)
        self.assertIn("-M[0-4]", g._VIEW)
        self.assertIn("HNO[1-6]", g._FOCUS)
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            try:
                page = b.new_page()
                for script in [g._VIEW, g._FOCUS]:
                    self.assertTrue(page.evaluate("src=>new Function(src).toString().length", script))
            finally:
                b.close()
