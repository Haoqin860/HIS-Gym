import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import parse_qs, unquote, urlparse

from pilot import api_marley_purchase as purchase


class Rehearsal:
    """Exercise native request construction and actual SQL independently on a toy db."""

    def __init__(self, site):
        self.verified_actors = {"purchase": "reader"}
        self.verified_grants = {"purchase_reader": "reader"}
        self.db = sqlite3.connect(":memory:")
        self.calls = []
        schema = {**purchase.FIELDS, purchase.GROUP: purchase.GROUP_FIELDS}
        self.rows = {kind: {} for kind in schema}
        self.intact = True
        for model, fields in schema.items():
            cols = ",".join(f"`{f}`" for f in fields)
            self.db.execute(f"CREATE TABLE `tab{model}` ({cols})")
        for model, key, data in purchase.fixture(site):
            if model not in schema:
                continue
            row = {"name": key, **data}
            values = [row[f] for f in schema[model]]
            slots = ",".join("?" for _ in values)
            self.db.execute(f"INSERT INTO `tab{model}` VALUES({slots})", values)
            self.rows[model][key] = row
            if model in purchase.CHILD.values():
                self.rows[data["parenttype"]][data["parent"]].setdefault(
                    "items", []
                ).append(row)

    def sql(self, query):
        self.calls.append("sql")
        return "\n".join(row[0] for row in self.db.execute(query))

    def request(self, role, path):
        assert role == "purchase"
        self.calls.append("api")
        url = urlparse(path)
        head, *key = unquote(url.path.removeprefix("/api/resource/")).split("/")
        assert head in purchase.HEADS
        if key:
            return {"data": self.rows[head][key[0]]}
        query = parse_qs(url.query)
        assert json.loads(query["filters"][0]) == [
            ["name", "like", purchase.common.PREFIX + "%"]
        ]
        fields = json.loads(query["fields"][0])
        return {
            "data": [
                {i: v[i] for i in fields}
                for v in reversed(list(self.rows[head].values()))
            ]
        }

    def unchanged(self):
        return self.intact


class TestPurchasing(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, purchase, "SITE", purchase.SITE)
        self.addCleanup(setattr, purchase.common, "PREFIX", purchase.common.PREFIX)

    def instance(self, n=1):
        site = f"H30-MARLEY-P0{n}"
        api = Rehearsal(site)
        self.addCleanup(api.db.close)
        frappe = Mock()
        frappe.db.exists.return_value = False
        frappe.db.get_value.side_effect = lambda model, *args, **kw: (
            None if model == purchase.GROUP else "fixture"
        )
        purchase.seed_matrix(frappe, site)
        self.assertEqual(frappe.get_doc.call_count, len(list(purchase.fixture(site))))
        return api

    def measure(self, api):
        return purchase.measure(
            api,
            purchase.RULES,
            api.verified_actors,
            lambda s: "'" + s + "'",
            RuntimeError,
        )[0]

    def test_all_six(self):
        self.assertEqual(
            json.loads(
                (Path(purchase.__file__).parent / "data" / purchase.SCOPE).read_text()
            ),
            purchase.RULES,
        )
        pins = set()
        for n in range(1, 7):
            a = self.instance(n)
            pins.add(purchase.setup_digest(purchase.SITE))
            result = self.measure(a)
            self.assertEqual(result["status"], "api_pass", result)
            self.assertTrue(result["read_only_grants_verified"])
            self.assertEqual(sum(k.endswith("_rejected") for k in result["checks"]), 16)
            self.assertTrue(result["checks"]["reverse_order_accepted"])
            self.assertTrue(result["checks"]["supplier_tree_and_leaf_links_verified"])
            self.assertEqual(a.calls, ["api"] * 18 + ["sql"] * 9)
        self.assertEqual(len(pins), 6)
        self.assertEqual(len(set(purchase.EXTRA_TABLES)), 16)

    def test_prerequisites_and_private_supplier_group(self):
        site = "H30-MARLEY-P01"
        frappe = Mock()
        frappe.db.exists.return_value = False
        frappe.db.get_value.return_value = "existing"
        with self.assertRaisesRegex(ValueError, "expected_empty_supplier_tree"):
            purchase.seed_matrix(frappe, site)
        frappe.get_doc.assert_not_called()
        for missing in ("Company", "Item Group"):

            def get(model, *args, missing=missing, **kwargs):
                return None if model in (purchase.GROUP, missing) else "fixture"

            frappe.db.get_value.side_effect = get
            with self.assertRaisesRegex(ValueError, "purchase_prerequisites"):
                purchase.seed_matrix(frappe, site)
            frappe.get_doc.assert_not_called()
        frappe.db.get_value.side_effect = lambda model, *args, **kw: (
            None if model == purchase.GROUP else "fixture"
        )
        phases = []
        purchase.seed_matrix(frappe, site, phase=phases.append)
        self.assertEqual(phases[0], "purchase_prerequisites")
        self.assertEqual(phases[-1], "purchase_fixture_commit")
        self.assertEqual(phases.count("purchase_seed_supplier_group"), 2)
        inserted = [call.args[0] for call in frappe.get_doc.call_args_list]
        root, leaf = [x for x in inserted if x["doctype"] == purchase.GROUP]
        self.assertEqual(
            (root["lft"], leaf["lft"], leaf["rgt"], root["rgt"]), (1, 2, 3, 4)
        )
        self.assertEqual(leaf["parent_supplier_group"], root["name"])
        self.assertEqual(
            [x["supplier_group"] for x in inserted if x["doctype"] == purchase.SUP],
            [leaf["name"]] * 2,
        )

    def test_supplier_tree_and_wrong_supplier_leaf_are_rejected(self):
        for sql in (
            "UPDATE `tabSupplier Group` SET rgt=5 WHERE is_group=0",
            "DELETE FROM `tabSupplier Group` WHERE is_group=1",
            "UPDATE `tabSupplier` SET supplier_group='wrong'",
        ):
            a = self.instance()
            a.db.execute(sql)
            self.assertNotEqual(self.measure(a)["status"], "api_pass")
            self.assertNotIn("wrong", json.dumps(self.measure(a)))

    def test_unobserved_corrupt_and_displaced_rows_never_pass(self):
        for case in (
            "protection",
            "hidden",
            "partial",
            "tampered",
            "swapped",
            "unobserved",
            "join",
        ):
            with self.subTest(case=case):
                a = self.instance()
                key = purchase.target(purchase.SITE)
                item = a.rows[purchase.PO][key]["items"][0]
                if case == "protection":
                    a.intact = False
                elif case == "hidden":
                    del a.rows[purchase.PO][key]
                elif case == "partial":
                    item["qty"] += 1
                elif case == "tampered":
                    a.db.execute(
                        "UPDATE `tabPurchase Order Item` SET stock_qty=stock_qty+1 WHERE parent=?",
                        (key,),
                    )
                elif case == "swapped":
                    item["parent"] = key + "1"
                elif case == "unobserved":
                    del item["qty"]
                else:
                    a.db.execute(
                        "UPDATE `tabPurchase Invoice Item` SET pr_detail='bad' WHERE purchase_order=?",
                        (key,),
                    )
                    c = purchase.common.Read(
                        a, "purchase", lambda k: "'" + k + "'", RuntimeError
                    )
                    with self.assertRaises(ValueError):
                        purchase.joined_answer(c, key)
                self.assertNotEqual(self.measure(a)["status"], "api_pass")

    def test_scoring_binds_receipt_quantities_to_order_lines(self):
        a = self.instance()
        ref = purchase.answer(a.rows, purchase.target(purchase.SITE))
        self.assertEqual(purchase.grade(ref, ref), 100)
        self.assertEqual(purchase.grade(dict(ref, order="other"), ref), 0)
        self.assertEqual(
            purchase.grade(dict(ref, bill="other", supplier="other"), ref), 50
        )
        self.assertEqual(purchase.grade({"order": ref["order"]}, ref), 25)
        reversed_rows = ref["links"][::-1]
        self.assertEqual(purchase.grade(dict(ref, links=reversed_rows), ref), 100)
        for key in ("links", "amounts"):
            rows = ref[key]
            self.assertEqual(
                purchase.grade(dict(ref, **{key: rows + [rows[0]]}), ref), 75
            )
            self.assertEqual(
                purchase.grade(dict(ref, **{key: [dict(rows[0], cost=0)]}), ref), 0
            )
        self.assertEqual(purchase.grade(dict(ref, comments="excess"), ref), 0)

    def test_misaligned_proof_stops_before_read(self):
        a = self.instance()
        a.verified_actors = {"purchase": "other"}
        with self.assertRaises(RuntimeError):
            self.measure(a)
        self.assertFalse(a.calls)
        with self.assertRaises(ValueError):
            purchase.setup_digest("H30-MARLEY-P07")

    def test_role_and_scope(self):
        a = self.instance()
        a.verified_grants = {}
        with self.assertRaises(RuntimeError):
            self.measure(a)
        a.verified_grants = {"purchase_reader": "reader"}
        with self.assertRaises(RuntimeError):
            purchase.measure(
                a, {purchase.TASK: "changed"}, a.verified_actors, None, RuntimeError
            )
        self.assertFalse(a.calls)
        f = Mock()
        f.get_roles.return_value = [purchase.ROLE]
        f.get_meta.return_value.get_permlevel_access.side_effect = lambda op, user: (
            [0] if op == "read" else []
        )
        f.has_permission.side_effect = lambda model, op, user: op == "read"
        self.assertEqual(purchase.verify_roles(f, a.verified_actors), a.verified_grants)
        for denied in (*purchase.HEADS, "Item", "Patient"):
            f.has_permission.side_effect = lambda model, op, user, denied=denied: (
                op == "read" or (model == denied and op == "write")
            )
            with self.assertRaises(ValueError):
                purchase.verify_roles(f, a.verified_actors)
