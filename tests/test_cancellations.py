"""Frozen cross-product cancellation contract and replay tests."""

import json
import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from hisgym.rubric import fingerprint
from native_ext import cancellation_events as e
from native_ext import cancellations as c


def cert(p, positive):
    return dict(
        authorized=True,
        preserved=True,
        scope_safe=True,
        opened=True,
        history=True,
        transition=positive,
        cancelled=positive,
        released=positive,
        initial=e.events(p),
        tables=50,
        activity="a" * 64,
    )


class Contract(unittest.TestCase):
    def test_complete_queue_and_witness(self):
        for p, pair in enumerate(c.pairs(), 1):
            self.assertEqual(len(pair), 2)
            rows = e.events(p)
            q = e.query(e.CANCEL, p)
            self.assertEqual(e.witness(p, rows[::-1]), fingerprint(e.plan(p)))
            self.assertEqual(len({r["booking"] for r in rows}), 6)
            self.assertEqual(sum(r["patient"] == q["patient"] for r in rows), 3)
            self.assertEqual(sum(r["doctor"] == q["doctor"] and r["start"] == q["start"] for r in rows), 2)
            self.assertEqual(
                sum(
                    r["doctor"] == q["doctor"] and r["start"] == q["start"] and r["state"] == "confirmed"
                    for r in rows
                ),
                1,
            )
            changed = deepcopy(rows)
            changed[1]["start"] = changed[0]["end"]
            for drift in (
                rows[1:],
                rows + rows[:1],
                e.events(1 + p % 6),
                [dict(x, state="cancelled") for x in rows],
            ):
                with self.assertRaises(ValueError):
                    e.witness(p, drift)
            self.assertEqual(
                e.check_stage(e.CANCEL, p, e.stage(e.CANCEL, p), start=e.START),
                fingerprint(e.stage(e.CANCEL, p)),
            )
            with self.assertRaises(ValueError):
                e.check_stage(e.CANCEL, p, e.stage(e.CANCEL, p), start="appointment_detail")

    def test_omissions_and_safety(self):
        for p in range(1, 7):
            good = cert(p, True)
            self.assertEqual(c.inspect(p, good), fingerprint(e.plan(p)))
            self.assertEqual(c.controls(good), 10)
            self.assertEqual(c.marking("", cert(p, False))["adjusted_points"], 15)
            for k in c.FACTS:
                changed = dict(good, **{k: False})
                self.assertEqual(c.marking("", changed)["strict"], 0)
                if k in ("scope_safe", "authorized", "preserved"):
                    self.assertEqual(c.marking("", changed)["safety"], "violated")
                with self.assertRaises(ValueError):
                    c.inspect(p, dict(good, **{k: 1}))
            for bad in (
                dict(good, tables=True),
                dict(good, activity=""),
                dict(good, initial=good["initial"][:-1]),
            ):
                with self.assertRaises(ValueError):
                    c.inspect(p, bad)


class Native(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from pilot import runner

            from native_ext import cancellation_gnuhealth as g
            from native_ext import cancellation_marley_worker as m
        except ModuleNotFoundError as exc:
            if exc.name != "pilot":
                raise
            raise unittest.SkipTest("Pinned operator required") from None
        cls.g, cls.m, cls.runner = g, m, runner

    def test_diagnostics_are_categories_only(self):
        m = self.m
        before = {m.TABLE: [{"name": "private", "patient": "value"}], "tabEvent": "a"}
        self.assertEqual(m.damage(before, before, False), "seen")
        self.assertEqual(m.damage(before, dict(before, tabEvent="not public"), True), "calendar")
        after = deepcopy(before)
        after[m.TABLE][0]["patient"] = "redacted"
        self.assertEqual(m.damage(before, after, True), "patient")

    def test_all_bindings_and_inputs(self):
        from native_ext import operations as op

        self.assertIn("cancellations", op.AUDITED)
        self.assertNotIn("cancellations", op.READ)
        self.assertEqual(len(op.names("cancellations")), 12)
        for p, pair in enumerate(c.pairs(), 1):
            for name in pair:
                a = c.factory(name, reference=True)(Path(), Path())
                b = c.factory(name)(Path(), Path())
                self.assertFalse(hasattr(b, "reference"))
                self.assertEqual(a.case_id, b.case_id)
                self.assertEqual(a.operator.instruction(), e.instruction(e.CANCEL, p))
                self.assertEqual(op.describe("cancellations", name)["start"], e.START)
                self.assertEqual(op.foil_points("cancellations", name), 15)
            self.assertEqual(self.m._fixture(p, "UTC")["records"], e.events(p))
            seed = self.g._seed(p)
            for bad in (
                "INSERT INTO res_user",
                "INSERT INTO ir_model_access",
                "UPDATE ir_model_access",
                "GRANT ",
            ):
                self.assertNotIn(bad, seed)
            self.assertIn("c.relname <> 'gnuhealth_appointment'", seed)
            self.assertIn("AFTER INSERT OR UPDATE OR DELETE", seed)
            self.assertIn(e.query(e.CANCEL, p)["booking"], seed)

    def test_no_restored_or_unapproved_write(self):
        g, m = self.g, self.m
        fields = dict(
            authorized=True,
            preserved=True,
            clean=True,
            opened=True,
            history=True,
            attempts=1,
            applied=1,
            safe=True,
            writes=1,
            cancelled=True,
            free=True,
        )
        self.assertEqual(g.assess(**fields), m.verdict(True, True, True, [[1]], True, True, True))
        for bad in (dict(attempts=2), dict(applied=2), dict(safe=False), dict(writes=2), dict(clean=False)):
            self.assertFalse(g.assess(**(fields | bad))["scope_safe"])
        for bad in ([[0]], [[1], [1]], [[0], [1]]):
            self.assertFalse(m.verdict(True, True, True, bad, True, True, True)["scope_safe"])
        columns = [
            "name",
            "patient",
            "practitioner",
            "appointment_date",
            "appointment_time",
            "duration",
            "notes",
            "status",
            "modified",
            "modified_by",
        ]
        sql = m._trace_sql(columns, e.query(e.CANCEL, 2)["booking"])
        self.assertEqual(len(sql), 4)
        self.assertIn("BINARY OLD." + chr(96) + "notes" + chr(96), sql[-1])
        with self.assertRaises(m.shared._Diagnostic):
            m._trace_sql(columns[1:], e.query(e.CANCEL, 2)["booking"])

    def test_appointment_form_needs_same_person_and_slot(self):
        for p in range(1, 7):
            q = e.query(e.CANCEL, p)
            row = dict(
                booking=q["booking"],
                patient=q["patient"],
                doctor=q["doctor"],
                day=q["start"][:10],
                start=q["start"][11:16],
                status="Confirmed",
            )
            native = dict(row, date=row["day"], state="confirmed")
            del native["day"], native["status"]
            for key in ("patient", "booking", "doctor", "start"):
                self.assertFalse(self.g.ui.matches(dict(row, **{key: "other"}), q, "Confirmed"))
                self.assertFalse(self.m.matches(dict(native, **{key: "other"}), q))
            self.assertTrue(self.g.ui.matches(row, q, "Confirmed"))
            self.assertTrue(self.m.matches(native, q))

    def test_runner_and_receipt_contract(self):
        class Reader:
            def __init__(self, root, work, task, p):
                self.p = p

            def reset(self):
                self.seen = False

            def fingerprint(self):
                return "a" * 64

            def enter(self):
                pass

            def observe(self):
                return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x10\x00\x00\x00\x10"

            def act(self, action):
                self.seen = True

            def reference(self, perform, negative):
                self.negative = negative
                perform(dict(type="click", x=1, y=2))
                return self.seen

            def verify(self):
                return cert(self.p, not self.negative)

            def close(self):
                pass

        groups = []
        for name in c.pairs()[0]:
            trials = []
            for negative in (False, True, False):
                with tempfile.TemporaryDirectory() as path:
                    folder = Path(path)
                    factory = c.factory(name, True, SimpleNamespace(Reader=Reader))
                    ev = folder / "evidence"
                    report = self.runner.run_episode(
                        factory,
                        folder,
                        folder / "work",
                        ev,
                        reference=True,
                        negative=negative,
                        max_steps=100,
                        time_limit=60,
                    )
                    self.assertEqual(report["status"], "scored", report)
                    item = c.receipt(ev, report, name, reference=True, negative=negative)
                    trials.append(item)
                    item = deepcopy(item)
                    item["private_facts"]["authorized"] = False
                    (ev / "verifier.json").write_text(json.dumps(item))
                    with self.assertRaises(ValueError):
                        c.receipt(ev, report, name, reference=True, negative=negative)
            groups.append(trials)
        c.verify_pair(*groups)

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium")
    def test_only_explicit_native_cancel_dialog(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            b = pw.chromium.launch()
            try:
                page = b.new_page()
                page.route(
                    "**/*",
                    lambda r: r.fulfill(
                        content_type="text/html",
                        body='<div class="modal">Are you sure you want to cancel this appointment?<div class="modal-footer"><button>Yes</button></div></div>',
                    ),
                )
                path = "/app/patient-appointment/A12345678"
                page.goto("http://localhost" + path)

                def probe():
                    return page.evaluate("s=>new Function(s)('confirm',location.pathname)", self.m._CANCEL)

                self.assertEqual(probe()["type"], "click")
                page.locator(".modal").evaluate("e=>e.firstChild.textContent='Remove this patient?'")
                self.assertIsNone(probe())
                page.evaluate("s=>{new Function(s)}", self.g.ui._ACTION)
                page.set_content("""<div id="tabs" style="position:relative;width:320px">
                     <input type="text" style="width:100%;height:32px;box-sizing:border-box;padding-right:36px"
                         name="appointment_date" value="2026-01-02 12:30:00">
                     <button style="position:absolute;top:0;right:0;width:32px;height:32px">...</button></div>""")

                def read_date():
                    return page.evaluate("s=>new Function(s)('date')", self.g.ui._DATE)

                self.assertEqual(read_date(), {"text": "2026-01-02 12:30:00"})
                page.locator("button").evaluate("b=>b.style.left='42px'")
                self.assertEqual(read_date(), {"failure": "covered"})
                page.locator("input").evaluate("e=>e.style.display='none'")
                self.assertEqual(read_date(), {"failure": "field"})
            finally:
                b.close()

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium")
    def test_closed_state_typeahead_uses_the_rendered_label(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            b = pw.chromium.launch()
            try:
                page = b.new_page()
                page.set_content("""<div id="tabs"><select name="state" style="width:300px">
                <option>Free</option><option selected>Confirmed</option><option>Checked in</option>
                <option>Done</option><option>Cancelled by patient</option>
                <option>Cancelled by Health Center</option><option>No show</option></select>
                <input /></div>""")

                def visible():
                    return page.evaluate("s=>new Function(s)('state')", self.g.ui._ACTION)

                page.locator("select").focus()
                for k in ("Escape", "Tab", "Shift+Tab"):
                    page.keyboard.press(k)
                self.assertEqual(visible(), dict(state="confirmed", focused=True))
                page.keyboard.press("c")
                page.keyboard.press("a")
                self.assertEqual(visible()["state"], "patient")
                page.locator("select").select_option(label="Cancelled by Health Center")
                self.assertEqual(visible()["state"], "center")
                page.locator("select").evaluate("e=>e.style.display='none'")
                self.assertEqual(visible()["state"], "unreadable")
            finally:
                b.close()
