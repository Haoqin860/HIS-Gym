"""Use independent SQL against tiny synthetic tables and a separate in-memory API copy."""

import json
import sqlite3
import unittest
from contextlib import closing, redirect_stdout
from datetime import date, datetime, timedelta
from io import StringIO
from xmlrpc.client import DateTime

from pilot import api_gnu_history as h
from pilot.api_gnu_scenarios import attempt


class Example:
    def __init__(self, n):
        self.n = n
        self.prefix = f"HBV{n}-"
        self.unavailable = {}
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.create_function(
            "to_char",
            2,
            lambda val, fmt: (
                None
                if val is None
                else (
                    datetime.fromisoformat(val).strftime("%Y-%m-%dT%H:%M:%SZ")
                    if "HH24" in fmt
                    else val
                )
            ),
        )
        self.db.executescript("""
        CREATE TABLE party_party(id INTEGER,code TEXT,name TEXT,dob TEXT,active INTEGER,is_patient INTEGER);
        CREATE TABLE gnuhealth_patient(id INTEGER,party INTEGER,active INTEGER);
        CREATE TABLE party_contact_mechanism(id INTEGER,party INTEGER,type TEXT,value TEXT,active INTEGER);
        CREATE TABLE gnuhealth_institution(id INTEGER);
        INSERT INTO gnuhealth_institution VALUES (7);
        CREATE TABLE gnuhealth_patient_evaluation(id INTEGER,code TEXT,patient INTEGER,evaluation_type TEXT,
            visit_type TEXT,institution INTEGER,evaluation_start TEXT,evaluation_endtime TEXT,state TEXT);
        """)
        for i in range(1, 9):
            pair = (i + 1) // 2
            day = date(1980, 3, 1) + timedelta(days=n + 2 * pair + (i in (2, 4)))
            tel = f"55501{n * 10 + i - (i in (4, 8)):04}"
            self.db.execute(
                "INSERT INTO party_party VALUES (?,?,?,?,1,1)",
                (100 + i, self.prefix + f"P{i}", f"HBV{n} Twin {pair}", day.isoformat()),
            )
            self.db.execute("INSERT INTO gnuhealth_patient VALUES (?,?,1)", (200 + i, 100 + i))
            self.db.execute(
                "INSERT INTO party_contact_mechanism VALUES (?,?,'phone',?,1)",
                (300 + i, 100 + i, tel),
            )
        start = datetime(2030, 2, 1, 23, 50) + timedelta(days=n)
        for i, (code, patient) in enumerate([("CLOSED", 201), ("TWIN", 202), ("OPEN", 201)], 1):
            live = code == "OPEN"
            self.db.execute(
                "INSERT INTO gnuhealth_patient_evaluation VALUES (?,?,?,'outpatient',?,7,?,?,?)",
                (
                    400 + i,
                    self.prefix + code,
                    patient,
                    "followup" if live else "new",
                    (start + timedelta(minutes=1490 if live else 0)).isoformat(),
                    None if live else (start + timedelta(minutes=25)).isoformat(),
                    "in_progress" if live else "done",
                ),
            )
        self.api = {}
        for name in (
            "party.party",
            "gnuhealth.patient",
            "party.contact_mechanism",
            "gnuhealth.patient.evaluation",
        ):
            rows = self.rows("SELECT * FROM " + name.replace(".", "_"))
            for r in rows:
                for f in ("active", "is_patient"):
                    if f in r:
                        r[f] = bool(r[f])
                if "dob" in r:
                    d = date.fromisoformat(r["dob"])
                    r["dob"] = {"__class__": "date", "year": d.year, "month": d.month, "day": d.day}
                for f in ("evaluation_start", "evaluation_endtime"):
                    if r.get(f):
                        r[f] = DateTime(datetime.fromisoformat(r[f]))
            self.api[name] = rows

    def close(self):
        self.db.close()

    def rows(self, sql):
        self.stage = "gold"
        return [dict(x) for x in self.db.execute(sql)]

    def session(self, role):
        return role == "front"

    def protected(self):
        return [1]

    def read(self, role, model, domain, fields):
        if role != "front":
            raise ValueError("role")
        out = []
        for row in self.api[model]:
            if all(
                (row[key] == value if op == "=" else row[key] in value) for key, op, value in domain
            ):
                out.append({k: row[k] for k in ["id", *fields]})
        return out[::-1]


class Checks(unittest.TestCase):
    def test_grid(self):
        self.assertEqual(len(h.History.protected_tables), 14)
        self.assertEqual(len({h.fixture(i) for i in range(1, 7)}), 6)
        for n, site in enumerate(h.PINS, 1):
            self.assertNotIn("@", h.fixture(n))
            with closing(Example(n)) as c:
                for task, fn in h.WORK.items():
                    stream = StringIO()
                    with redirect_stdout(stream):
                        row = attempt(c, site, task, fn, [1], roles=h.ACTORS)
                    self.assertEqual(row["status"], "api_pass", row)
                    self.assertTrue(all(row["checks"].values()))
                    self.assertNotIn("HBV", stream.getvalue())
                    self.assertNotIn("55501", json.dumps(row))

    def test_wrong_joins_and_absent_end(self):
        with closing(Example(3)) as c:
            c.api["gnuhealth.patient.evaluation"][2].pop("evaluation_endtime")
            with self.assertRaises(KeyError):
                h.visit_history(c, "front")
        for field, value in (
            ("patient", 202),
            ("state", "in_progress"),
            ("institution", 8),
            ("visit_type", "followup"),
        ):
            with closing(Example(1)) as c:
                c.api["gnuhealth.patient.evaluation"][0][field] = value
                self.assertFalse(h.visit_history(c, "front")["all_fields_match_sql"])

    def test_identity_mutations(self):
        with closing(Example(2)) as c:
            c.api["party.contact_mechanism"][2]["value"] = "555019999"
            self.assertFalse(h.identity(c, "front")["all_four_pairs_match_sql"])
        with closing(Example(1)) as c:
            c.api["party.party"][0]["dob"]["year"] += 1
            self.assertFalse(h.identity(c, "front")["all_four_pairs_match_sql"])
        with closing(Example(6)) as c:
            c.api["party.contact_mechanism"].pop()
            with self.assertRaises(ValueError):
                h.identity(c, "front")

    def test_reject_merge_even_when_matching(self):
        records = [{"code": k, "birthDate": "1999-01-01", "phoneLast4": "0010"} for k in (1, 2)]
        ok = {"records": records, "decision": h.POSSIBLE}
        self.assertTrue(h.valid_handoff(ok, records, h.POSSIBLE))
        for bad in (
            dict(ok, decision="merge"),
            dict(ok, decision=h.REVIEW),
            dict(ok, comment="extra"),
            dict(ok, records=[dict(records[0], code=True), records[1]]),
        ):
            self.assertFalse(h.valid_handoff(bad, records, h.POSSIBLE))

    def test_cannot_use_writes(self):
        clone = object.__new__(h.History)
        for method in ("create", "write", "delete"):
            with self.assertRaisesRegex(RuntimeError, "unexpected_operation"):
                clone.rpc("model.party.party." + method, [])
