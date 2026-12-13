"""Local doubles verify the two read paths. No native API credit is emitted."""

import json
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlparse

from test_marley_sites import Double, Failure

from pilot import api_marley_directory as b

ACTORS = {"nurse": "observer", "warehouse": "reviewer"}


class Reader(Double):
    def __init__(self, n=1):
        super().__init__()
        self.verified_actors = ACTORS.copy()
        self.verified_grants = b.grants(ACTORS)
        self.ok = True
        self.early = None
        self.calls = []
        self.site = f"H30-MARLEY-P0{n}"
        self.demo = b.fixture(self.site)
        self.flags = SimpleNamespace(in_import=True)
        b.seed_matrix(self, self.site)
        assert self.flags.in_import
        self.freeze()

    def get_value(self, model, *args, **kw):
        return None if model in (b.GROUP, b.UNIT) else "Company"

    def get_doc(self, values):
        if values["doctype"] != b.UNIT:
            return super().get_doc(values)
        doc = SimpleNamespace()

        def insert():
            assert not self.flags.in_import
            row = dict(values)
            key = row[b.LABEL] + " - DEMO"
            doc.name = key
            row["name"] = key
            if row["is_group"]:
                start = 10 * len(self.tabs[b.UNIT]) + 1
                row.update(
                    lft=start,
                    rgt=start + 9,
                    inpatient_occupancy=0,
                    service_unit_type="",
                    occupancy_status="",
                )
            else:
                start = (
                    self.tabs[b.UNIT][row[b.PARENT]]["lft"]
                    + 1
                    + 2 * (len(self.tabs[b.UNIT]) - 2)
                )
                row.update(lft=start, rgt=start + 1, inpatient_occupancy=1)
            self.tabs[b.UNIT][key] = row

        doc.insert = insert
        return doc

    def unchanged(self):
        return self.ok

    def request(self, role, path):
        u = urlparse(path)
        model = unquote(u.path.split("/")[-1])
        query = parse_qs(u.query)
        columns = json.loads(query["fields"][0])
        if model not in b.MODELS[role] or query["order_by"] != ["name asc"]:
            raise AssertionError("wrong reader")
        if {"tax_id", "bank", "mobile_no", "patient", "supplier_details"} & set(
            columns
        ):
            raise AssertionError("unexpected disclosure")
        offset = int(query["limit_start"][0])
        limit = int(query["limit_page_length"][0])
        self.calls.append((role, model, offset))
        if offset and self.early == model:
            return {"data": []}
        rows = sorted(super().request(role, path)["data"], key=lambda x: x["name"])
        return {"data": rows[offset : offset + limit]}

    def results(self):
        return b.measure(self, b.RULES, ACTORS, repr, Failure)


class Directories(unittest.TestCase):
    def reader(self, *args, **kwargs):
        d = Reader(*args, **kwargs)
        self.addCleanup(d.conn.close)
        return d

    def test_profiles_and_scores(self):
        self.assertEqual(
            json.loads((Path(b.__file__).parent / "data" / b.SCOPE).read_text()),
            b.RULES,
        )
        states, enabled, pins = Counter(), Counter(), set()
        for n in range(1, 7):
            d = self.reader(n)
            rows = d.results()
            self.assertEqual(
                [r["status"] for r in rows], ["api_pass", "api_pass"], rows
            )
            self.assertEqual({r["task"]: r["handoff_points"] for r in rows}, b.EXPECTED)
            for r in rows:
                self.assertTrue(
                    r["read_only_grants_verified"]
                    and r["native_actor_verified"]
                    and r["independent_sql"]
                )
                self.assertEqual(r["review_rule_sha256"], b.RULES[r["task"]])
            pins.add(b.setup_digest(d.site))
            _, _, bed, supplier = b.INPUT
            states[d.served[b.UNIT][bed][b.STATUS]] += 1
            enabled[d.served[b.SUP][supplier]["disabled"]] += 1
            self.assertIn(("nurse", b.UNIT, 3), d.calls)
            self.assertIn(("warehouse", b.SUP, 3), d.calls)
        self.assertEqual(len(pins), 6)
        self.assertEqual(states, {"Vacant": 3, "Occupied": 3})
        self.assertEqual(enabled, {0: 3, 1: 3})

    def test_pagination_and_protection(self):
        for model, idx in ((b.UNIT, 0), (b.SUP, 1)):
            d = self.reader()
            d.early = model
            self.assertNotEqual(d.results()[idx]["status"], "api_pass")
        d = self.reader()
        d.ok = False
        self.assertEqual([r["status"] for r in d.results()], ["api_mismatch"] * 2)
        d.verified_grants = {}
        with self.assertRaises(Failure):
            d.results()

    def test_independent_sql_damage(self):
        for sql, idx in [
            ("UPDATE @tabHealthcare Service Unit@ SET rgt=lft", 0),
            ("DELETE FROM @tabInpatient Occupancy@", 0),
            ("UPDATE @tabItem@ SET item_code='bad'", 0),
            ("UPDATE @tabSupplier Group@ SET is_group=1", 1),
            ("UPDATE @tabPurchase Order@ SET docstatus=0", 1),
            ("DELETE FROM @tabPurchase Order Item@", 1),
        ]:
            d = self.reader()
            d.conn.execute(sql.replace("@", chr(96)))
            self.assertNotEqual(d.results()[idx]["status"], "api_pass", sql)

    def test_wrong_api_read_and_type_confusion(self):
        for field, invalid, idx in [
            ("occupancy_status", "unknown", 0),
            ("company", "Other", 0),
            ("supplier_type", "unknown", 1),
            ("disabled", False, 1),
        ]:
            d = self.reader()
            _, _, bed, supplier = b.INPUT
            d.served[(b.UNIT, b.SUP)[idx]][(bed, supplier)[idx]][field] = invalid
            self.assertNotEqual(d.results()[idx]["status"], "api_pass", field)

    def test_separate_permissions(self):
        by_actor = {v: k for k, v in ACTORS.items()}
        roles = {v: set(b.EXTRA_ROLES[k]) for k, v in ACTORS.items()}
        fake = SimpleNamespace(
            get_roles=roles.get,
            get_meta=lambda _: SimpleNamespace(
                get_permlevel_access=lambda op, user: [0] if op == "read" else []
            ),
            has_permission=lambda model, op, user: (
                op == "read" and model in b.MODELS[by_actor[user]]
            ),
        )
        self.assertEqual(b.verify_roles(fake, ACTORS), b.grants(ACTORS))
        current = fake.has_permission
        for bad in [
            (b.SUP, "write", "reviewer"),
            (b.UNIT, "read", "reviewer"),
            (b.SUP, "read", "observer"),
            (b.UNIT, "submit", "observer"),
        ]:
            fake.has_permission = lambda model, op, user, extra=bad: (
                current(model, op, user) or (model, op, user) == extra
            )
            with self.assertRaises(ValueError):
                b.verify_roles(fake, ACTORS)
