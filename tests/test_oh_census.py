"""Local tests for OpenHospital's limited ward representation and strict rubric."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from pilot import api_oh_census as c


def wire(row):
    s, p, w, t, d, a = row
    return {
        "id": int(s),
        "patient": {"code": int(p)},
        "ward": {"code": w},
        "admitted": a,
        "admDate": t.replace(" ", "T"),
        "disDate": d,
    }


class LocalCensus(unittest.TestCase):
    def setUp(self):
        self.rows = c.state(True)
        self.reader = c.Reader(Path("."), Path("."))
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE oh_patient(PAT_ID TEXT PRIMARY KEY, PAT_ACTIVE INTEGER DEFAULT 1);
        CREATE TABLE oh_ward(WRD_ID_A TEXT PRIMARY KEY, WRD_ACTIVE INTEGER DEFAULT 1);
        CREATE TABLE oh_admission(ADM_ID TEXT PRIMARY KEY,ADM_PAT_ID TEXT,ADM_WRD_ID_A TEXT,
          ADM_DATE_ADM TEXT, ADM_DATE_DIS TEXT,ADM_IN INTEGER,ADM_ACTIVE INTEGER DEFAULT 1,ADM_DELETED TEXT DEFAULT 'N');
        """)
        db.executemany(
            "INSERT INTO oh_patient(PAT_ID) VALUES (?)",
            [(v,) for v in {row[1] for row in self.rows}],
        )
        db.executemany("INSERT INTO oh_ward(WRD_ID_A) VALUES (?)", [(c.A,), (c.B,)])
        db.executemany(
            "INSERT INTO oh_admission(ADM_ID,ADM_PAT_ID,ADM_WRD_ID_A,ADM_DATE_ADM,ADM_DATE_DIS,ADM_IN) VALUES (?,?,?,?,?,?)",
            self.rows,
        )
        self.reader.observe = lambda query: [
            tuple("NULL" if v is None else str(v) for v in r) for r in db.execute(query)
        ]
        self.db = db

    def test_synthetic_patients_have_all_primitive_fields(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("""CREATE TABLE oh_patient(
            PAT_ID INTEGER PRIMARY KEY, PAT_FNAME TEXT, PAT_SNAME TEXT, PAT_NAME TEXT,
            PAT_SEX TEXT, PAT_CITY TEXT, PAT_AGE INTEGER,
            PAT_MOTH CHAR(1), PAT_FATH CHAR(1), PAT_ESTA CHAR(1), PAT_PTOGE CHAR(1)
        )""")
        db.execute("INSERT INTO oh_patient(PAT_ID) VALUES (3)")
        self.reader._sql = db.execute
        self.reader.observe = lambda q: [[str(x) for x in r] for r in db.execute(q)]
        self.reader.seed_patients()
        # The observer only checks the new charts. Existing rows stay unchanged.
        flags = db.execute(
            "SELECT PAT_MOTH,PAT_FATH,PAT_ESTA,PAT_PTOGE FROM oh_patient ORDER BY PAT_ID"
        ).fetchall()
        self.assertEqual(flags, [(None,) * 4] + [("N",) * 4] * 9)
        for field in c.PATIENT_FLAGS:
            db.execute("DELETE FROM oh_patient WHERE PAT_ID != 3")
            db.execute(f"""CREATE TRIGGER nullable AFTER INSERT ON oh_patient
                           BEGIN UPDATE oh_patient SET {field}=NULL WHERE PAT_ID=NEW.PAT_ID; END""")
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                self.reader.seed_patients()
            db.execute("DROP TRIGGER nullable")

    def test_diagnostic_is_bounded_to_this_get(self):
        with tempfile.TemporaryDirectory() as path:
            self.reader.session = Path(path)
            log = self.reader.session / "api.log"
            log.write_bytes(b"stale: cannot set char field")
            self.reader.origin = "http://127.0.0.1"
            self.reader.token = "private"
            self.reader.client = Mock()
            for body, expected in (
                (b"PRIVATE TEST VALUE", "unclassified"),
                (b"DateTimeParseException SECRET", "date_binding"),
                (
                    b"PropertyAccessException Null value was assigned to a property SECRET",
                    "primitive_null",
                ),
            ):
                self.reader.client.open.side_effect = HTTPError(
                    "local", 500, "private", {}, io.BytesIO(body)
                )
                with self.assertRaises(HTTPError):
                    self.reader.http("/admissions?paged=false")
                self.assertEqual(self.reader.read_error, expected)
            self.assertEqual(self.reader.client.open.call_count, 3)

    def test_real_oracle_queries_and_full_controls(self):
        self.assertEqual(self.reader.ledger(), self.rows)
        for task in c.RULES:
            truth = self.reader.oracle(task)
            rows = c.select([c.project(wire(row)) for row in self.rows[::-1]], task)
            self.assertEqual(rows, truth)
            checks = c.evaluate(task, rows, truth, self.rows)
            self.assertTrue(all(checks.values()), checks)
            self.assertEqual(sum(k.endswith("_rejected") for k in checks), 8)
            self.assertFalse(
                c.evaluate(task, rows[1:], truth, self.rows)["target_full_credit"]
            )
        roster = self.reader.oracle(c.CENSUS)
        self.assertEqual({x[0] for x in roster}, {"82001", "82005", "82009"})
        group = c.admission_answer(c.DEMO, self.reader.oracle(c.ADMISSIONS))
        self.assertEqual(group["total"], 5)
        self.assertEqual(group["by_ward"], {c.A: 3, c.B: 2})

    def test_reassigned_cohort_never_claims_admission_ward(self):
        self.db.execute(
            "UPDATE oh_admission SET ADM_WRD_ID_A=? WHERE ADM_ID='82004'", (c.B,)
        )
        truth = self.reader.oracle(c.ADMISSIONS)
        ledger = self.reader.ledger()
        checks = c.evaluate(c.ADMISSIONS, c.select(ledger, c.ADMISSIONS), truth, ledger)
        self.assertTrue(checks["target_full_credit"])
        self.assertFalse(checks["unchanged_admission_wards_verified"])
        self.assertNotEqual(ledger, c.state(True))

    def test_native_time_and_state(self):
        self.assertEqual(c.native_time([2026, 11, 12, 8, 0]), c.CLOCK)
        for bad in ([2026, 11, 12, 8, 0, 0, 1], "2026-11-12T08:00:00Z", "2026-11-12"):
            with self.assertRaises(RuntimeError):
                c.native_time(bad)
        for wrong in (
            {"id": True},
            {"admitted": 0},
            {"admitted": True},
            {"disDate": c.CLOCK},
        ):
            with self.assertRaises(RuntimeError):
                c.project({**wire(self.rows[0]), **wrong})

    def test_only_api_can_supply_the_answers(self):
        def listing(path):
            if path.startswith("/admissions?"):
                return {"data": list(map(wire, self.rows))}
            return [wire(r) for r in self.rows if path == "/admissions/patient/" + r[1]]

        self.reader.observe = lambda _: self.fail("read() cannot access the observer")
        self.reader.http = listing
        self.assertEqual(self.reader.read(), self.rows)
        for missing in ("/admissions/patient/81004", "/admissions/patient/81009"):
            self.reader.http = lambda p, m=missing: [] if p == m else listing(p)
            with self.assertRaises(RuntimeError):
                self.reader.read()

    def test_grants_do_not_allow_business_writes(self):
        base = "GRANT USAGE ON *.* TO 'bench_api'@'localhost'\n"
        valid = base + "".join(
            f"GRANT {k} ON {v} TO 'bench_api'@'localhost'\n" for k, v in c.GRANTS
        )
        self.reader.observe = lambda _: [["admissions.read"]]
        self.reader._sql = lambda *_a, **_kw: valid.encode()
        self.reader.verify_grants()
        for additional in [
            "GRANT UPDATE ON oh.oh_admission TO user",
            "GRANT USAGE ON *.* TO user WITH GRANT OPTION",
        ]:
            self.reader._sql = lambda *_a, b=additional, **_kw: (valid + b).encode()
            with self.assertRaises(RuntimeError):
                self.reader.verify_grants()

    def test_failure_redacts_contents_and_creates_no_receipt(self):
        with (
            tempfile.TemporaryDirectory() as path,
            patch.object(
                c.Reader, "audit", side_effect=RuntimeError("PRIVATE TEST VALUE")
            ),
            patch.object(c.Reader, "close") as close,
            contextlib.redirect_stdout(io.StringIO()) as captured,
        ):
            with self.assertRaisesRegex(RuntimeError, "site verification stopped"):
                c.run(Path("."), Path(path), lambda **kw: None)
            close.assert_called_once()
            self.assertNotIn("PRIVATE TEST VALUE", captured.getvalue())
            self.assertFalse(list(Path(path).iterdir()))
            self.assertEqual(
                json.loads(captured.getvalue().splitlines()[-1].split(" ", 1)[1])[
                    "stage"
                ],
                "init",
            )
