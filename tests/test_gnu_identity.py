"""Offline consistency tests. Do not count SQLite records as native evidence."""

import json
import sqlite3
import unittest
from contextlib import closing, redirect_stdout
from datetime import date
from io import StringIO
from unittest.mock import patch

from test_gnu_history import Example

from pilot import api_gnu_identity as g
from pilot.api_gnu_scenarios import attempt


class ExamplePair:
    read = Example.read
    session = Example.session
    close = Example.close

    def __init__(self, n):
        self.n = n
        self.unavailable = {}
        self.calls = 0
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE party_party(id INTEGER PRIMARY KEY,code TEXT UNIQUE,name TEXT,
                is_patient BOOLEAN,is_person BOOLEAN,active BOOLEAN,dob TEXT,gender TEXT);
            CREATE TABLE gnuhealth_patient(id INTEGER PRIMARY KEY,party INTEGER UNIQUE,active BOOLEAN);
            CREATE TABLE party_contact_mechanism(id INTEGER PRIMARY KEY,party INTEGER,
                type TEXT,value TEXT,value_compact TEXT,active BOOLEAN,sequence INTEGER);
        """)
        self.db.executescript(g.fixture(n))
        self.db.execute("UPDATE gnuhealth_patient SET id=id+200")
        self.api = {}
        for model in ("party.party", "gnuhealth.patient", "party.contact_mechanism"):
            docs = self.rows("SELECT * FROM " + model.replace(".", "_"))
            for r in docs:
                if "dob" in r:
                    d = date.fromisoformat(r["dob"])
                    r["dob"] = {
                        "__class__": "date",
                        "year": d.year,
                        "month": d.month,
                        "day": d.day,
                    }
            self.api[model] = docs

    def rows(self, sql):
        rows = [dict(row) for row in self.db.execute(sql)]
        for r in rows:
            for k in (
                "active",
                "is_patient",
                "person_live",
                "phone_live",
                "chart_live",
            ):
                if k in r and r[k] is not None:
                    r[k] = bool(r[k])
        return rows

    def protected(self):
        self.calls += 1
        return "baseline"


class Identity(unittest.TestCase):
    def test_matching_partner_and_exact_rule(self):
        self.assertEqual(
            [g.partner(n)[-3:] for n in range(1, 7)],
            ["P01", "P05", "P06", "P02", "P04", "P03"],
        )
        self.assertEqual(len({g.fixture(n) for n in range(1, 7)}), 6)
        for n in range(1, 7):
            site = list(g.PINS)[n - 1]
            with self.subTest(site=site), closing(ExamplePair(n)) as c:
                out = StringIO()
                with redirect_stdout(out):
                    result = attempt(
                        c, site, g.TASK, g.identity, "baseline", roles={g.TASK: g.ROLE}
                    )
                self.assertEqual(result["status"], "api_pass")
                self.assertTrue(result["checks"]["equal_suffix_distinct_full_phone"])
                self.assertTrue(result["native_actor_verified"])
                self.assertEqual(len(result["checks"]), 15)
                self.assertEqual(c.calls, 4)
                self.assertTrue(all(x is True for x in result["checks"].values()))
                self.assertEqual(json.loads(out.getvalue().split(" ", 1)[1]), result)
                for cohort in g.cohorts(n):
                    for code, name, dob, phone, *_ in cohort:
                        for value in (code, name, dob, phone):
                            self.assertNotIn(value, out.getvalue())

    def test_readback_requires_full_values_actors_and_disabled_decoy(self):
        with closing(ExamplePair(1)) as c:
            with self.assertRaises(ValueError):
                g.identity(c, "doctor")
            row = next(x for x in c.api["party.contact_mechanism"] if x["active"])
            row["value"] = "9" + row["value"][1:]
            with self.assertRaisesRegex(ValueError, "disagree"):
                g.identity(c, g.ROLE)
        with closing(ExamplePair(1)) as c:
            c.db.execute("UPDATE gnuhealth_patient SET active=1 WHERE active=0")
            with self.assertRaisesRegex(ValueError, "fixture_mismatch"):
                g.identity(c, g.ROLE)
        with closing(ExamplePair(1)) as c:
            next(x for x in c.api["party.party"] if not x["active"])["active"] = True
            with self.assertRaisesRegex(ValueError, "cardinality"):
                g.identity(c, g.ROLE)
        with closing(ExamplePair(1)) as c:
            next(x for x in c.api["gnuhealth.patient"] if x["active"])["party"] = -1
            with self.assertRaisesRegex(ValueError, "cardinality"):
                g.identity(c, g.ROLE)

    def test_score_rejects_transient_and_permanent_protection_change(self):
        with (
            closing(ExamplePair(1)) as c,
            patch.object(c, "protected", side_effect=[1, 2]),
        ):
            result = g.identity(c, g.ROLE)
            self.assertFalse(result["protected_during_readback"])
            self.assertFalse(result["exact_active_pair_and_disposition"])
        with (
            closing(ExamplePair(1)) as c,
            patch.object(c, "protected", side_effect=[1, 1, 1, 2]),
            redirect_stdout(StringIO()),
            self.assertRaisesRegex(RuntimeError, "changed_protection"),
        ):
            attempt(c, "test", g.TASK, g.identity, 1, roles={g.TASK: g.ROLE})

    def test_only_reads_through_session_before_sql(self):
        with closing(ExamplePair(2)) as c:
            timeline = []
            read, rows = c.read, c.rows

            def native(role, model, domain, fields):
                timeline.append("read")
                self.assertEqual(role, "front")
                self.assertNotIn("code", fields)
                return read(role, model, domain, fields)

            def observe(sql):
                timeline.append("sql")
                self.assertTrue(sql.startswith("SELECT"))
                return rows(sql)

            c.rows, c.read = observe, native
            self.assertTrue(all(g.identity(c, g.ROLE).values()))
            self.assertEqual(timeline, ["read"] * 15 + ["sql"] * 5)
