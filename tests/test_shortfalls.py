"""An ID from a log with the wrong selected row is never item evidence."""

import copy
import json
import os
import unittest

from native_ext import operations as op
from native_ext import shortfall_events as e
from native_ext import shortfalls as m


def cohort(p):
    obj = e.plan(p)
    k = obj["query"]["series"]
    cases = []
    reports = []
    for row in obj["rows"]:
        n = row["source"]
        tid = row["rank"]
        body = dict(
            id=100 + row["item"],
            test=("CEA", "CBC")[tid],
            tid=tid + 3,
            request=row["group"],
            pid=50 + n,
            code=k + "-P" + str(n),
            patient="Synthetic Audit " + str(n),
            date=obj["date"] + " 09:00:00",
            state=row["status"],
            ok=True,
            marker=k + "-L" + str(row["item"]),
            rank=tid,
        )
        cases.append(body)
        if row["status"] == "tested":
            report = {a: body[a] for a in ("test", "tid", "request", "pid", "patient", "date", "ok")}
            reports.append(
                dict(report, id=row["item"] + 30, state="done", name=k + "-RESULT-" + str(row["group"]))
            )
    return cases, reports


def delivered(ref):
    rows = [x[:4] for x in ref["orders"]]
    views = []
    for x in ref["orders"]:
        views.extend(
            [dict(kind="orders", rows=rows, selected=x[:4]), dict(kind="menu"), dict(kind="log", id=x[4])]
        )
    views.append(dict(kind="reports", rows=ref["reports"], selected=None))
    return [dict(sha256=f"{n:064x}", visible=x) for n, x in enumerate(views)]


class MissingTest(unittest.TestCase):
    def setUp(self):
        try:
            from native_ext import shortfall_gnuhealth as reader
        except ModuleNotFoundError as exc:
            if exc.name != "pilot":
                raise
            self.skipTest("requires pinned pilot")
        self.reader = reader

    def test_scope_and_guards(self):
        self.assertEqual(len(op.names("shortfalls")), 6)
        self.assertEqual(m.pairs(), [])
        for p in e.PROFILES:
            name = m.selector("gnuhealth", p, "N02")
            self.assertEqual(m.parse(name), ("gnuhealth", p, "N02"))
            self.assertEqual(op.describe("shortfalls", name)["start"], e.START)
            self.assertEqual(m.factory(name, reference=True).roles, ("lab",))
            self.assertEqual(
                e.check_stage("N02", p, e.stage("N02", p), start=e.START), m.fingerprint(e.stage("N02", p))
            )
            self.assertRaises(
                ValueError, e.check_stage, "N02", p, dict(e.stage("N02", p), role="doctor"), start=e.START
            )
            sql = self.reader.seed(p)
            self.assertIn("s017_attempts", sql)
            self.assertIn("perm_write=FALSE", sql)
            self.assertNotIn("INSERT INTO res_user", sql)
            self.assertIn("gnuhealth_patient_lab_test", sql)
        self.assertRaises(ValueError, m.parse, "shortfalls:gnuhealth-p07-missing")
        self.assertRaises(ValueError, m.selector, "marley", 1, "N02")

    def test_independent_authorized_and_foil(self):
        ids, tests = [], []
        for p in e.PROFILES:
            a, b = cohort(p)
            ref = self.reader.projection(a, b, p)
            checked = dict(records=ref, trace=delivered(ref), role=True, preserved=True, read_only=True)
            self.assertEqual(m.contrasts(checked), 13)
            good = m.response(ref, False)
            ids.append(json.loads(good)["missing"][0])
            tests.append(next(row["test"] for row in a[:2] if row["state"] == "ordered"))
            self.assertEqual(m.marking(good, checked)["strict"], 1)
            self.assertEqual(m.marking(m.response(ref, True), checked)["strict"], 0)
            self.assertEqual(m.marking(good, dict(checked, trace=[]))["adjusted_points"], 0)
            for field in ("request", "patient", "test", "state", "date", "name", "tid", "pid", "ok"):
                damaged = copy.deepcopy(b)
                damaged[0][field] = None
                self.assertRaises(ValueError, self.reader.projection, a, damaged, p)
            for field in ("request", "state", "rank", "code", "marker", "ok", "patient", "date", "tid"):
                damaged = copy.deepcopy(a)
                damaged[0][field] = None
                self.assertRaises(ValueError, self.reader.projection, damaged, b, p)
        self.assertEqual(ids.count("101"), 3)
        self.assertEqual(tests.count("CEA"), 3)

    def test_different_selection_and_unserved_frames(self):
        ref = self.reader.projection(*cohort(1), 1)
        ok = m.response(ref, False)
        trace = delivered(ref)
        checked = dict(records=ref, trace=trace, role=True, preserved=True, read_only=True)
        for i in (0, 1, 2, 3, 4, 5, -1):
            partial = copy.deepcopy(trace)
            partial[i]["visible"] = None
            self.assertEqual(m.marking(ok, dict(checked, trace=partial))["strict"], 0)
        moved = copy.deepcopy(trace)
        moved[0]["visible"]["selected"] = moved[3]["visible"]["selected"]
        self.assertEqual(m.marking(ok, dict(checked, trace=moved))["strict"], 0)
        self.assertRaises(ValueError, m.observations, trace, trace[:-1])
        self.assertRaises(ValueError, m.observations, trace, trace[::-1])
        m.observations(trace, trace)
        self.assertRaises(ValueError, m.observations, [dict(trace[0], visible={"kind": "log", "id": "bad"})])
        self.assertRaises(ValueError, m.normalized, dict(ref, reports=ref["reports"][::-1][:1]))

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium")
    def test_displayed_widgets_only(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            try:

                def frame(content):
                    page.set_content('<main id="tabs">' + content + "</main>")
                    return page.evaluate("s=>new Function(s)('frame')", self.reader.ui._VIEW)

                view = (
                    '<table><tbody><tr class="active"><td data-title="Order: ">545,010</td>'
                    '<td data-title="Test Type: ">CEA</td><td data-title="Source name: ">Synthetic Audit 1</td>'
                    '<td data-title="State: ">Tested</td></tr></tbody></table>'
                )
                row = ["545010", "Synthetic Audit 1", "CEA", "tested"]
                self.assertEqual(frame(view), dict(kind="orders", rows=[row], selected=row))
                self.assertIsNone(frame(view.replace(">CEA<", "><span hidden>CEA</span><")))
                self.assertIsNone(frame(view + "<div style='position:fixed;inset:0;background:white'></div>"))
                self.assertIsNone(
                    frame(view.replace(">CEA<", "><div style='overflow:hidden;width:5px'>CEA</div><"))
                )
                modal = (
                    '<div class="modal in"><h3 class="modal-title">Logs (Synthetic)</h3>'
                    '<label id="model">Model:</label><input style="width:320px" readonly aria-labelledby="model" value="gnuhealth.patient.lab.test">'
                    '<label id="l">ID:</label><input readonly aria-labelledby="l" value="152"></div>'
                )
                self.assertEqual(frame(view + modal), dict(kind="log", id="152"))
                self.assertIsNone(frame(view + modal.replace("readonly", "type=hidden readonly")))
                self.assertIsNone(frame(view + modal.replace("Logs", "Other")))
                self.assertIsNone(frame(view + modal.replace("gnuhealth.patient.lab.test", "gnuhealth.lab")))
                self.assertIsNone(frame(view + modal.replace("320px", "30px")))
                self.assertIsNone(frame(view + modal.replace('aria-labelledby="l"', 'aria-labelledby="x"')))
            finally:
                browser.close()
