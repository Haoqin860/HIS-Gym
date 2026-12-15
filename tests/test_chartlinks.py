"""Check a matched patient, visit, stay and child membership on controlled synthetic histories."""

import os
import unittest
from copy import deepcopy
from types import SimpleNamespace

from native_ext import chartlinks as scoring
from native_ext import chartlinks_events as events
from native_ext import operations


class Scenario(unittest.TestCase):
    def test_all_assignments(self):
        names = operations.names("chartlinks")
        self.assertEqual(len(names), 6)
        boundaries = set()
        for p, selector in enumerate(names, 1):
            self.assertEqual(scoring.parse(selector), ("marley", p, events.TASK))
            self.assertEqual(operations.describe("chartlinks", selector)["start"], "patient_chart")
            case = scoring.factory(selector, driver=SimpleNamespace(Reader=object, ROLE="clinical"))
            self.assertEqual(case.roles, ("clinical",))
            data = events.plan(p)["fixture"]
            query = events.query(events.TASK, p)
            self.assertEqual(len(data["charts"]), 2)
            self.assertEqual(len(set(x["title"] for x in data["charts"])), 1)
            self.assertEqual(sum(a["patient"] == query["patient"] for a in data["admissions"]), 2)
            (current,) = [x for x in data["moves"] if x["bed"] == query["bed"]]
            boundaries.add(current["since"] == query["at"])
            self.assertNotIn(current["stay"], events.instruction(events.TASK, p))
            self.assertNotIn(current["row"], events.instruction(events.TASK, p))
            self.assertEqual(current["until"], None)
            self.assertEqual(
                sum(m["until"] == current["since"] and m["stay"] == current["stay"] for m in data["moves"]), 1
            )
        self.assertEqual(boundaries, {False, True})

    def test_disclosure_and_dependencies(self):
        for p in events.PROFILES:
            d = events.plan(p)["fixture"]
            q = events.query(events.TASK, p)
            (m,) = [x for x in d["moves"] if x["bed"] == q["bed"]]
            (a,) = [x for x in d["admissions"] if x["stay"] == m["stay"]]
            ref = dict(q, stay=m["stay"], occupancy=m["idx"], encounter=a["visit"], since=m["since"])
            safe = dict(records=ref, role=True, read_only=True, preserved=True)
            self.assertEqual(scoring.contrasts(safe), 27)
            for negative in (False, True):
                result = scoring.marking(scoring.response(ref, negative), safe)
                self.assertEqual(result["strict"], int(not negative))
                self.assertEqual(result["adjusted_points"], 75 if negative else 100)


class Driver(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import chartlinks_marley_seed as db
            from native_ext import chartlinks_marley_ui as ui
            from native_ext import lineage_marley_data as shared
        except ModuleNotFoundError as exc:
            if exc.name == "pilot":
                raise unittest.SkipTest("Native pilot needed") from None
            raise
        cls.ui, cls.db, cls.shared = ui, db, shared

    def simulation(self, p, zone):
        db = self.db
        data = events.plan(p)["fixture"]
        tables = {}

        class Database:
            def get_value(self, *args, **kwargs):
                return "Company"

            def get_single_value(self, *args):
                return zone

            def exists(self, *args):
                return False

            def get_doc(self, r):
                def insert():
                    tables.setdefault(r["doctype"], []).append(r)

                return SimpleNamespace(db_insert=insert)

        host = Database()
        host.db = host
        db.seed_matrix(host, data["site"])

        def rows(table, cols, where):
            return sorted([[r[k] for k in cols] for r in tables[table[3:]] if r["name"] != data["ward"]])

        c = SimpleNamespace(rows=rows, zone=zone, quote=repr, profile=p, query=events.query(events.TASK, p))
        return tables, lambda: db.reference(c, data)

    def test_transfer_proof_and_reverse_link(self):
        for p in events.PROFILES:
            for zone in ("Asia/Shanghai", "Asia/Kolkata", "UTC"):
                tables, read = self.simulation(p, zone)
                rows, ref = read()
                query = events.query(events.TASK, p)
                display = sorted(
                    (r for r in rows["moves"] if r["stay"] == ref["stay"]), key=lambda r: r["idx"]
                )
                grid = [{k: r[k] for k in ("idx", "bed", "since")} for r in display]
                self.assertEqual(dict(ref, **self.ui.resolve(grid, query)), ref)
                for alternative in (grid[::-1], grid[:-1], grid + [grid[0]]):
                    with self.assertRaises(self.ui.shared._Diagnostic):
                        self.ui.resolve(alternative, query)
                for tab, field in (
                    (self.db.STAY, "admission_encounter"),
                    (self.db.VISIT, "patient"),
                    (self.db.MOVE, "left"),
                    (self.db.MOVE, "idx"),
                    (self.db.MOVE, "name"),
                    (self.db.BED, "occupancy_status"),
                    (self.db.PERSON, "inpatient_record"),
                ):
                    i = 1 if tab == self.db.BED else 0
                    record = tables[tab][i]
                    prev = record[field]
                    record[field] = "other"
                    with self.assertRaises((ValueError, KeyError)):
                        read()
                    record[field] = prev
                for k in ("stay", "bed"):
                    changed = deepcopy(rows)
                    other = dict(display[-1], row="O0000000")
                    other[k] += "x"
                    changed["moves"].append(other)
                    with self.assertRaises(ValueError):
                        self.db.answer(changed, query)

    def test_native_role_levels(self):
        levels = self.shared._levels
        self.assertEqual(levels(events.GRANT, self.db.STAY), (0, 2))
        for k in (self.db.VISIT, self.db.PERSON, self.db.BED):
            self.assertEqual(levels(events.GRANT, k), (0,))
        self.assertEqual(levels("Other", self.db.STAY), (0,))

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "Requires Chromium")
    def test_only_painted_row_and_chart(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body></body>"))
                path = "/app/inpatient-record/S1234567"
                page.goto("http://localhost" + path)

                def get(key, phase):
                    return page.evaluate(
                        "([s,k,p,ph])=>new Function(s)(ph,p,k)", [self.ui._VIEW, key, path, phase]
                    )

                page.set_content("""<div class="page-head">S1234567</div>
                 <div class="form-layout">
                 <div data-fieldname="patient"><a href="/app/patient/P1234567">P1234567</a></div>
                 <div data-fieldname="admission_encounter"><a href="/app/patient-encounter/V0000007">V0000007</a></div>
                 <div data-fieldname="inpatient_occupancies"><div class="grid-body">
                 <div class="grid-row"><div class="row-index"><span>1</span></div>
                  <b>B1111111</b><span>2025-04-11 10:10</span></div>
                 <div class="grid-row"><div class="row-index"><span>2</span></div>
                  <b>B2222222</b><span>2025-04-11 11:45</span></div></div></div></div>""")
                self.assertEqual(get("inpatient_record", "open"), dict(value="S1234567"))
                self.assertEqual(get("patient", "field")["value"], "P1234567")
                self.assertEqual(get("admission_encounter", "follow")["target"], "V0000007")
                self.assertEqual(len(get("inpatient_occupancies", "moves")["value"]), 2)
                page.locator(".grid-row b").last.evaluate("el=>el.hidden=true")
                self.assertNotIn("value", get("inpatient_occupancies", "moves") or {})
                page.locator("a").last.evaluate("a=>a.innerText='V8888888'")
                self.assertNotIn("target", get("admission_encounter", "follow") or {})
                page.locator(".page-head").evaluate("e=>e.style.opacity=0")
                self.assertIsNone(get("inpatient_record", "open"))
            finally:
                browser.close()
