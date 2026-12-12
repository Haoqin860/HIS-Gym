import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import parse_qs, unquote, urlparse

from pilot import api_marley_drug as drug


class Rehearsal:
    """Exercise native request construction and actual SQL independently on a toy db."""

    def __init__(self, site):
        self.verified_actors = {"pharmacy": "reader"}
        self.verified_grants = {"pharmacy_reader": "reader"}
        self.db = sqlite3.connect(":memory:")
        self.calls = []
        self.rows = {kind: {} for kind in drug.FIELDS}
        self.intact = True
        for model, fields in drug.FIELDS.items():
            cols = ",".join(f"`{f}`" for f in fields)
            self.db.execute(f"CREATE TABLE `tab{model}` ({cols})")
        for model, key, data in drug.fixture(site):
            if model not in drug.FIELDS:
                continue
            row = {"name": key, **data}
            values = [row[f] for f in drug.FIELDS[model]]
            slots = ",".join("?" for _ in values)
            self.db.execute(f"INSERT INTO `tab{model}` VALUES({slots})", values)
            self.rows[model][key] = row
            if model == drug.LINK:
                self.rows[drug.MED][data["parent"]].setdefault(
                    "linked_items", []
                ).append(row)

    def sql(self, query):
        self.calls.append("sql")
        return "\n".join(row[0] for row in self.db.execute(query))

    def request(self, role, path):
        assert role == "pharmacy"
        self.calls.append("api")
        url = urlparse(path)
        head, *key = unquote(url.path.removeprefix("/api/resource/")).split("/")
        assert head in {drug.MED, drug.ITEM}
        if key:
            return {"data": self.rows[head][key[0]]}
        query = parse_qs(url.query)
        assert json.loads(query["filters"][0]) == [
            ["name", "like", drug.common.PREFIX + "%"]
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


class TestMedication(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, drug, "SITE", drug.SITE)
        self.addCleanup(setattr, drug.common, "PREFIX", drug.common.PREFIX)

    def instance(self, n=1):
        site = f"H30-MARLEY-P0{n}"
        api = Rehearsal(site)
        self.addCleanup(api.db.close)
        frappe = Mock()
        frappe.db.exists.return_value = False
        frappe.db.get_value.return_value = "fixture"
        drug.seed_matrix(frappe, site)
        self.assertEqual(frappe.get_doc.call_count, len(list(drug.fixture(site))))
        return api

    def measure(self, api):
        return drug.measure(
            api, drug.RULES, api.verified_actors, lambda s: "'" + s + "'", RuntimeError
        )[0]

    def test_all_six(self):
        self.assertEqual(
            json.loads((Path(drug.__file__).parent / "data" / drug.SCOPE).read_text()),
            drug.RULES,
        )
        pins = set()
        for n in range(1, 7):
            a = self.instance(n)
            pins.add(drug.setup_digest(drug.SITE))
            result = self.measure(a)
            self.assertEqual(result["status"], "api_pass", result)
            self.assertTrue(result["read_only_grants_verified"])
            self.assertEqual(sum(k.endswith("_rejected") for k in result["checks"]), 11)
            self.assertTrue(result["checks"]["reverse_order_accepted"])
            self.assertEqual(a.calls, ["api"] * 9 + ["sql"] * 4)
        self.assertEqual(len(pins), 6)

    def test_disagreements_fail(self):
        for scenario in ("link", "master", "protected", "hidden", "foreign_link"):
            with self.subTest(scenario=scenario):
                a = self.instance()
                if scenario == "link":
                    next(iter(a.rows[drug.LINK].values()))["stock_uom"] = "wrong"
                elif scenario == "master":
                    a.db.execute("UPDATE tabMedication SET strength=7")
                elif scenario == "protected":
                    a.intact = False
                elif scenario == "hidden":
                    del a.rows[drug.MED][drug.common.PREFIX + "Definition-C"]
                else:
                    a.db.execute("""INSERT INTO `tabMedication Linked Item`
                     SELECT 'other',parent,parenttype,parentfield,idx,item,item_code,stock_uom,is_billable
                     FROM `tabMedication Linked Item` LIMIT 1""")
                self.assertNotEqual(self.measure(a)["status"], "api_pass")

    def test_points(self):
        api = self.instance()
        c = drug.common.Read(api, "pharmacy", lambda s: "'" + s + "'", RuntimeError)
        oracle = drug.joined_answer(c, drug.common.PREFIX + "Definition-A")
        one, two = oracle["products"]
        for response, score in [
            (dict(oracle, products=[one, one]), 45),
            ({k: v for k, v in oracle.items() if k != "products"}, 45),
            (dict(oracle, code="near"), 0),
            (dict(oracle, strength=True), 45),
            (dict(oracle, disabled=False), 45),
            (dict(oracle, products=[dict(one, unit=two["unit"]), two]), 75),
            (dict(oracle, products=[two, one]), 100),
            (dict(oracle, products=[one, dict(two, unrequested="value")]), 0),
            (dict(oracle, unit=None, products=[]), 15),
        ]:
            self.assertEqual(drug.grade(response, oracle), score)

    def test_role_and_scope(self):
        a = self.instance()
        a.verified_grants = {}
        with self.assertRaises(RuntimeError):
            self.measure(a)
        a.verified_grants = {"pharmacy_reader": "reader"}
        with self.assertRaises(RuntimeError):
            drug.measure(
                a, {drug.TASK: "changed"}, a.verified_actors, None, RuntimeError
            )
        self.assertFalse(a.calls)
        f = Mock()
        f.get_roles.return_value = [drug.ROLE]
        f.get_meta.return_value.get_permlevel_access.side_effect = lambda op, user: (
            [0] if op == "read" else []
        )
        f.has_permission.side_effect = lambda model, op, user: op == "read"
        self.assertEqual(drug.verify_roles(f, a.verified_actors), a.verified_grants)
        for denied in (drug.ITEM, drug.MED, "Patient"):
            f.has_permission.side_effect = lambda model, op, user, denied=denied: (
                op == "read" or (model == denied and op == "write")
            )
            with self.assertRaises(ValueError):
                drug.verify_roles(f, a.verified_actors)
