"""Use independent in-memory database and paged RPC doubles, never a native receipt."""

import re
import sqlite3
import unittest
from datetime import datetime
from hashlib import sha256
from unittest.mock import patch
from xmlrpc.client import DateTime

from pilot import api_gnu_census as g

SCHEMA = {
    "res_group": "name active",
    "res_user": "name login active menu language",
    '"res_user-res_group"': '"user" "group"',
    "ir_model_access": 'model "group" active perm_read perm_create perm_write perm_delete',
    "ir_model": "model",
    "product_uom": "active",
    "party_party": "code name is_person is_patient gender active",
    "gnuhealth_patient": "party active",
    "gnuhealth_institution": "code",
    "gnuhealth_hospital_ward": "name institution gender state number_of_beds",
    "product_template": "name code default_uom type active",
    "product_product": "template code is_bed active",
    "gnuhealth_hospital_bed": "product institution ward bed_type state",
    "gnuhealth_inpatient_registration": "name patient institution admission_type hospitalization_date discharge_date bed state",
    "gnuhealth_bed_transfer": "registration bed_from bed_to transfer_date",
}


def sql(statement):
    statement = (
        statement.replace(" ON COMMIT DROP", "")
        .replace("::timestamp", "")
        .replace("TIMESTAMP '", "'")
    )
    return re.sub(
        r"(\w+\.\w+)\+interval '8 hours'", r"datetime(\1, '+8 hours')", statement
    )


def rights():
    return {m: {"read": 1, "create": 0, "delete": 0, "write": 0} for m in g.MODELS}


class Site(g.CensusSite):
    def __init__(self, n):
        self.n = n
        self.connection = sqlite3.connect(":memory:")
        db = self.connection
        db.row_factory = sqlite3.Row
        db.create_function("to_char", 2, lambda x, _: x)
        for table, fields in SCHEMA.items():
            db.execute(
                f"CREATE TABLE {table}(id INTEGER PRIMARY KEY,"
                + ",".join(fields.split())
                + ")"
            )
        db.execute("INSERT INTO res_user(login,active,menu) VALUES ('dxqa_front',1,1)")
        db.execute("INSERT INTO gnuhealth_institution(code) VALUES('local')")
        db.execute("INSERT INTO product_uom(active) VALUES (1)")
        db.executemany(
            "INSERT INTO ir_model(model) VALUES (?)", [(m,) for m in g.MODELS]
        )
        self.prepare_fixture()
        self.data = {
            m: self.rows("SELECT * FROM " + m.replace(".", "_")) for m in g.MODELS
        }
        self.calls = []

    def _sql(self, q):
        if q.startswith("BEGIN;"):
            self.connection.executescript(sql(q))
            return ""
        raw = self.connection.execute(sql(q)).fetchone()
        return (
            str(raw[0]) if len(raw) == 1 else "|".join("t" if x else "f" for x in raw)
        )

    def rows(self, q):
        return [dict(r) for r in self.connection.execute(sql(q))]

    def session(self, role):
        assert role == g.ROLE
        return "test-session"

    def rpc(self, method, args, session=None):
        assert session == "test-session"
        model, action = method.removeprefix("model.").rsplit(".", 1)
        items = self.data[model]
        self.calls.append((model, action))
        if action == "search":
            domain, offset, limit, order, _ = args
            assert limit == 3 and order == [["id", "ASC"]]
            for k, op, val in domain:

                def matches(row, key=k, value=val, operator=op):
                    x = row[key]
                    if isinstance(value, datetime):
                        x = datetime.fromisoformat(x)
                    if operator == "in":
                        return x in value
                    return {
                        "=": x == value,
                        "<=": x <= value,
                        "<": x < value,
                        ">=": x >= value,
                    }[operator]

                items = list(filter(matches, items))
            return [x["id"] for x in items][offset : offset + limit]
        assert action == "read"
        ids, fields, _ = args
        assert "discharge_date" not in fields

        def value(x, k):
            if k in ("hospitalization_date", "transfer_date"):
                return DateTime(datetime.fromisoformat(x))
            return x

        return [
            {k: value(item[k], k) for k in [*fields, "id"]}
            for item in reversed(items)
            if item["id"] in ids
        ]


class CensusTests(unittest.TestCase):
    def setup_site(self, n=1):
        site = Site(n)
        self.addCleanup(site.connection.close)
        return site

    def test_all_patients_transfers_and_answer_checks(self):
        digests = set()
        for n in range(1, 7):
            with self.subTest(n=n), patch.object(g.Clone, "rpc", return_value=rights()):
                site = self.setup_site(n)
                digests.add(sha256(g.fixture(n).encode()).hexdigest())
                for check in g.WORK.values():
                    outcomes = check(site, g.ROLE)
                    self.assertEqual(sum(k.endswith("_rejected") for k in outcomes), 8)
                    self.assertTrue(all(outcomes.values()), outcomes)
                self.assertTrue(outcomes["repeat_admission_included"])
                self.assertGreaterEqual(site.calls.count((g.STAY, "search")), 8)
                self.assertEqual({m for m, _ in site.calls}, set(g.MODELS))
        self.assertEqual(len(digests), 6)
        self.assertEqual(len(set(g.CensusSite.protected_tables)), 22)

    def test_shifted_day_and_same_name(self):
        site = self.setup_site()
        demo = g.paired.fixture(g.partner(1))
        selected, history = g.transact(
            site, g.ROLE, institution=1, start=demo["start"], end=demo["end"]
        )
        self.assertEqual(len(selected), 8)
        self.assertEqual(len(history), 8)
        self.assertEqual(len({r[1] for r in selected}), 7)
        self.assertIn(demo["start"], {r[4] for r in selected})
        self.assertNotIn(demo["end"], {r[4] for r in selected})
        self.assertEqual(g.utc(demo["start"]), datetime(2025, 1, 9, 16))
        demo2 = g.paired.fixture(g.partner(1))
        g.verify_inputs(site, demo2)
        selected, _ = g.reference(site, demo2, True)
        self.assertEqual(len(selected), 5)
        answer = g.paired.roster_answer(demo2, selected)
        self.assertEqual(g.paired.score_roster(answer, demo2, selected), 100)
        self.assertEqual(len({r[1] for r in selected}), 5)

    def test_reject_mismatched_store_and_response(self):
        with patch.object(g.Clone, "rpc", return_value=rights()):
            site = self.setup_site()
            site.data[g.MOVE][0]["bed_to"] = -1
            with self.assertRaisesRegex(ValueError, "invalid_transfer"):
                g.evaluate(site, g.ROLE, roster=False)
            site = self.setup_site()
            site.data[g.STAY] = [r for r in site.data[g.STAY] if r["state"] != "done"]
            result = g.evaluate(site, g.ROLE, roster=False)
            self.assertFalse(result["api_pages_transfers_and_beds_match_sql"])
            self.assertFalse(result["actual_admission_window_and_complete_counts"])
            site = self.setup_site()
            site.connection.execute(
                "UPDATE gnuhealth_inpatient_registration SET discharge_date='2020-04-03'"
            )
            with self.assertRaisesRegex(ValueError, "restored_input_mismatch"):
                g.evaluate(site, g.ROLE, roster=True)

    def test_scope_and_read_only_permissions(self):
        self.assertEqual(set(g.CensusSite.role_logins), {g.ROLE})
        for perm in ("write", "delete", "create", "read"):
            info = rights()
            info[g.MOVE][perm] = int(perm != "read")
            self.assertEqual(g.access_problem(info), g.MOVE + "_" + perm)
        site = self.setup_site()
        with (
            patch.object(g.Clone, "rpc", return_value={}),
            self.assertRaisesRegex(ValueError, "unexpected_effective_rights"),
        ):
            g.evaluate(site, g.ROLE, roster=True)
        self.assertEqual(site.stage, "census_effective_rights_" + g.STAY + "_missing")
        self.assertEqual(g.access_problem([]), "invalid_response")
        self.assertFalse(site.calls)
        with self.assertRaises(ValueError):
            g.fixture(7)
        with self.assertRaises(ValueError):
            g.literal("not an input'")
        with self.assertRaises(ValueError):
            g.page(site, "front", g.STAY, [], [])
