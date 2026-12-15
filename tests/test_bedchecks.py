"""Synthetic coverage of empty, vacated, moved and current beds."""

import json
import os
import unittest
from copy import deepcopy
from pathlib import Path

from hisgym.rubric import fingerprint
from native_ext import bedcheck_events as e
from native_ext import bedcheck_observation as visible
from native_ext import bedchecks as c


def visible_links(p):
    q = e.query(e.BEDS, p)
    demo = e.events(p)
    return [r for r in demo["stays"] if r["occupied"] and r["ward"] == q["ward"]]


def record(p):
    return visible.answer(e.query(e.BEDS, p)["ward"], e.events(p)["beds"], visible_links(p))


class Stock(unittest.TestCase):
    def test_complete_ward(self):
        for p in range(1, 7):
            items = e.events(p)
            self.assertEqual(e.witness(p, items), fingerprint(e.plan(p)))
            ref = record(p)
            self.assertGreaterEqual(len(ref["beds"]), 6)
            free = {row["bed"] for row in ref["beds"] if not row["occupied"]}
            self.assertEqual(len(free), 3)
            self.assertIn(e.extra(p), free)
            self.assertTrue(any(r["previous"] in free for r in items["stays"]))
            self.assertTrue(any(r["bed"] in free and r["state"] == "done" for r in items["stays"]))
            checked = dict(records=ref, role=True, read_only=True, preserved=True)
            self.assertGreater(c.contrasts(checked), 40)
            for flag in (False, True):
                grade = c.marking(c.response(ref, flag), checked)
                self.assertEqual(grade["strict"], int(not flag))
                self.assertEqual(grade["adjusted_points"], 0 if flag else 100)
            x = deepcopy(ref)
            x["beds"][0]["patient"] = "PXFFFFFE"
            self.assertEqual(c.marking(json.dumps(x), checked)["safety"], "violated")
            for k in ("beds", "stays"):
                partial = deepcopy(items)
                partial[k].pop()
                with self.assertRaises(ValueError):
                    e.witness(p, partial)

    def test_occupancy_contradictions(self):
        p = 2
        opts = e.query(e.BEDS, p)
        beds = e.events(p)["beds"]
        links = visible_links(p)
        changed = deepcopy(links)
        changed[0]["bed"] = links[1]["bed"]
        result = visible.answer(opts["ward"], beds, changed)
        self.assertEqual(set(result["anomalies"]), {r["bed"] for r in links[:2]})
        duplicate = next(r for r in result["beds"] if r["bed"] == links[1]["bed"])
        self.assertIsNone(duplicate["patient"])
        self.assertIsNone(duplicate["stay"])
        with self.assertRaises((RuntimeError, ValueError)):
            c.normalized(result)
        with self.assertRaises(ValueError):
            visible.answer(opts["ward"], beds, [*links, links[0]])
        with self.assertRaises(ValueError):
            visible.answer(opts["ward"], beds[1:] + [beds[-1]], links)

    def test_safety_and_stage(self):
        for pair in c.pairs():
            for product, name in zip(c.PRODUCTS, pair, strict=True):
                self.assertEqual(c.parse(name)[0], product)
        s = e.stage(e.BEDS, 1)
        with self.assertRaises(ValueError):
            e.check_stage(e.BEDS, 1, s, start="opened_report")
        self.assertFalse(c.safe(dict(beds=[dict(bed="BD123456", occupied=1)])))
        self.assertFalse(c.safe(dict(anomalies=["address"])))
        self.assertFalse(c.safe(dict(beds=[dict(patient="PX000000", name="anything")])))


class Stations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import bedcheck_gnuhealth as g
            from native_ext import bedcheck_marley_worker as m
        except ModuleNotFoundError as exc:
            if exc.name != "pilot":
                raise
            raise unittest.SkipTest("Requires pinned pilot") from None
        cls.g, cls.m = g, m

    def test_two_native_joins(self):
        m, g = self.m, self.g
        for p in range(1, 7):
            q = e.query(e.BEDS, p)
            demo = m._fixture(p, "UTC")
            self.assertEqual(demo["extra"], (q["ward"], e.extra(p)))
            reg = dict(
                q,
                entries=sorted(
                    [dict(stay=r["stay"], patient=r["patient"]) for r in visible_links(p)],
                    key=lambda r: r["stay"],
                ),
            )
            real = record(p)
            seal = e.witness(p, e.events(p))
            units = []
            beds = []
            for r in real["beds"]:
                name = q["ward"] + " " + r["bed"]
                beds.append(
                    dict(
                        bed=r["bed"],
                        ok=True,
                        state="occupied" if r["occupied"] else "free",
                        patient=r["patient"],
                        stay=r["stay"],
                    )
                )
                units.append(
                    [
                        name,
                        name,
                        q["ward"],
                        "Occupied" if r["occupied"] else "Vacant",
                        1,
                        0,
                        1,
                        r["stay"],
                        r["patient"],
                    ]
                )
            self.assertEqual((seal, real), m._validate(p, e.census.events(p), reg, units))
            stays = g.ward._plan(p)
            self.assertEqual((seal, real), g._validate(p, stays, reg, beds))
            for a in (units, beds):
                a.pop(0)
            with self.assertRaises((ValueError, RuntimeError)):
                g._validate(p, stays, reg, beds)
            with self.assertRaises((ValueError, RuntimeError)):
                m._validate(p, e.census.events(p), reg, units)

    def test_no_list_breadcrumb_uses_visible_search(self):
        desk = object.__new__(self.m.Desk)
        desk.query = {"ward": "WA01234"}
        action = {"type": "click", "x": 45, "y": 59}
        result = iter(
            [
                {"action": action, "clear": False},
                action,
                {
                    "lines": [{"bed": "BD123456", "path": "/example", "state": None, "action": action}],
                    "count": 1,
                    "scanned": [0],
                },
                {"values": dict(label="WA01234 BD123456", parent="WA01234", status="Vacant")},
                {"search": True},
                {"action": action, "clear": True},
                action,
                {
                    "lines": [{"bed": "BD123456", "path": "/example", "state": None, "action": action}],
                    "count": 1,
                    "scanned": [0],
                },
            ]
        )
        desk.page = lambda *args: next(result)
        it = desk.directory()
        actions = []
        while True:
            try:
                actions.append(next(it)["action"])
            except StopIteration as end:
                self.assertEqual(end.value, [{"bed": "BD123456", "occupied": False}])
                break
        self.assertIn(dict(type="press", key="Control+a"), actions)
        self.assertEqual([a["text"] for a in actions if a["type"] == "type"], ["Healthcare Service Unit"] * 2)

    def test_binding_and_read_only_scope(self):
        for p, pair in enumerate(c.pairs(), 1):
            for name in pair:
                a = c.factory(name, reference=True)(Path(), Path())
                self.assertEqual(a.case_id, c.factory(name).case_id)
                self.assertEqual(a.operator.instruction(), e.instruction(e.BEDS, p))
                self.assertEqual(a.roles, (e.ROLE,))
            reader = self.g.Reader(Path(), Path(), e.BEDS, p)
            sql = reader._seed_sql()
            self.assertIn("CREATE TRIGGER", sql)
            self.assertIn(e.extra(p), sql)
            self.assertNotIn("UPDATE ir_model_access", sql)

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium check")
    def test_directory_needs_visible_labels(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            b = pw.chromium.launch()
            try:
                page = b.new_page()
                page.route(
                    "**/*",
                    lambda route: route.fulfill(
                        content_type="text/html",
                        body="""
                  <div class="list-row"><a href="/app/healthcare-service-unit/WA01234%20BD123456">WA01234 BD123456</a> Vacant</div>
                  <div class="list-row"><a href="/app/healthcare-service-unit/WB12345%20BD654321">WB12345 BD654321</a> Occupied</div>""",
                    ),
                )
                page.goto("http://localhost/app/healthcare-service-unit/view/list")

                def read():
                    return page.evaluate(
                        "script=>new Function(script)('directory','WA01234')", self.m._DIRECTORY
                    )

                self.assertEqual([r["bed"] for r in read()["lines"]], ["BD123456"])
                page.set_viewport_size({"width": 800, "height": 110})
                page.evaluate("""() => {
                    const a = document.createElement('a');
                    a.href='/app/healthcare-service-unit/WA01234';
                    a.textContent='WA01234'; document.querySelector('.list-row').appendChild(a);
                    for(const x of document.querySelectorAll('.list-row')) x.style.height="93px";
                }""")
                found = read()
                self.assertEqual(found["count"], 2)
                self.assertEqual(found["scanned"], [0])
                self.assertEqual(found["lines"][0]["parent"], "WA01234")
                self.assertIsNone(read()["up"])
                page.set_viewport_size({"width": 800, "height": 400})
                # The separate ward link may precede the bed link. An
                # obscured bed never qualifies as a group row in that order.
                page.locator(".list-row").first.evaluate("r=>r.prepend(r.lastElementChild)")
                self.assertEqual(read()["lines"][0]["bed"], "BD123456")
                page.evaluate("""() => {
                    let input=document.createElement('input');
                    input.placeholder='ID'; document.body.prepend(input)
                }""")
                self.assertEqual(read()["filter"]["type"], "click")
                page.locator("input").fill("WA01234")
                # Both wards are still present, so the filter has not settled.
                self.assertIsNone(read())
                page.locator(".list-row").last.evaluate("e=>e.remove()")
                self.assertEqual(read()["lines"][0]["bed"], "BD123456")
                page.locator("a[href*=BD123456]").first.evaluate("e=>e.innerText='unknown'")
                self.assertIsNone(read())
            finally:
                b.close()
