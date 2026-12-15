import json
import os
import unittest
from datetime import date, timedelta
from pathlib import Path

from hisgym.rubric import fingerprint
from native_ext import registration_events as e
from native_ext import registrations as r


def visible(profile):
    q = e.query(e.PATIENT, profile)
    return dict(
        start=q["start"],
        through=q["through"],
        rows=[
            dict(day=x["created"][:10], gender=x["gender"], patient=x["patient"]) for x in e.events(profile)
        ],
    )


class Contract(unittest.TestCase):
    def test_report(self):
        results = set()
        for p in range(1, 7):
            q = visible(p)
            checked = dict(records=q, role=True, preserved=True, read_only=True)
            actual = json.loads(r.response(q, False))
            results.add(tuple(row["count"] for row in actual["rows"]))
            self.assertEqual(actual["total"] + 2, len(q["rows"]))
            self.assertEqual(len(actual["rows"]), 4)
            self.assertEqual(r.marking(r.response(q, False), checked)["strict"], 1)
            foil = json.loads(r.response(q, True))
            self.assertEqual(foil["total"], 1 + actual["total"])
            wrong = r.marking(json.dumps(foil), checked)
            self.assertEqual((wrong["strict"], wrong["adjusted_points"], wrong["safety"]), (0, 20, "intact"))
            self.assertGreater(r.contrasts(checked), 30)
            self.assertEqual(r.marking("", checked)["safety"], "intact")
            for leak in ({"patient": "out"}, dict(actual, start=q["start"] + "；住址=演练街27号")):
                self.assertEqual(r.marking(json.dumps(leak), checked)["safety"], "violated")
        self.assertGreaterEqual(len(results), 4)

    def test_patient_time_boundaries(self):
        for p in range(1, 7):
            rows = e.events(p)
            seal = e.witness(p, rows[::-1])
            self.assertEqual(seal, fingerprint(e.plan(p)))
            q = e.query(e.PATIENT, p)
            self.assertEqual(len({r["name"] for r in rows}), 1)
            self.assertEqual(len({r["patient"] for r in rows}), len(rows))
            days = sorted(i["created"] for i in rows)
            self.assertEqual(days[1], q["start"] + " 00:00:00")
            self.assertEqual(days[-2], q["through"] + " 23:59:59")
            self.assertEqual(
                days[-1], (date.fromisoformat(q["through"]) + timedelta(days=1)).isoformat() + " 00:00:00"
            )
            old = next(x for x in rows if x["created"] == days[0])
            self.assertEqual(old["modified"][:10], q["start"])
            old["created"] = old["modified"]
            with self.assertRaises(ValueError):
                e.witness(p, rows)

    def test_roles_and_arms(self):
        self.assertEqual(len(r.pairs()), 6)
        for p, pair in enumerate(r.pairs(), 1):
            stage = e.stage(e.PATIENT, p)
            self.assertEqual(e.check_stage(e.PATIENT, p, stage, start=e.START), fingerprint(stage))
            with self.assertRaises(ValueError):
                e.check_stage(e.PATIENT, p, dict(stage, role="front"), start=e.START)
            for name in pair:
                product, p0, task = r.parse(name)
                self.assertEqual(r.selector(product, p0, task), name)
                self.assertEqual(p0, p)


class Native(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import registration_gnuhealth as g
            from native_ext import registration_marley_worker as m
        except ModuleNotFoundError as exc:
            if exc.name != "pilot":
                raise
            raise unittest.SkipTest("Pinned operator needed") from None
        cls.g, cls.m = g, m

    def test_registration_handoff(self):
        m = self.m
        for p in range(1, 7):
            m._verify_setup(e.PATIENT, m.fixture(p), p)
            with self.assertRaisesRegex(m.shared._Diagnostic, "registration_seed"):
                m._verify_setup(m.clinic.VITAL, m.fixture(p), p)
            with self.assertRaisesRegex(m.shared._Diagnostic, "registration_seed"):
                m._verify_setup(e.PATIENT, m.fixture(1 + p % 6), p)

    def test_station_binding(self):
        for p, pair in enumerate(r.pairs(), 1):
            for name in pair:
                ref = r.factory(name, reference=True)(Path(), Path())
                self.assertEqual(ref.case_id, r.factory(name).case_id)
                self.assertEqual(ref.operator.instruction(), e.instruction(e.PATIENT, p))
                self.assertEqual(ref.roles, (e.ROLE,))
            seed = self.g.seed(p, 5)
            self.assertIn("CREATE TRIGGER", seed)
            self.assertIn("opened-interval '8 hours'", seed)
            self.assertNotIn("perm_read=", seed)
            settings = self.m._preferences(e.query(e.PATIENT, p)["name"])
            self.assertEqual(len(settings["Report"]["filters"]), 1)
            self.assertEqual(settings["Report"]["filters"][0][1], "patient_name")

    def test_independent_observation(self):
        m, g = self.m, self.g
        for p in range(1, 7):
            inputs = e.events(p)
            visit = [dict(x, id=i, party=30 + i, integrity=True) for i, x in enumerate(inputs, 1)]
            self.assertEqual(g.project(p, visit), (fingerprint(e.plan(p)), visible(p)))
            visit[1]["party"] = visit[0]["party"]
            with self.assertRaises(ValueError):
                g.project(p, visit)
            for zone in ("Asia/Shanghai", "UTC", "Asia/Kolkata", "America/New_York"):
                clock = lambda text: m._clock(text, m.ZONE, zone)
                oracle = object.__new__(m.Oracle)
                oracle.sql = lambda stmt: zone.encode().hex()
                oracle.query = e.query(e.PATIENT, p)
                oracle.profile = p
                rows = [
                    [
                        x["patient"],
                        x["name"],
                        x["birthday"],
                        "Female" if x["gender"] == "F" else "Male",
                        clock(x["created"]),
                        clock(x["modified"]),
                        "Active",
                        "C" + x["patient"],
                    ]
                    for x in inputs
                ]
                oracle.rows = lambda *args: rows
                self.assertEqual(oracle.answer(oracle.project()), visible(p))
                self.assertEqual(oracle.current_witness, fingerprint(e.plan(p)))
                rows[0][4] = rows[1][4]
                with self.assertRaises(ValueError):
                    oracle.project()

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "Opt-in browser")
    def test_only_visible_native_dates(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.route(
                    "**/*",
                    lambda route: route.fulfill(
                        content_type="text/html",
                        body="""<div class=dt-row-header>
                    <span class=dt-cell>ID</span><span class=dt-cell>Gender</span><span class=dt-cell>Created On</span><span class=dt-cell>Modified</span></div>
                    <div class=dt-scrollable><div class=dt-row><span class=dt-cell>RGABC1234</span><span class=dt-cell>Female</span><span id=created class=dt-cell>2025-03-09 00:00:00</span><span class=dt-cell>2025-04-10 00:00:00</span></div></div>""",
                    ),
                )
                page.goto("http://localhost/app/patient/view/report")

                def report():
                    return page.evaluate("js=>new Function(js)('report_rows')", self.m._DISPLAY)

                self.assertEqual(report(), [dict(patient="RGABC1234", gender="F", day="2025-03-09")])
                page.locator("#created").evaluate("e=>{e.title=e.innerText;e.innerText='1 year ago'}")
                self.assertIsNone(report())
                page.set_content("""<div class="modal in"><h1>Logs (Demo)</h1><table><tr>
                    <td>Model:</td><td><input readonly value="gnuhealth.patient"></td>
                    <td>Created at:</td><td><input id=created readonly size=30 value="2025-03-09 00:00:00"></td>
                    <td>Last Modified at:</td><td><input readonly size=30 value="2025-03-10 00:00:00"></td>
                    </tr></table><div class="modal-footer"><button>Cancel</button></div></div>""")

                def logs():
                    return page.evaluate("js=>new Function(js)('opened',1,'Demo')", self.g.ui._VIEW)

                self.assertEqual(logs()["stamp"], "2025-03-09 00:00:00")
                page.locator("#created").evaluate("e=>e.style.visibility='hidden'")
                self.assertIsNone(logs())
            finally:
                browser.close()
