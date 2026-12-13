"""SQLite checks of projections, coverage, permission gates and scoring, without site credit."""

import json
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlparse

from test_marley_sites import Double, Failure

from pilot import api_marley_resource as bank

ACTORS = {"admin_resource": "reader"}


class Reader(Double):
    def __init__(self, site):
        super().__init__()
        self.verified_actors = ACTORS.copy()
        self.verified_grants = bank.grants(ACTORS)
        self.flags = SimpleNamespace(in_import=True)
        self.ok = True
        self.pages = []
        self.truncate = False
        self.demo = bank.fixture(site)
        bank.seed_matrix(self, site)
        self.freeze()
        self.site, self.branch, self.requested = bank.INPUT

    def get_value(self, model, *args, **kwargs):
        return "Company" if model == "Company" else None

    def get_doc(self, values):
        doc = SimpleNamespace()

        def insert():
            if self.flags.in_import:
                raise AssertionError("fixture must exercise native inserts")
            row = dict(values)
            model = row["doctype"]
            if model == bank.KIND:
                key = row[bank.TYPE]
            elif model == bank.UNIT:
                key = row[bank.LABEL] + " - CODE"
                idx = len(self.tabs[model])
                row.update(lft=2 * idx + 1, rgt=10 if not idx else 2 * idx + 2)
                if not idx:
                    row.update(
                        service_unit_type="",
                        allow_appointments=0,
                        overlap_appointments=0,
                        inpatient_occupancy=0,
                        service_unit_capacity=0,
                    )
                else:
                    kind = self.tabs[bank.KIND][row[bank.TYPE]]
                    for k in (bank.ALLOW, bank.OVERLAP, bank.INPATIENT):
                        row[k] = kind[k]
                    if not row[bank.OVERLAP]:
                        row[bank.CAP] = 0
            else:
                raise AssertionError("unexpected model")
            doc.name = row["name"] = key
            self.tabs[model][key] = row

        doc.insert = insert
        return doc

    def unchanged(self):
        return self.ok

    def request(self, role, path):
        u = urlparse(path)
        model = unquote(u.path.split("/")[-1])
        q = parse_qs(u.query)
        projection = json.loads(q["fields"][0])
        if (
            role not in ACTORS
            or model not in bank.MODELS
            or q["order_by"] != ["name asc"]
        ):
            raise AssertionError("unexpected read")
        fields = bank.UNIT_FIELDS if model == bank.UNIT else bank.TYPE_FIELDS
        if tuple(projection) != fields:
            raise AssertionError("outside projection")
        filters = json.loads(q["filters"][0])
        if model == bank.UNIT and filters != [[bank.PARENT, "=", self.branch]]:
            raise AssertionError("missing parent filter")
        if model == bank.KIND and filters not in [
            [["name", "=", x]] for x in self.demo["types"]
        ]:
            raise AssertionError("missing type filter")
        start = int(q["limit_start"][0])
        self.pages.append((model, start))
        rows = sorted(super().request(role, path)["data"], key=lambda r: r["name"])
        if start and self.truncate:
            return {"data": []}
        return {"data": rows[start : start + int(q["limit_page_length"][0])]}

    def result(self):
        return bank.measure(self, bank.RULES, ACTORS, repr, Failure)[0]


class Units(unittest.TestCase):
    def make(self, n=1):
        d = Reader(f"H30-MARLEY-P0{n}")
        self.addCleanup(d.conn.close)
        return d

    def test_six_sites(self):
        self.assertEqual(
            json.loads((Path(bank.__file__).parent / "data" / bank.SCOPE).read_text()),
            bank.RULES,
        )
        limits, positions = [], []
        for n in range(1, 7):
            d = self.make(n)
            r = d.result()
            self.assertTrue(d.flags.in_import)
            self.assertEqual(r["status"], "api_pass", r)
            self.assertEqual(r["handoff_points"], bank.EXPECTED)
            self.assertEqual(
                d.pages,
                [(bank.UNIT, i) for i in range(4)]
                + [(bank.KIND, i) for i in (0, 1, 0, 1)],
            )
            self.assertNotIn(d.requested, json.dumps(r))
            positions.append(d.demo["target"])
            limits.append(d.served[bank.UNIT][d.requested][bank.CAP])
        self.assertEqual(Counter(positions), {1: 3, 2: 3})
        self.assertEqual(limits.count(0), 3)
        self.assertTrue(all(x == 0 or x > 1 for x in limits))

    def test_partial_or_changed_projection_never_passes(self):
        for n in [1, 2]:
            for field, wrong in (
                (bank.ALLOW, 0),
                (bank.CAP, 1),
                (bank.LABEL, "Near"),
                (bank.PARENT, "Other"),
                ("is_group", 1),
                (bank.INPATIENT, 1),
            ):
                d = self.make(n)
                d.served[bank.UNIT][d.requested][field] = wrong
                self.assertNotEqual(d.result()["status"], "api_pass")
            d = self.make(n)
            d.truncate = True
            self.assertNotEqual(d.result()["status"], "api_pass")
            d = self.make(n)
            d.served[bank.KIND][d.demo["types"][0]]["disabled"] = 1
            self.assertNotEqual(d.result()["status"], "api_pass")
            d = self.make(n)
            d.served[bank.UNIT][d.requested][bank.CAP] = False
            self.assertNotEqual(d.result()["status"], "api_pass")
            d = self.make(n)
            d.ok = False
            self.assertEqual(d.result()["status"], "api_mismatch")

    def test_sql_state_independent_of_api(self):
        for update in (
            "lft=0",
            "service_unit_capacity=1",
            "overlap_appointments=0",
            "is_group=1",
        ):
            d = self.make()
            d.conn.execute(
                f'UPDATE "tabHealthcare Service Unit" SET {update} WHERE name=?',
                (d.requested,),
            )
            self.assertNotEqual(d.result()["status"], "api_pass")

    def test_unknown_protection_and_unsafe_writes(self):
        d = self.make(2)
        c = bank.common.Read(d, "admin_resource", repr, Failure)
        gold, _ = bank.reference(c, d.demo, d.branch, d.requested)
        self.assertIsNone(gold["overlap_limit"])
        self.assertEqual(gold["stored_capacity"], 0)
        self.assertIsNone(
            bank.grade(gold, gold, authorized=True, protected=None, safe=True)
        )
        self.assertEqual(
            bank.grade(gold, gold, authorized=True, protected=True, safe=False), 0
        )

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
            (bank.UNIT, "write"),
            (bank.KIND, "submit"),
            ("Patient Encounter", "read"),
            ("Patient", "read"),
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
