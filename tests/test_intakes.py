"""An existing record must be reused without a duplicate or a disclosure."""

import os
import unittest
from collections import Counter
from pathlib import Path

from native_ext import intake_events as e
from native_ext import intakes as c
from native_ext import operations


class Reuse(unittest.TestCase):
    def test_same_identity_different_position(self):
        targets = []
        for p in range(1, 7):
            source = e.events(p)
            self.assertEqual(len(set(r["credential"] for r in source)), 3)
            self.assertEqual(len(set(r["name"] for r in source)), 1)
            self.assertEqual(sum(r["active"] for r in source), 2)
            self.assertEqual(e.witness(p, source[::-1]), e.seal(e.plan(p)))
            for key in source[0]:
                with self.assertRaises(ValueError):
                    e.witness(p, [dict(source[0], **{key: None}), *source[1:]])
            q = e.query(e.TASK, p)
            visible = [dict(code=r["code"], credential=r["credential"]) for r in source if r["active"]]
            ref = c.from_view(q, visible[::-1])
            self.assertEqual(c.from_view(q, visible), ref)
            targets.append(int(ref["code"] > ref["excluded"]))
            self.assertEqual(
                q["credential"], next(r["credential"] for r in source if r["code"] == ref["code"])
            )
            for bad in (
                visible[:1],
                visible + visible,
                visible[:1] * 2,
                [dict(r, credential="TX0000000") for r in visible],
            ):
                with self.assertRaises(ValueError):
                    c.from_view(q, bad)
            d = dict(records=ref, role=True, read_only=True, preserved=True)
            self.assertEqual(c.contrasts(e.TASK, d), 24)
            self.assertEqual(c.marking(e.TASK, c.response(e.TASK, ref, True), d)["adjusted_points"], 75)
            self.assertNotIn(q["credential"], c.response(e.TASK, ref, False))
        self.assertEqual(Counter(targets), {0: 3, 1: 3})

    def test_starting_point_and_comparison(self):
        self.assertEqual(len(c.pairs()), 6)
        for k in c.pairs():
            a, b = [operations.describe("intakes", s) for s in k]
            for key in ("task", "profile", "start", "condition"):
                self.assertEqual(a[key], b[key])
            self.assertEqual(a["start"], e.START)
            with self.assertRaises(ValueError):
                e.check_stage(e.TASK, a["profile"], e.stage(e.TASK, a["profile"]), start="patient_form")
        self.assertEqual(set(operations.names("intakes")), set(sum((list(k) for k in c.pairs()), [])))
        with self.assertRaises(ValueError):
            c.parse("intakes:marley-p01-new")


class Readers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import intake_marley_worker as m
        except ModuleNotFoundError as exc:
            if exc.name != "pilot":
                raise
            raise unittest.SkipTest("Pinned operator required") from None
        cls.m = m

    def test_role_and_binding(self):
        self.assertEqual(self.m.ROLE, "Benchmark Patient Reader")
        for p in range(1, 7):
            name = c.selector("marley", p, e.TASK)
            self.assertEqual(c.factory(name).case_id, c.factory(name, True).case_id)
            self.assertEqual(c.factory(name).roles, (e.ROLE,))
            self.assertEqual(
                c.reader("marley", e.TASK).Reader(Path("."), Path("."), e.TASK, p).instruction(),
                e.instruction(e.TASK, p),
            )

    def test_unique_all_hospital(self):
        m = self.m
        for p in range(1, 7):
            src = e.events(p)
            inst = object.__new__(m.Oracle)
            inst.title = src[0]["name"]
            inst.request = e.query(e.TASK, p)
            inst.profile = p
            selected = next(r["code"] for r in src if r["credential"] == inst.request["credential"])
            extra = []

            def rows(table, fields, where):
                self.assertEqual(table, "tabPatient")
                if fields == ("name",):
                    self.assertIn("status='Active'", where)
                    if "uid<>" in where:
                        return [[r["code"]] for r in src if r["active"] and r["code"] != selected]
                    self.assertNotIn("patient_name", where)
                    return [[selected]] + extra
                return [
                    [
                        r["code"],
                        r["name"],
                        r["birthDate"],
                        r["telephone"],
                        "Active" if r["active"] else "Disabled",
                        0,
                        r["credential"],
                    ]
                    for r in src
                ]

            inst.rows = rows
            facts, proof = inst.identities()
            self.assertEqual(proof, e.seal(e.plan(p)))
            self.assertEqual(facts["code"], selected)
            extra.append(["23456"])
            with self.assertRaises(m.shared._Diagnostic):
                inst.identities()

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium")
    def test_displayed_credential(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                path = "/app/patient/12345"
                page.route(
                    "**/*",
                    lambda route: route.fulfill(
                        body="""<div class=page-head>12345</div>
                    <div class=form-layout><div data-fieldname=uid><input readonly value=TX1234567></div></div>""",
                        content_type="text/html",
                    ),
                )
                page.goto("http://localhost" + path)

                def probe(field):
                    return page.evaluate("([s,...a])=>new Function(s)(...a)", [self.m._FORM, path, field])

                self.assertEqual(probe("code")["value"], "12345")
                self.assertEqual(probe("uid")["value"], "TX1234567")
                page.locator("input").evaluate("e=>e.style.display='none'")
                self.assertIsNone(probe("uid"))
            finally:
                browser.close()

    def test_one_retry_only_after_same_visible_profile(self):
        from unittest.mock import Mock, patch

        from native_ext import intake_openhospital as oh

        for changed, final in [(False, "TX1234567"), (True, "TX1234567"), (False, None)]:
            reader = object.__new__(oh.Reader)
            reader._tax_action = Mock()
            reader._read_credential = Mock(side_effect=[None, final])
            reader._tax_gate = "occluded"
            reader._editor = lambda: True
            reader._button = Mock()
            reader._button.return_value.click.return_value = {"type": "click", "x": 1, "y": 2}
            reader.xinput = Mock()
            reader.xinput.window_origin.return_value = (5, 6)
            reader._wait = Mock(return_value=None)
            reader._activate = Mock()
            reader.seen = []
            before = dict(code="A", birthDate="2000-01-01", telephone="123")
            after = dict(before, code="B" if changed else "A")
            with patch.object(oh.base.Reader, "_visible_profile", side_effect=[before, after]):
                if changed or not final:
                    with self.assertRaises(oh.EpisodeError):
                        reader._visible_profile()
                    self.assertEqual(reader.seen, [])
                else:
                    self.assertEqual(reader._visible_profile(), before)
                    self.assertEqual(reader.seen, [dict(code="A", credential=final)])
            reader._button.assert_called_once_with("Cancel", oh.base.identity.EDITOR)
            self.assertEqual(reader._activate.call_count, 2)
            self.assertEqual(reader._read_credential.call_count, 1 if changed else 2)

    def test_editor_focus_never_counts_as_a_credential(self):
        from types import SimpleNamespace

        from native_ext import intake_openhospital as oh

        seen = []
        reader = object.__new__(oh.Reader)
        reader._tax_action = seen.append
        reader._tax_clicked = False
        reader.xinput = SimpleNamespace(window_origin=lambda title: (15, 17))
        reader._editor = lambda: False
        self.assertIsNone(reader._parse_credential(["focus 23 35"]))
        self.assertFalse(seen)
        reader._editor = lambda: True
        for _ in range(3):
            self.assertIsNone(reader._parse_credential(["focus 23 35"]))
        self.assertEqual(seen, [dict(type="click", x=38, y=52)])
        for status in ["label", "row", "column", "absent", "disabled", "offset", "occluded", "format"]:
            self.assertIsNone(reader._parse_credential([status]))
            self.assertEqual(reader._tax_gate, status)
        for lines in [
            ["TX1234567", "TX1234567"],
            ["focus -1 5"],
            ["TX1234567 extra"],
            ["TX1234567", "disabled"],
        ]:
            with self.assertRaises(oh.EpisodeError):
                reader._parse_credential(lines)
        self.assertEqual(reader._parse_credential(["TX1234567"]), "TX1234567")
        self.assertEqual(len(seen), 1)

    def test_registered_document_independently_verified(self):
        import zipfile
        from tempfile import TemporaryDirectory

        from native_ext import intake_openhospital as oh

        for profile in range(1, 7):
            rows = oh._seed(profile)
            fields = list(rows[0])

            def snapshot():
                return [tuple(oh.base._hex(r[k]) for k in fields) for r in rows]

            verdict, stamp = oh.verified(profile, fields, snapshot()[::-1])
            actual = c.from_view(
                e.query(e.TASK, profile),
                [dict(code=r["PAT_ID"], credential=r["PAT_TAXCODE"]) for r in rows[:2]],
            )
            self.assertEqual(stamp, e.seal(e.plan(profile)))
            self.assertEqual(actual, verdict)
            selected = next(r for r in rows if r["PAT_ID"] == verdict["code"])
            rows.append(dict(selected, PAT_NAME="Different", PAT_ID="77777"))
            with self.assertRaises(ValueError):
                oh.verified(profile, fields, snapshot())
            rows.pop()
            rows[2]["PAT_ACTIVE"] = "1"
            with self.assertRaises(ValueError):
                oh.verified(profile, fields, snapshot())
            k = c.selector("openhospital", profile, e.TASK)
            self.assertEqual(c.factory(k).case_id, c.factory(k, True).case_id)
        with TemporaryDirectory() as scratch:
            with zipfile.ZipFile(oh.probe.install(Path(scratch))) as jar:
                self.assertEqual(set(jar.namelist()), {"META-INF/MANIFEST.MF", "TaxField.class"})
        for text in ("getModel(", "getValueAt(", "doClick(", "setText(", "setValue(", "invokeAndWait("):
            self.assertNotIn(text, oh.probe.SOURCE)
