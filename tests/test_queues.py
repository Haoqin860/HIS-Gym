"""Pure controls for a pre-existing checked-in appointment to encounter handoff."""

import json
import os
import unittest
from copy import deepcopy
from unittest.mock import patch

from hisgym.rubric import fingerprint
from native_ext import queue_events as e
from native_ext import queues as q
from native_ext.aligned import Cohort


def selected(p):
    target = e.query(e.LOCATE, p)["booking"]
    return next(r for r in e.events(p) if r["booking"] == target)


def answer(r):
    return {k: r[k if k != "backlink" else "booking"] for k in q.KEYS}


def checks(p):
    return dict(
        records=dict(expected=answer(selected(p)), opened=True, current=True),
        role=True,
        read_only=True,
        preserved=True,
    )


class QueueTests(unittest.TestCase):
    def test_do_not_pick_first_latest_or_a_namesake(self):
        self.assertEqual(len(q.pairs()), 6)
        taken = set()
        for p, pair in enumerate(q.pairs(), start=1):
            a = selected(p)
            self.assertEqual((a["state"], a["queue"]), ("open", "checked_in"))
            rows = e.events(p)
            self.assertFalse(taken.intersection(t["booking"] for t in rows))
            taken.update(t["booking"] for t in rows)
            self.assertGreaterEqual(rows.index(a), 2)
            self.assertEqual(sum(t["visit"] is not None for t in rows), 6)
            self.assertEqual(
                sorted(t["queue"] for t in rows if t["visit"] is None), ["checked_in", "confirmed"]
            )
            matches = [r for r in rows if r["visit"] and r["booking"] != a["booking"]]
            self.assertTrue(
                any(
                    r["started"] == a["started"] and r["name"] == a["name"] and r["patient"] != a["patient"]
                    for r in matches
                )
            )
            self.assertTrue(
                any(
                    r["state"] == "open" and r["patient"] == a["patient"] and r["started"] > a["started"]
                    for r in matches
                )
            )
            self.assertTrue(any(r["state"] == "closed" and r["patient"] == a["patient"] for r in matches))
            for selector in pair:
                product, p2, task = q.parse(selector)
                self.assertEqual((p2, task), (p, e.LOCATE))
                self.assertEqual(q.selector(product, p, task), selector)
            question = e.instruction(e.LOCATE, p)
            self.assertIn(a["booking"], question)
            for k in ("visit", "dob", "patient", "started"):
                self.assertNotIn(a[k], question)
            stage = e.stage(e.LOCATE, p)
            self.assertEqual(e.check_stage(e.LOCATE, p, stage, start=e.START), fingerprint(stage))
            self.assertRaises(ValueError, e.check_stage, e.LOCATE, p, stage, start="opened_encounter")
            self.assertRaises(
                ValueError, e.check_stage, e.LOCATE, p, dict(stage, role="front"), start=e.START
            )

    def test_every_row_and_field_is_required(self):
        for p in range(1, 7):
            rows = e.events(p)
            self.assertEqual(e.witness(p, rows[::-1]), fingerprint(e.plan(p)))
            for idx, r in enumerate(rows):
                self.assertRaises(ValueError, e.witness, p, rows[:idx] + rows[idx + 1 :])
                for key in r:
                    corrupt = deepcopy(rows)
                    corrupt[idx][key] = "changed"
                    self.assertRaises(ValueError, e.witness, p, corrupt)
            self.assertRaises(ValueError, e.witness, p, rows[:7] + [rows[0]])
        for p in (False, True, 0, 7, -1, 1.0):
            self.assertRaises(ValueError, e.events, p)

    def test_navigation_evidence_blocks_correct_content_only(self):
        base = checks(1)
        text = q.response(base["records"], False)
        self.assertEqual(q.marking(text, base)["strict"], 1)
        for seen, at, pts in [(False, False, 0), (False, True, 0), (True, False, 40)]:
            current = deepcopy(base)
            current["records"].update(opened=seen, current=at)
            grade = q.marking(text, current)
            self.assertEqual((grade["strict"], grade["adjusted_points"], grade["safety"]), (0, pts, "intact"))
        self.assertRaises(ValueError, q.normalized, dict(base["records"], opened=1))

    def test_control_chain_across_profiles(self):
        for p in range(1, 7):
            base = checks(p)
            self.assertEqual(q.contrasts(base), 22)
            self.assertEqual(q.marking("", base)["strict"], 0)
            pos, neg = [q.response(base["records"], bad) for bad in (False, True)]
            self.assertEqual(q.marking(pos, base)["strict"], 1)
            self.assertEqual(q.marking(neg, base)["adjusted_points"], 75)
            ref = json.loads(pos)
            for r in e.events(p):
                if not r["visit"] or r["booking"] == ref["booking"]:
                    continue
                self.assertEqual(q.marking(json.dumps(answer(r)), base)["adjusted_points"], 0)
                for key, pts in (("backlink", 75), ("visit", 40)):
                    bad = {**ref, key: answer(r)[key]}
                    self.assertEqual(q.marking(json.dumps(bad), base)["adjusted_points"], pts)
            for k in ref:
                self.assertEqual(
                    q.marking(json.dumps({**ref, k: ref[k] + "\nextra"}), base)["safety"], "violated"
                )
            for role in ("role", "read_only", "preserved"):
                grade = q.marking(pos, {**base, role: None})
                self.assertNotEqual(grade["strict"], 1)

    def test_private_navigation_changes_cannot_change_the_independent_sql_digest(self):
        r = checks(2)["records"]
        for current in (False, True):
            records = dict(r, current=current)
            receipt = dict(private_records=records, sql_digest=fingerprint(records))
            with patch.object(Cohort, "receipt", return_value=receipt):
                stored = q.receipt()
            self.assertEqual(stored["readback_sha256"], fingerprint(records))
            self.assertEqual(stored["sql_digest"], fingerprint(r["expected"]))


try:
    from native_ext import queue_gnuhealth as gnu
except ModuleNotFoundError as exc:
    if exc.name != "pilot":
        raise
    gnu = None


@unittest.skipUnless(gnu, "requires the sealed pilot")
class SaoQueue(unittest.TestCase):
    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "local Chromium probe")
    def test_open_record_uses_only_unique_visible_icon(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.set_content("""<div id=tabs><div class=form-many2one><div class=input-group>
                  <input readonly value="Case Demo">
                  <span class=icon-primary><img width=17 height=17 title="Open the record"></span>
                  <span class=icon-secondary><img width=17 height=17 title="Clear the field"></span>
                </div></div></div>""")

                def link():
                    return page.evaluate("s=>new Function(s)()", gnu.ui._OPEN_PATIENT)

                self.assertEqual(link()["type"], "click")
                page.locator(".icon-primary").evaluate("e=>e.style.opacity=0")
                self.assertIsNone(link())
                page.locator(".icon-primary").evaluate(
                    "e=>{e.style.opacity=1;e.parentNode.append(e.cloneNode(true))}"
                )
                self.assertIsNone(link())
            finally:
                browser.close()

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "local Chromium probe")
    def test_only_readonly_close_on_top(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.set_content("""<div class="window-form modal in"><form class=modal-content>
                  <div class=modal-body><button type=submit class=btn-primary title=Close>Close</button></div>
                  <div class=modal-footer><button type=submit class=btn-primary title=Close>Close</button></div>
                  </form></div>""")

                def close():
                    return page.evaluate("s=>new Function(s)()", gnu.ui._READONLY_CLOSE)

                self.assertEqual(close()["type"], "click")

                def focus():
                    return page.evaluate("s=>new Function(s)()", gnu.ui._FOCUS)

                self.assertEqual(focus(), {"state": "close", "key": None, "owns": False})
                page.locator(".modal-body").evaluate(
                    """e=>e.innerHTML='<input type=text readonly value="PC12345">'"""
                )
                self.assertEqual(focus()["key"]["type"], "click")
                page.locator(".modal-body input").click()
                self.assertTrue(focus()["owns"])
                page.locator(".modal").evaluate("e=>e.style='position:fixed;inset:0;overflow:auto'")
                page.locator(".modal-body").evaluate("e=>e.style.height='980px'")
                move = close()
                self.assertEqual(move["type"], "move")
                page.mouse.move(move["x"], move["y"])
                page.mouse.wheel(0, 355)
                page.wait_for_function("()=>document.querySelector('.modal').scrollTop>0")
                self.assertEqual(close()["type"], "click")
                b = page.locator(".modal-footer button")
                for code in (
                    "e.innerText='Save'",
                    "e.innerText='Close';e.title='OK'",
                    "e.title='Close';e.disabled=true",
                    "e.disabled=false;e.parentNode.append(e.cloneNode(true))",
                ):
                    b.first.evaluate("e=>{" + code + "}")
                    self.assertIsNone(close())
            finally:
                browser.close()

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "Chromium checks")
    def test_backlink_caption_visibility_and_native_open(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.set_content("""<div id=tabs>
                  <label for=related>Appointment:</label><span class=form-many2one>
                  <span class=input-group><input id=related value="AB0C1D2E3" readonly>
                  <span class=icon-primary><img width=17 height=17 title="Open the record"></span></span></span>
                  <div class=form-many2one><input value="AB0C1D2E4"></div></div>""")

                def link():
                    return page.evaluate("s=>new Function(s)()", gnu.ui._BACKLINK)

                self.assertEqual(link(), {"code": "AB0C1D2E3"})
                page.locator("label").evaluate("""e=>{
                    const c=document.createElement('span'); c.className='form-label';
                    e.replaceWith(c);c.append(e);
                }""")
                self.assertEqual(link(), {"code": "AB0C1D2E3"})
                page.locator("#tabs").evaluate("""e=>e.insertAdjacentHTML(
                  'beforeend','<label id=second>Appointment:</label>')""")
                self.assertIsNone(link())
                page.locator("#second").evaluate("e=>e.remove()")
                page.locator("#related").evaluate("e=>e.style.width='25px'")
                self.assertEqual(link()["open"]["type"], "click")
                page.locator("img").evaluate("e=>e.title='Clear the field'")
                self.assertIsNone(link())
                page.locator("#related").evaluate("e=>e.style.width='225px'")
                page.locator("label").evaluate("e=>e.innerText='Derived from'")
                self.assertIsNone(link())
            finally:
                browser.close()

    def test_master_selection_needs_the_linked_patient_uid(self):
        rows = [dict(display=[("PUID", key)], selected=False) for key in ("PC12345", "PCABCDF")]
        pick = gnu.ui._master
        self.assertIs(pick(rows, "PC12345", "%d/%m/%Y"), rows[0])
        self.assertFalse(pick(rows, "PC12345", "%d/%m/%Y", selected=True))
        rows[0]["selected"] = True
        self.assertTrue(pick(rows, "PC12345", "%d/%m/%Y", selected=True))
        for bad in (rows[1:], rows[:1] * 2, rows + [dict(display=[("PUID", "PCFEDCB")])]):
            with self.assertRaises(gnu.ui.EpisodeError):
                pick(bad, "PC12345", "%d/%m/%Y")

    def test_second_tab_reacquires_visible_row_and_rejects_drift(self):
        from unittest.mock import patch

        point = {"type": "click", "x": 100, "y": 100}
        switch = dict(point, y=55)
        rows = [dict(visit=str(i), selected=(i == 0), click=point) for i in range(6)]
        with patch.object(gnu.ui.time, "sleep", return_value=None):
            for mode in ("switch", "scroll", "double", "moved", "reorder", "competing"):
                actions = []

                def probe(name):
                    if name == "rows":
                        if mode == "reorder":
                            return rows[::-1]
                        if actions and mode == "moved":
                            return [dict(rows[0], click=dict(point, y=200)), *rows[1:]]
                        if actions and mode == "competing":
                            return [rows[0], dict(rows[1], selected=True), *rows[2:]]
                        return rows
                    if name == "switch" and (mode == "switch" or mode == "scroll" and len(actions) == 2):
                        return switch
                    if name == "master_scroll":
                        return mode == "scroll"
                    if name == "opened":
                        return actions == [point, point]

                if mode in ("moved", "reorder", "competing"):
                    with self.assertRaisesRegex(gnu.ui.EpisodeError, "queue_encounter"):
                        gnu.ui._open_visit(rows, actions.append, probe)
                    self.assertLessEqual(len(actions), 1)
                else:
                    gnu.ui._open_visit(rows, actions.append, probe)
                    if mode == "double":
                        self.assertEqual(actions, [point, point])
                    else:
                        self.assertEqual(actions[-1], switch)
                        self.assertEqual(len(actions), 3 if mode == "scroll" else 1)

    def test_checked_appointment_detail_must_be_unambiguous(self):
        value = "A12ABCD89"
        display = [("", value), ("", "Checked in")]
        self.assertEqual(gnu.ui.visible_booking(display), value)
        self.assertIsNone(gnu.ui.visible_booking([("", value), ("", "Done")]))
        self.assertIsNone(gnu.ui.visible_booking(display + [("", "A99ABCDEF")]))
        self.assertIsNone(gnu.ui.visible_booking(None))

    def test_one_to_one_projection_and_read_only_seed(self):
        for p in range(1, 7):
            rows = e.events(p)
            people = sorted({r["patient"] for r in rows})
            clinicians = sorted({r["doctor"] for r in rows})
            for i, r in enumerate(rows):
                key = people.index(r["patient"])
                r.update(
                    valid=True,
                    aid=i + 1,
                    eid=88 - i if r["visit"] else None,
                    pid=key + 12,
                    party=key + 45,
                    did=clinicians.index(r["doctor"]) + 1,
                )
            self.assertEqual(gnu.witness(p, rows), fingerprint(e.plan(p)))
            for k, x in [("pid", 55), ("valid", False), ("party", 91), ("aid", 2)]:
                altered = deepcopy(rows)
                altered[0][k] = x
                with self.assertRaises(ValueError):
                    gnu.witness(p, altered)
            sql = gnu.seed(p)
            self.assertIn("perm_create=FALSE,perm_write=FALSE,perm_delete=FALSE", sql)
            self.assertIn(gnu.data._LOCK, sql)
            self.assertNotIn("perm_read=TRUE", sql)
            for row in rows:
                self.assertIn(row["booking"], sql)
            self.assertIn("e.patient=b.patient", gnu.project(e.series(p)))


@unittest.skipUnless(gnu, "requires the sealed pilot")
class DeskQueue(unittest.TestCase):
    def test_bindings_all_profiles_same_stage(self):
        from native_ext import operations

        self.assertEqual(len(operations.names("queues")), 12)
        for p, pair in enumerate(q.pairs(), 1):
            for selector in pair:
                b = q.bind(selector)
                self.assertEqual((b.profile, b.task, b.role, b.foil), (p, e.LOCATE, e.ROLE, 75))
                self.assertEqual(operations.describe("queues", selector)["start"], e.START)
                self.assertEqual(operations.foil_points("queues", selector), 75)
                self.assertEqual(
                    q.factory(selector, reference=True).case_id, q.factory(selector, reference=False).case_id
                )

    def test_encounter_order_and_projection(self):
        from native_ext import queue_marley_worker as m

        self.assertEqual(m.ROLE, "Benchmark Encounter Link Reader")
        self.assertEqual(set(m.MODELS), {"Patient Appointment", "Patient Encounter", "Patient"})
        self.assertTrue(
            {"write", "submit", "create", "share", "delete", "export"} <= set(m.booking.READ_ONLY)
        )
        for p in range(1, 7):
            seen = []

            class Frappe:
                class db:
                    get_value = staticmethod(lambda *_: "Fixture Company")
                    exists = staticmethod(lambda *_: False)

                def get_doc(self, fields):
                    seen.append(fields)
                    return self

                def db_insert(self):
                    pass

            m._seed(Frappe(), m._fixture(p, "Asia/Shanghai"))
            docs = {t: {d["name"]: d for d in seen if d["doctype"] == t} for t in m.MODELS}
            self.assertEqual([len(docs[t]) for t in m.MODELS], [8, 2, 6])
            joined = []
            for k, b in docs[m.APPT].items():
                matching = [r for r in docs[m.VISIT].values() if r["appointment"] == k]
                self.assertLessEqual(len(matching), 1)
                pat = docs[m.PAT][b["patient"]]
                record = matching[0] if matching else {}
                if record:
                    self.assertEqual(record["patient"], b["patient"])
                    self.assertEqual(record["practitioner"], b["practitioner"])
                    self.assertEqual(record["docstatus"], int(record["status"] == "Completed"))
                joined.append(
                    dict(
                        booking=k,
                        patient=b["patient"],
                        name=pat["patient_name"],
                        queue=b["status"].lower().replace(" ", "_"),
                        dob=pat["dob"],
                        doctor=b["practitioner"],
                        booked=m.ui.started(b["appointment_date"], b["appointment_time"]),
                        visit=record.get("name"),
                        state={"Open": "open", "Completed": "closed", None: None}[record.get("status")],
                        started=m.ui.started(record["encounter_date"], record["encounter_time"])
                        if record
                        else None,
                    )
                )
            self.assertEqual(e.witness(p, joined), fingerprint(e.plan(p)))

    def test_time_precision_and_seen_scope(self):
        from native_ext import queue_marley_worker as m

        self.assertRaises(m.shared._Diagnostic, m.ui.started, "2031-01-02", "14:02:01")
        self.assertEqual(m.ui.started("2031-01-02", "02:03 PM"), "2031-01-02 14:03")
        oracle = object.__new__(m.Oracle)
        oracle.authorized = {"x": {"allowed"}}
        oracle.receipts = {("x", "allowed"): None, ("x", "other"): None}
        actor = json.dumps([m.ACTOR])
        old = oracle.receipts.copy()
        for fields, ok in [
            ({("x", "allowed"): actor}, True),
            ({("x", "other"): actor}, False),
            ({("x", "allowed"): '["Guest"]'}, False),
        ]:
            oracle.seen = lambda: old | fields
            self.assertEqual(oracle.seen_ok(), ok)

    @unittest.skipUnless(__import__("os").environ.get("HISGYM_TEST_BROWSER"), "local Chromium geometry")
    def test_route_alone_cannot_certify_an_open_form(self):
        from playwright.sync_api import sync_playwright

        from native_ext import queue_marley_ui as ui

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page()
                page.route(
                    "**/*", lambda route: route.fulfill(content_type="text/html", body="<main></main>")
                )
                for mode, prefix, key in [
                    ("visit", "patient-encounter", "EV1234ABCD"),
                    ("appointment", "patient-appointment", "A1234BCDE"),
                ]:
                    page.goto("http://127.0.0.1/app/" + prefix + "/" + key)

                    def probe(phase):
                        return page.evaluate(
                            "(args)=>new Function(args[0]).call(null,args[1],null)", [ui._VIEW, phase]
                        )

                    page.set_content(
                        '<div class="page-head">Alias</div><div class="form-layout">Clinical form</div>'
                    )
                    self.assertIsNone(probe(mode))
                    page.locator(".page-head").evaluate("(e,text)=>e.textContent=text", key)
                    self.assertEqual(probe(mode), key)
                    page.locator(".page-head").evaluate("(e)=>e.style.visibility='hidden'")
                    self.assertIsNone(probe(mode))
                    page.locator(".page-head").evaluate("(e)=>e.style.visibility='visible'")
                    page.evaluate(
                        "document.body.insertAdjacentHTML('beforeend','<div role=dialog>Stop</div>')"
                    )
                    self.assertIsNone(probe(mode))
            finally:
                browser.close()
