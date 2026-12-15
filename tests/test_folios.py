"""Counterexamples for read-only billing exercises, with no real posting."""

import json
import os
import sqlite3
import unittest
from copy import deepcopy
from types import SimpleNamespace

from native_ext import folio_events as ev
from native_ext import folios as f
from native_ext import operations as ops


class Contract(unittest.TestCase):
    def test_profiles(self):
        self.assertEqual(len(ops.names("folios")), 24)
        self.assertFalse(f.pairs())
        for p in ev.PROFILES:
            sample = ev.events(p)
            self.assertEqual(tuple(len(sample[k]) for k in ("invoices", "items", "flows")), (5, 6, 9))
            self.assertEqual(ev.witness(p, sample), ev.digest(ev.plan(p)))
            for k in sample:
                malformed = deepcopy(sample)
                malformed[k].pop()
                with self.assertRaises(ValueError):
                    ev.witness(p, malformed)
            for t in ev.TASKS:
                name = f.selector("marley", p, t)
                desc = ops.describe("folios", name)
                self.assertEqual((desc["start"], desc["task"], desc["profile"]), (ev.START, t, p))
                stage = ev.stage(t, p)
                self.assertEqual(ev.check_stage(t, p, stage, start=ev.START), ev.digest(stage))
                with self.assertRaises(ValueError):
                    ev.check_stage(t, p, dict(stage, role="other"), start=ev.START)
                with self.assertRaises(ValueError):
                    ev.check_stage(t, p, stage, start="direct_item")
        with self.assertRaises(ValueError):
            f.selector("gnuhealth", 1, ev.LINE)


class FakeLedger:
    """Capture the synthetic seed, do not open an actual instance."""

    def __init__(self):
        self.docs = {}
        self.db = SimpleNamespace(
            exists=lambda t, k: k in self.docs.get(t, {}), get_value=lambda *args: "Company"
        )

    def get_doc(self, doc):
        def save():
            key = doc["name"]
            rows = self.docs.setdefault(doc["doctype"], {})
            if key in rows:
                raise ValueError("collision")
            rows[key] = doc

        return SimpleNamespace(db_insert=save)

    def rows(self, table, cols, where="1"):
        with sqlite3.connect(":memory:") as db:
            data = list(self.docs[table[3:]].values())
            names = sorted(set().union(*(d.keys() for d in data)))
            db.execute("CREATE TABLE t (" + ",".join(f'"{k}"' for k in names) + ")")
            db.executemany(
                "INSERT INTO t VALUES (" + ",".join("?" for k in names) + ")",
                [[d.get(k) for k in names] for d in data],
            )
            return [
                list(x)
                for x in db.execute(
                    "SELECT "
                    + ",".join(f"\x60{k}\x60" for k in cols)
                    + " FROM t WHERE "
                    + where
                    + " ORDER BY name"
                )
            ]


class Independent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import folio_marley_data as data
            from native_ext import folio_marley_ui as ui
        except ModuleNotFoundError as exc:
            if exc.name not in ("pilot", "pilot.marley", "pilot.runner"):
                raise
            raise unittest.SkipTest("Pinned pilot unavailable") from exc
        cls.data, cls.ui = data, ui

    def load(self, p):
        test = FakeLedger()
        self.data.seed.seed(test, ev.plan(p))
        state = object.__new__(self.data.Oracle)
        state.rows = test.rows
        state.profile = p
        state.quote = lambda s: "'" + s.replace("'", "''") + "'"
        return test, state

    def test_checkpoints(self):
        for p in ev.PROFILES:
            _, state = self.load(p)
            rows = state.projection()
            self.assertEqual(rows, ev.events(p))
            payments = [r for r in rows["flows"] if r["status"] == "Submitted"]
            for t in ev.TASKS:
                q = ev.query(t, p)
                goal = self.data.answer(t, q, rows)
                validation = dict(records=goal, role=True, preserved=True, read_only=True)
                self.assertGreater(f.contrasts(t, validation), 20)
                if t == ev.LINE:
                    self.assertNotEqual(goal["uom"], goal["stock_uom"])
                    self.assertEqual(goal["stock_qty"], goal["qty"] * goal["factor"])
                    self.assertEqual(goal["line"], 1 + p % 2)
                    continue
                if t == ev.PERIOD:
                    bills = [
                        r for r in rows["invoices"] if r["posted"] == 1 and r["customer"] == q["customer"]
                    ]
                    display = self.ui.reconcile(t, q, bills, payments)
                    self.assertEqual(goal["due"], 25 + 6 + p)
                    self.assertEqual(goal["net"], goal["gross"] - goal["due"] + 24 + p)
                    self.assertNotEqual(sum(x["due"] for x in bills if x["date"] >= q["start"]), goal["due"])
                else:
                    bills = [r for r in rows["invoices"] if r["invoice"] == q["invoice"]]
                    detail = {k: goal[k] for k in ("product", "visit", "gross", "rate", "qty")}
                    display = self.ui.reconcile(t, q, bills, payments, detail)
                    self.assertEqual(goal["net"], goal["gross"] - 6 - p)
                self.assertEqual(f.normalized(t, display), goal)
                for wrong in rows["flows"]:
                    if wrong["payment"] in {r["payment"] for r in goal["flows"]}:
                        continue
                    addition = {k: wrong[k] for k in ("payment", "invoice", "amount")}
                    result = f.marking(
                        t, json.dumps(dict(goal, flows=goal["flows"] + [addition])), validation
                    )
                    self.assertEqual((result["strict"], result["adjusted_points"]), (0, 45))

    def test_bad_references(self):
        for model, col, value in (
            ("Payment Entry Reference", "allocated_amount", 3),
            ("Sales Invoice Item", "conversion_factor", 99),
            ("Sales Invoice Item", "reference_dt", "Unrelated"),
            ("Payment Entry", "party", "C000000"),
            ("Payment Entry", "paid_from", None),
            ("Payment Entry", "paid_to", "other"),
            ("Payment Entry", "paid_from_account_currency", "other"),
            ("Sales Invoice", "patient", "P000000"),
            ("Account", "disabled", 1),
        ):
            fixture, state = self.load(3)
            next(iter(fixture.docs[model].values()))[col] = value
            with self.assertRaises((self.data.shared._Diagnostic, ValueError)):
                state.projection()

    def test_linked_reference_prerequisite(self):
        for p in ev.PROFILES:
            ledger, state = self.load(p)
            for r in ledger.docs["Payment Entry"].values():
                self.assertTrue(
                    all(r[k] for k in ("party", "paid_from", "paid_to", "paid_amount", "received_amount"))
                )
                pair = [ledger.docs["Account"][r[k]]["account_type"] for k in ("paid_from", "paid_to")]
                self.assertEqual(
                    pair, ["Receivable", "Cash"] if r["payment_type"] == "Receive" else ["Cash", "Receivable"]
                )
            row = next(r for r in ledger.docs["Payment Entry"].values() if r["payment_type"] == "Pay")
            row["paid_from"], row["paid_to"] = row["paid_to"], row["paid_from"]
            with self.assertRaises(self.data.shared._Diagnostic):
                state.projection()
            row["paid_from"], row["paid_to"] = row["paid_to"], row["paid_from"]
            ledger.docs["Account"][row["paid_from"]]["disabled"] = 1
            with self.assertRaises(self.data.shared._Diagnostic):
                state.projection()

    def test_guards(self):
        for field in ("-41", "-41.00", "¥ -41.00", "-CNY 41.00"):
            self.assertEqual(self.ui.value(field), -41)
        for field in ("1.012", "17 66", "1.0 address", "-+41", "(30)"):
            with self.assertRaises(self.data.shared._Diagnostic):
                self.ui.value(field)
        with self.assertRaises(self.data.shared._Diagnostic):
            self.ui.key("EFFFFFF EAAAABB", "E")
        signals = list(
            self.data.triggers(0, self.data.BILL, ["name", "modified", "modified_by", "_seen", "grand_total"])
        )
        self.assertEqual(len(signals), 3)
        self.assertIn("grand_total", signals[1])
        self.assertNotIn("_seen", signals[1])

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "Local Chromium")
    def test_visible_only(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                tab = browser.new_page()
                tab.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body></body>"))
                root = self.ui.ROOT
                address = root + "/F123456"

                def observe(phase, need=None):
                    return tab.evaluate(
                        "([body,...args])=>new Function(body)(...args)",
                        [self.ui._DOM, root, phase, address, 1, need],
                    )

                tab.goto("http://folio.test" + root)
                tab.set_content(
                    '<div class="list-row"><a href="'
                    + address
                    + '">Open</a> <span>Paid</span> <b hidden>F123456</b></div>'
                )
                result = observe("list")
                self.assertIsNone(result[0]["code"])
                self.assertEqual(result[0]["status"], "Paid")
                tab.goto("http://folio.test" + address)
                tab.set_content("""<div class="form-layout">
                    <div class="frappe-control" data-fieldname="items"><div class="grid-body"><div class="grid-row">
                    <div class="row-index">1</div>
                    <div>S123456</div>
                    <button class="btn-open-row">Edit</button>
                    <div class="frappe-control" data-fieldname="income_account">
                       <input class="control-value" value="R654321" hidden>
                    </div>
                    <div class="frappe-control" data-fieldname="uom">
                        <span style="display:block" class="control-value" title="U999999">U123456</span>
                    </div>
                    </div></div></div>
                    </div>""")
                self.assertEqual(observe("open")["product"], "S123456")
                self.assertIsNone(observe("child", ["uom"]))
                tab.locator(".grid-row").evaluate("e=>e.classList.add('grid-row-open')")
                tab.evaluate("""() => {const e=document.createElement('div');
                e.id='freeze';e.className='modal-backdrop fade in dark grid-form';e.style.height='15px';document.body.append(e);}""")
                self.assertEqual(observe("child", ["income_account", "uom"])["fields"], {"uom": "U123456"})
                self.assertIn("missing", observe("child", ["income_account"]))
                self.assertEqual(observe("close"), dict(type="press", key="Escape"))
                tab.locator("#freeze").evaluate("e=>e.innerText='Loading'")
                self.assertIsNone(observe("child", ["uom"]))
                tab.locator("#freeze").evaluate("e=>{e.innerText='';e.classList.remove('grid-form')}")
                self.assertIsNone(observe("child", ["uom"]))
                tab.locator("#freeze").evaluate("e=>e.remove()")
                tab.locator(".grid-row").evaluate("e=>e.style.opacity=0")
                self.assertIsNone(observe("open"))
                root = self.ui.PAY
                address = root + "/E123456"
                tab.goto("http://folio.test" + address)
                tab.set_content("""<div class="form-layout">
                <div class="frappe-control" data-fieldname="references"><div class="grid-body">
                <div class="grid-row">
                    <span>Sales Invoice</span> <span>F234567</span>
                    <div data-fieldname="allocated_amount"><div class="static-area">-19.00</div></div>
                </div></div></div></div>""")
                self.assertEqual(observe("allocation"), dict(invoice="F234567", allocated="-19.00"))
                tab.locator(".static-area").evaluate("e=>e.hidden=true")
                self.assertNotIn("allocated", observe("allocation") or {})
                self.assertEqual(observe("why"), "type_code_cell")
                tab.locator(".static-area").evaluate("e=>e.hidden=false")
                tab.locator(".grid-row").evaluate("e=>e.after(e.cloneNode(true))")
                self.assertIsNone(observe("allocation"))
                self.assertEqual(observe("why"), "many")
            finally:
                browser.close()
