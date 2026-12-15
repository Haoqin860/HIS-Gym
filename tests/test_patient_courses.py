"""Exercise six plans, cross-profile drift, navigation and independent assessment."""

import os
import unittest

from native_ext import operations as op
from native_ext import plan_events as e
from native_ext import plans as p


class PatientCourses(unittest.TestCase):
    def setUp(self):
        try:
            from native_ext import plan_gnuhealth as driver
        except ModuleNotFoundError as ex:
            if ex.name != "pilot":
                raise
            self.skipTest("pinned pilot required")
        self.m = driver

    @staticmethod
    def rows(profile):
        q = e.query(e.PLAN, profile)
        return [
            dict(
                row,
                puid=row["patient"],
                id=i + 10,
                pid=int(row["patient"][-1]),
                title=q["title"],
                canonical=True,
                unique_product=True,
                medicine="Demo Alpha",
                drug_id=19,
            )
            for i, row in enumerate(e.plan(profile)["rows"])
        ]

    def test_sql_ui_and_foil_dates(self):
        for n, j in enumerate((1, 4, 6, 5, 2, 3), 1):
            self.assertEqual(e.ordinal(n), j)
            data = self.rows(n)
            truth, stamp = self.m.projection(data, n)
            self.assertEqual(stamp, p.fingerprint(e.plan(n)))
            self.assertEqual(truth, self.m.ui.summarize(data[::-1], e.query(e.PLAN, n)))
            self.assertEqual(truth["answer"]["frequency"], 6 if j % 2 else 8)
            flags = dict(role=True, read_only=True, preserved=True, records=truth)
            self.assertEqual(p.contrasts(e.PLAN, flags), 43)
            for foil, want in ((True, 75), (False, 100)):
                text = p.response(e.PLAN, truth, foil)
                self.assertNotIn("closed", text)
                self.assertEqual(p.marking(e.PLAN, text, flags)["adjusted_points"], want)
            self.assertIn("s017_guard", self.m.seed(n))
            self.assertNotIn("INSERT INTO gnuhealth_medicament", self.m.seed(n))
            self.assertIn(f"'HBR{j}-P1','HBR{j}-P1'", self.m.seed(n))

    def test_projection_drift(self):
        for k, bad in (
            ("patient", "HBR1-P2"),
            ("active", 1),
            ("completed", True),
            ("linked", True),
            ("prn", True),
            ("frequency", 8),
            ("pid", 2),
            ("unique_product", False),
            ("canonical", False),
            ("drug_id", 33),
            ("puid", ""),
            ("title", "other"),
        ):
            data = self.rows(1)
            data[1][k] = bad
            with self.subTest(k=k), self.assertRaises(ValueError):
                self.m.projection(data, 1)
        with self.assertRaises(ValueError):
            self.m.projection(self.rows(1), 2)
        with self.assertRaises(self.m.ui.EpisodeError):
            self.m.ui.summarize(self.rows(1)[:2], e.query(e.PLAN, 1))

    def test_role_and_stage(self):
        names = op.names("plans")
        self.assertEqual(len(names), 6)
        self.assertEqual(p.pairs(), [])
        for name in names:
            product, n, t = p.parse(name)
            self.assertEqual(product, "gnuhealth")
            self.assertEqual(op.describe("plans", name)["start"], e.START)
            self.assertEqual(p.factory(name).roles, ("doctor",))
            self.assertEqual(p.factory(name, reference=True).case_id, p.factory(name).case_id)
            self.assertEqual(e.check_stage(t, n, e.stage(t, n), start=e.START), p.fingerprint(e.stage(t, n)))
            with self.assertRaises(ValueError):
                e.check_stage(t, n, e.stage(t, n) | dict(role="nurse"), start=e.START)
        with self.assertRaises(ValueError):
            p.selector("marley", 1, e.PLAN)

    def test_visible_fields(self):
        if not os.getenv("HISGYM_TEST_BROWSER"):
            self.skipTest("local Chromium")
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            b = pw.chromium.launch()
            try:
                page = b.new_page()
                page.set_content("""<div id=tabs>
                    <div><label for=medicine>Medicament:</label>
                       <span class=form-many2one><input id=medicine readonly value='Demo Alpha'></span></div>
                    <div><label for=linked>Prescription:</label>
                       <span class=form-many2one><input id=linked readonly value=''></span></div>
                    <div><label for=a>Active:</label><input id=a type=checkbox checked disabled></div>
                    <textarea>HBR1-M1</textarea>
                </div>""")

                def fields():
                    return page.evaluate("s=>new Function(s)('record','HBR1')", self.m.ui._VIEW)

                self.assertTrue(fields()["active"])
                self.assertFalse(fields()["linked"])
                self.assertEqual(fields()["medicine"], "Demo Alpha")
                page.locator("#medicine").evaluate("x=>x.style.width='20px'")
                self.assertIsNone(fields()["medicine"])
                page.locator("textarea").evaluate("x=>x.style.visibility='hidden'")
                self.assertIsNone(fields())
            finally:
                b.close()

    def test_cold_sessions_are_invalidated_and_one_new_login_is_required(self):
        from unittest.mock import Mock

        reader = object.__new__(self.m.Reader)
        reader.old_sessions = "3"
        reader.users = {e.ROLE: 13}
        reader.role = e.ROLE
        reader._actor = lambda: 13
        reader.audit = Mock()
        reader.audit.read_text.return_value = "login\ncohort\nlocation_read\n"
        for n in ("0", "1", "2", "4"):
            reader._sql = Mock(return_value=n)
            self.assertEqual(reader._session(), (n == "1", True))
        reader._sql = Mock(return_value="1")
        reader.audit.read_text.return_value += "mutation\n"
        self.assertEqual(reader._session(), (True, False))
        reader.audit.read_text.return_value += "actor_change\n"
        self.assertEqual(reader._session(), (False, False))

    def test_open_first_visible_row_and_wait_for_repaint(self):
        m = self.m

        class Reached(Exception):
            pass

        for selected in (False, True):
            for shortcut in (False, True):
                desk = m.ui.Desk(None, "HBR1", "%Y-%m-%d", 3)
                point = dict(type="click", x=123, y=53)
                switch = dict(type="click", x=99, y=21)
                actions = []
                goal = ([point] if not selected else []) + ([switch] if shortcut else [point, point])

                def probe(q):
                    if q == "rows":
                        return dict(selected=selected or bool(actions), point=point)
                    if q == "switch":
                        return switch if shortcut else None
                    if q == "form":
                        return actions == goal
                    raise Reached

                desk.probe = probe
                with self.assertRaises(Reached):
                    desk.read(actions.append, e.query(e.PLAN, 1))
                self.assertEqual(actions, goal)

    def test_dismiss_only_our_readonly_dialog(self):
        from unittest.mock import Mock, patch

        ui = self.m.ui
        primary = dict(type="click", x=300, y=760)
        key = dict(type="click", x=102, y=115)
        for button in (primary, None):
            desk = ui.Desk(Mock(), "HBR1", "%Y-%m-%d", 3)
            actions = []
            desk.probe = lambda how: how == "owned"
            desk.gui.script.side_effect = [
                button,
                dict(state="off", key=key, owns=False),
                dict(state="off", owns=True),
            ]
            with patch.object(ui.time, "sleep"):
                desk.dismiss(actions.append)
            self.assertEqual(actions, [primary] if button else [key, dict(type="press", key="Escape")])
        desk.gui.script.side_effect = [None, dict(state="other")]
        with self.assertRaisesRegex(ui.EpisodeError, "no_focus_other"):
            desk.dismiss(actions.append)
        self.assertEqual(len(actions), 2)
