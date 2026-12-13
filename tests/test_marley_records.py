"""Local, isolated scorer controls. No site credit from these data."""

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlparse

from test_marley_sites import Double, Failure

from pilot import api_marley_records as b

ACTORS = {"doctor": "observer", "request": "reviewer"}


class Reader(Double):
    def __init__(self, n=1, zone="Asia/Shanghai"):
        super().__init__()
        self.verified_actors = ACTORS.copy()
        self.verified_grants = b.grants(ACTORS)
        self.zone = zone
        self.ok = True
        self.early = None
        self.calls = []
        self.site = f"H30-MARLEY-P0{n}"
        self.demo = b.fixture(self.site)
        for key in (*b.PRIORITIES, *b.STATES):
            code, system = key.rsplit("-", 1)
            self.tabs[b.CODE][key] = dict(name=key, code_system=system, code_value=code)
        b.seed_matrix(self, self.site)
        self.freeze()
        self.conn.execute("CREATE TABLE tabSingles (doctype,field,value)")
        self.conn.execute(
            "INSERT INTO tabSingles VALUES ('System Settings','time_zone',?)", (zone,)
        )

    def get_meta(self, doctype):
        assert doctype == b.VISIT
        return SimpleNamespace(is_submittable=1)

    def get_single_value(self, name, key):
        assert (name, key) == ("System Settings", "time_zone")
        return self.zone

    def get_value(self, *args, **kw):
        return super().get_value(*args)

    def unchanged(self):
        return self.ok

    def request(self, role, path):
        u = urlparse(path)
        model = unquote(u.path.split("/")[-1])
        query = parse_qs(u.query)
        columns = json.loads(query["fields"][0])
        filters = json.loads(query["filters"][0])
        first = self.demo["visits"]["A"]
        if model not in b.MODELS[role] or query["order_by"] != ["name asc"]:
            raise AssertionError("wrong reader")
        if model != b.TEST and ["patient", "=", first["chart"]] not in filters:
            raise AssertionError("unscoped visit or order")
        if (
            "encounter_comment" in columns
            and ["name", "=", first["number"]] not in filters
        ):
            raise AssertionError("unrequested note text")
        if {"patient_name", "modified"} & set(columns):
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


class Records(unittest.TestCase):
    def reader(self, *args, **kwargs):
        d = Reader(*args, **kwargs)
        self.addCleanup(d.conn.close)
        return d

    def test_profiles_and_scores(self):
        self.assertEqual(
            json.loads((Path(b.__file__).parent / "data" / b.SCOPE).read_text()),
            b.RULES,
        )
        codes, priority, status, inputs = set(), set(), set(), set()
        for i in range(1, 7):
            d = self.reader(i)
            inputs.add(b.setup_digest(d.site))
            r = d.results()
            self.assertEqual([x["task"] for x in r], [b.DRAFT, b.REQUEST])
            for rec in r:
                self.assertEqual(rec["status"], "api_pass", rec)
                self.assertEqual(rec["handoff_points"], b.EXPECTED[rec["task"]])
                self.assertTrue(
                    rec["native_actor_verified"] and rec["read_only_grants_verified"]
                )
                self.assertNotIn(d.demo["display"], json.dumps(rec))
                self.assertNotIn(d.demo["visits"]["A"]["sections"][0], json.dumps(rec))
            self.assertEqual(
                [i for _, m, i in d.calls if m == b.VISIT], [0, 1, 2, 3, 4, 0, 1]
            )
            self.assertEqual([i for _, m, i in d.calls if m == b.ORDER], [0, 1, 2, 3])
            order = d.demo["orders"]["A"]
            codes.add(order["test"])
            priority.add(order["priority"])
            status.add(order["state"])
        self.assertEqual(
            (len(codes), len(priority), len(status), len(inputs)), (2, 2, 2, 6)
        )

    def test_incomplete_paging_and_unverified_protection(self):
        for model, idx in ((b.VISIT, 0), (b.ORDER, 1)):
            d = self.reader()
            d.early = model
            r = d.results()
            self.assertEqual(r[idx]["status"], "api_error")
            self.assertEqual(r[1 - idx]["status"], "api_pass")
        d = self.reader()
        d.ok = False
        for r in d.results():
            self.assertEqual(r["status"], "api_mismatch")
            self.assertFalse(r["checks"]["protected_before_and_after"])

    def test_wrong_api_rows_rejected(self):
        for t, k, name, val in (
            (b.VISIT, "visits", "encounter_comment", "incomplete"),
            (b.VISIT, "visits", "appointment", "different"),
            (b.VISIT, "visits", "docstatus", False),
            (b.VISIT, "visits", "status", "Completed"),
            (b.VISIT, "visits", "encounter_time", "18:00:00"),
            (b.ORDER, "orders", "priority", b.PRIORITIES[0]),
            (b.ORDER, "orders", "quantity", True),
            (b.ORDER, "orders", "order_group", "unrelated"),
            (b.ORDER, "orders", "status", "cancelled"),
        ):
            with self.subTest(field=name):
                d = self.reader()
                d.served[t][d.demo[k]["A"]["number"]][name] = val
                r = d.results()
                self.assertNotEqual(r[int(t == b.ORDER)]["status"], "api_pass")
        d = self.reader()
        for row in d.served[b.TEST].values():
            row["lab_test_code"] = "unrelated"
        self.assertEqual(d.results()[1]["status"], "api_mismatch")

    def test_sql_only_damage(self):
        for sql, idx in (
            ("UPDATE `tabPatient Encounter` SET modified='2000-01-01'", 0),
            ("UPDATE `tabPatient Appointment` SET status='Open'", 0),
            ("UPDATE `tabPatient Encounter` SET encounter_comment='changed'", 0),
            ("UPDATE tabSingles SET value='UTC'", 0),
            ("UPDATE `tabLab Prescription` SET parent='unknown'", 1),
            ("UPDATE `tabCode Value` SET code_value='other'", 1),
            ("UPDATE `tabService Request` SET quantity=2", 1),
            ("UPDATE `tabLab Test Template` SET disabled=1", 1),
        ):
            with self.subTest(statement=sql):
                d = self.reader()
                d.conn.execute(sql)
                r = d.results()
                self.assertEqual(r[idx]["status"], "api_error")
                self.assertEqual(r[1 - idx]["status"], "api_pass")

    def test_timestamps_and_denied_scopes(self):
        d = self.reader(zone="UTC")
        self.assertEqual(d.results()[0]["status"], "api_pass")
        with self.assertRaises(ValueError):
            b.grants(dict.fromkeys(ACTORS, "same"))
        with self.assertRaises(Failure):
            b.measure(d, dict.fromkeys(b.RULES, "bad"), ACTORS, repr, Failure)
        d.verified_grants = {}
        with self.assertRaises(Failure):
            d.results()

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
            (b.ORDER, "write", "reviewer"),
            (b.VISIT, "read", "reviewer"),
            (b.ORDER, "read", "observer"),
            (b.VISIT, "submit", "observer"),
        ]:
            fake.has_permission = lambda model, op, user, extra=bad: (
                current(model, op, user) or (model, op, user) == extra
            )
            with self.assertRaises(ValueError):
                b.verify_roles(fake, ACTORS)
