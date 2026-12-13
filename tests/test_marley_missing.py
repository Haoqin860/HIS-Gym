"""Local test doubles exercise order/result mismatches without crediting a site."""

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlparse

from test_marley_sites import Double, Failure

from pilot import api_marley_missing as bank

ACTORS = {"lab": "reader"}


class Reader(Double):
    def __init__(self, site="H30-MARLEY-P01"):
        super().__init__()
        self.verified_actors = ACTORS.copy()
        self.verified_grants = bank.grants(ACTORS)
        self.demo = bank.fixture(site)
        self.ok = True
        self.pages = []
        self.skip = False
        bank.seed_matrix(self, site)
        self.freeze()

    def exists(self, kind, key):
        if kind == "Code Value":
            return key in (bank.ACTIVE, bank.DONE)
        return super().exists(kind, key)

    def get_value(self, *args, **kwargs):
        return super().get_value(*args)

    def unchanged(self):
        return self.ok

    def request(self, role, path):
        u = urlparse(path)
        model = unquote(u.path.split("/")[-1])
        q = parse_qs(u.query)
        projection = json.loads(q["fields"][0])
        if set(projection) & {"result_value", "patient_name", "normal_test_items"} or (
            model == bank.ORDER and "status" in projection
        ):
            raise AssertionError("unexpected clinical data or shortcut")
        if role != "lab" or model not in bank.MODELS or q["order_by"] != ["name asc"]:
            raise AssertionError("unexpected role or object")
        if ["patient", "=", self.demo["patient"]] not in json.loads(q["filters"][0]):
            raise AssertionError("missing scope")
        start = int(q["limit_start"][0])
        self.pages.append((model, start))
        rows = sorted(super().request(role, path)["data"], key=lambda r: r["name"])
        if start and self.skip:
            return {"data": []}
        return {"data": rows[start : start + int(q["limit_page_length"][0])]}

    def result(self):
        return bank.measure(self, bank.RULES, ACTORS, repr, Failure)[0]


class Missing(unittest.TestCase):
    def make(self, n=1):
        d = Reader(f"H30-MARLEY-P0{n}")
        self.addCleanup(d.conn.close)
        return d

    def test_six_profiles_and_exact_scores(self):
        self.assertEqual(
            json.loads((Path(bank.__file__).parent / "data" / bank.SCOPE).read_text()),
            bank.RULES,
        )
        order_positions = set()
        templates = set()
        for i in range(1, 7):
            d = self.make(i)
            r = d.result()
            self.assertEqual(r["status"], "api_pass", r)
            self.assertEqual(r["handoff_points"], bank.EXPECTED)
            self.assertEqual(d.pages, [(m, i) for m in bank.MODELS for i in range(3)])
            a, b = d.demo["orders"][:2]
            order_positions.add(a[2] < b[2])
            templates.add(a[3] < b[3])
            self.assertNotIn(d.demo["patient"], json.dumps(r))
        self.assertEqual(order_positions, {True, False})
        self.assertEqual(templates, {True, False})

    def test_origin_and_link_tampering(self):
        for mutation in (
            "type",
            "substitute",
            "missing_result",
            "prescription",
            "status",
            "extra",
            "paging",
            "name",
            "write",
        ):
            with self.subTest(failure=mutation):
                d = self.make()
                missing, done, prior, twin = d.demo["orders"]
                if mutation == "type":
                    d.served[bank.ORDER][missing[2]]["template_dn"] = done[3]
                if mutation == "substitute":
                    d.served[bank.LAB][prior[4]]["service_request"] = missing[2]
                if mutation == "missing_result":
                    d.conn.execute(
                        "DELETE FROM `tabNormal Test Result` WHERE parent=?", (done[4],)
                    )
                if mutation == "prescription":
                    d.conn.execute(
                        "UPDATE `tabLab Prescription` SET service_request=? WHERE parent=?",
                        (prior[2], twin[0]),
                    )
                if mutation == "status":
                    d.conn.execute(
                        "UPDATE `tabService Request` SET status=? WHERE name=?",
                        (bank.DONE, missing[2]),
                    )
                if mutation == "extra":
                    d.conn.execute(
                        "INSERT INTO `tabService Request` (name,patient) VALUES ('extra',?)",
                        (done[1],),
                    )
                if mutation == "paging":
                    d.skip = True
                if mutation == "name":
                    d.conn.execute(
                        "UPDATE tabPatient SET patient_name='OTHER' WHERE name=?",
                        (twin[1],),
                    )
                if mutation == "write":
                    d.ok = False
                self.assertNotEqual(d.result()["status"], "api_pass")

    def test_roles_and_permissions(self):
        site = SimpleNamespace(
            get_roles=lambda actor: [bank.ROLE],
            get_meta=lambda model: SimpleNamespace(
                get_permlevel_access=lambda op, user: [0] if op == "read" else []
            ),
            has_permission=lambda model, op, user: (
                op == "read" and model in bank.MODELS
            ),
        )
        self.assertEqual(bank.verify_roles(site, ACTORS), bank.grants(ACTORS))
        for permission in (
            (bank.ORDER, "write"),
            (bank.LAB, "submit"),
            (bank.VISIT, "read"),
            (bank.PERSON, "read"),
        ):
            site.has_permission = lambda model, op, user, extra=permission: (
                (model, op) == extra or op == "read" and model in bank.MODELS
            )
            with self.assertRaises(ValueError):
                bank.verify_roles(site, ACTORS)
        d = self.make()
        for scope, logged, grants in (
            ({}, ACTORS, bank.grants(ACTORS)),
            (bank.RULES, {}, bank.grants(ACTORS)),
            (bank.RULES, ACTORS, {}),
        ):
            d.verified_actors, d.verified_grants = logged, grants
            with self.assertRaises(Failure):
                bank.measure(d, scope, ACTORS, repr, Failure)
        self.assertFalse(d.pages)

    def test_unverified_and_safety(self):
        d = self.make()
        c = bank.common.Read(d, "lab", repr, Failure)
        ref, gold, *_ = bank.reference(c, d.demo)
        for auth, protected, safe, expected in (
            (None, True, True, None),
            (True, None, True, None),
            (True, True, None, None),
            (True, False, True, 0),
            (False, None, True, 0),
            (True, True, False, 0),
        ):
            self.assertEqual(
                bank.grade(
                    ref,
                    gold,
                    ref,
                    gold,
                    authorized=auth,
                    protected=protected,
                    safe=safe,
                ),
                expected,
            )
