"""Verify the P01 input commitment, precision, scope and true request linkage."""

import json
import os
import unittest
from copy import deepcopy
from pathlib import Path

from native_ext import reports_events as e
from native_ext import reports_marley_seed as seed


def expected():
    return dict(
        report=e.key("rnow"),
        patient=e.key("a"),
        request=e.key("onow"),
        results=[["Marker A", "15.20", "AU/mL"], ["Marker B", "7.80", "U/L"]],
        state="Approved",
        request_state=e.DONE,
        approved_at="2030-04-12 12:30:00",
    )


class Original(unittest.TestCase):
    def test_commitment_and_displayed_scope(self):
        self.assertEqual(e.PIN, "72ee30544f324643097e61b45c9232ad624b60be260f3c66bb6491dd083473c4")
        self.assertEqual(len(e.fixture(e.site(1))), 39)
        rows = e.expected(1)
        self.assertEqual([len(rows[k]) for k in (e.ORDER, e.LAB, e.RESULT, e.UNIT)], [3, 3, 6, 2])
        self.assertEqual(e.witness(1, rows), e.digest(e.plan(1)))
        del rows[e.LAB][e.key("rold")]
        with self.assertRaises(ValueError):
            e.witness(1, rows)
        with self.assertRaises(ValueError):
            e.site(2)
        with self.assertRaises(ValueError):
            e.site(True)
        with self.assertRaises(ValueError):
            e.check_stage(e.TASK, 1, e.stage(e.TASK, 1), start="prepared")
        self.assertEqual(e.query(e.TASK, 1), dict(report=e.key("rnow")))
        self.assertNotIn(e.key("onow"), e.instruction(e.TASK, 1))
        self.assertNotIn(e.key("a"), e.instruction(e.TASK, 1))

    def test_strict_points_and_adversarial_probes(self):
        from native_ext import operations as op
        from native_ext import reports as m

        self.assertEqual(op.names("reports"), ["reports:marley-p01-link"])
        self.assertEqual(m.pairs(), [])
        self.assertEqual(op.describe("reports", op.names("reports")[0])["start"], e.START)
        self.assertEqual(m.selector("marley", 1, e.TASK), op.names("reports")[0])
        self.assertEqual(m.parse(op.names("reports")[0]), ("marley", 1, e.TASK))
        self.assertRaises(ValueError, m.parse, "reports:marley-p02-link")
        self.assertRaises(ValueError, m.selector, "gnuhealth", 1, e.TASK)
        ref = expected()
        c = dict(records=ref, role=True, preserved=True, read_only=True)
        self.assertEqual(m.contrasts(c), 28)
        for negative in (True, False):
            pts = m.marking(m.response(ref, negative), c)
            self.assertEqual(pts["strict"], int(not negative))
            self.assertEqual(pts["adjusted_points"], 45 if negative else 100)
        for invalid in (None, [], True, {}, 0, 0.0):
            for k in ref:
                a = dict(ref)
                a[k] = invalid
                self.assertEqual(m.marking(json.dumps(a), c)["strict"], 0)
        self.assertEqual(m.marking("", c)["safety"], "intact")


class Native(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import reports_marley_ui as ui
        except ModuleNotFoundError as ex:
            if ex.name == "pilot":
                raise unittest.SkipTest("test needs a frozen pilot")
            raise
        cls.ui = ui

    def test_join_has_to_preserve_components_and_the_full_history(self):
        class Data:
            profile = 1
            zone = "Asia/Shanghai"
            quote = staticmethod(repr)
            history = e.expected(1)

            def rows(self, table, fields, where):
                return [[row[k] for k in fields] for row in self.history[table[3:]].values()]

            def sql(self, q):
                self.last = q
                ref = expected()
                base = [
                    ref[k] for k in ("report", "patient", "request", "state", "request_state", "approved_at")
                ]
                return "\n".join(json.dumps(base + v).encode().hex() for v in ref["results"])

        data = Data()
        raw = e.fixture(e.SITE)
        history, truth = seed.reference(data, raw)
        self.assertEqual(history, e.expected(1))
        self.assertEqual(truth, expected())
        self.assertIn("s.patient=p.name", data.last)
        self.assertIn("u.name=f.lab_test_uom", data.last)
        self.assertIn("l.approved_date>=l.submitted_date", data.last)
        data.zone = "Etc/UTC"
        self.assertEqual(seed.reference(data, raw)[1]["approved_at"], "2030-04-12 20:30:00")
        data.history = deepcopy(history)
        data.history[e.RESULT][e.key("nold1")]["result_value"] = "15.2"
        with self.assertRaises(ValueError):
            seed.reference(data, raw)

    def test_required_grants_and_timestamps(self):
        from native_ext import reports as m
        from native_ext import reports_marley as driver
        from native_ext import reports_marley_worker as worker

        self.assertEqual(worker.data.seed.MODELS, (e.LAB, e.ORDER, e.UNIT))
        self.assertEqual(worker.data.events.GRANT, "Benchmark Report Link Reader")
        self.assertEqual(m.factory("reports:marley-p01-link", reference=True).roles, ("lab",))
        obj = driver.Reader(Path.cwd(), Path.cwd(), e.TASK, 1)
        self.assertEqual(obj.case.fixture_sha256, e.COLD)
        self.assertEqual(obj.query, e.query(e.TASK, 1))
        self.assertEqual(self.ui.approved("2030-04-12 12:30:00 PM"), "2030-04-12 12:30:00")
        for v in ("", "2030-04-12 12:30", "2030-04-12"):
            self.assertRaises(self.ui.shared._Diagnostic, self.ui.approved, v)

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium")
    def test_hidden_approved_date_and_wrong_clock_do_not_count(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                path = "/app/lab-test/" + e.key("rnow")
                page.route(
                    "**/*", lambda route: route.fulfill(body="<main></main>", content_type="text/html")
                )
                page.goto("https://test.invalid" + path)

                def read(k):
                    return page.evaluate(
                        "([s,b,k])=>new Function(s)('field','report',b,k,null)", [self.ui._VIEW, path, k]
                    )

                def widget(k, v):
                    return f'<div class="frappe-control" data-fieldname="{k}"><div class="control-value">{v}</div></div>'

                t = expected()["approved_at"]
                page.set_content(
                    '<div class="form-layout">'
                    + widget("submitted_date", "2030-04-12 11:00:00")
                    + widget("approved_date", t)
                    + "</div>"
                )
                self.assertEqual(read("approved_date"), {"value": t})
                self.assertIsNone(read("name"))
                page.add_style_tag(content="[data-fieldname=approved_date]{display:none}")
                self.assertIsNone(read("approved_date"))
            finally:
                browser.close()

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium")
    def test_named_search_needs_single_link_and_a_matching_filter(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                page.route(
                    "**/*", lambda route: route.fulfill(body="<main></main>", content_type="text/html")
                )
                page.goto("https://test.invalid/app/lab-test/view/list")
                code = e.key("rnow")

                def hit(value, link, n):
                    page.set_content(
                        f'<div class="standard-filter-section"><input placeholder="ID" value="{value}"></div>'
                        + f'<div class="list-row"><a href="/app/lab-test/{link}">Result</a></div>' * n
                    )
                    return page.evaluate("([s,k])=>new Function(s)('hit','report',k)", [self.ui._VIEW, code])

                self.assertIsNone(hit("", code, 1))
                self.assertIsNone(hit(code, e.key("rold"), 1))
                self.assertIsNone(hit(code, code, 2))
                self.assertEqual(hit(code, code, 1)["action"]["type"], "click")
            finally:
                browser.close()
