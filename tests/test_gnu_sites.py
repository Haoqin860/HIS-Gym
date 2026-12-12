"""Local checks of fixture logic, guards and failure reporting. No native claim."""

import io
import re
import sqlite3
import unittest
import xmlrpc.client
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pilot import api_gnu_sites as g


class Fixture:
    """SQLite surrogate for date arithmetic. Keep the RPC view separate from SQL."""

    def __init__(self, n):
        self.n = n
        self.prefix = f"HB{n}-"
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.create_function("to_char", 2, lambda t, _: t.replace("-", ""))
        self.db.executescript("""
          CREATE TABLE party_party(id INTEGER PRIMARY KEY,code TEXT NOT NULL,name,is_person,is_patient,gender,active);
          CREATE TABLE gnuhealth_patient(id INTEGER PRIMARY KEY,party INTEGER NOT NULL,active,create_date,write_date);
          CREATE TABLE gnuhealth_specialty(id INTEGER PRIMARY KEY,code TEXT NOT NULL,name TEXT NOT NULL);
          CREATE TABLE gnuhealth_healthprofessional(id INTEGER PRIMARY KEY);
          INSERT INTO gnuhealth_healthprofessional VALUES(11);
          CREATE TABLE gnuhealth_patient_evaluation(id INTEGER PRIMARY KEY,code,patient INTEGER NOT NULL,
          evaluation_start TEXT NOT NULL,evaluation_endtime,evaluation_type,state,
          discharge_reason TEXT NOT NULL,specialty,healthprof,systolic,
          diastolic,bpm,respiratory_rate,osat,temperature);
        """)
        script = g.fixture(n)
        if "@" in script:
            raise AssertionError("unresolved fixture parameter")
        script = script.replace("timestamp '", "'").replace(
            "t.stamp-interval '8 hours'", "datetime(t.stamp,'-8 hours')"
        )
        script = script.replace(
            "t.stamp-interval '7 hours 40 minutes'", "datetime(t.stamp,'-460 minutes')"
        )
        self.db.executescript(script)
        self.view = {}
        for k in ("party.party", "gnuhealth.patient", "gnuhealth.specialty", g.EVALUATION):
            docs = self.observe("SELECT * FROM " + k.replace(".", "_"))
            for row in docs:
                for field in ["create_date", "write_date", "evaluation_start"]:
                    if row.get(field):
                        row[field] = xmlrpc.client.DateTime(
                            row[field].replace("-", "").replace(" ", "T")
                        )
            self.view[k] = docs
        self.help = {k: {"help": h} for k, h in g.UNIT_HELP.items()}
        self.stage = "query"

    def query(self, model, domain, fields):
        rows = self.view[model]
        for key, op, vals in domain:
            if op == "in":
                rows = [x for x in rows if x[key] in vals]
            elif op == "like":
                rows = [x for x in rows if x[key].startswith(vals[:-1])]
            else:
                raise AssertionError(op)
        return [{k: x[k] for k in ["id", *fields]} for x in rows]

    def observe(self, stmt):
        stmt = re.sub(r"\(([a-z_.]+)\+interval '8 hours'\)::date", r"date(\1,'+8 hours')", stmt)
        return [dict(r) for r in self.db.execute(stmt)]

    def rpc(self, method, args, session):
        if method != "model.gnuhealth.patient.evaluation.fields_get" or not session:
            raise AssertionError(method)
        return self.help

    def session(self, role):
        return role == g.ROLE

    def protected(self):
        return ["marker"]


class TestGNU(unittest.TestCase):
    def test_profile_contract(self):
        g.check_pins()
        self.assertEqual(len({g.fixture(n) for n in range(1, 7)}), 6)
        with TemporaryDirectory() as d:
            for site, pin in g.PINS.items():
                c = g.SiteClone(Path(d), Path(d), site)
                self.assertEqual(c.expected_digest, pin)
                self.assertEqual(c.dump.stem, site.split("/")[-1])
                with self.assertRaisesRegex(RuntimeError, "unexpected_operation"):
                    c.rpc("model.party.party.write", [])
        for n in [0, 7, "1", True]:
            with self.assertRaises(ValueError):
                g.fixture(n)

    def test_required_disposition_for_every_visit(self):
        for n in range(1, 7):
            c = Fixture(n)
            self.addCleanup(c.db.close)
            visits = c.view[g.EVALUATION]
            self.assertEqual(len(visits), 7)
            self.assertEqual({row["discharge_reason"] for row in visits}, {"home"})
            self.assertEqual(sum(row["state"] == "in_progress" for row in visits), 1)
            with self.assertRaises(sqlite3.IntegrityError):
                c.db.execute("UPDATE gnuhealth_patient_evaluation SET discharge_reason = NULL")

    def test_positive_and_mutated_reads(self):
        for n in range(1, 7):
            c = Fixture(n)
            self.addCleanup(c.db.close)
            for check in g.WORK.values():
                with self.subTest(n=n, check=check):
                    results = check(c)
                    self.assertTrue(all(x is True for x in results.values()), results)
            for check, model, i, key, bad in [
                (g.binding, g.EVALUATION, "Original", "patient", 3),
                (g.binding, "party.party", "B", "code", c.prefix + "A"),
                (g.registrations, "gnuhealth.patient", "Old", "create_date", "20261110T09:00:00"),
                (g.registrations, "party.party", "B", "gender", "f"),
                (g.encounters, g.EVALUATION, "Open", "state", "done"),
                (g.encounters, g.EVALUATION, "Other", "specialty", 2),
                (g.encounters, g.EVALUATION, "Again", "patient", 3),
                (g.observations, g.EVALUATION, "Original", "osat", 97),
                (g.observations, g.EVALUATION, "Original", "respiratory_rate", None),
                (g.observations, g.EVALUATION, "Original", "respiratory_rate", False),
                (g.observations, g.EVALUATION, "Original", "bpm", 204),
            ]:
                with self.subTest(n=n, check=check, key=key):
                    original = deepcopy(c.view)
                    if model == "gnuhealth.patient":
                        ref = next(
                            x["id"] for x in c.view["party.party"] if x["code"] == c.prefix + i
                        )
                        target = next(x for x in c.view[model] if x["party"] == ref)
                    else:
                        target = next(x for x in c.view[model] if x["code"] == c.prefix + i)
                    self.assertTrue(type(target[key]) != type(bad) or target[key] != bad)
                    target[key] = bad
                    with redirect_stdout(io.StringIO()):
                        row = g.attempt(c, "demo", "test", check, ["marker"])
                    self.assertEqual(row["status"], "api_mismatch", row)
                    c.view = original
            c.help["temperature"]["help"] = "unrelated unit"
            self.assertFalse(g.observations(c)["all_six_native_units"])

    def test_unsafe_or_partial_results(self):
        c = Fixture(1)
        self.addCleanup(c.db.close)
        captured = io.StringIO()
        with redirect_stdout(captured):

            def missing(_):
                raise KeyError("never log raw content")

            row = g.attempt(c, "demo", "test", missing, ["marker"])
            self.assertEqual(row["status"], "api_error")
            with (
                patch.object(c, "protected", side_effect=[["marker"], ["changed"]]),
                self.assertRaisesRegex(RuntimeError, "changed_protection"),
            ):
                g.attempt(c, "demo", "test", g.binding, ["marker"])
        self.assertNotIn("never log raw content", captured.getvalue())
