"""Matched doctor observations. Tests use only synthetic data and widgets."""

import os
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

from hisgym.rubric import fingerprint
from native_ext import observation_events as e
from native_ext import observations as c


class MeasurementDesign(unittest.TestCase):
    def test_each_profile_needs_chart_and_clock(self):
        missing = []
        self.assertEqual(len(c.pairs()), 6)
        for p in range(1, 7):
            q = e.query(e.VITAL, p)
            rows = e.events(p)
            self.assertEqual(fingerprint(e.plan(p)), e.witness(p, rows[::-1]))
            attended = [r for r in rows if r["completed"] and r["stamp"].startswith(q["day"])]
            self.assertEqual(len(attended), 3)
            [r] = [r for r in attended if r["visit"] == q["target"]]
            self.assertEqual(sum(t["stamp"] == r["stamp"] for t in attended), 2)
            self.assertEqual(sum(t["patient"] == r["patient"] for t in attended), 2)
            self.assertEqual(r["respiratory_rate"], "0")
            [blank] = [k for k in e.UNITS if r[k] is None]
            missing.append(blank)
            for product in c.PRODUCTS:
                self.assertEqual(c.parse(c.selector(product, p, e.VITAL)), (product, p, e.VITAL))
        self.assertEqual(set(missing), set(e.UNITS) - {"respiratory_rate"})
        self.assertTrue(all(missing.count(k) == 2 for k in missing))

    def test_false_matches_are_rejected(self):
        for name in e.events(1)[0]:
            rows = e.events(1)
            rows[1][name] = "wrong"
            with self.assertRaises(ValueError):
                e.witness(1, rows)
        for p in (False, 7, 0, "6"):
            with self.assertRaises(ValueError):
                e.events(p)
        for s, start in ((dict(e.stage(e.VITAL, 1), role="nurse"), e.START), (e.stage(e.VITAL, 1), "opened")):
            with self.assertRaises(ValueError):
                e.check_stage(e.VITAL, 1, s, start=start)


def raw(g, profile):
    rows = g._inputs(profile)
    masters = {}
    for i, r in enumerate(rows):
        pid = 1 + sorted({x["patient"] for x in rows}).index(r["patient"])
        r.update(
            id=i + 1,
            pid=pid,
            party=9 + pid,
            puid=r["patient"],
            sid=1 + i % 3,
            valid=True,
            included=(
                r["state"] == "done"
                and (datetime.fromisoformat(r["stamp"]) + timedelta(hours=8)).date().isoformat()
                == e.query(e.VITAL, profile)["day"]
            ),
        )
        masters[r["patient"]] = dict(
            code=r["patient"], puid=r["puid"], dob=r["dob"], id=r["party"], pid=r["pid"]
        )
    return dict(visits=rows, masters=list(masters.values()))


class NativeReadings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import observation_gnuhealth as g
            from native_ext import observation_marley_worker as m
        except ModuleNotFoundError as exc:
            if exc.name != "pilot":
                raise
            raise unittest.SkipTest("Requires the pinned native pilot") from None
        cls.g, cls.m = g, m

    def test_two_independent_clocks_and_grades(self):
        g, m = self.g, self.m
        self.assertEqual(m.clinic.role_for(e.VITAL), "Nursing User")
        self.assertEqual(m.ROLE, "Physician")
        for p in range(1, 7):
            self.assertIn("CREATE TRIGGER", g.seed(p))
            projection = m.fixture(p)
            seal, answer = g._check(p, raw(g, p))
            self.assertEqual(seal, e.witness(p, m._observed(projection)))
            oracle = m.Oracle.__new__(m.Oracle)
            oracle.query = e.query(e.VITAL, p)
            oracle.offset = 480
            oracle.task = e.VITAL
            self.assertEqual(oracle.answer(projection), answer)
            self.assertEqual(answer["values"]["respiratory_rate"]["value"], "0")
            for product in c.PRODUCTS:
                name = c.selector(product, p, e.VITAL)
                b = c.bind(name)
                self.assertEqual(b.role, e.ROLE)
                station = c.factory(name, reference=True)(Path(), Path())
                self.assertEqual(station.operator.instruction(), e.instruction(e.VITAL, p))
                if product == "marley":
                    self.assertEqual(station.operator.role, "Physician")
                v = dict(records=answer, role=True, read_only=True, preserved=True)
                self.assertGreater(b.contrast(v), 10)
                for negative in (False, True):
                    mark = b.mark(b.reply(answer, negative), v)
                    self.assertEqual(mark["strict"], int(not negative))
                    self.assertEqual(mark["adjusted_points"], 75 if negative else 100)

    def test_link_status_measure_or_unit_drift(self):
        g, m = self.g, self.m
        for key in (
            "pid",
            "party",
            "puid",
            "department",
            "valid",
            "included",
            "stamp",
            "patient",
            "respiratory_rate",
        ):
            data = raw(g, 1)
            data["visits"][1][key] = None if key != "stamp" else "2028-05-14 00:00:00"
            with self.assertRaises((ValueError, RuntimeError)):
                g._check(1, data)
        for k, v in (
            ("temperature", "10.00 °F"),
            ("state", True),
            ("respiratory_rate", "18 breaths/min"),
            ("day", "2030-08-10"),
        ):
            data = m.fixture(1)
            data["rows"][0][k] = v
            with self.assertRaises((ValueError, RuntimeError)):
                e.witness(1, m._observed(data))

    def test_only_visible_vital_fields(self):
        m = self.m
        for p in range(1, 7):
            q = e.query(e.VITAL, p)
            page = m.Desk(Mock(), e.VITAL, q, m.DATE_STYLE, 0)
            rows = deepcopy(m.fixture(p)["rows"])
            page.routes = [page.base + "/" + r["code"] for r in rows]

            def open_row(route):
                yield from ()
                return dict(visit=route.split("/")[-1], state="Submitted")

            def field(route, key):
                yield from ()
                row = next(r for r in rows if r["code"] == route.split("/")[-1])
                value = row[key]
                if key in m.clinic.MEASURES and value is not None:
                    return m.clinic._measure(key, value)
                return value

            page.open_row = open_row
            page.field = field
            page.breadcrumb = Mock(return_value={"step": "list"})
            observed = list(page.reference())[-1]["record"]
            self.assertEqual(observed, self.g._check(p, raw(self.g, p))[1])
            next(r for r in rows if r["code"] == q["target"])["respiratory_rate"] = "2 breaths/min"
            self.assertNotEqual(observed, list(page.reference())[-1]["record"])

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium check")
    def test_paired_filter_requires_a_visible_document(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                page.route(
                    "**/*",
                    lambda route: route.fulfill(
                        body="""<html><body>
                    <div class="filter-tag">Temperature is not set</div>
                    <div class="list-row"><a href="/app/vital-signs/EVFEEDCAFE">EVFEEDCAFE</a></div>
                    </body></html>""",
                        content_type="text/html",
                    ),
                )
                page.goto("http://localhost/app/vital-signs")

                def probe():
                    return page.evaluate(
                        "script => new Function(script)('result','temperature')", self.m._FILTER
                    )

                self.assertEqual(probe()["value"], "EVFEEDCAFE")
                page.locator("a").evaluate("e=>e.hidden=true")
                self.assertIsNone(probe())
            finally:
                browser.close()
