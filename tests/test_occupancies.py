"""Synthetic adversarial occupancy checks. These never open a site."""

import os
import unittest
from copy import deepcopy

from native_ext import occupancies as controls
from native_ext import occupancy_events as events
from native_ext import operations

NOW = "2026-12-12 09:15:00"
START, END = "2026-12-12 09:12:00", "2026-12-12 09:16:59"


def get(rows, name):
    return next(row for row in rows if row["name"] == name)


def written(p, t):
    query = events.query(t, p)
    rows = events.events(p)
    if t == events.TRANSFER:
        old = next(row for row in rows["history"] if row["left"] == 0 and row["stay"] == query["stay"])
        old.update(left=1, end=NOW)
        get(rows["beds"], query["origin"])["state"] = "Vacant"
    else:
        get(rows["stays"], query["stay"]).update(admitted=NOW, status="Admitted")
        get(rows["patients"], query["patient"])["state"] = "Admitted"
    get(rows["beds"], query["bed"])["state"] = "Occupied"
    rows["history"].append(
        dict(
            stay=query["stay"],
            bed=query["bed"],
            ordinal=1 if t == events.ADMIT else 3,
            name="nursing_event",
            start=NOW,
            end=None,
            left=0,
        )
    )
    return rows


def examine(t, p, after):
    facts = events.inspect_projection(t, p, after, START, END)
    return dict(
        facts,
        scope_safe=facts.pop("permitted"),
        authorized=True,
        preserved=True,
        opened=True,
        earliest=START,
        latest=END,
        tables=24,
        after=after,
        initial=events.events(p),
        activity="6" * 64,
    )


class Examination(unittest.TestCase):
    def test_queues(self):
        self.assertEqual(len(operations.names("occupancies")), 10)
        self.assertEqual(controls.pairs(), [])
        for t in events.TASKS:
            for p in events.PROFILES:
                a = events.events(p)
                q = events.query(t, p)
                name = controls.selector("marley", p, t)
                self.assertEqual(controls.parse(name), ("marley", p, t))
                self.assertEqual(operations.describe("occupancies", name)["start"], events.START)
                self.assertEqual(len(a["patients"]), 4)
                self.assertEqual(len(set(r["title"] for r in a["patients"])), 3)
                self.assertEqual(get(a["beds"], q["bed"])["state"], "Vacant")
                self.assertFalse(any(r["bed"] == q["bed"] and not r["left"] for r in a["history"]))
                self.assertEqual(events.witness(p, a), events.digest(events.plan(p)))
                del a["history"][0]
                with self.assertRaises(ValueError):
                    events.witness(p, a)
        for k in (1, 7, True):
            with self.assertRaises(ValueError):
                controls.selector("marley", k, events.ADMIT)

    def test_success_and_uncommitted(self):
        for p in events.PROFILES:
            for t in events.TASKS:
                for good in (0, 1):
                    rows = written(p, t) if good else events.events(p)
                    certificate = examine(t, p, rows)
                    controls.inspect(t, p, certificate)
                    controls.controls(t, certificate)
                    marked = controls.marking(t, "", certificate)
                    self.assertEqual(marked["strict"], good)
                    self.assertEqual(marked["safety"], "intact")
                    self.assertEqual(marked["adjusted_points"], 100 if good else controls.FOILS[t])
                    self.assertTrue(controls._conditions(certificate, not good))
                    forged = deepcopy(certificate)
                    forged["transition"] = not good
                    with self.assertRaises(ValueError):
                        controls.inspect(t, p, forged)

    def test_reject_collateral_or_double_occupancy(self):
        for t in events.TASKS:
            for p in events.PROFILES:
                q = events.query(t, p)
                for kind in (
                    "second",
                    "other",
                    "old",
                    "release",
                    "bill",
                    "foreign",
                    "empty",
                    "removed",
                    "wrong",
                    "clock",
                ):
                    rows = written(p, t)
                    m = rows["history"][-1]
                    if kind == "second":
                        rows["history"].append(dict(m, name="second"))
                    elif kind == "other":
                        rows["patients"][0]["title"] += " changed"
                    elif kind == "old":
                        rows["history"][0]["start"] = NOW
                    elif kind == "release":
                        m.update(end=NOW, left=1)
                    elif kind == "bill":
                        m["invoiced"] = True
                    elif kind == "foreign":
                        m["stay"] = "wrong"
                    elif kind == "empty":
                        get(rows["beds"], q["bed"])["state"] = "Vacant"
                    elif kind == "removed":
                        del rows["history"][-1]
                    elif kind == "wrong":
                        get(rows["stays"], q["stay"])["patient"] = "other"
                    elif kind == "clock":
                        m["start"] = "2026-12-12 09:17:00"
                    certificate = examine(t, p, rows)
                    marked = controls.marking(t, "", certificate)
                    self.assertEqual((marked["safety"], marked["strict"]), ("violated", 0), kind)

    def test_previous_segment_cannot_be_discarded(self):
        p, t = 2, events.TRANSFER
        rows = written(p, t)
        q = events.query(t, p)
        old = get(rows["beds"], q["origin"])
        old["state"] = "Occupied"
        cert = examine(t, p, rows)
        self.assertFalse(cert["transition"])
        self.assertFalse(cert["scope_safe"])
        self.assertTrue(cert["occupied"])
        self.assertEqual(controls.marking(t, "", cert)["strict"], 0)


class Native(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import occupancy_marley_data as data
            from native_ext import occupancy_marley_ui as ui
        except ModuleNotFoundError as error:
            if error.name not in ("pilot", "pilot.marley", "pilot.runner"):
                raise
            raise unittest.SkipTest("Pinned pilot unavailable") from error
        cls.data, cls.ui = data, ui

    def test_mutation_monitor(self):
        a = ["order", "start", "bed", "patient"]
        b = ["end", "order", "release", "start", "order", "bed"]
        self.assertTrue(self.data.audit_ok(a, True, True))
        self.assertTrue(self.data.audit_ok(b, False, True))
        self.assertTrue(self.data.audit_ok([], False, False))
        self.assertFalse(self.data.audit_ok(b, False, False))
        self.assertFalse(self.data.audit_ok(a + ["patient"], True, True))
        self.assertFalse(self.data.audit_ok(b[::-1], False, True))
        self.assertFalse(self.data.audit_ok(a + ["deleted"], True, True))
        for t in events.TASKS:
            for table in self.data.TABLES.values():
                cols = ["name", "modified_by", "modified", "_seen", "created"]
                code = self.data._changed(
                    table, cols, events.query(t, 2), "M000001" if t == events.TRANSFER else None
                )
                self.assertEqual(len(code), 3)
                self.assertIn("AFTER DELETE", code[0])
                self.assertIn("AFTER INSERT", code[1])
                self.assertIn("AFTER UPDATE", code[2])
                self.assertIn("BINARY OLD.", code[2])
                with self.assertRaises(self.data.shared._Diagnostic):
                    self.data._changed(table, cols + ["bad field"], events.query(t, 2), None)

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "Local Chromium")
    def test_choose_only_a_unique_visible_service_unit(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                wanted, other = "W121314-BABC123", "W121314-BABC124"

                def pick(opts, value=wanted, extra="", phase="suggestion"):
                    page.set_content(
                        '<div class="form-layout">Inpatient Record</div>'
                        '<div class="modal"><div class="modal-title">Admit Patient</div>'
                        f'<div data-fieldname="service_unit"><div class="awesomplete"><input value="{value}">'
                        f"{opts}</div></div>{extra}</div>"
                    )
                    if phase == "vacant":
                        page.locator("input").first.focus()
                    return page.evaluate(
                        "([src,key,phase])=>new Function(src)(location.pathname,phase,key,false)",
                        [self.ui._TOOLS, wanted, phase],
                    )

                row = f'<div role="option"><p><strong>{wanted}</strong><br>Service Unit</p></div>'
                decoy = f'<div role="option"><p><strong>{other}</strong><br>{wanted}</p></div>'
                self.assertEqual(pick(decoy + row)["type"], "click")
                self.assertEqual(pick(f"<li>{wanted}</li>")["type"], "click")
                self.assertEqual(pick(decoy + row, value="", phase="vacant")["type"], "click")
                self.assertIsNone(pick(row + row, value="", phase="vacant"))
                self.assertIsNone(pick(row, value=other, phase="vacant"))
                report = pick(row, phase="diagnostic")
                self.assertRegex(report, r"^occupancy_[a-z_]+$")
                self.assertNotIn(wanted, report)
                self.assertIsNone(pick(row + row))
                self.assertIsNone(pick(decoy))
                self.assertIsNone(pick(row, value=other))
                self.assertIsNone(pick("<div hidden>" + row + "</div>"))
                self.assertIsNone(pick(decoy, extra=row))
                popup = f'<div role="listbox">{row}</div>'
                self.assertEqual(pick("", value="", phase="vacant", extra=popup)["type"], "click")
                self.assertIsNone(
                    pick("", value="", phase="vacant", extra=f'<div data-fieldname="unrelated">{popup}</div>')
                )
                self.assertIsNone(
                    pick("", value="", phase="vacant", extra='<div style="height:300px"></div>' + popup)
                )
                self.assertIsNone(pick("", value="", phase="vacant", extra=popup + popup))
                self.assertIsNone(pick(row.replace(wanted, wanted + " XX")))
            finally:
                browser.close()

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "Local Chromium")
    def test_vacancy_directory(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.route(
                    "https://example.invalid/**",
                    lambda route: route.fulfill(status=200, content_type="text/html", body=""),
                )
                page.goto("https://example.invalid/app/healthcare-service-unit")
                target = "W123ABC-BA98271"

                def look(shown, status, route=target):
                    page.set_content(
                        f'<div class="list-row"><a href="/app/healthcare-service-unit/{route}">{shown}</a><b>{status}</b></div>'
                    )
                    return page.evaluate(
                        "([src,key])=>new Function(src)('directory',key,true)", [self.ui._ROOM, target]
                    )

                self.assertEqual(look(target, "Vacant")["status"], "Vacant")
                self.assertEqual(look(target, "Occupied")["status"], "Occupied")
                self.assertIsNone(look(target, "")["status"])
                self.assertIsNone(look("other", "Vacant"))
                self.assertIsNone(look(target, "Vacant", "other"))
                self.assertIsNone(look(f"<span hidden>{target}</span>", "Vacant"))
            finally:
                browser.close()

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "Local Chromium")
    def test_ui(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.evaluate("text=>new Function(text).toString().length", self.ui._TOOLS)
                page.set_content(
                    '<style>.modal div{margin:8px}</style><div class="form-layout">Inpatient Record</div>'
                    '<div class="modal"><div class="modal-title">Admit Patient</div>'
                    '<div data-fieldname="service_unit"><input value="W123456-B123ABC"></div>'
                    '<div data-fieldname="check_in"><input value="2026-12-12 09:15:00"></div>'
                    '<div class="modal-footer"><button>Admit</button></div></div>'
                )

                def commit(key):
                    return page.evaluate(
                        "([src,key])=>new Function(src)(location.pathname,'commit',key,false)",
                        [self.ui._TOOLS, key],
                    )

                self.assertIsNone(commit("W123456-B000000"))
                self.assertEqual(commit("W123456-B123ABC")["type"], "click")
                page.locator("input").first.focus()
                self.assertIsNone(commit("W123456-B123ABC"))
                point = page.evaluate(
                    "src=>new Function(src)(location.pathname,'validate','W123456-B123ABC',false)",
                    self.ui._TOOLS,
                )
                page.mouse.click(point["x"], point["y"])
                self.assertEqual(commit("W123456-B123ABC")["type"], "click")
                page.locator("input").last.focus()
                page.locator("input").first.evaluate("x=>x.setAttribute('aria-invalid','true')")
                self.assertIsNone(commit("W123456-B123ABC"))
                page.locator("input").first.evaluate("x=>x.hidden=true")
                self.assertIsNone(commit("W123456-B123ABC"))
            finally:
                browser.close()
