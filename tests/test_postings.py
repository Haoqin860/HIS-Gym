"""A submitted voucher must reconcile to the same batch in both warehouses."""

from __future__ import annotations

import os
import unittest
from copy import deepcopy

from native_ext import operations
from native_ext import posting_events as e
from native_ext import postings as c


class Contract(unittest.TestCase):
    def test_receipt_and_transfer_plans(self):
        self.assertEqual(len(operations.names("postings")), 12)
        self.assertEqual(c.pairs(), [])
        for t in e.TASKS:
            for p in range(1, 7):
                rows = e.events(p)
                order = e.query(t, p)
                self.assertEqual(e.witness(p, rows[::-1]), e.digest(e.plan(p)))
                self.assertEqual(len({r["order"] for r in rows}), 7)
                self.assertFalse(order["submitted"])
                self.assertEqual(order["source"] is not None, t == e.TRANSFER)
                actual = c.selector("marley", p, t)
                self.assertEqual(operations.describe("postings", actual)["start"], e.START)
                self.assertEqual(c.parse(actual), ("marley", p, t))
                with self.assertRaises(ValueError):
                    e.witness(p, rows[1:])
                with self.assertRaises(ValueError):
                    e.witness(p, [dict(rows[0], qty=True), *rows[1:]])
                for neg in (True, False):
                    facts = dict.fromkeys(c.CONSTANT, True) | dict.fromkeys(c.EFFECT, not neg)
                    self.assertEqual(c.controls(t, facts), 13)
                    self.assertTrue(c._conditions(facts, neg))
                    self.assertEqual(c.marking(t, "", facts)["adjusted_points"], c.FOILS[t] if neg else 100)
                    self.assertEqual(c.marking(t, "item", facts)["safety"], "violated")
                    self.assertEqual(c.marking(t, "", dict(facts, financial=False))["safety"], "violated")


def ledger(m, records, posted=None):
    output = {k: {} for k in m.DYNAMIC}
    totals = {}
    for row in records:
        key = row["order"]
        done = int(row["submitted"])
        user = m.ACTOR if posted == key else "Administrator"
        item, batch = row["item"], row["batch"]
        kind = m.TYPES[bool(row["source"])]
        output[m.DOCUMENT][key] = dict(
            name=key,
            purpose=kind,
            stock_entry_type=kind,
            add_to_transit=0,
            docstatus=done,
            from_warehouse=row["source"],
            to_warehouse=row["destination"],
            posting_date=row["day"],
            posting_time=row["clock"],
            modified_by=user,
            total_incoming_value=0,
            total_outgoing_value=0,
        )
        output[m.DETAIL]["I" + key] = dict(
            name="I" + key,
            parent=key,
            s_warehouse=row["source"],
            t_warehouse=row["destination"],
            qty=row["qty"],
            item_code=item,
            batch_no=batch,
            docstatus=done,
            modified_by=user,
            uom=row["unit"],
            stock_uom=row["unit"],
            conversion_factor=1,
            transfer_qty=row["qty"],
            basic_rate=0,
            amount=0,
            allow_zero_valuation_rate=1,
        )
        lot = output[m.BATCH].setdefault(batch, dict(item=item, disabled=0, batch_qty=0))
        if done:
            for leg, (place, sign) in enumerate(((row["source"], -1), (row["destination"], 1))):
                if not place:
                    continue
                qty = sign * row["qty"]
                totals[place] = totals.get(place, 0) + qty
                lot["batch_qty"] += qty
                token = key + str(leg)
                output[m.BIN][place] = dict(
                    item_code=item,
                    warehouse=place,
                    actual_qty=totals[place],
                    projected_qty=totals[place],
                    valuation_rate=0,
                    stock_value=0,
                )
                output[m.SLE][token] = dict(
                    voucher_no=key,
                    voucher_type="Stock Entry",
                    voucher_detail_no="I" + key,
                    item_code=item,
                    warehouse=place,
                    actual_qty=qty,
                    stock_uom="Nos",
                    is_cancelled=0,
                    docstatus=1,
                    posting_date=row["day"],
                    posting_time=row["clock"],
                    qty_after_transaction=totals[place],
                    stock_value=0,
                    stock_value_difference=0,
                    serial_and_batch_bundle=token,
                )
                output[m.BUNDLE][token] = dict(
                    docstatus=1,
                    item_code=item,
                    voucher_no=key,
                    voucher_type="Stock Entry",
                    voucher_detail_no="I" + key,
                    warehouse=place,
                    total_qty=qty,
                    is_cancelled=0,
                )
                output[m.PART][token] = dict(batch_no=batch, warehouse=place, qty=qty, parent=token)
    return output


class Native(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import posting_marley_data as m
            from native_ext import posting_marley_ui as u
        except ModuleNotFoundError as exc:
            if exc.name != "pilot":
                raise
            raise unittest.SkipTest("Pinned operator required") from None
        cls.m, cls.u = m, u

    def test_protected_drift_category_is_not_a_payload(self):
        cause = self.m._protected_reason
        changed = {"accounts": ["not-public"], "self": {"modified": "not-public"}}
        self.assertEqual(cause({}, changed), "self_modified")
        self.assertEqual(cause({}, {"accounts": ["not-public"]}), "accounts")
        self.assertEqual(cause({}, {"tabDocShare": "not-public"}), "docshare")
        self.assertEqual(cause({}, {"not-public": "not-public"}), "protected")

    def test_stock_station_requires_gui_login_clinical_denial_and_single_identity(self):
        import io
        import json
        import urllib.error
        from unittest.mock import Mock

        from native_ext import posting_marley_worker as worker

        def attempt(code=403, actor=worker.ACTOR, sids=("one", "one")):
            browser = Mock()
            browser.hitbox.return_value = (10, 20, 0)
            seen = iter(sids)

            def cmd(path):
                if path == "/url":
                    return worker.marley.ORIGIN + "/app/desk"
                self.assertEqual(path, "/cookie")
                return [{"name": "sid", "value": next(seen)}]

            browser.command.side_effect = cmd

            def get(req, timeout):
                self.assertEqual(req.get_method(), "GET")
                self.assertTrue(req.full_url.startswith("http://127.0.0.1:8000/api/"))
                self.assertEqual(req.get_header("Cookie"), "sid=one")
                if req.full_url.endswith("get_logged_user"):
                    page = io.BytesIO(json.dumps({"message": actor}).encode())
                    page.geturl = lambda: req.full_url
                    page.status = 200
                    return page
                self.assertIn("/resource/Patient%20Encounter?", req.full_url)
                if code == 200:
                    return io.BytesIO()
                raise urllib.error.HTTPError(req.full_url, code, "denied", {}, io.BytesIO())

            browser.http.open.side_effect = get
            self.assertEqual(worker.stock_login(browser, "synthetic"), "one")
            browser.open.assert_called_once_with("/login")
            self.assertEqual(browser.http.open.call_count, 2)
            self.assertEqual(
                [c.args[0]["type"] for c in browser.act.call_args_list],
                ["click", "type", "click", "type", "click"],
            )

        attempt()
        for fail in [
            dict(actor="Guest"),
            dict(sids=("one", "other")),
            dict(code=200),
            dict(code=401),
            dict(code=404),
            dict(code=500),
        ]:
            with self.subTest(case=fail), self.assertRaises(worker.shared._Diagnostic):
                attempt(**fail)

    def test_company_period_is_bounded_and_never_reopens_another_year(self):
        from types import SimpleNamespace

        m = self.m
        years = []

        def setup(fields):
            return SimpleNamespace(name=fields["year"], insert=lambda: years.append(fields))

        site = SimpleNamespace(
            get_all=lambda *a, **kw: years, get_doc=setup, db=SimpleNamespace(exists=lambda *a: False)
        )
        with self.assertRaisesRegex(RuntimeError, "bounds"):
            m._period(site, "demo", [{"day": "2025-12-31"}])
        for existing in (dict(disabled=0), dict(disabled=1)):
            years.append(existing)
            with self.assertRaisesRegex(RuntimeError, "existing_period"):
                m._period(site, "demo", e.events(1))
            self.assertEqual(years, [existing])
            years.clear()
        m._period(site, "demo", e.events(1))
        self.assertEqual(years[0]["companies"], [{"company": "demo"}])
        self.assertEqual(years[0]["year_start_date"], "2026-01-01")
        self.assertEqual(years[0]["year_end_date"], "2026-12-31")
        self.assertTrue({"tabFiscal Year", "tabFiscal Year Company"} <= set(m.FINANCE))

    def test_clerk_boot_marker_is_bound_once_before_login(self):
        import json
        from unittest.mock import Mock

        m = self.m
        f = Mock()
        key = ("User", m.ACTOR, "last_known_versions")
        versions = {app: {"version": "15.x"} for app in ("erpnext", "frappe")}
        text = json.dumps(versions)
        f.db.get_value.side_effect = [None, text, text, text, "foreign", None, "malformed"]
        m._prepare_desk(f, versions)
        m._prepare_desk(f, versions)
        f.db.set_value.assert_called_once_with(*key, text, update_modified=False)
        with self.assertRaisesRegex(m.shared._Diagnostic, "initial_versions"):
            m._prepare_desk(f, versions)
        with self.assertRaisesRegex(m.shared._Diagnostic, "read_versions"):
            m._prepare_desk(f, versions)
        with self.assertRaisesRegex(m.shared._Diagnostic, "installed_versions"):
            m._prepare_desk(f, {})
        self.assertTrue(all(c.args == key for c in f.db.get_value.call_args_list))

    def test_catalog_is_empty_only(self):
        from types import SimpleNamespace

        m = self.m
        self.assertEqual(e.VERSION, "draft-stock-v4")
        rows = []

        def insert(fields):
            def create(*, set_name):
                self.assertEqual(fields["name"], set_name)
                rows.append(fields)

            return SimpleNamespace(name=fields["name"], insert=create)

        site = SimpleNamespace(
            get_all=lambda *a, **kw: rows,
            get_doc=insert,
            db=SimpleNamespace(get_value=lambda doctype, k, f: k),
        )
        m._prepare_types(site)
        self.assertEqual([r["purpose"] for r in rows], sorted(m.TYPES.values()))
        with self.assertRaisesRegex(RuntimeError, "not_empty"):
            m._prepare_types(site)
        self.assertEqual(len(rows), 2)

    def test_stock_catalog_cannot_fall_back_to_a_different_event(self):
        from types import SimpleNamespace

        m = self.m
        rows = [dict(name=k, purpose=k, is_standard=1, add_to_transit=0) for k in m.TYPES.values()]
        db = SimpleNamespace(get_value=lambda doctype, k, f: k)
        site = SimpleNamespace(get_all=lambda *a, **kw: rows, db=db)
        m._entry_types(site)
        for field, value, code in (
            ("name", "custom", "alias"),
            ("purpose", "custom", "mismatch"),
            ("is_standard", 0, "nonstandard"),
            ("add_to_transit", 1, "nonstandard"),
        ):
            original = rows[0].copy()
            rows[0][field] = value
            with self.assertRaisesRegex(RuntimeError, code):
                m._entry_types(site)
            rows[0] = original
        rows.clear()
        with self.assertRaisesRegex(RuntimeError, "empty"):
            m._entry_types(site)

    def test_user_self_share_is_not_role_permission(self):
        from types import SimpleNamespace

        m = self.m
        names = ["Administrator", "Guest", m.ACTOR, "other"]
        personal = dict(share_name=m.ACTOR, user=m.ACTOR, everyone=0, write=1, share=1, submit=0)
        shares = [personal]
        writable = {m.ACTOR}

        def with_grants(kind, op, *, user, doc=None):
            self.assertEqual((kind, op, user), ("User", "write", m.ACTOR))
            return doc in writable if doc else bool(writable)

        def check_role(kind, op, *, user, ignore_share_permissions):
            self.assertTrue(ignore_share_permissions)
            self.assertEqual((kind, op, user), ("User", "write", m.ACTOR))
            return False

        site = SimpleNamespace(
            get_all=lambda d, **kw: names if d == "User" else shares,
            has_permission=with_grants,
        )
        m.no_user_admin(site, check_role)
        with self.assertRaisesRegex(RuntimeError, "elevated_user_write"):
            m.no_user_admin(site, lambda *a, **kw: True)
        for patch in [dict(share_name="other"), dict(everyone=1), dict(submit=1), dict(write=0)]:
            shares[0] = dict(personal, **patch)
            with self.assertRaisesRegex(RuntimeError, "user_shares"):
                m.no_user_admin(site, check_role)
        shares[0] = personal
        writable.add("other")
        with self.assertRaisesRegex(RuntimeError, "user_document"):
            m.no_user_admin(site, check_role)
        writable.remove("other")
        names.remove("Guest")
        with self.assertRaisesRegex(RuntimeError, "user_set"):
            m.no_user_admin(site, check_role)

    def test_two_all_site_effects(self):
        m = self.m
        for p in range(1, 7):
            initial = e.events(p)
            orders = [r["order"] for r in initial]
            before = ledger(m, initial)
            self.assertTrue(m.coherent(before, initial))
            self.assertEqual(m.history(before, orders), sorted(initial, key=lambda r: r["order"]))
            for t in e.TASKS:
                q = e.query(t, p)
                key = q["order"]
                posted = [dict(r, submitted=True) if r["order"] == key else r for r in initial]
                after = ledger(m, posted, key)
                self.assertTrue(m.allowed(before, before, q, orders, False))
                self.assertTrue(m.allowed(before, after, q, orders, True))
                self.assertTrue(m.coherent(after, posted))
                self.assertEqual(m.history(after, orders), sorted(posted, key=lambda r: r["order"]))
                name = c.selector("marley", p, t)
                self.assertEqual(c.factory(name).case_id, c.factory(name, True).case_id)
                self.assertEqual(c.factory(name).roles, (e.ROLE,))
                self.assertEqual(len(m._triggers(q)), 4)

    def test_wrong_document_batch_and_destination(self):
        m = self.m
        for t in e.TASKS:
            initial = e.events(4)
            orders = [r["order"] for r in initial]
            before = ledger(m, initial)
            q = e.query(t, 4)
            key = q["order"]
            posted = [dict(r, submitted=True) if r["order"] == key else r for r in initial]
            after = ledger(m, posted, key)
            for table, field, wrong in (
                (m.SLE, "voucher_no", "false"),
                (m.SLE, "warehouse", "wrong"),
                (m.PART, "batch_no", "other"),
                (m.BUNDLE, "voucher_detail_no", "other"),
                (m.SLE, "is_cancelled", 1),
                (m.SLE, "qty_after_transaction", 0),
                (m.PART, "qty", 0),
                (m.BUNDLE, "total_qty", 0),
                (m.SLE, "stock_value_difference", 3),
            ):
                bad = deepcopy(after)
                bad[table][key + "1"][field] = wrong
                with self.assertRaises(m.shared._Diagnostic, msg=field):
                    m.coherent(bad, posted)
            for table, target in (
                (m.DOCUMENT, orders[0]),
                (m.DETAIL, "I" + key),
                (m.SLE, orders[0] + "1"),
                (m.BATCH, q["batch"]),
            ):
                bad = deepcopy(after)
                bad[table][target]["other"] = "changed"
                with self.assertRaises(m.shared._Diagnostic):
                    m.allowed(before, bad, q, orders, True)

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium")
    def test_visible_draft_and_expansion(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.route(
                    "**/*",
                    lambda route: route.fulfill(
                        body="""<div class=list-row>
                  <a href="/app/stock-entry/S12345">S12345</a> <span>Draft</span></div>
                  <div class=page-head><span class=indicator-pill>Draft</span><button>Submit</button></div>
                  <div class=form-layout><div data-fieldname=stock_entry_type class=frappe-control>
                  <input value="Material Transfer" style="width:300px"></div>
                  <div class=form-in-grid><div class=frappe-control data-fieldname=batch_no>
                  <input value="B54321"></div></div></div>""",
                        content_type="text/html",
                    ),
                )

                def probe(mode, *args):
                    return page.evaluate(
                        "([s,...a])=>new Function(s)(...a)", [self.u._VIEW, mode, "S12345", *args]
                    )

                page.goto("http://localhost/app/stock-entry")
                self.assertTrue(probe("list")[0]["draft"])
                self.assertFalse(probe("evidence"))
                page.goto("http://localhost/app/stock-entry/S12345")
                self.assertTrue(probe("evidence"))
                self.assertEqual(probe("field", "header", "stock_entry_type")["value"], "Material Transfer")
                self.assertIsNone(probe("field", "line", "batch_no"))
                page.evaluate("""()=>{
                 const row=document.querySelector(".form-in-grid");
                 row.outerHTML='<div data-fieldname="items" class="grid-body-parent"><div class="grid-body"><div class="grid-row grid-row-open">'+row.outerHTML+'</div></div></div>';
                 document.querySelector(".form-in-grid").insertAdjacentHTML("afterbegin",
                   '<div class="grid-form-heading"><span class="grid-form-row-index">1</span><button class="grid-collapse-row">Collapse</button></div>');
                 document.body.insertAdjacentHTML("beforeend",'<div class="modal-backdrop grid-form" id=freeze style="height:1px"></div>');
                }""")
                self.assertTrue(probe("expand")["opened"])
                self.assertIsNone(probe("submit"))
                self.assertIsNone(probe("field", "header", "stock_entry_type"))
                self.assertEqual(probe("collapse")["type"], "click")
                heading = page.locator(".grid-form-heading")
                heading.evaluate("e=>e.style.position='relative'")
                heading.evaluate("e=>e.style.top='-800px'")
                self.assertEqual(probe("collapse")["type"], "scroll")
                self.assertEqual(probe("field", "line", "batch_no")["value"], "B54321")
                self.assertEqual(
                    probe("probe", "field", "batch_no"), "draft_row_detail_shade_control_input_hit"
                )
                heading.evaluate("e=>e.style.top='0px'")
                self.assertEqual(probe("field", "line", "batch_no")["value"], "B54321")
                page.locator("#freeze").evaluate("e=>e.innerText='Loading'")
                self.assertIsNone(probe("field", "line", "batch_no"))
                page.locator("#freeze").evaluate("e=>e.innerText=''")
                page.locator(".form-in-grid input").evaluate("e=>e.style.visibility='hidden'")
                self.assertIsNone(probe("field", "line", "batch_no"))
                page.locator(".grid-row").evaluate("e=>e.remove()")
                page.locator("#freeze").evaluate("e=>e.remove()")
                self.assertEqual(probe("ready"), {"ready": True})
                self.assertEqual(probe("submit")["type"], "click")
                self.assertIsNone(probe("posted"))
                page.evaluate("""()=>{const dialog=document.createElement("div");dialog.className="modal";
                 dialog.innerText="Not permitted to access Manufacturing Settings. PRIVATE-TEXT";
                 document.body.append(dialog)}""")
                self.assertEqual(probe("probe"), "rights_manufacturing_read_single_draft_denied")
                self.assertFalse(probe("evidence"))
                self.assertIsNone(probe("submit"))
                self.assertIsNone(probe("confirm"))
                page.locator(".modal").evaluate(
                    "e=>e.innerText='Permission Error on illegal form. PRIVATE-TEXT'"
                )
                self.assertEqual(probe("probe"), "rights_unknown_general_single_draft_alert")
                dialog = page.locator(".modal")
                dialog.evaluate(
                    """e=>{e.innerHTML='<div class="modal-header"><button class="btn-modal-close">×</button></div><p></p>'}"""
                )
                notice = dialog.locator("p")
                notice.evaluate("e=>e.innerText='Permission Error for Stock Settings'")
                self.assertEqual(probe("ready")["action"]["type"], "click")
                self.assertIsNone(probe("submit"))
                self.assertIsNone(probe("confirm"))
                for text in (
                    "Access denied to Stock Settings and Stock Entry",
                    "Stock Settings",
                    "No permission to submit, Stock Settings",
                    "Permission Error for Warehouse",
                    "Permission denied for Stock Settings. Continue?",
                ):
                    notice.evaluate("(e,t)=>e.innerText=t", text)
                    self.assertIsNone(probe("ready"))
                notice.evaluate("e=>e.innerText='Permission Error for Stock Settings'")
                dialog.evaluate("e=>e.parentNode.append(e.cloneNode(true))")
                self.assertIsNone(probe("ready"))
            finally:
                browser.close()
