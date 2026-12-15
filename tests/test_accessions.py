"""A completion stamp and two original results, tethered to a real request list."""

import copy
import json
import os
import unittest

from native_ext import accession_events as events
from native_ext import accessions as m
from native_ext import operations as op


def sample(p):
    plan = events.plan(p)
    return [
        dict(
            id=n + 3,
            oid=n + 13,
            status="done",
            progress="tested",
            title=plan["title"],
            linked=True,
            result=" | ".join(" ".join(item) for item in x["results"]),
            request_date=x["ordered"],
            **{k: v for k, v in x.items() if k != "results"},
        )
        for n, x in enumerate(plan["records"])
    ]


class Accessions(unittest.TestCase):
    def test_planned_history(self):
        self.assertEqual(len(op.names("accessions")), 6)
        self.assertEqual(m.pairs(), [])
        for p in events.PROFILES:
            name = m.selector("gnuhealth", p, events.TASK)
            self.assertEqual(m.parse(name), ("gnuhealth", p, events.TASK))
            self.assertEqual(op.describe("accessions", name)["start"], events.START)
            rows = sample(p)
            prior, now, other = rows[:3]
            self.assertEqual(prior["patient"], now["patient"])
            self.assertEqual(prior["test"], now["test"])
            self.assertNotEqual(prior["request"], now["request"])
            self.assertEqual(other["title"], now["title"])
            self.assertNotEqual(other["patient"], now["patient"])
            self.assertNotEqual(now["analysis"], now["finished"])
            self.assertEqual(now["analysis"][:10] != now["finished"][:10], bool(p % 2))
            self.assertNotIn(now["request"], events.instruction(events.TASK, p))
            self.assertRaises(
                ValueError, events.check_stage, events.TASK, p, {"role": "lab"}, start=events.START
            )
            self.assertRaises(ValueError, m.selector, "marley", p, events.TASK)
            self.assertRaises(ValueError, m.parse, name.replace("origin", "link"))

    @staticmethod
    def load():
        try:
            from native_ext import accession_gnuhealth as g

            return g
        except ModuleNotFoundError as exc:
            if exc.name == "pilot":
                raise unittest.SkipTest("requires private adapter")
            raise

    def test_no_unseen_credit_and_regrade(self):
        g = self.load()
        for p in events.PROFILES:
            rows = sample(p)
            ref = g.projection(rows, p)
            report = m.response(ref, False)
            self.assertEqual(json.loads(report)["results"], sorted(events.plan(p)["records"][1]["results"]))
            frame = {"sha256": "c" * 64, "visible": [ref["request"]]}
            checked = dict(records=ref, trace=[frame], role=True, read_only=True, preserved=True)
            self.assertEqual(m.contrasts(checked), 29)
            self.assertEqual(m.marking(report, checked)["strict"], 1)
            for bad in (None, [rows[0]["request"]], [rows[2]["request"]]):
                self.assertEqual(
                    m.marking(report, dict(checked, trace=[dict(frame, visible=bad)]))["strict"], 0
                )
            self.assertRaises(ValueError, m.observations, [frame], [])
            self.assertRaises(ValueError, m.observations, [frame], [dict(frame, sha256="f" * 64)])
            self.assertRaises(ValueError, m.observations, [dict(frame, visible=["bad"])])
            for key in ("analysis", "ordered"):
                t = m.marking(json.dumps(dict(ref, finished_at=rows[1][key])), checked)
                self.assertEqual(t["adjusted_points"], 75)
            t = m.marking(json.dumps(dict(ref, approved_at=ref["finished_at"])), checked)
            self.assertEqual(t["safety"], "violated")
            self.assertEqual(m.marking(m.response(ref, True), checked)["adjusted_points"], 45)
            for field in ref:
                for x in ({}, False, None, [ref[field]], "0123；住址=演练地点"):
                    self.assertEqual(m.marking(json.dumps(dict(ref, **{field: x})), checked)["strict"], 0)

    def test_snapshot_rebuild_and_grants(self):
        g = self.load()
        for p in events.PROFILES:
            a = sample(p)
            self.assertEqual(g.projection(a, p), g.projection(a[::-1], p))
            self.assertEqual(
                m.factory(m.selector("gnuhealth", p, events.TASK), reference=True).roles, ("lab",)
            )
            sql = g.seed(p)
            for s in ("gnuhealth_patient_lab_test", "gnuhealth_lab(", "s017_attempts", "perm_write=FALSE"):
                self.assertIn(s, sql)
            self.assertNotIn("INSERT INTO res_user", sql)
            self.assertRaises(ValueError, g.projection, a[1:], p)
            for key in a[0]:
                if key in ("ordered", "analysis", "finished"):
                    value = "2001-01-01 12:12:12"
                elif key in ("id", "oid"):
                    value = a[3][key]
                elif key == "linked":
                    value = False
                else:
                    value = "altered"
                x = copy.deepcopy(a)
                x[1][key] = value
                self.assertRaises(ValueError, g.projection, x, p)

    def test_rendered_completion_stamps_and_original_precision(self):
        g = self.load()
        for p in events.PROFILES:
            a = sample(p)[1]
            fields = {}
            display = [
                ["Order:", f"{int(a['request']):,}"],
                ["Request Date:", a["ordered"]],
                ["Analysis Date:", a["analysis"]],
                ["Results:", a["result"]],
                ["State:", "Done"],
                ["Test Type:", a["test"]],
            ]
            g.ui.inspect(display, fields, "%m/%d/%Y")
            self.assertNotIn("finished_at", fields)
            self.assertEqual(fields["request"], a["request"])
            self.assertEqual(fields["results"], events.plan(p)["records"][1]["results"])
            for label in ("Validated on:", "Last modified:", "Signed:", "Created at:"):
                g.ui.inspect([(label, a["finished"])], fields, "%m/%d/%Y")
                self.assertNotIn("finished_at", fields)
            g.ui.inspect([("Finished on:", a["finished"])], fields, "%m/%d/%Y")
            self.assertEqual(fields["finished_at"], a["finished"])
            self.assertRaises(
                g.ui.EpisodeError, g.ui.inspect, [("Finished on:", a["analysis"])], fields, "%m/%d/%Y"
            )
            self.assertIsNone(g.ui.finished("2030-02-30 12:12:12", "%m/%d/%Y"))
            self.assertIsNone(g.ui.finished("2030-02-12 12:12", "%m/%d/%Y"))

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium")
    def test_order_visibility_and_doctype(self):
        from playwright.sync_api import sync_playwright

        ui = self.load().ui
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                html = (
                    '<main id="tabs"><div class="navbar-header"><a class="navbar-brand dropdown-toggle">Lab Test Requests</a></div>'
                    '<div class="filter-box"><input placeholder="Search"></div><table><tbody><tr>'
                    '<td data-title="Order:">523,447</td><td data-title="Source name:">Case Twin</td>'
                    '<td data-title="Test Type:">Assay 12AC</td><td data-title="State:">Tested</td></tr></tbody></table></main>'
                )

                def read(h):
                    page.set_content(h)
                    return page.evaluate("s=>new Function(s)('rows')", ui._PANEL)

                self.assertEqual(read(html), [dict(request="523447", state="Tested", test="Assay 12AC")])
                for orig, alt in (
                    ("523,447", "<b hidden>523,447</b>"),
                    ("Lab Test Requests", "Lab Results"),
                    ("Tested", "Ordered"),
                    ("Case Twin", "Unknown"),
                    ("Assay 12AC", "<span hidden>Assay 12AC</span>"),
                ):
                    self.assertIsNone(read(html.replace(orig, alt)))
                self.assertIsNone(
                    read(html + "<aside style='position:fixed;inset:0;background:white'></aside>")
                )
            finally:
                browser.close()
