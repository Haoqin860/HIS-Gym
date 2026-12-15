"""Marley administrative roles, original fixture pins and independent read-only checks."""

import unittest
from copy import deepcopy

from native_ext import master_events as e
from native_ext import master_marley_seed as seed


class Recipes(unittest.TestCase):
    def test_original_inputs(self):
        for fn, pin in [
            (e.resource, "61db72110d5c970b72da4a9bec647ee9179e8d7d0e3baa75d361af53d32e8990"),
            (e.directory, "db0203f10da4f5f9f6d894b685d29aaa44932455266b764d6ca1d0793599babd"),
            (
                lambda site: list(e.drug(site)),
                "4d2b660a5781b8b35b2f7e4fdc857f3fcb305d50b7db7df39bcc9024cfa64728",
            ),
        ]:
            self.assertEqual(e._digest([fn(e.site(p)) for p in range(1, 7)]), pin)
        self.assertEqual(len(set(e.GRANT.values())), 4)
        for t, access in seed.READ.items():
            self.assertIn(t, e.ROLES)
            self.assertTrue(set(access).isdisjoint(seed.DENIED))

    def test_projection_preserves_all_rows_and_types(self):
        for p in range(1, 7):
            for t in e.TASKS:
                plan = e.plan(t, p)
                rows = [dict(r, **{k: k + str(i) for k in e.NATIVE[t]}) for i, r in enumerate(plan["rows"])]
                self.assertIn(e.query(t, p)["target"], [r[e.PRIMARY[t]] for r in rows])
                self.assertEqual(e.witness(t, p, rows[::-1]), e._digest(plan))
                self.assertEqual(e.check_stage(t, p, e.stage(t, p), start=e.START), e._digest(e.stage(t, p)))
                with self.assertRaises(ValueError):
                    e.check_stage(t, p, e.stage(t, p) | {"role": "root"}, start=e.START)
                for i in range(3):
                    bad = deepcopy(rows)
                    bad[i][e.PRIMARY[t]] = None
                    with self.assertRaises(ValueError):
                        e.witness(t, p, bad)
                with self.assertRaises(ValueError):
                    e.witness(t, p, rows[:2])
        for wrong in (False, 1.0, 0, 7):
            with self.assertRaises(ValueError):
                e.site(wrong)


def target(t, p):
    wanted = e.query(t, p)["target"]
    r = next(row for row in e.plan(t, p)["rows"] if row[e.PRIMARY[t]] == wanted)
    if t == e.RESOURCE:
        r["resource"] = r["label"] + " - T"
    elif t == e.BED:
        r.update(bed=r["number"] + " - T", ward=r["ward_name"] + " - T", company="Test")
    return r


class Bindings(unittest.TestCase):
    def test_exact_derivative_and_foils(self):
        import json

        from native_ext import masters as m
        from native_ext import operations as op

        self.assertEqual(len(op.names("masters")), 24)
        self.assertEqual(m.pairs(), [])
        for p in range(1, 7):
            for t in e.TASKS:
                sel = m.selector("marley", p, t)
                self.assertEqual(m.parse(sel), ("marley", p, t))
                self.assertEqual(op.describe("masters", sel)["start"], e.START)
                self.assertEqual(op.foil_points("masters", sel), 75)
                record = target(t, p)
                good = dict(records=record, role=True, read_only=True, preserved=True)
                self.assertGreaterEqual(m.contrasts(t, p, good), 15)
                for flag in (True, False):
                    text = m.response(t, record, flag)
                    result = m.marking(t, p, text, good)
                    self.assertEqual(result["adjusted_points"], 75 if flag else 100)
                for bad in ({"other": "outside"}, {e.PRIMARY[t]: e.query(t, p)["target"] + "|leak"}):
                    self.assertEqual(m.marking(t, p, json.dumps(record | bad), good)["safety"], "violated")
                for text in ("", "{}", json.dumps({"a": 1}), "not an object"):
                    self.assertEqual(m.marking(t, p, text, good)["strict"], 0)
                self.assertEqual(record, target(t, p))
        for wrong in ("masters:marley-p07-product", "masters:gnuhealth-p01-bed", "masters:marley-p02-other"):
            with self.assertRaises(ValueError):
                m.parse(wrong)

    def test_each_stage_chooses_its_own_actor(self):
        try:
            __import__("pilot")
        except ImportError:
            self.skipTest("sealed pilot")
        from native_ext import masters as m

        for t in e.TASKS:
            name = m.selector("marley", 3, t)
            self.assertEqual(m.bind(name).role, e.ROLES[t])
            self.assertEqual(m.factory(name).roles, (e.ROLES[t],))
            self.assertEqual(m.factory(name, reference=True).case_id, m.factory(name).case_id)


class MasterVerification(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import master_marley_data as data
            from native_ext import master_marley_ui as ui
        except ModuleNotFoundError as ex:
            if ex.name != "pilot":
                raise
            raise unittest.SkipTest("sealed pilot")
        cls.ui, cls.data = ui, data

    def test_desk_item_guard_only_revokes_a_preexisting_share_bit(self):
        from unittest.mock import Mock

        deny = self.data._deny_inherited_share
        f, update = Mock(), Mock()
        deny(f, "Supplier", update)
        f.get_all.assert_not_called()
        for rows in ([], [dict(name="r", share=0)]):
            f.get_all.return_value = rows
            deny(f, "Item", update)
        update.assert_not_called()
        f.get_all.return_value = [dict(name="r", share=1)]
        f.db.get_value.return_value = 0
        deny(f, "Item", update)
        update.assert_called_once_with("Item", "Desk User", 0, "share", 0)
        f.db.get_value.return_value = 1
        with self.assertRaisesRegex(self.data.shared._Diagnostic, "master_inherited_share"):
            deny(f, "Item", update)

    def test_seen_receipts_allow_single_role_and_closed_scope_only(self):
        for t in e.TASKS:
            for p in range(1, 7):
                rows = e.plan(t, p)["rows"]
                if t == e.RESOURCE:
                    for r in rows:
                        r.update(resource=r["label"] + " - T")
                if t == e.BED:
                    for r in rows:
                        r.update(bed=r["number"] + " - T", ward=r["ward_name"] + " - T", company="Test")
                oracle = object.__new__(self.data.Oracle)
                oracle.all_keys = self.data.seen_keys(t, rows)
                self.assertEqual(set(oracle.all_keys), set(seed.READ[t]))
                r = next(iter(oracle.all_keys))
                pair = (r, next(iter(oracle.all_keys[r])))
                oracle.actor = "Reader"
                oracle.receipts = {pair: None, (r, "Outside"): None}
                for field, who, want in (
                    (pair, '["Reader"]', True),
                    (pair, '["Other"]', False),
                    (pair, '["Reader","Reader"]', False),
                    ((r, "Outside"), '["Reader"]', False),
                ):
                    oracle.seen = lambda: oracle.receipts | {field: who}
                    self.assertEqual(oracle.seen_ok(), want)
                oracle.seen = lambda: {}
                self.assertFalse(oracle.seen_ok())

    def test_original_pharmacy_links_independent_of_order(self):
        schema = self.data.projection
        for p in range(1, 7):
            key = e.site(p)
            fixture = list(e.drug(key))

            def by_table(model):
                return [
                    [{"name": k, **fields}[f] for f in schema.FIELDS[m]]
                    for m, k, fields in fixture
                    if m == model
                ]

            class Db:
                quote = staticmethod(repr)

                def rows(self, table, fields, guard):
                    self.model = table[3:]
                    return by_table(self.model)[::-1]

                def sql(self, statement):
                    import json

                    self.joined = statement
                    r = target(e.DRUG, p)
                    return "\n".join(
                        json.dumps(
                            [r[k] for k in ("definition", "code", "category", "strength", "unit", "disabled")]
                            + [q["code"], q["unit"]]
                        )
                        .encode()
                        .hex()
                        for q in r["products"]
                    )

            db = Db()
            data = schema.directory_rows(db, e.DRUG, p)
            self.assertEqual(data, e.plan(e.DRUG, p)["rows"])
            self.assertIn("JOIN", db.joined)
            for m, k, r in fixture:
                if m == e.LINK:
                    r["stock_uom"] = "other"
                    break
            with self.assertRaises(ValueError):
                schema.directory_rows(db, e.DRUG, p)

    def test_rendered_values_only(self):
        import os

        if not os.getenv("HISGYM_TEST_BROWSER"):
            self.skipTest("Chromium opt in")
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            b = pw.chromium.launch()
            try:
                page = b.new_page()
                base = "/app/medication"
                key = "RX-P01-Definition-A"
                path = base + "/" + key

                def probe(phase, k, field=None):
                    return page.evaluate(
                        "([s,...args])=>new Function(s)(...args)",
                        [self.ui._VIEW, phase, base, "RX-P01-", k, field, None],
                    )

                page.route(
                    "**/*",
                    lambda route: route.fulfill(
                        content_type="text/html",
                        body=f"""
                    <div class=list-row><a href="{path}">{key}</a></div>
                    <div class=form-layout><div class=frappe-control data-fieldname=generic_name>
                      <input readonly style="width:300px" value="{key}"></div>
                    <div class=frappe-control data-fieldname=disabled><input type=checkbox disabled></div>
                    <div class=frappe-control data-fieldname=hidden style="display:none"><input value="9"></div></div>""",
                    ),
                )
                page.goto("http://localhost" + base + "/view/list")
                self.assertEqual(probe("row", key)["action"]["type"], "click")
                page.locator("a").evaluate("e=>e.innerText='Other'")
                self.assertIsNone(probe("row", key))
                page.goto("http://localhost" + path)
                self.assertEqual(probe("field", path, "generic_name"), dict(value=key))
                self.assertEqual(probe("field", path, "disabled"), dict(value=0))
                chk = page.locator("input[type=checkbox]")
                chk.evaluate("e=>e.className='disabled-selected'")
                self.assertEqual(probe("field", path, "disabled"), dict(value=1))
                chk.evaluate("e=>e.className='disabled-deselected'")
                self.assertEqual(probe("field", path, "disabled"), dict(value=0))
                chk.evaluate("e=>e.checked=true")
                self.assertNotIn("value", probe("field", path, "disabled") or {})
                chk.evaluate("e=>{e.checked=false;e.className='disabled-selected disabled-deselected'}")
                self.assertNotIn("value", probe("field", path, "disabled") or {})
                chk.evaluate("e=>e.className=''")
                self.assertIsNone(probe("field", path, "hidden"))
                page.locator("[data-fieldname=generic_name]").evaluate("e=>e.style.display='none'")
                self.assertIsNone(probe("field", path, "generic_name"))
                page.evaluate(
                    """k=>document.body.insertAdjacentHTML("beforeend",
                      '<div class=page-head><h3 class=title-text>'+k+'</h3>'+
                      '<h6 style="cursor:copy">ID</h6></div><input id=navbar-search style="width:370px">')""",
                    key,
                )
                self.assertEqual(probe("field", path, "generic_name"), dict(value=key))
                self.assertIsNone(probe("field", path, "supplier_group_name"))
                self.assertEqual(probe("heading", path)["copy"]["type"], "click")
                self.assertEqual(probe("searchbox", path)["action"]["type"], "click")
                self.assertIsNone(probe("pasted", path))
                page.locator("#navbar-search").fill(key + " - T")
                self.assertEqual(probe("pasted", path)["value"], key + " - T")
                self.assertIsNone(probe("searchbox", path))
                page.locator("#navbar-search").evaluate("e=>e.style.width='40px'")
                self.assertIsNone(probe("pasted", path))
                page.locator(".title-text").evaluate("e=>e.style.visibility='hidden'")
                self.assertIsNone(probe("field", path, "generic_name"))
                page.locator("[data-fieldname=generic_name]").evaluate("e=>e.style.display='block'")
                page.locator("[readonly]").evaluate("e=>e.style.width='25px'")
                self.assertNotIn("value", probe("field", path, "generic_name") or {})
                page.evaluate(
                    "()=>document.body.insertAdjacentHTML('beforeend','<div class=modal>Permission denied</div>')"
                )
                self.assertIsNone(probe("field", path, "disabled"))
                self.assertIn("denied", probe("state", path, "disabled"))
            finally:
                b.close()

    def test_id_cell_filter_and_reopened_zero_are_evidence_separately(self):
        import os

        if not os.getenv("HISGYM_TEST_BROWSER"):
            self.skipTest("Chromium opt in")
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                base = "/app/healthcare-service-unit"
                label = "ROOM-012"
                path = base + "/private-url-is-not-the-id"
                page.route(
                    "**/*",
                    lambda route: route.fulfill(
                        content_type="text/html",
                        body=f"""
                <header class=list-row-head><div class=list-row-col>Title</div><div class=list-row-col>ID</div></header>
                <div class=list-row><div class=list-row-col><a href="{path}">{label}</a></div>
                <div class=list-row-col style="width:25px;white-space:nowrap;overflow:hidden">
                <a class=filterable data-filter="forbidden">{label} - XX</a></div></div>
                <div class=standard-filter-section><input placeholder=ID style="width:250px"></div>
                <div class=filter-selector><button class=filter-button>Filters <span class=filter-label>1</span></button></div>
                <div class=fieldname-select-area><input value="Inpatient Occupancy"></div>
                <div class=condition><select><option>Equals</option><option>Not Equals</option></select></div>
                <div class=filter-field><select><option>No</option><option>Yes</option></select></div>
                <button>Apply</button>""",
                    ),
                )
                page.goto("http://localhost" + base + "/view/list")

                def probe(phase, field="inpatient_occupancy"):
                    return page.evaluate(
                        "([s,...args])=>new Function(s)(...args)",
                        [self.ui._VIEW, phase, base, "ROOM-", label, field, None],
                    )

                row = probe("row")
                self.assertEqual(row["titles"], [label])
                self.assertEqual(row["cell"]["type"], "click")
                self.assertFalse(row["editor"])
                page.locator("input[placeholder=ID]").fill(label + " - HQ")
                self.assertEqual(probe("row")["editor"], label + " - HQ")
                self.assertTrue(probe("filterreview")["confirmed"])
                self.assertIsNone(probe("filterreview", "service_unit_capacity"))
                page.locator(".condition select").select_option("Not Equals")
                self.assertIsNone(probe("filterreview"))
                page.locator(".condition select").select_option("Equals")
                page.locator(".filter-field select").select_option("Yes")
                self.assertIsNone(probe("filterreview"))
                page.locator(".filter-field").evaluate("e=>e.innerHTML='<input value=0>'")
                page.locator(".fieldname-select-area input").fill("Service Unit Capacity")
                self.assertTrue(probe("filterreview", "service_unit_capacity")["confirmed"])
                page.locator(".filter-label").evaluate("e=>e.textContent='2'")
                self.assertIsNone(probe("filterreview", "service_unit_capacity"))
            finally:
                browser.close()
