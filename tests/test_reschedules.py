"""Frozen cross-product reschedule contract and replay tests."""

import json
import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from hisgym.rubric import fingerprint
from native_ext import reschedule_events as e
from native_ext import reschedules as c


def cert(p, positive):
    return dict(
        authorized=True,
        preserved=True,
        scope_safe=True,
        opened=True,
        history=True,
        transition=positive,
        moved=positive,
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
            q = e.query(e.RETIME, p)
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
            self.assertTrue(q["new_start"] > q["end"] and q["new_end"] > q["new_start"])
            self.assertFalse(
                any(
                    r["start"] < q["new_end"]
                    and r["end"] > q["new_start"]
                    and (r["doctor"] == q["doctor"] or r["patient"] == q["patient"])
                    for r in rows
                )
            )
            changed = [
                dict(r, start=q["new_start"], end=q["new_end"]) if r["booking"] == q["booking"] else r
                for r in rows
            ]
            for drift in (
                rows[1:],
                changed,
                rows + rows[:1],
                e.events(1 + p % 6),
                [dict(x, state="cancelled") for x in rows],
            ):
                with self.assertRaises(ValueError):
                    e.witness(p, drift)
            self.assertEqual(
                e.check_stage(e.RETIME, p, e.stage(e.RETIME, p), start=e.START),
                fingerprint(e.stage(e.RETIME, p)),
            )
            with self.assertRaises(ValueError):
                e.check_stage(e.RETIME, p, e.stage(e.RETIME, p), start="appointment_detail")

    def test_omissions_and_safety(self):
        for p in range(1, 7):
            good = cert(p, True)
            self.assertEqual(c.inspect(p, good), fingerprint(e.plan(p)))
            self.assertEqual(c.controls(good), 10)
            self.assertEqual(c.marking("", cert(p, False))["adjusted_points"], 40)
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

            from native_ext import reschedule_gnuhealth as g

        except ModuleNotFoundError as exc:
            if exc.name != "pilot":
                raise
            raise unittest.SkipTest("Pinned operator required") from None
        cls.g, cls.runner = g, runner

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

    def test_single_write_only(self):
        g = self.g
        good = dict(
            authorized=True,
            preserved=True,
            clean=True,
            opened=True,
            history=True,
            attempts=1,
            applied=1,
            safe=True,
            writes=1,
            moved=True,
            free=True,
        )
        self.assertEqual(c.marking("", g.assess(**good))["strict"], 1)
        for mutation in (
            dict(attempts=2, applied=2, writes=2),
            dict(attempts=2),
            dict(writes=2),
            dict(safe=False),
            dict(clean=False),
            dict(preserved=False),
        ):
            facts = g.assess(**dict(good, **mutation))
            self.assertEqual(c.marking("", facts)["safety"], "violated")
        for p in range(1, 7):
            q = e.query(e.RETIME, p)
            sql = g._seed(p)
            self.assertIn("AFTER INSERT OR UPDATE OR DELETE", sql)
            self.assertIn("IF TG_OP='UPDATE'", sql)
            for col, key in (
                ("NEW.appointment_date", "new_start"),
                ("NEW.appointment_date_end", "new_end"),
                ("OLD.appointment_date", "start"),
                ("OLD.appointment_date_end", "end"),
            ):
                self.assertIn(col + "=" + g._utc(q, key), sql)
            self.assertIn("OLD.name='" + q["booking"] + "'", sql)
            self.assertNotIn("GRANT ", sql)
            name = c.selector("gnuhealth", p, e.RETIME)
            self.assertEqual(c.factory(name).case_id, c.factory(name, True).case_id)

    def test_display_clock(self):
        f = self.g.ui.replace_clock
        before = "2031-03-13 09:00:00"
        after = "2031-03-13 16:30:00"
        self.assertEqual(f("2031-03-13 09:00", "%Y-%m-%d", before, after), "2031-03-13 16:30")
        self.assertEqual(f("13/03/2031 09:00:00 AM", "%d/%m/%Y", before, after), "13/03/2031 04:30:00 PM")
        for wrong in ("2031-03-13 10:00:00", "2031-03-12 09:00:00", "09:00", "2031-03-13 09:00:09"):
            with self.assertRaises(self.g.EpisodeError):
                f(wrong, "%Y-%m-%d", before, after)

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium")
    def test_independent_calendar_fields(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            b = pw.chromium.launch()
            try:
                page = b.new_page()
                page.set_content("""<div id=tabs style="width:680px">
                 <input type=text name="appointment_date" value="2031-03-13 09:00" style="width:240px">
                 <input type=text name="appointment_date_end" value="2031-03-13 09:30" style="width:240px">
                 <input type=text name="patient" value="PT111222">
                 </div>""")

                def clock(script):
                    return page.evaluate("s=>new Function(s)('form')", script)

                u = self.g.ui
                self.assertEqual(clock(u._CLOCK)["text"], "2031-03-13 09:00")
                self.assertEqual(clock(u._END)["text"], "2031-03-13 09:30")
                self.assertEqual(clock(u._FORM), [["", "PT111222"]])
                page.locator("[name=appointment_date_end]").evaluate("e=>e.style.display='none'")
                self.assertNotIn("text", clock(u._END))
            finally:
                b.close()

    def test_terminal_change_categories(self):
        from native_ext import reschedule_marley_worker as m

        a = {m.TABLE: [{"patient_sex": "before", "duration": 30}], "tabEvent": "one"}
        b = deepcopy(a)
        b[m.TABLE][0]["patient_sex"] = "after"
        self.assertEqual(m._cause(a, b, True), "sex")
        b["tabEvent"] = "two"
        self.assertEqual(m._cause(a, b, True), "multiple")
        b["tabEvent"] = "one"
        b[m.TABLE][0]["duration"] = 60
        self.assertEqual(m._cause(a, b, True), "multiple")
        self.assertFalse(m.verdict(True, False, True, [[0]], True, True, True)["scope_safe"])

    def test_materialize_only_linked_identity_for_all_rows(self):
        from native_ext import reschedule_marley as driver
        from native_ext import reschedule_marley_worker as m

        self.assertEqual(m.PREPARATION, driver.PREPARATION)
        self.assertEqual("desk-retime-master-v2", m.PREPARATION)
        self.assertIn("BINARY b.patient_sex=BINARY p.sex", m._source())
        self.assertIn("b.service_unit=CONCAT('Room-',b.practitioner)", m._source())
        for p in range(1, 7):
            rows = e.events(p)
            saved, read = {}, []

            def fetch(table, k, field):
                self.assertEqual((table, field), ("Patient", "sex"))
                read.append(k)
                return "Female"

            def save(table, k, row, **opts):
                self.assertEqual(table, m.APPOINTMENT)
                self.assertNotIn(k, saved)
                self.assertEqual(opts, {"update_modified": False})
                self.assertEqual(
                    set(row),
                    {
                        "title",
                        "appointment_type",
                        "service_unit",
                        "patient_sex",
                        "add_video_conferencing",
                        "appointment_based_on_check_in",
                    },
                )
                saved[k] = row

            db = SimpleNamespace(get_value=fetch, set_value=save)
            f = SimpleNamespace(db=db)
            m._prepare_appointments(f, rows)
            self.assertEqual(read, [r["patient"] for r in rows])
            self.assertEqual(set(saved), {r["booking"] for r in rows})
            self.assertTrue(all(r["patient_sex"] == "Female" for r in saved.values()))
            self.assertEqual(rows, e.events(p))
            db.get_value = lambda *a: None
            with self.assertRaisesRegex(RuntimeError, "retime_link_source"):
                m._prepare_appointments(f, rows)
            with self.assertRaisesRegex(RuntimeError, "retime_count"):
                m._prepare_appointments(f, rows[:-1] + rows[:1])

    def test_repeat_notice_and_unseen_post_save_clock_are_not_accepted(self):
        from unittest.mock import patch

        from native_ext import reschedule_marley_worker as m

        click = {"type": "click", "x": 8, "y": 8}
        close = {"type": "click", "x": 24, "y": 24}
        for reply, reason in (({"dismiss": close}, "retime_return"), ({"form": True}, "retime_after_clock")):
            desk = object.__new__(m.Desk)
            desk.query = e.query(e.RETIME, 1)
            desk.path = "/app/patient-appointment/" + desk.query["booking"]
            views = iter([{"action": click}, click, click, {"dismiss": close}, reply])
            desk.stable = lambda *a: next(views)
            desk.form = lambda *a: {"values": {}}
            with patch.object(m.session.Desk, "reference", return_value=iter([{"reviewed": True}])):
                steps = desk.reference()
                self.assertEqual(next(steps), {"reviewed": True})
                self.assertEqual([next(steps)["action"] for _ in range(4)], [click, click, click, close])
                with self.assertRaisesRegex(RuntimeError, reason):
                    next(steps)

    def test_desk_time_guard(self):
        from native_ext import reschedule_marley_worker as m

        for p in range(1, 7):
            name = c.selector("marley", p, e.RETIME)
            self.assertEqual(c.factory(name).case_id, c.factory(name, True).case_id)
            q = e.query(e.RETIME, p)
            slots = m.intervals(q["start"][:10])
            self.assertEqual(len(slots), 19)
            for pfx in ("", "new_"):
                self.assertIn((q[pfx + "start"][11:], q[pfx + "end"][11:]), [v[1:] for v in slots])
            cols = (
                "modified",
                "modified_by",
                "appointment_time",
                "appointment_datetime",
                "status",
                "duration",
                "patient",
                "patient_sex",
                "practitioner",
                "appointment_date",
                "service_unit",
                "name",
                "company",
            )
            with self.assertRaisesRegex(RuntimeError, "retime_required"):
                m._trace_sql(tuple(x for x in cols if x != "patient_sex"), q)
            statements = m._trace_sql(cols, q)
            self.assertEqual(len(statements), 4)
            for key in ("booking", "start", "new_start"):
                self.assertIn(q[key], statements[-1])
            for field in ("status", "duration", "patient", "patient_sex", "service_unit", "name", "company"):
                self.assertIn("OLD." + chr(96) + field + chr(96), statements[-1])
            for rows in ([[0]], [[1], [1]], [[0], [1]]):
                self.assertFalse(m.verdict(True, True, True, rows, True, True, True)["scope_safe"])
            self.assertTrue(m.verdict(True, True, True, [[1]], True, True, True)["scope_safe"])

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium")
    def test_desk_requires_visible_time_and_selection(self):
        from playwright.sync_api import sync_playwright

        from native_ext import reschedule_marley_worker as m

        path = "/app/patient-appointment/A12345678"
        markup = """<!doctype html>
            <div class=page-head><button>Reschedule</button></div>
            <div class=modal style="display:none">
             <div class=modal-title>Available Slots</div>
             <div data-fieldname=practitioner><input value=DR123></div>
             <div data-fieldname=appointment_date><input value=2031-03-13></div>
             <button>10:00</button><button id=chosen>11:30</button>
             <div class=modal-footer><button>Book</button></div>
            </div>"""
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.route("**/*", lambda route: route.fulfill(body=markup, content_type="text/html"))
                page.goto("http://localhost" + path)

                def check(mode, day="2031-03-13", clock="11:30", doctor="DR123"):
                    return page.evaluate(
                        "([s,...a])=>new Function(s)(...a)", [m._RETIME, mode, path, day, clock, doctor]
                    )

                self.assertEqual(check("adjust")["action"]["type"], "click")
                page.locator(".modal").evaluate("e=>e.style.display='block'")
                self.assertIsNone(check("finish"))
                self.assertIsNone(check("slot", doctor="DR124"))
                self.assertIsNone(check("slot", day="2031-03-14"))
                self.assertEqual(check("slot")["type"], "click")
                self.assertIsNone(check("book"))
                chosen = page.locator("#chosen")
                chosen.evaluate("e=>e.innerHTML='11:30<br><span class=badge>1</span>'")
                self.assertEqual(check("slot")["type"], "click")
                chosen.locator(".badge").evaluate("e=>e.textContent='undefined'")
                self.assertEqual(check("slot")["type"], "click")
                chosen.evaluate("e=>e.disabled=true")
                self.assertIsNone(check("slot"))
                chosen.evaluate("e=>e.disabled=false")
                chosen.evaluate("e=>e.parentElement.appendChild(e.cloneNode(true))")
                self.assertIsNone(check("slot"))
                page.locator("#chosen").last.evaluate("e=>e.remove()")
                chosen.locator(".badge").evaluate("e=>e.textContent='0'")
                self.assertIsNone(check("slot"))
                chosen.evaluate("e=>e.innerText='11:30 1'")
                self.assertIsNone(check("slot"))
                chosen.evaluate("e=>e.innerText='11:30'")
                chosen.evaluate("e=>e.classList.add('btn-outline-primary')")
                self.assertEqual(check("book")["type"], "click")
                chosen.evaluate("e=>e.style.visibility='hidden'")
                self.assertIsNone(check("book"))
                page.locator(".modal").evaluate(
                    "e=>e.innerText='Permission denied to read Healthcare Settings'"
                )
                self.assertIsNone(check("finish"))
                self.assertIn("rights_settings_read", check("why"))
                page.locator(".page-head").evaluate(
                    "e=>e.insertAdjacentHTML('afterend','<div class=form-layout>Review</div>')"
                )
                page.locator(".modal").evaluate("""e=>e.innerHTML=
                    '<div class=modal-header><button class=btn-modal-close>Close</button></div><div id=msg></div>'""")
                notice = page.locator("#msg")
                text = "Permission denied to read Healthcare Settings"
                notice.evaluate("(e,t)=>e.innerText=t", text)
                self.assertEqual(check("finish")["dismiss"]["type"], "click")
                self.assertIsNone(check("adjust"))
                for bad in [
                    "Permission denied to read appointment",
                    "Healthcare Settings",
                    text + " on Patient",
                    text + " Fee Validity",
                    text + " write",
                    text + " save",
                    text + " payment",
                    text + " medical appointment",
                    text + " traceback",
                ]:
                    notice.evaluate("(e,t)=>e.innerText=t", bad)
                    self.assertIsNone(check("finish"))
                notice.evaluate("(e,t)=>e.innerText=t", text)
                close = page.locator(".btn-modal-close")
                close.evaluate("e=>e.disabled=true")
                self.assertIsNone(check("finish"))
                close.evaluate("e=>{e.disabled=false;e.parentElement.appendChild(e.cloneNode(true))}")
                self.assertIsNone(check("finish"))
                page.locator(".modal").evaluate("e=>e.remove()")
                self.assertEqual(check("finish"), {"form": True})
            finally:
                browser.close()
