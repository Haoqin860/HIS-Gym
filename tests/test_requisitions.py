"""Historical input and independent scoring checks for all six profiles."""

import json
import os
import sqlite3
import unittest
from copy import deepcopy
from types import SimpleNamespace

from native_ext import operations
from native_ext import requisitions as family
from native_ext import requisitions_events as events
from native_ext import requisitions_marley_seed as seed


class Inputs(unittest.TestCase):
    def setUp(self):
        self.assertEqual(len(operations.names("requisitions")), 6)

    def test_six(self):
        for p in events.PROFILES:
            plan = events.plan(p)
            name = family.selector("marley", p, events.TASK)
            self.assertEqual(operations.describe("requisitions", name)["start"], events.START)
            self.assertEqual(events.PINS[p], plan["original"])
            q = events.query(events.TASK, p)
            self.assertNotEqual(q["request"], q["start"])
            self.assertEqual(q["start"], plan["fixture"]["orders"]["B"]["number"])
            d = plan["fixture"]
            rows = {}
            for l, o in d["orders"].items():
                visit = d["visits"][o["parent"]]
                item = d["tests"][o["test"]]
                rows[l] = dict(
                    request=o["number"],
                    patient=visit["chart"],
                    encounter=visit["number"],
                    test=item["name"],
                    code=item["code"],
                    quantity=1,
                    priority=o["priority"],
                    status=o["state"],
                    docstatus=1,
                )
            self.assertEqual(events.digest(plan), events.witness(p, rows))
            corrupt = deepcopy(rows)
            corrupt["D"]["priority"] = rows["A"]["priority"]
            with self.assertRaises(ValueError):
                events.witness(p, corrupt)
            r = rows["A"]
            checked = dict(records=r, role=True, preserved=True, read_only=True)
            self.assertEqual(family.contrasts(checked), 33)
            for other in "BCD":
                self.assertEqual(family.marking(json.dumps(rows[other]), checked)["adjusted_points"], 0)
            self.assertEqual(family.marking(family.response(r, True), checked)["adjusted_points"], 75)
            self.assertEqual(
                seed.seen_keys(events.TASK, rows)[events.TEST], {d["tests"][k]["name"] for k in (0, 1)}
            )
            self.assertEqual(rows["A"]["patient"], rows["C"]["patient"])
            self.assertNotEqual(rows["D"]["patient"], rows["A"]["patient"])
            self.assertEqual(rows["A"]["encounter"], rows["B"]["encounter"])

    def test_seed_sql(self):
        class Ledger:
            def __init__(self):
                self.docs = {}
                self.db = SimpleNamespace(
                    exists=lambda t, k: t == events.CODE,
                    get_value=lambda *args, **kwargs: "Company",
                    set_value=lambda *args, **kwargs: None,
                    get_single_value=lambda *args: "UTC",
                )

            def get_meta(self, k):
                return SimpleNamespace(is_submittable=True)

            def get_doc(self, d):
                def save():
                    self.docs.setdefault(d["doctype"], []).append(d)

                return SimpleNamespace(db_insert=save)

        for p in events.PROFILES:
            data = Ledger()
            seed.seed_matrix(data, events.site(p))
            with sqlite3.connect(":memory:") as db:
                db.create_function("HEX", 1, lambda x: x.encode().hex())
                data.docs[events.CODE] = [
                    dict(name=x, code_system=x.split("-")[-1], code_value=x.rsplit("-", 1)[0])
                    for x in (*events.PRIORITIES, *events.STATES)
                ]
                for model, items in data.docs.items():
                    keys = sorted(items[0])
                    db.execute(
                        "CREATE TABLE [tab" + model + "](" + ",".join("[" + k + "]" for k in keys) + ")"
                    )
                    db.executemany(
                        "INSERT INTO [tab" + model + "] VALUES (" + ",".join("?" for _ in keys) + ")",
                        [[r[k] for k in keys] for r in items],
                    )

                def sql(cmd):
                    return "\n".join(x[0] for x in db.execute(cmd))

                def read(t, keys, guard):
                    return db.execute(
                        "SELECT " + ",".join(keys) + " FROM [" + t + "] WHERE " + guard
                    ).fetchall()

                c = SimpleNamespace(
                    profile=p,
                    task=events.TASK,
                    query=events.query(events.TASK, p),
                    rows=read,
                    quote=lambda x: "'" + x + "'",
                    sql=sql,
                )
                demo = events.plan(p)["fixture"]
                all_rows, goal = seed.reference(c, demo)
                self.assertEqual(all_rows["A"], goal)
                db.execute("UPDATE [tabLab Prescription] SET idx=3 WHERE idx=2")
                with self.assertRaises(ValueError):
                    seed.reference(c, demo)

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "Local Chromium")
    def test_visible(self):
        from playwright.sync_api import sync_playwright

        from native_ext import requisitions_marley_ui as ui

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                tab = browser.new_page()
                ctx = "/app/service-request/B123456abcdef12"
                tab.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body></body>"))
                tab.goto("http://request.test" + ctx)
                tab.set_content(
                    '<div class="page-head">B123456abcdef12</div><div class="form-layout">Form</div>'
                )
                first = tab.evaluate("([s,p])=>new Function(s)('initial',p)", [ui._VIEW, ctx])
                self.assertEqual(first["order"], ctx.split("/")[-1])
                self.assertFalse(first["submitted"])
                tab.locator(".form-layout").evaluate("e=>{e.style.height='2200px';window.scrollTo(0,470)}")

                def rebound():
                    return tab.evaluate("([s,p])=>new Function(s)('rebound',p)", [ui._VIEW, ctx])

                self.assertEqual(rebound()["restore"], {"type": "scroll", "dx": 0, "dy": -510})
                self.assertIsNone(tab.evaluate("([s,p])=>new Function(s)('initial',p)", [ui._VIEW, ctx]))
                tab.evaluate("()=>window.scrollTo(0,0)")
                self.assertEqual(rebound(), first)

                def bound():
                    return tab.evaluate("([s,p])=>new Function(s)('initial',p)", [ui._VIEW, ctx])

                tab.set_content("""<div class="page-head"><b style="pointer-events:none">B123456abcdef12</b></div>
                   <div class="form-layout">Form</div>""")
                self.assertEqual(bound()["order"], ctx.split("/")[-1])
                tab.locator("b").evaluate("e=>e.hidden=true")
                self.assertIsNone(bound())
                tab.locator("b").evaluate("e=>{e.hidden=false;e.innerText='B123456abcdef13'}")
                self.assertIsNone(bound())
                tab.locator("b").evaluate("e=>e.innerText='B123456abcdef12'")
                tab.locator(".page-head").evaluate("e=>{e.style.width='15px';e.style.overflow='hidden'}")
                self.assertIsNone(bound())
                tab.locator(".page-head").evaluate(
                    "e=>{e.removeAttribute('style');e.innerHTML+='<i>B123456abcdef13</i>'}"
                )
                self.assertIsNone(bound())
                tab.locator(".page-head").evaluate("e=>e.innerHTML=''")
                tab.locator(".form-layout").evaluate(
                    """e=>e.innerHTML='<div data-fieldname="name"><input readonly value="B123456abcdef12"></div>'"""
                )
                self.assertEqual(bound()["order"], ctx.split("/")[-1])
                self.assertIsNone(tab.evaluate("([s,p])=>new Function(s)('submitted',p)", [ui._VIEW, ctx]))
                tab.set_content("""<div class="page-head"><div class="inner-group-button">
                    <button data-toggle="dropdown">Create</button>
                    <div class="dropdown-menu"><a class="dropdown-item">Lab Test</a></div>
                    </div></div><div class="form-layout">Document</div>""")
                visible = tab.evaluate("([s,p])=>new Function(s)('submitted',p)", [ui._VIEW, ctx])
                self.assertTrue(visible["offered"])
                self.assertEqual(
                    tab.evaluate("a=>document.elementFromPoint(a.x,a.y).innerText", visible["action"]),
                    "Create",
                )
                tab.locator(".dropdown-menu").evaluate("e=>e.hidden=true")
                self.assertNotIn(
                    "offered", tab.evaluate("([s,p])=>new Function(s)('submitted',p)", [ui._VIEW, ctx])
                )
                self.assertFalse(ui.client_guard("no document guard"))
                self.assertIsNone(tab.evaluate("([s,p])=>new Function(s)('after',p)", [ui._VIEW, ctx]))
                tab.set_content(
                    '<div class="form-layout"><div class="frappe-control" data-fieldname="quantity"><input hidden value="3"><div class="control-value">1</div></div></div>'
                )

                def view():
                    return tab.evaluate(
                        "([script,...args])=>new Function(script)(...args)",
                        [ui._VIEW, "field", ctx, "quantity"],
                    )

                self.assertEqual(view(), dict(value="1"))
                tab.locator(".control-value").evaluate("e=>e.hidden=true")
                self.assertIsNone(view())
                with self.assertRaises(ui.shared._Diagnostic):
                    ui.read_code("1 outside", "quantity")
                tab.set_content("""<div class="form-layout"><div class="frappe-control" data-fieldname="priority">
                    <label class="control-label">Priority</label>
                    <div class="control-value"><a style="pointer-events:none">ASAP-Priority</a></div>
                    <input hidden value="Routine-Priority"></div></div>""")

                def priority():
                    return tab.evaluate("([s,p])=>new Function(s)('field',p,'priority')", [ui._VIEW, ctx])

                self.assertEqual(priority(), dict(value="ASAP-Priority"))
                tab.locator(".control-value").evaluate("e=>e.hidden=true")
                self.assertNotIn("value", priority() or {})
                tab.set_content("""<div class="form-layout">
                   <div class="frappe-control" data-fieldname="priority">
                     <label class="control-label">Priority</label>
                     <div class="control-input-wrapper"><div class="control-value" style="width:600px">
                     <span>Urgent-Priority</span></div></div>
                     <div class="help-box">Routine-Priority</div>
                   </div></div>
                   <div id="cover" style="position:fixed;left:300px;top:0;width:240px;height:90px;background:white"></div>""")
                self.assertEqual(priority(), dict(value="Urgent-Priority"))
                tab.locator("#cover").evaluate("e=>e.style.left='51px'")
                self.assertNotIn("value", priority() or {})
                tab.locator("#cover").evaluate("e=>e.hidden=true")
                tab.locator(".control-value").evaluate("e=>{e.style.overflow='hidden';e.style.width='38px'}")
                self.assertNotIn("value", priority() or {})
                gate = tab.evaluate("([s,p])=>new Function(s)('fieldstate',p,'priority')", [ui._VIEW, ctx])
                self.assertIn("_clipinnerrightlarge_", gate)
                tab.locator(".control-value").evaluate("e=>{e.style.width='600px';e.style.opacity='0'}")
                self.assertNotIn("value", priority() or {})
                tab.locator(".control-value").evaluate(
                    "e=>{e.style.opacity='1';e.innerHTML='<b>Urgent-Priority</b><span>extra</span>'}"
                )
                self.assertNotIn("value", priority() or {})
                tab.locator(".control-value").evaluate(
                    "e=>{e.innerText='Routine-Priority';e.style.marginTop='1500px'}"
                )
                self.assertGreater(priority()["action"]["dy"], 0)
                tab.locator(".control-value").evaluate("e=>e.scrollIntoView({block:'center'})")
                self.assertEqual(priority(), dict(value="Routine-Priority"))
                tab.set_content("""<!doctype html>
                  <style>html {height:100%;overflow-y:scroll}body {margin:0}</style>
                  <div style="height:1550px"></div>
                  <div class="form-layout">
                   <div class="frappe-control" data-fieldname="priority">
                     <label class="control-label">Priority</label>
                     <div class="control-value"><span>Urgent-Priority</span></div>
                   </div></div><div style="height:1450px"></div>""")
                self.assertNotIn("value", priority() or {})
                tab.locator(".control-value").evaluate("e=>e.scrollIntoView({block:'center'})")
                self.assertLess(tab.evaluate("document.documentElement.getBoundingClientRect().bottom"), 0)
                self.assertEqual(priority(), dict(value="Urgent-Priority"))
                tab.locator(".form-layout").evaluate("e=>e.style.cssText='height:19px;overflow:hidden'")
                self.assertNotIn("value", priority() or {})
                tab.locator(".form-layout").evaluate("e=>e.removeAttribute('style')")
                tab.evaluate("window.scrollTo(0,0)")
                self.assertNotIn("value", priority() or {})
                where = "/app/lab-test-template/Panel-aabb1234-2"
                tab.goto("http://localhost" + where)

                def template():
                    return tab.evaluate(
                        "([s,p])=>new Function(s)('field',p,'lab_test_name')", [ui._VIEW, where]
                    )

                tab.set_content("""<div class="page-head"><b>Panel-aabb1234-2</b></div>
                     <div class="form-layout">Form <div data-fieldname="lab_test_name" hidden>Panel-aabb1234-2</div></div>""")
                self.assertEqual(template(), dict(value="Panel-aabb1234-2"))
                tab.locator("b").evaluate("e=>e.innerText='Panel-aabb1234-1'")
                self.assertNotIn("value", template() or {})
                tab.locator("b").evaluate("e=>{e.innerText='Panel-aabb1234-2';e.hidden=true}")
                self.assertNotIn("value", template() or {})
                tab.locator("b").evaluate("e=>{e.hidden=false;e.innerHTML+=' <i>Panel-aabb1234-1</i>'}")
                self.assertNotIn("value", template() or {})
            finally:
                browser.close()
