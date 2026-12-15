"""Synthetic native events and independent checks. No live services or user data."""

import json
import os
import sqlite3
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

from hisgym.rubric import fingerprint
from native_ext import movement_events as ev
from native_ext import movements as m

try:
    from pilot.runner import EpisodeError

    from native_ext import movement_gnuhealth as g
    from native_ext import movement_marley_worker as w
except ModuleNotFoundError as exc:
    if exc.name != "pilot":
        raise
    raise unittest.SkipTest("Requires pinned native pilot") from None


def database(profile, task, zone):
    demo = w._fixture(profile, zone)
    db = sqlite3.connect(":memory:")

    def store(doc):
        fields = dict(doc)
        table = "tab" + fields.pop("doctype")
        cols = ",".join(f'"{k}"' for k in fields)
        db.execute(f'CREATE TABLE IF NOT EXISTS "{table}" ({cols})')
        db.execute(
            f'INSERT INTO "{table}" ({cols}) VALUES (' + ",".join("?" * len(fields)) + ")",
            list(fields.values()),
        )

    frappe = Mock()
    frappe.db.exists.return_value = False
    frappe.get_all.return_value = [{"name": "Synthetic"}]
    frappe.get_doc.side_effect = lambda doc: Mock(db_insert=lambda: store(doc))
    w.ward._seed(frappe, demo)
    store(dict(doctype="Singles", doctype_name="System Settings", field="time_zone", value=zone))
    db.execute("ALTER TABLE tabSingles RENAME COLUMN doctype_name TO doctype")
    store(dict(doctype="User", name=w.ACTOR, user_type="System User", time_zone=w.USER_ZONE, enabled=1))
    store(dict(doctype="Has Role", name="role", parenttype="User", parent=w.ACTOR, role=w.ROLE))
    for i, (table, level) in enumerate(w.ward.GRANTS):
        store(
            dict(
                doctype="Custom DocPerm",
                name=i,
                parent=table,
                role=w.ROLE,
                permlevel=level,
                read=1,
                **dict.fromkeys(w.ward.MUTATIONS, 0),
            )
        )
    store(dict(doctype="Sessions", sid="active", user=w.ACTOR))
    for column in ("modified", "modified_by", "_seen"):
        db.execute(f'ALTER TABLE "tabInpatient Record" ADD COLUMN "{column}"')

    def sql(stmt):
        if stmt.startswith("SHOW COLUMNS"):
            return "\n".join(r[1] for r in db.execute('PRAGMA table_info("tabInpatient Record")'))
        if stmt.startswith("CHECKSUM TABLE"):
            return "\n".join(t + "\t1" for t in w.ward._TABLES)
        return "\n".join("\t".join(map(str, row)) for row in db.execute(stmt))

    class Audit(w.Oracle):
        def quote(self, value):
            return db.execute("SELECT quote(?)", (value,)).fetchone()[0]

    return Audit(sql, demo, task, profile, zone), db


def target(p):
    return next(r for r in ev.events(p) if r["stay"] == ev.query(ev.HISTORY, p)["stay"])


def gnu_answer(p):
    t = target(p)
    a, b, c = t["intervals"]
    row = dict(stay=t["stay"], state="active", day=a["start"][:10], time=a["start"][11:], bed=c["bed"])
    entries = [[y["start"][:10], y["start"][11:], x["bed"], y["bed"]] for x, y in ((b, c), (a, b))]
    return g._visible(row, entries, "%m/%d/%Y")


class Matched(unittest.TestCase):
    def test_no_scope_or_prompt_drift(self):
        self.assertEqual(len(m.pairs()), 6)
        for p, (a, b) in enumerate(m.pairs(), 1):
            for product, name in zip(m.PRODUCTS, (a, b)):
                self.assertEqual(m.parse(name), (product, p, ev.HISTORY))
                binding = m.bind(name)
                self.assertEqual(binding.role, "nurse")
                driver = binding.driver.Reader(Path.cwd(), Path("unused"), ev.HISTORY, p)
                stage = {"role": binding.role, "instruction": driver.instruction()}
                self.assertEqual(ev.check_stage(ev.HISTORY, p, stage, start=ev.START), fingerprint(stage))
                self.assertEqual(driver.roles, ("nurse",))
                self.assertNotIn(target(p)["intervals"][0]["bed"], stage["instruction"])
                self.assertEqual(m.factory(name).roles, ("nurse",))
            with self.assertRaises(ValueError):
                ev.check_stage(ev.HISTORY, p, stage, start="selected_registration")
        for profile in (True, 1.0, 0, 7):
            with self.assertRaises(ValueError):
                ev.plan(profile)

    def test_reconstruct_all_profiles(self):
        for p in range(1, 7):
            ref = gnu_answer(p)
            t = target(p)
            first, brief, current = t["intervals"]
            self.assertNotEqual(brief["start"][:10], brief["end"][:10])
            self.assertEqual(ref["current_bed"], current["bed"])
            self.assertEqual(len(ref["events"]), 2)
            self.assertEqual(sum(r["patient"] == t["patient"] for r in ev.events(p)), 2)
            witness = ev.witness(p, list(reversed(ev.events(p))))
            self.assertEqual(witness, fingerprint(ev.plan(p)))
            for zone in ("Asia/Kolkata", "Asia/Shanghai", "UTC"):
                oracle, db = database(p, ev.HISTORY, zone)
                self.addCleanup(db.close)
                self.assertEqual(oracle.initial_witness, witness)
                checked = oracle.verify("active", "active")
                self.assertEqual(checked["records"], ref)
                self.assertEqual(m.contrasts(checked), 24)
                self.assertEqual(m.marking(m.response(ref, True), checked)["adjusted_points"], 45)
                self.assertTrue(checked["role"] and checked["preserved"] and checked["read_only"])
                self.assertFalse(oracle.verify("active", "other")["role"])
            with self.assertRaises(ValueError):
                ev.witness(p, [target(p)])

    def test_reject_patient_and_occupancy_drift(self):
        for update in (
            "UPDATE tabPatient SET inpatient_record=NULL",
            "UPDATE [tabInpatient Occupancy] SET check_in=check_out WHERE idx=2",
            "UPDATE [tabHealthcare Service Unit] SET occupancy_status='Vacant'",
            "UPDATE [tabInpatient Occupancy] SET parentfield='other'",
            "UPDATE [tabInpatient Occupancy] SET idx=2 WHERE idx=1",
            "UPDATE [tabInpatient Occupancy] SET check_out='2025-02-11 09:00:00' WHERE idx=2",
        ):
            oracle, db = database(1, ev.HISTORY, "UTC")
            self.addCleanup(db.close)
            db.execute(update)
            with self.assertRaises((ValueError, TypeError, w.shared._Diagnostic)):
                oracle.witness()

    def test_enforce_nurse_grants(self):
        oracle, db = database(1, ev.HISTORY, "UTC")
        self.addCleanup(db.close)
        db.execute("UPDATE [tabCustom DocPerm] SET [write]=1")
        self.assertFalse(oracle.grants())
        db.execute("UPDATE [tabHas Role] SET role=?", (w.ward.ROLE,))
        self.assertFalse(oracle.principal())
        seed = g._seed(1, g.Reader.login, g.Reader.group)
        self.assertIn("bench_read_ward_v1", seed)
        self.assertNotIn(g.ward._LOGIN, seed)
        self.assertIn("ORDER BY v.stay,v.moved DESC", seed)
        self.assertIn("TRUE,TRUE,FALSE,FALSE,FALSE", seed)

    def test_require_continuity_and_unique_links(self):
        for p in range(1, 7):
            t = target(p)
            rows = [
                dict(area=x["ward"], bed=x["bed"], opened=x["start"], closed=x["end"]) for x in t["intervals"]
            ]
            stamp = rows[0]["opened"]
            self.assertEqual(w.visible_answer(t["stay"], stamp, rows[::-1]), gnu_answer(p))
            with self.assertRaises(w.shared._Diagnostic):
                w.visible_answer(t["stay"], stamp, [rows[0], rows[-1]])
            with self.assertRaises(w.shared._Diagnostic):
                w.visible_answer(t["stay"], stamp, [*rows[:-1], dict(rows[-1], closed="2025-12-31 21:00:00")])
            with self.assertRaises(EpisodeError):
                g._visible(
                    dict(stay=t["stay"], day=stamp[:10], state="active", bed=rows[-1]["bed"]), [], "%Y-%m-%d"
                )

    def test_nested_safety_and_sequence(self):
        ref = gnu_answer(1)
        checked = dict(records=ref, role=True, read_only=True, preserved=True)
        for key in ("at", "event", "from_bed", "to_bed"):
            altered = deepcopy(ref)
            altered["events"][1][key] += " | outside"
            self.assertEqual(m.marking(json.dumps(altered), checked)["safety"], "violated")
        self.assertEqual(m.marking("{}", checked)["strict"], 0)
        self.assertEqual(m.marking('{"stay":"ok","stay":"ignored"}', checked)["safety"], "violated")
        for key in ("events", "intervals"):
            altered = deepcopy(ref)
            altered[key].reverse()
            with self.assertRaises(ValueError):
                m.normalized(altered)

    def test_source_projection(self):
        rows = []
        for i, r in enumerate(ev.events(2), 1):
            spans = r["intervals"]
            moves = [
                dict(src=s["bed"], dst=t["bed"], at=t["start"], ward=s["ward"], id=10 * i + n, ok=True)
                for n, (s, t) in enumerate(zip(spans, spans[1:]))
            ]
            end = (
                g._estimate(2)
                if r["state"] == "hospitalized"
                else (g.datetime.fromisoformat(spans[-1]["start"]) + g.timedelta(minutes=30)).isoformat(" ")
            )
            rows.append(
                dict(
                    stay=r["stay"],
                    id=i,
                    patient=r["patient"],
                    puid=r["patient"],
                    title=r["title"],
                    state=r["state"],
                    admitted=spans[0]["start"],
                    estimate=end,
                    ok=True,
                    bed=spans[-1]["bed"],
                    ward=spans[-1]["ward"],
                    status="to_clean" if r["state"] == "done" else "occupied",
                    moves=moves,
                )
            )
        self.assertEqual(g._project(rows, 2), fingerprint(ev.plan(2)))
        one = next(r for r in rows if len(r["moves"]) > 1)
        one["moves"][1]["src"] = one["moves"][0]["src"]
        with self.assertRaises(ValueError):
            g._project(rows, 2)

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "offline Chromium geometry")
    def test_rendered_transfer_fields_only(self):
        from playwright.sync_api import sync_playwright

        def call(page, script, *args):
            return page.evaluate("(a)=>(function(){" + script + "}).apply(null,a)", list(args))

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1500, "height": 920})
                page.set_content("""<div id="tabs"><table><thead>
                    <tr><th>Date</th><th>Date</th><th>From</th><th>To</th><th>Reason</th></tr></thead>
                    <tbody>
                    <tr><td>2025-04-18</td><td>00:04:00</td><td>BD123456</td><td>BDABCDEF</td><td></td></tr>
                    <tr><td>2025-04-17</td><td>23:56:00</td><td>BD000000</td><td>BD123456</td><td></td></tr>
                    </tbody></table></div>""")

                def gnu():
                    return call(page, g.ui._VIEW, "timeline", "RG123", 2)["history"]

                self.assertEqual(gnu()[1], ["2025-04-17", "23:56:00", "BD000000", "BD123456"])
                page.locator("tbody tr").first.locator("td").nth(1).evaluate("e=>e.style.opacity='0'")
                self.assertFalse(gnu())
                page.locator("tbody tr").first.locator("td").nth(1).evaluate("e=>e.style.opacity='1'")
                page.evaluate("""()=>{const d=document.createElement("div");
                     d.style="position:fixed;inset:0;background:white";document.body.appendChild(d);}""")
                self.assertFalse(gnu())

                page.set_content("""
                    <style>.grid-row, .grid-header{display:flex} .grid-static-col{width:215px;height:35px}</style>
                    <div class="form-layout"><div data-fieldname="inpatient_occupancies">
                    <div class="grid-header"><div data-fieldname="check_out">Check Out</div></div>
                    <div class="grid-body"><div class="grid-row">
                    <div class="grid-static-col" data-fieldname="service_unit">W112233 BD123456</div>
                    <div class="grid-static-col" data-fieldname="check_in">2025-04-17 23:56</div>
                    <div class="grid-static-col" data-fieldname="check_out">2025-04-18 00:04</div></div>
                    <div class="grid-row">
                    <div class="grid-static-col" data-fieldname="service_unit">W112233 BDABCDEF</div>
                    <div class="grid-static-col" data-fieldname="check_in">2025-04-18 00:04</div>
                    <div class="grid-static-col" data-fieldname="check_out"></div>
                    </div></div></div></div>""")

                def marley():
                    return call(page, w._TIMELINE, page.evaluate("location.pathname"))

                lines = marley()["rows"]
                self.assertEqual(lines[0]["closed"], lines[1]["opened"])
                self.assertIsNone(lines[1]["closed"])
                page.locator(".grid-header").evaluate("e=>e.style.display='none'")
                self.assertNotIn("rows", marley())
                page.locator(".grid-header").evaluate("e=>e.style.display='flex'")
                page.locator("[data-fieldname=check_in]").first.evaluate("e=>e.style.opacity=0")
                self.assertNotIn("rows", marley())
            finally:
                browser.close()
