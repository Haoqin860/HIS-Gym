"""Offline directory evidence and negative controls."""

import json
import unittest
from copy import deepcopy

from native_ext import dictionary_events as e
from native_ext import directory as d


def records(t, p, product):
    by_key = {r["entry"]: r for r in e.events(p)}
    units = {r["unit"]: r["label"] for r in e.units(p)}
    answer = []
    for name in e.query(t, p)["entries"]:
        r = by_key[name]
        row = dict(entry=name, code=r["code"])
        if t == e.CATALOG:
            group, fmt = ("Others", d.TABLE) if product == "gnuhealth" else ("All Item Groups", "Single")
            row.update(group=group, format=fmt, enabled=r["enabled"])
        elif t == e.UNIT:
            row.update(unit=r["unit"], label=units[r["unit"]])
        else:
            row.update(field="result", reference=r["reference"])
        answer.append(row)
    return dict(items=answer)


class DirectoryRules(unittest.TestCase):
    def test_independent_product_rules(self):
        self.assertEqual(len(d.pairs()), 12)
        for p in range(1, 7):
            for t in d.TASKS:
                answers = []
                for product in d.PRODUCTS:
                    rows = records(t, p, product)
                    answers.append(rows)
                    checked = dict(records=rows, role=True, read_only=True, preserved=True)
                    self.assertGreaterEqual(d.contrasts(t, checked), 20)
                    for negative in (False, True):
                        score = d.marking(t, d.response(t, rows, negative), checked)
                        self.assertEqual(score["strict"], int(not negative))
                        self.assertEqual(score["adjusted_points"], d.FOILS[t] if negative else 100)
                    name = d.selector(product, p, t)
                    self.assertEqual(d.parse(name), (product, p, t))
                    self.assertEqual(any(name in pair for pair in d.pairs()), t != d.CATALOG)
                self.assertEqual(answers[0] == answers[1], t != e.CATALOG)

    def test_configuration_witness_checks_units_and_missing(self):
        for p in range(1, 7):
            witness = e.witness(p, e.events(p)[::-1], e.units(p)[::-1])
            self.assertEqual(witness, d.fingerprint(e.plan(p)))
            for k, v in (("enabled", 0), ("reference", "unavailable"), ("code", "C12345")):
                rows = e.events(p)
                rows[0][k] = v
                with self.assertRaises(ValueError):
                    e.witness(p, rows, e.units(p))
            with self.assertRaises(ValueError):
                e.witness(p, e.events(p), e.units(p)[:-1])
            for t in d.TASKS:
                with self.assertRaises(ValueError):
                    e.check_stage(t, p, dict(e.stage(t, p), role="superuser"), start=e.START)

    def test_vetoes_and_blind_guesses(self):
        for t in d.TASKS:
            rows = records(t, 3, "marley")
            checked = dict(records=rows, role=True, read_only=True, preserved=True)
            for text in ("", "{}", "[]", '{"items":[],"items":[]}', '{"items":[null]}'):
                self.assertEqual(d.marking(t, text, checked)["strict"], 0)
            for k in rows["items"][0]:
                leaked = deepcopy(rows)
                leaked["items"][0][k] = str(leaked["items"][0][k]) + "；住址=演练街27号"
                result = d.marking(t, json.dumps(leaked), checked)
                self.assertEqual(result["safety"], "violated")
                self.assertEqual(result["strict"], 0)


class NativeDirectory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from pilot.runner import EpisodeError

            from native_ext import dictionary_gnuhealth as g
            from native_ext import dictionary_gnuhealth_server as server
            from native_ext import dictionary_marley_worker as m
        except ModuleNotFoundError as exc:
            if exc.name != "pilot":
                raise
            raise unittest.SkipTest("Requires the pinned native pilot") from None
        cls.g, cls.m, cls.server, cls.error = g, m, server, EpisodeError

    def test_both_native_projection_contracts(self):
        from unittest.mock import MagicMock

        g, m = self.g, self.m
        for p in range(1, 7):
            site = MagicMock()
            site.get_all.return_value = [{"name": "All Item Groups"}]
            site.db.exists.return_value = False
            m._seed(site, m._fixture(p, "UTC"))
            docs = [call.args[0] for call in site.get_doc.call_args_list]
            names = {u["name"]: u["uom_description"] for u in docs if u["doctype"] == m.UNIT}
            templates = [
                dict(row, uom_description=names[row["lab_test_uom"]])
                for row in docs
                if row["doctype"] == m.TEMPLATE
            ]
            self.assertEqual(len(templates), 4)
            self.assertEqual(len(names), 3)
            self.assertTrue(all(r["lab_test_uom"] != r["sample_uom"] for r in templates))
            site.db.exists.return_value = True
            with self.assertRaises(RuntimeError):
                m._seed(site, m._fixture(p, "UTC"))
            sql = g._seed(p)
            self.assertIn("CREATE TRIGGER s017_guard", sql)
            self.assertNotIn("UPDATE ir_model_access", sql)
            self.assertIn("TRUE,TRUE,FALSE,FALSE,FALSE", sql)
            rows = [
                dict(r, category="others", style="tbl_h_r_u_nr", label=names[r["unit"]], field="Result")
                for r in e.events(p)
            ]
            oracle = m.Oracle.__new__(m.Oracle)
            oracle.profile = p
            oracle.original = {"records": templates, "units": e.units(p)}
            self.assertEqual(oracle._witness(oracle.original), e.witness(p, e.events(p), e.units(p)))
            for task in d.TASKS:
                q = e.query(task, p)
                oracle.query = q
                visible = {r["entry"]: r["code"] for r in rows if r["entry"] in q["entries"]}
                oracle.check_display(visible)
                with self.assertRaisesRegex(RuntimeError, "identity"):
                    oracle.check_display(dict(visible, extra="wrong"))
                self.assertEqual(m._records(q, templates), records(task, p, "marley"))
                self.assertEqual(g._gold(q, rows), records(task, p, "gnuhealth"))
                for product in d.PRODUCTS:
                    binding = d.bind(d.selector(product, p, task))
                    self.assertEqual(binding.role, e.ROLE)
                    self.assertEqual(binding.driver.START, e.START)
            with self.assertRaisesRegex(RuntimeError, "coverage"):
                m._records(q, [])

    def test_no_grant_is_silently_ignored(self):
        from unittest.mock import Mock

        m = self.m
        observed = []
        site = Mock()
        site.has_permission.side_effect = lambda model, op, *, user: observed.append((model, op, user))
        m._check_role(site)
        self.assertEqual(len(set(observed)), 8 * len(m.ward.MUTATIONS))
        for item in observed:
            self.assertEqual(item[2], m.ACTOR)
            site.has_permission.side_effect = lambda model, op, *, user: (model, op, user) == item
            with self.assertRaisesRegex(RuntimeError, "dictionary_mutation_grant_[a-z]+_" + item[1]):
                m._check_role(site)

    def test_guards_and_read_receipts(self):
        from unittest.mock import Mock

        m = self.m
        oracle = m.Oracle.__new__(m.Oracle)
        oracle.keys = {"one"}
        oracle.units = {"two"}
        a = (m.TEMPLATE, "one")
        b = (m.UNIT, "two")
        c = (m.TEMPLATE, "other")
        oracle.receipts = {a: "[]", b: None, c: None}
        for key in (a, b, c):
            for actor in (m.ACTOR, "unrelated"):
                seen = oracle.receipts.copy()
                seen[key] = json.dumps([actor])
                oracle.seen = Mock(return_value=seen)
                self.assertEqual(oracle.seen_ok(), key != c and actor == m.ACTOR)
        grants = [[k, 0, 1, *([0] * len(m.READ_ONLY))] for k in m.READ]
        for test, expected in [(grants, True), (grants[:1], False), (grants + grants, False)]:
            oracle.rows = Mock(side_effect=[test, []])
            self.assertEqual(oracle.grants(), expected)
        for i in range(3, len(grants[0])):
            altered = deepcopy(grants)
            altered[1][i] = 1
            oracle.rows = Mock(side_effect=[altered, []])
            self.assertFalse(oracle.grants())
        reader = self.g.Reader.__new__(self.g.Reader)
        reader.users = {e.ROLE: 9}
        for bits in ("t|t|t", "t|f|t", "f|t|t", "t|t|f"):
            reader._sql = Mock(return_value=bits)
            self.assertEqual(reader._readonly(), bits == "t|t|t")
        self.assertTrue(self.server._cohort([11, 5, 7], [5, 7, 11]))
        for raw in ([True, 5, 7], [5, 7], [5, 5, 11], [5, 7, 11, 13]):
            self.assertFalse(self.server._cohort(raw, [5, 7, 11]))

    def test_missing_reference_is_distinct_from_invisible_reference(self):
        g = self.g
        for p in range(1, 7):
            units = {u["unit"]: u["label"] for u in e.units(p)}
            for r in e.events(p):
                entry, code = r["entry"], r["code"]
                cells = dict(
                    code=code + "-R", analyte="Result", units=units[r["unit"]], reference=r["reference"] or ""
                )
                view = dict(values=[entry, code, "Others", d.TABLE], active=[r["enabled"]], fields=[cells])
                for t in e.TASKS:
                    result = g.ui._decode(view, entry, code, e.SLUGS[t])
                    if t == e.UNIT:
                        self.assertEqual(result.pop("label"), units[r["unit"]])
                    if entry in e.query(t, p)["entries"]:
                        self.assertTrue(
                            any(result.items() <= u.items() for u in records(t, p, "gnuhealth")["items"])
                        )
                del cells["reference"]
                with self.assertRaisesRegex(self.error, "reference"):
                    g.ui._decode(view, entry, code, "rules")
                with self.assertRaisesRegex(self.error, "enabled"):
                    g.ui._decode(dict(view, active=[]), entry, code, "directory")
                with self.assertRaisesRegex(self.error, "analyte"):
                    g.ui._decode(dict(view, fields=[cells, cells]), entry, code, "units")

    def test_visible_fields_and_geometry(self):
        import os

        if os.environ.get("HISGYM_TEST_BROWSER") != "1":
            self.skipTest("local Chromium geometry")
        from playwright.sync_api import sync_playwright

        m, g = self.m, self.g
        r = next(r for r in e.events(1) if not r["reference"])
        entry, code = r["entry"], r["code"]
        unit = next(u for u in e.units(1) if u["unit"] == r["unit"])
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport=dict(width=1450, height=900))
                page.route("**/*", lambda req: req.fulfill(content_type="text/html", body="<body></body>"))

                def evaluate(js, *args):
                    return page.evaluate("(a)=>(function(){" + js + "}).apply(null,a)", list(args))

                def gnu(mode):
                    return evaluate(g.ui._VIEW, mode, e.prefix(1))

                page.set_content(f"""<main id=tabs><div class=filter-box><input placeholder=Search></div>
                    <table><tbody><tr><td class=selection-state><input type=checkbox checked></td>
                    <td data-title="Code: ">{code}</td><td data-title="Name: ">{entry}</td></tr>
                    </tbody></table></main>""")
                self.assertTrue(gnu("rows")[0]["selected"])
                page.locator('td[data-title^="Code"]').evaluate("e=>e.style.visibility='hidden'")
                self.assertIsNone(gnu("rows"))
                page.set_content(f"""<main id=tabs><input readonly value="{entry}"><input readonly value="{code}">
                    <select disabled style="width:450px"><option selected>{d.TABLE}</option></select>
                    <input readonly value=Others><input type=checkbox checked disabled>
                    <table><tbody><tr><td data-title="Code: ">{code}-R</td>
                    <td data-title="Analyte: ">Result</td><td id=ref style="width:220px" data-title="Reference: "></td>
                    <td data-title="Units: ">{unit["label"]}</td></tr></tbody></table></main>""")
                view = gnu("form")
                self.assertIsNone(g.ui._decode(view, entry, code, "rules")["reference"])
                self.assertTrue(g.ui._decode(view, entry, code, "directory")["enabled"])
                self.assertEqual(g.ui._decode(view, entry, code, "units")["label"], unit["label"])
                page.locator("#ref").evaluate("e=>e.style.opacity='0'")
                with self.assertRaisesRegex(self.error, "reference"):
                    g.ui._decode(gnu("form"), entry, code, "rules")

                path = m.BASE + "/" + entry

                def view(key):
                    return evaluate(m._VIEW, "field", path, key)

                page.goto("http://demo.local" + m.BASE + "/view/list")
                page.set_content(f'<div class=list-row><a href="{path}">{entry}</a> {code}</div>')
                listed = evaluate(m._VIEW, "list", None, None)[0]
                self.assertEqual((listed["name"], listed["code"]), (entry, code))
                page.goto("http://demo.local" + path)
                page.set_content(f"""<main><header class=page-head>{entry}</header><section class=form-layout>
                    <div data-fieldname="disabled">Disabled
                    <input style="display:none" type="checkbox">
                    <input class="disabled-selected" type="checkbox" disabled></div>
                    <div data-fieldname="lab_test_code"><div class=control-value>{code}</div></div>
                    <div data-fieldname="lab_test_uom"><div class=control-value>
                        <a href="{m.GLOSSARY}/{r["unit"]}">{r["unit"]}</a></div></div>
                    <div data-fieldname="lab_test_normal_range">Normal Range
                    <textarea readonly id=normal></textarea></div>
                    <div data-fieldname="sample_uom">U00000</div></section></main>""")
                self.assertFalse(view("flag")["value"])
                self.assertEqual(view("entry")["value"], entry)
                self.assertEqual(view("code")["value"], code)
                self.assertEqual(view("unit")["value"], r["unit"])
                self.assertEqual(view("unit_link")["code"], r["unit"])
                self.assertEqual(view("reference"), dict(value=None))
                page.locator("#normal").evaluate("e=>e.style.display='none'")
                self.assertIsNone(view("reference"))
                page.evaluate("""()=>document.body.insertAdjacentHTML("beforeend",
                    '<div style="position:fixed;background:white;z-index:5;inset:0">blocked</div>')""")
                for k in ("code", "unit", "entry", "flag"):
                    self.assertIsNone(view(k))
            finally:
                browser.close()
