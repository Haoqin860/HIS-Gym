"""Geometry-only widgets. Browser tests use a tiny page with no HIS code or data."""

import os
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

try:
    from native_ext import party
except ModuleNotFoundError as error:
    if error.name != "pilot":
        raise
    raise unittest.SkipTest("Requires the pinned pilot package") from None


class ViewTest(unittest.TestCase):
    @patch("native_ext.party.time.sleep")
    def test_move_before_scrolling_and_reject_conflicts(self, _):
        r = party.Reader(Path(), Path(), 1, 4)
        r.date_format = "%m/%d/%Y"
        r.gui = Mock()
        visible = dict(values=["10000011111"], flags=["nested"], birthDate=[], code=[], telephone=[])
        r._visible = lambda what: visible
        page = dict(flags=[], values=[], plan=[dict(x=19, y=420, dx=0, dy=220)])
        r.gui.script.side_effect = [page, page, page, {**page, "values": ["76543210", "12/01/2000"]}]
        clicks = []
        results = {}
        r._form(clicks.append, results, set())
        self.assertEqual(results, dict(code="76543210", birthDate="2000-12-01", telephone="10000011111"))
        self.assertEqual(clicks, [dict(type="move", x=19, y=420), dict(type="scroll", dx=0, dy=220)])
        r.gui.script.side_effect = [{**page, "values": ["76543210", "01111111"]}]
        with self.assertRaisesRegex(party.EpisodeError, "gnu_conflicting_visible_code"):
            r._form(clicks.append, {}, set())

    @patch("native_ext.party.time.sleep")
    def test_no_raw_diagnostic(self, _):
        raw = [
            {
                "name": "redacted",
                "field_text_blank": 3,
                "date_text_readable": "private",
                "date_unpaired": True,
                "code_text_narrow": 67,
                "field_calendar_other": 1,
            }
        ]
        self.assertEqual(party._sanitized(raw), [{"field_text_blank": 3, "field_calendar_other": 1}])

    @patch("native_ext.party.time.sleep")
    def test_redacted_error(self, _):
        r = party.Reader(Path(), Path(), 1, 4)
        r.date_format = "%m/%d/%Y"
        r.gui = Mock()
        r._visible = lambda what: dict(flags=[], values=["10000111111"], birthDate=[], code=[], telephone=[])
        r.gui.script.return_value = dict(flags=["narrow", "unexpected"], values=[], plan=[])
        with self.assertRaisesRegex(party.EpisodeError, "^gnu_missing_code_birthDate_first_n$"):
            r._form(None, {}, {"first"})

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "optional Chromium geometry test")
    def test_obscured_charts_never_contribute(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 800, "height": 500})
                page.set_content("""
                <style>input{font:16px monospace;width:190px;height:22px;display:block;}
                #tabs{position:relative}.cover{position:absolute;top:0;left:137px;width:65px;height:24px;
                background:#eee;z-index:3} #outer{height:150px;overflow:auto}
                </style>
                <div id=tabs>
                <input readonly value="88776655"><div class=cover></div>
                <input value="1987-06-04" readonly style="pointer-events:none">
                <input value="55554444" style="opacity:0">
                <input value="33334444" style="width:19px">
                <input type=hidden value="00876543"><input type=password value="1989-10-26">
                <span style="visibility:hidden">11223344</span>
                <span>Case Q (12341234)</span>
                <span style="position:fixed;left:870px">66554433</span>
                <div id=outer><p style="height:370px">Department</p>
                <span>1986-11-01</span></div>
                </div>""")

                def read():
                    return page.evaluate("()=>{" + party._PAINT + "}")

                got = read()
                self.assertEqual(set(got["values"]), {"88776655", "1987-06-04", "12341234"})
                self.assertTrue(got["plan"])
                page.locator(".cover").evaluate("el => el.style.left='10px'")
                self.assertNotIn("88776655", read()["values"])
                page.locator("#outer").evaluate("el => el.scrollTop=el.scrollHeight")
                self.assertIn("1986-11-01", read()["values"])
            finally:
                browser.close()

    def test_scroll_to_end_needs_two_complete_overlapping_observations(self):
        first = {"click": {"x": 101, "y": 100}, "edge": "home", "shown": "03/04/2???"}
        last = dict(first, edge="end", shown="???04/2001")
        self.assertEqual(party._joined(first, last), "03/04/2001")
        for wrong in (
            None,
            dict(last, edge="home"),
            dict(last, shown="???05/2001"),
            dict(last, shown="??????2001"),
            dict(last, shown="?????????1"),
            dict(last, click={}),
        ):
            self.assertIsNone(party._joined(first, wrong))

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "optional local date widget")
    def test_visible_slices_need_actual_horizontal_scroll(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                p = browser.new_page(viewport={"width": 500, "height": 300})
                p.set_content("""
                <div id=tabs><label>Date of Birth</label>
                <input style='padding:5px;width:83px;font:16px monospace;text-align:left;text-overflow:clip'
                value='01/02/2003' readonly></div>""")

                def view():
                    return p.evaluate("()=>{" + party._PAINT + "}")

                v = view()
                self.assertNotIn("01/02/2003", v["values"])
                self.assertEqual(set(v["dateView"]), {"click"})
                click = v["dateView"]["click"]
                p.mouse.click(click["x"], click["y"])
                p.mouse.wheel(-240, 0)
                p.wait_for_timeout(150)
                a = view()["dateView"]
                p.mouse.wheel(240, 0)
                p.wait_for_timeout(150)
                b = view()["dateView"]
                self.assertEqual(party._joined(a, b), "01/02/2003")
                p.locator("input").evaluate("el=>el.disabled=true")
                self.assertIsNone(view()["dateView"])
            finally:
                browser.close()
