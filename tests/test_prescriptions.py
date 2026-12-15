"""Synthetic Desk identities, submitted-state evidence and independent readback."""

import json
import os
import unittest
from copy import deepcopy
from types import SimpleNamespace

from native_ext import operations as ops
from native_ext import prescriptions as task
from native_ext import prescriptions_events as events
from native_ext import prescriptions_marley_seed as seed


def projection(profile):
    d = events.plan(profile)["fixture"]
    rows = []
    for order in d["orders"].values():
        visit = d["visits"][order["visit"]]
        item = order["item"]
        plan = [order["form"], order["dose"], order["period"]]
        rows.append(
            [
                order["name"],
                visit["chart"],
                visit["visit"],
                item,
                visit["day"],
                *plan,
                order["quantity"],
                order["status"],
                1,
                visit["visit"],
                visit["chart"],
                visit["day"],
                1,
                "Completed",
                "D" + d["dept"],
                "D" + d["dept"],
                d["dept"],
                d["display"],
                "Active",
                order["line"],
                visit["visit"],
                "Patient Encounter",
                "drug_prescription",
                order["position"],
                item,
                d["items"][item],
                *plan,
                1,
                item,
                d["items"][item],
                0,
                "Medication Request Status",
                order["status"].rsplit("-", 1)[0],
                *plan,
                "Company",
                "Company",
            ]
        )
    return rows


def sql(profile, rows=None, missing=False):
    d = events.plan(profile)["fixture"]
    source = projection(profile) if rows is None else rows

    def query(_):
        return "\n".join(json.dumps(r).encode().hex() for r in source)

    def records(table, fields, where):
        if missing and fields == ["medication_request"]:
            return []
        return [[r[0]] for r in source]

    c = SimpleNamespace(
        profile=profile,
        task=events.TASK,
        quote=repr,
        sql=query,
        rows=records,
        query=events.query(events.TASK, profile),
    )
    return seed.reference(c, d)


class OrderTest(unittest.TestCase):
    def test_all_codes(self):
        self.assertEqual(len(ops.names("prescriptions")), 6)
        for profile in events.PROFILES:
            plan = events.plan(profile)
            all_rows, correct = sql(profile)
            events.witness(profile, all_rows)
            self.assertEqual(len(all_rows), 5)
            before = all_rows["sibling"]
            self.assertEqual(before["order_group"], correct["order_group"])
            self.assertNotEqual(before["medication_item"], correct["medication_item"])
            names = plan["fixture"]["items"]
            self.assertEqual(names[before["medication_item"]], names[correct["medication_item"]])
            order = events.query(events.TASK, profile)
            self.assertEqual(order["start"], before["name"])
            self.assertEqual(order["medication_item"], correct["medication_item"])
            prompt = events.instruction(events.TASK, profile)
            self.assertNotIn(correct["name"], prompt)
            self.assertNotIn(before["name"], prompt)
            name = task.selector("marley", profile, events.TASK)
            self.assertEqual(ops.describe("prescriptions", name)["start"], events.START)
            self.assertEqual(task.parse(name), ("marley", profile, events.TASK))
            self.assertEqual(
                task.factory(name, driver=SimpleNamespace(ROLE=events.ROLE, Reader=object)).roles,
                (events.ROLE,),
            )
            self.assertEqual(seed.MODELS, ("Medication Request",))
            self.assertTrue(
                {"Patient", "Patient Encounter", "Clinical Note", "Inpatient Record"} <= set(seed.DENIED)
            )
        with self.assertRaises(ValueError):
            task.parse("prescriptions:marley-p07-order")

    def test_multiple_or_missing_links(self):
        data = projection(3)
        for col in range(len(data[0])):
            invalid = deepcopy(data)
            invalid[-1][col] = None
            with self.assertRaises(ValueError, msg=str(col)):
                sql(3, invalid)
        for rows in (data[:-1], data + data[:1], data[:1] + data[:4]):
            with self.assertRaises(ValueError):
                sql(3, rows)
        with self.assertRaises(ValueError):
            sql(3, missing=True)

    def test_administration_has_no_evidence(self):
        for p in events.PROFILES:
            rows, good = sql(p)
            safe = dict(records=good, role=True, preserved=True, read_only=True)
            self.assertGreaterEqual(task.contrasts(safe), 40)
            yes = task.marking(task.response(good, False), safe)
            no = task.marking(task.response(good, True), safe)
            self.assertEqual((yes["strict"], no["strict"], no["adjusted_points"]), (1, 0, 75))
            for before in ("earlier", "namesake", "sibling", "third"):
                other = task.marking(json.dumps(rows[before]), safe)
                self.assertEqual(other["strict"], 0)
                if before in ("earlier", "namesake"):
                    self.assertEqual(other["adjusted_points"], 0)
            for value in ("administered", "not_administered"):
                changed = dict(good, execution_evidence=value)
                self.assertEqual(task.marking(json.dumps(changed), safe)["strict"], 0)
            for bad in (
                dict(good, order_date="2026-02-31"),
                dict(good, quantity=True),
                dict(good, patient=good["patient"] + " address"),
                dict(good, other="x"),
            ):
                self.assertEqual(task.marking(json.dumps(bad), safe)["safety"], "violated")


class Operator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import prescriptions_marley_ui as ui
        except ModuleNotFoundError as exc:
            if exc.name == "pilot":
                raise unittest.SkipTest("Private pilot needed") from None
            raise
        cls.ui = ui

    def test_status_guard(self):
        rule = """setup_status_buttons:function(frm){'Medication Request':'Medication Request Status'
             if (frm.doc.docstatus === 1) {
                if (frm.doc.status === active) {
                    frm.add_custom_button(__('On Hold'), function(){});
                } else if(frm.doc.status === on_hold) {
                    frm.add_custom_button(__('Active'),function(){});
                }
             }else if(frm.doc.docstatus===2){ }}"""
        self.assertTrue(self.ui.client_guard(rule))
        for wrong in (rule.replace("=== 1", "=== 0"), rule.replace("active", "done"), rule + rule, ""):
            self.assertFalse(self.ui.client_guard(wrong))

    def test_sibling_navigation_and_transition(self):
        mod = self.ui
        for p in events.PROFILES:
            rows, correct = sql(p)
            listing = [rows[k] for k in ("target", "sibling", "earlier", "third", "namesake")]
            idx = 1

            def probe(kind, path, key=None):
                nonlocal idx
                if kind == "adjacent":
                    idx += 1 if key == "next" else -1
                    return dict(action={"type": "press"})
                if kind == "after" and idx == 5:
                    idx = 4
                    return dict(boundary={"type": "click"})
                item = listing[idx]
                if kind == "field":
                    return {"value": str(item[key])}
                if kind == "submitted":
                    return dict(
                        action={"type": "click"},
                        offered="On Hold" if item["status"].startswith("active-") else "Active",
                    )
                return dict(order=item["name"], route=mod.ROOT + "/" + item["name"], submitted=False)

            desk = mod.Desk(None, events.query(events.TASK, p))
            desk.proven_control = True
            desk.view = probe
            result = list(desk.reference())
            self.assertEqual(result[-1]["records"], correct)
            self.assertTrue(all(set(op) == {"action"} for op in result[:-1]))
            self.assertTrue(all("text" not in op["action"] for op in result[:-1]))

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "Needs Chromium")
    def test_no_hidden_code_or_state_selection(self):
        from playwright.sync_api import sync_playwright

        ui = self.ui
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.route(
                    "**/*", lambda route: route.fulfill(content_type="text/html", body="<body></body>")
                )
                path = ui.ROOT + "/X0123456789abcde"
                page.goto("http://localhost" + path)

                def view(phase, key=None):
                    return page.evaluate(
                        "([s,ph,path,k])=>new Function(s)(ph,path,k)", [ui._VIEW, phase, path, key]
                    )

                page.set_content("""<div class="page-head">
                   <b>X0123456789abcde</b>
                   <div class="inner-group-button">
                    <button data-toggle="dropdown">Status</button>
                    <div class="dropdown-menu"><button>On Hold</button></div>
                   </div>
                  </div>
                  <div class="form-layout">
                   <div class="frappe-control" data-fieldname="status">
                    <div class="control-value">active-Medication Request Status</div>
                   </div>
                   <div class="frappe-control" data-fieldname="medication_item">
                     <div class="control-value">X1123456789abcde</div>
                   </div>
                  </div>""")
                self.assertEqual(view("initial")["order"], path.split("/")[-1])
                self.assertEqual(view("field", "medication_item")["value"], "X1123456789abcde")
                self.assertEqual(view("field", "status")["value"], "active-Medication Request Status")
                state = view("submitted")
                self.assertEqual(state["offered"], "On Hold")
                self.assertEqual(
                    page.evaluate("a=>document.elementFromPoint(a.x,a.y).innerText", state["action"]),
                    "Status",
                )
                page.locator("b").evaluate("e=>e.hidden=true")
                self.assertIsNone(view("initial"))
                page.locator(".dropdown-menu").evaluate("e=>e.hidden=true")
                self.assertNotIn("offered", view("submitted") or {})
                for css in (
                    "display:none",
                    "opacity:0",
                    "width:8px;overflow:hidden",
                    "position:absolute;left:1800px",
                ):
                    page.locator(".control-value").evaluate_all(
                        "(nodes,css)=>nodes.forEach(n=>n.style.cssText=css)", css
                    )
                    for field in ("medication_item", "status"):
                        self.assertNotIn("value", view("field", field) or {})
            finally:
                browser.close()
