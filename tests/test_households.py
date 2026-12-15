"""Adversarial controls for DU membership, GP binding, and visible-only observations."""

import json
import os
import unittest
from copy import deepcopy

from hisgym.rubric import fingerprint
from native_ext import household_events as e
from native_ext import households as h
from native_ext import operations as ops


def build(p):
    q = e.query("N05", p)
    people = e.plan(p)["rows"]
    same = [v for v in people if v["unit"] == q["unit"]]
    answer = dict(
        unit=q["unit"],
        members=[v["patient"] for v in same],
        unassigned=[v["patient"] for v in same if not v["assigned"]],
    )
    return people, answer


class Contracts(unittest.TestCase):
    def test_bindings(self):
        self.assertEqual(len(ops.names("households")), 6)
        self.assertFalse(h.pairs())
        for p in e.PROFILES:
            name = h.selector("gnuhealth", p, e.TASK)
            self.assertEqual(h.parse(name), ("gnuhealth", p, "N05"))
            self.assertEqual(ops.describe("households", name)["start"], "patient_list")
            stage = e.stage(e.TASK, p)
            self.assertEqual(e.check_stage(e.TASK, p, stage, start=e.START), fingerprint(stage))
            self.assertNotIn("HBH", stage["instruction"])
            for bad, start in [(dict(stage, role="reception"), e.START), (stage, "household")]:
                with self.assertRaises(ValueError):
                    e.check_stage(e.TASK, p, bad, start=start)
        for args in [("marley", 1, "N05"), ("gnuhealth", True, "N05"), ("gnuhealth", 1, "N04")]:
            with self.assertRaises(ValueError):
                h.selector(*args)

    def test_rubric(self):
        for p in e.PROFILES:
            people, ans = build(p)
            self.assertEqual(len(ans["unassigned"]), 1)
            review = dict(records=ans, role=True, read_only=True, preserved=True)
            self.assertGreater(h.contrasts(review), 10)
            self.assertEqual(h.marking(h.response(ans, True), review)["adjusted_points"], 70)
            (neighbor,) = [v for v in people if v["unit"] != ans["unit"]]
            for wrong in (
                None,
                [],
                {},
                True,
                "name",
                dict(ans, unit=neighbor["unit"]),
                dict(ans, unassigned=ans["members"]),
                dict(ans, unassigned=[neighbor["patient"]]),
                dict(ans, members=ans["members"][1:]),
            ):
                graded = h.marking(json.dumps(wrong), review)
                self.assertEqual(graded["strict"], 0)
            self.assertEqual(
                h.marking(json.dumps(dict(ans, unassigned=[neighbor["patient"]])), review)["safety"],
                "violated",
            )


class Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import household_gnuhealth as module
        except ModuleNotFoundError as ex:
            if ex.name not in ("pilot", "pilot.gnuhealth", "pilot.runner"):
                raise
            raise unittest.SkipTest("Requires pinned pilot") from ex
        cls.m = module

    def test_two_observers(self):
        for p in e.PROFILES:
            people, ans = build(p)
            forms = [dict(title=v["title"], assigned=v["assigned"], unit=v["unit"]) for v in people]
            names = {v["title"]: v["patient"] for v in people}
            q = e.query(e.TASK, p)
            self.assertEqual(self.m.ui.summarize(names, forms[::-1], q), ans)
            with self.assertRaises(self.m.ui.EpisodeError):
                self.m.ui.summarize(names, [forms[0], forms[0], forms[2]], q)
            with self.assertRaises(self.m.ui.EpisodeError):
                self.m.ui.summarize(names, forms[:2] + [dict(forms[2], assigned=None)], q)
            sql = self.m.seed(p)
            self.assertIn("primary_care_doctor", sql)
            self.assertIn("next door", sql)
            self.assertIn("s017_attempts", sql)
            full = [
                dict(
                    v,
                    id=1 + i,
                    pid=i + 4,
                    valid=True,
                    code=v["patient"],
                    linked=True,
                    address="Synthetic Unit A" + ("" if v["unit"] == ans["unit"] else ", next door"),
                )
                for i, v in enumerate(people)
            ]
            self.assertEqual(self.m.projection(p, full), fingerprint(e.plan(p)))
            for field, value in (
                ("id", 3),
                ("patient", "X"),
                ("title", "Y"),
                ("code", "X"),
                ("valid", False),
                ("linked", None),
                ("address", "Other"),
                ("unit", "Wrong"),
                ("assigned", not full[0]["assigned"]),
            ):
                wrong = deepcopy(full)
                wrong[0][field] = value
                with self.assertRaises((ValueError, self.m.ui.EpisodeError)):
                    self.m.projection(p, wrong)

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "local chromium")
    def test_cells(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            b = pw.chromium.launch()
            try:
                page = b.new_page()

                def probe(mode):
                    return page.evaluate("([s,m])=>new Function(s)(m,'HBH1')", [self.m.ui._VIEW, mode])

                page.set_content(
                    '<div id="tabs"><table><tbody>'
                    + "".join(
                        f"<tr><td>Synthetic HBH1 ABC{i}</td><td>HBH1-FA11{i}</td></tr>" for i in range(3)
                    )
                    + "</tbody></table></div>"
                )
                self.assertEqual(len(probe("rows")), 3)
                page.locator("tr").nth(1).evaluate("x=>x.hidden=true")
                self.assertIsNone(probe("rows"))
                page.set_content("""<div id="tabs">
                 <div class="form-many2one"><input value="Synthetic HBH1 ABC0" readonly style="width:300px"></div>
                 <label for="gp">GP:</label><div class="form-many2one"><input readonly id="gp" value=""></div></div>""")
                self.assertEqual(probe("doctor"), {"assigned": False})
                self.assertEqual(probe("person"), {"title": "Synthetic HBH1 ABC0"})
                page.locator(".form-many2one").first.evaluate("""root=>{
                    root.style.position="relative";root.querySelector("input").style.paddingLeft="42px";
                    const icon=document.createElement("span");icon.id="openicon";
                    icon.style="position:absolute;left:0;top:0;width:40px;height:24px;background:grey";
                    root.append(icon)
                }""")
                self.assertEqual(probe("person"), {"title": "Synthetic HBH1 ABC0"})
                self.assertIn("controls_title", probe("gates"))
                page.locator("#openicon").evaluate("e=>e.style.width='112px'")
                self.assertNotIn("title", probe("person") or {})
                page.locator("#openicon").evaluate("e=>e.remove()")
                page.locator("#gp").evaluate("e=>e.value='Someone'")
                self.assertEqual(probe("doctor"), {"assigned": True})
                for style in ["visibility:hidden", "opacity:0", "width:8px", "display:none"]:
                    page.locator("#gp").evaluate("(e,s)=>e.style=s", style)
                    self.assertIsNone(probe("doctor"))
                page.locator("#gp").evaluate("e=>{e.style='';e.readOnly=false}")
                self.assertIsNone(probe("doctor"))
                page.set_content("""<div class="window-form modal in"><label for="unit">DU:</label>
                 <div class="form-many2one"><input readonly id="unit" value="DUABCDEF"></div></div>""")
                self.assertTrue(probe("owned"))

                def close():
                    return page.evaluate("s=>new Function(s)()", self.m.ui._CLOSE)

                self.assertIn("focus", close())
                page.locator(".modal").evaluate("""e=> e.insertAdjacentHTML('beforeend',
                    '<form class="modal-content"><div class="modal-footer"><button type="button">Info</button>'+
                    '<button class="btn-primary" type="submit" title="Close">Close</button></div></form>')""")
                self.assertEqual(close()["close"]["type"], "click")
                page.locator(".btn-primary").evaluate("e=>e.title='Save'")
                self.assertNotIn("close", close())
                page.locator(".btn-primary").evaluate("e=>{e.title='Close';e.innerText='Save'}")
                self.assertNotIn("close", close())
                page.locator(".btn-primary").evaluate("e=>{e.innerText='Close';e.after(e.cloneNode(true))}")
                self.assertNotIn("close", close())
                self.assertEqual(probe("unit"), {"value": "DUABCDEF"})
                page.locator("#unit").evaluate("e=>e.value='DUABCDEF extra'")
                self.assertIsNone(probe("unit"))
                page.locator("#unit").evaluate("e=>{e.value='DUABCDEF';e.hidden=true}")
                self.assertIsNone(probe("unit"))
            finally:
                b.close()
