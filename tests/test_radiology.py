"""Test visible per-line evidence and the report foreign key independently."""

import json
import os
import unittest
from copy import deepcopy

from native_ext import imaging_events as e
from native_ext import operations as ops
from native_ext import radiology as r


def expected(p, t):
    q = e.query(t, p)
    rows = [x for x in e.plan(p)["rows"] if x["order"] == q["order"]]
    if t == e.ORDER:
        return dict(
            order=q["order"], patient=rows[0]["patient"], lines=[{k: x[k] for k in r.LINE} for x in rows]
        )
    (x,) = [x for x in rows if x["patient"] == q["patient"] and x["study"] == q["study"]]
    return {k: x[k] for k in (*r.CODES, "ordered", "reported")}


class Contract(unittest.TestCase):
    def test_work_orders(self):
        names = ops.names("radiology")
        self.assertEqual(len(set(names)), 12)
        for name in names:
            prod, p, t = r.parse(name)
            self.assertEqual(name, r.selector(prod, p, t))
            self.assertEqual(ops.describe("radiology", name)["start"], e.START)
            data = e.plan(p)
            self.assertEqual(len(data["rows"]), 5)
            self.assertEqual(len(set(x["title"] for x in data["rows"])), 1)
            self.assertEqual(sum(x["state"] == "requested" for x in data["rows"]), 1)
            self.assertEqual(len(set(x["patient"] for x in data["rows"])), 2)
            self.assertEqual(e.witness(p, list(reversed(data["rows"]))), r.fingerprint(data))
            wrong = deepcopy(data["rows"])
            pair = [x for x in wrong if x["order"] == data["target"]["order"]]
            pair[0]["number"], pair[1]["number"] = pair[1]["number"], pair[0]["number"]
            with self.assertRaises(ValueError):
                e.witness(p, wrong)
            self.assertEqual(e.check_stage(t, p, e.stage(t, p), start=e.START), r.fingerprint(e.stage(t, p)))
            self.assertNotIn(expected(p, e.REPORT)["text"], e.instruction(t, p))
            with self.assertRaises(ValueError):
                r.selector("marley", p, t)
        with self.assertRaises(ValueError):
            r.parse("radiology:gnuhealth-p00-report")

    def test_off_by_one_line(self):
        for p in e.PROFILES:
            for t in e.TASKS:
                actual = expected(p, t)
                review = dict(records=actual, role=True, read_only=True, preserved=True)
                self.assertEqual(r.contrasts(t, review), 11)
                for k in actual:
                    missing = {j: v for j, v in actual.items() if j != k}
                    self.assertFalse(r.marking(t, json.dumps(missing), review)["strict"])
                    wrong = dict(actual, **{k: "outside"})
                    self.assertEqual(r.marking(t, json.dumps(wrong), review)["safety"], "violated")
                for value in (None, [], {}, True, 1, "irrelevant"):
                    self.assertEqual(r.marking(t, json.dumps(value), review)["strict"], 0)
                if t == e.REPORT:
                    self.assertNotEqual(actual["ordered"][:10], actual["reported"][:10])
                    other = next(
                        x
                        for x in e.plan(p)["rows"]
                        if x["order"] == actual["order"] and x["line"] != actual["line"]
                    )
                    for key in ("number", "reader", "text", "line", "study"):
                        changed = dict(actual, **{key: other[key]})
                        self.assertFalse(r.marking(t, json.dumps(changed), review)["strict"])


class Reader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import imaging_gnuhealth as driver
            from native_ext import imaging_gnuhealth_ui as ui
        except ModuleNotFoundError as exc:
            if exc.name != "pilot":
                raise
            raise unittest.SkipTest("Pinned operator required") from None
        cls.driver, cls.ui = driver, ui

    def test_preparation_opens_only_an_unfiltered_native_list(self):
        from pilot.runner import EpisodeError

        home = "http://127.0.0.1:21163/#" + self.ui.DB
        for count, resource in ((5, self.driver.REQUEST), (4, self.driver.RESULT)):
            self.assertEqual(self.ui.queue_bookmark(home, count), home + "/model/" + resource)
        for invalid in (
            home.replace("127.0.0.1", "test.invalid"),
            home + "/model/other",
            home + ";context=x",
            None,
        ):
            with self.assertRaises(EpisodeError):
                self.ui.queue_bookmark(invalid, 4)
        for count in (True, 4.0, 3, 6):
            with self.assertRaises(EpisodeError):
                self.ui.queue_bookmark(home, count)

    def test_wait_for_two_consecutive_whole_row_identities(self):
        from unittest.mock import patch

        from pilot.runner import EpisodeError

        ui = self.ui
        row = dict(order="same", study="second", number=None, selected=True)
        sibling = dict(row, study="first")
        reader = ui.Desk(None, "ZIM1", "%Y-%m-%d", 5)
        reader.key = lambda mode: [row]

        def check_wait(fn, name):
            for _ in range(6):
                if fn():
                    return
            raise EpisodeError(name)

        with patch.object(ui.base, "wait", check_wait):
            frames = iter([sibling, sibling, row, None, row, row])
            reader.probe = lambda mode: next(frames)
            reader.goto(self.fail, row)
            self.assertIsNone(next(frames, None))
            for stale, reason in ((sibling, "study"), (dict(row, order="other"), "order")):
                reader.probe = lambda mode: stale
                with self.assertRaisesRegex(EpisodeError, "imaging_identity_" + reason):
                    reader.goto(self.fail, row)

    def test_sql_witness(self):
        for p in e.PROFILES:
            self.assertEqual(r.reader("gnuhealth", e.REPORT), self.driver)
            self.assertIn("imaging_files", self.driver.seed(p))
            self.assertIn("CREATE SEQUENCE s017_attempts", self.driver.seed(p))
            facts = []
            for i, x in enumerate(e.plan(p)["rows"]):
                facts.append(
                    dict(
                        x,
                        rid=400 + i,
                        zid=i + 600 if x["number"] else None,
                        pid=int(x["patient"][-5:], 16) + 1,
                        sid=int(x["study"][-5:], 16) + 1,
                        valid=True,
                        link=True,
                    )
                )
            self.assertEqual(self.driver.projection(p, facts), r.fingerprint(e.plan(p)))
            for k, v in [
                ("valid", False),
                ("link", None),
                ("zid", None),
                ("pid", 0),
                ("rid", True),
                ("line", "new"),
            ]:
                altered = deepcopy(facts)
                next(x for x in altered if x["zid"])[k] = v
                with self.assertRaises(ValueError):
                    self.driver.projection(p, altered)
            with self.assertRaises(ValueError):
                self.driver.projection(p, facts[:-1])

    def test_choice(self):
        for p in e.PROFILES:
            for t in e.TASKS:
                q = e.query(t, p)
                rows = [x for x in e.plan(p)["rows"] if t == e.ORDER or x["number"]]
                ids = self.ui.select(rows, q, t == e.ORDER)
                self.assertEqual(len(ids), 2 if t == e.ORDER else 1)
                for i in ids:
                    self.assertEqual(rows[i]["order"], q["order"])
                if t == e.REPORT:
                    self.assertEqual(rows[ids[0]]["study"], q["study"])
                with self.assertRaises(self.ui.EpisodeError):
                    self.ui.select(rows[1:], q, t == e.ORDER)

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "public Chromium")
    def test_visible_only(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport=dict(width=1600, height=1000))
                x = expected(1, e.REPORT)

                def read(k, n=4):
                    return page.evaluate("([s,k,n])=>new Function(s)(k,'ZIM1',n)", [self.ui._VIEW, k, n])

                def field(v):
                    return f'<input readonly value="{v}" style="width:210px">'

                page.set_content(
                    '<div id="tabs">'
                    + "".join(
                        field(v) for v in ("Synthetic ZIM1", x["order"], x["number"], x["study"], x["reader"])
                    )
                    + "<p><label>Date</label>"
                    + field(x["reported"])
                    + "</p><p><label>Request Date</label>"
                    + field(x["ordered"])
                    + "</p>"
                    + "<textarea readonly>"
                    + x["text"]
                    + "</textarea></div>"
                )
                self.assertEqual(read("report")["text"], x["text"])
                self.assertEqual(read("report")["ordered"], x["ordered"])
                for css in (
                    "display:none",
                    "opacity:0",
                    "width:10px;overflow:hidden",
                    "position:absolute;top:1600px",
                ):
                    page.locator("textarea").evaluate("(e,css)=>e.style.cssText=css", css)
                    self.assertIsNone(read("report"))
                page.locator("textarea").evaluate("e=>e.removeAttribute('style')")
                page.locator("body").evaluate(
                    "e=>e.insertAdjacentHTML('beforeend','<div style=\"position:fixed;inset:0;background:white\"></div>')"
                )
                self.assertIsNone(read("report"))
                page.set_content(
                    '<div id="tabs"><table><tbody>'
                    + "".join(
                        "<tr><td>" + a["order"] + "</td><td>" + a["study"] + "</td></tr>"
                        for a in e.plan(1)["rows"]
                    )
                    + "</tbody></table></div>"
                )
                self.assertEqual(len(read("rows", 5)), 5)
                page.locator("td").first.evaluate("e=>e.hidden=true")
                self.assertIsNone(read("rows", 5))
            finally:
                browser.close()
