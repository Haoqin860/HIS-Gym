"""Cold database and REST are simulated. Test SQL and API independence locally."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from pilot import api_oh_opd as m
from pilot.opd_review import handoff, report, score_link, score_report


class CheckOpd(unittest.TestCase):
    def reader(self, site):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
          CREATE TABLE oh_patient(PAT_ID INTEGER PRIMARY KEY, PAT_FNAME TEXT, PAT_SNAME TEXT, PAT_NAME TEXT,
            PAT_SEX TEXT,PAT_CITY TEXT,PAT_AGE INTEGER,PAT_MOTH TEXT,PAT_FATH TEXT,PAT_ESTA TEXT,
            PAT_PTOGE TEXT,PAT_ACTIVE INTEGER,PAT_DELETED TEXT);
          CREATE TABLE oh_ward(WRD_ID_A TEXT PRIMARY KEY, WRD_NAME TEXT, WRD_NBEDS INTEGER,
            WRD_NQUA_NURS INTEGER, WRD_NDOC INTEGER, WRD_IS_OPD INTEGER, WRD_IS_PHARMACY INTEGER,
            WRD_ACTIVE INTEGER DEFAULT 1);
          CREATE TABLE oh_user(US_ID_A TEXT,US_UG_ID_A TEXT,US_PASSWD TEXT,US_DESC TEXT,US_ACTIVE INTEGER);
          CREATE TABLE oh_opd(OPD_ID INTEGER PRIMARY KEY, OPD_WRD_ID_A TEXT,OPD_DATE TEXT,OPD_PROG_YEAR INTEGER,
            OPD_SEX TEXT,OPD_AGE INTEGER,OPD_NOTE TEXT,OPD_PAT_ID INTEGER,OPD_USR_ID_A TEXT,OPD_ACTIVE INTEGER,
            OPD_CREATED_DATE TEXT);
        """)
        reader = m.Reader(Path("."), Path("."), site)
        reader._sql = db.execute
        reader.observe = lambda q: [[str(x) for x in row] for row in db.execute(q)]
        reader.restore = Mock()
        reader.provision = Mock()
        reader.launch = Mock()
        reader.statistics_login = lambda: reader.use(m.VOLUME)
        reader.verify_grants = Mock()
        reader.fields = {"oh_session_audit": ["SEA_US_ID_A"]}
        empty = {**{str(i): [] for i in range(63)}, "oh_session_audit": []}
        suffix = site[-3:].lower()
        login = [(("lk_" + suffix).encode().hex().upper(),)]
        staff = {**empty, "oh_session_audit": login}
        stats = {
            **empty,
            "oh_session_audit": login + [(("st_" + suffix).encode().hex().upper(),)],
        }
        reader._snapshot = Mock(side_effect=[empty, staff, staff, stats, stats])
        self.visits = [
            {
                "code": int(v),
                "patientCode": int(p),
                "date": t.replace(" ", "T"),
                "ward": {"code": w},
                "patientName": reader.charts[p],
            }
            for v, p, w, t in reader.visits
        ]
        self.calls = []

        def get(path):
            self.assertTrue(reader.business_path(path))
            self.calls.append((reader.task, path))
            if path == m.WINDOW:
                return {"data": self.visits[::-1]}
            self.assertEqual(reader.task, m.LINK)
            key = path.split("/")[-1]
            return {"code": int(key), "name": reader.charts[key]}

        reader.http = get
        return reader

    def test_six_copies_sql_and_roles(self):
        self.assertEqual(len(set(map(m.setup_digest, m.SITES))), 6)
        self.assertEqual(
            {report(m.START, m.END, m.cohort(s)[0])["total"] for s in m.SITES},
            set(range(5, 11)),
        )
        with patch.object(m.oh, "bcrypt_password", return_value="test"):
            for site in m.SITES:
                reader = self.reader(site)
                records = reader.audit()
                self.assertEqual(
                    [r["status"] for r in records], ["api_pass", "api_pass"]
                )
                self.assertEqual(
                    [
                        sum(k.endswith("_rejected") for k in r["checks"])
                        for r in records
                    ],
                    [9, 11],
                )
                self.assertEqual([k for k, _ in self.calls], [m.LINK] * 3 + [m.VOLUME])
                self.assertEqual(reader.permissions, ("opds.read",))
                self.assertFalse(reader.business_path(self.calls[1][1]))
                self.assertFalse(reader.business_path("/users"))
                self.assertEqual(reader.aggregate()["total"], len(reader.charts) + 1)
                self.assertEqual(reader.verify_grants.call_count, 2)

    def test_scores(self):
        a = handoff("v", "p", "p")
        self.assertEqual(score_link(a, a), 100)
        self.assertEqual(score_link(dict(a, visit="a"), a), 0)
        self.assertEqual(score_link(dict(a, master="twin"), a), 45)
        self.assertEqual(score_link(dict(a, relation="rebind"), a), 0)
        self.assertEqual(score_link(dict(a, phone="private"), a), 0)
        full = report(m.START, m.END, m.cohort(m.SITES[2])[0])
        self.assertEqual(score_report(full, full), 100)
        self.assertEqual(score_report(dict(full, total=5.0), full), 55)
        self.assertEqual(score_report(dict(full, total=True), full), 55)
        self.assertEqual(score_report(dict(full, total=4), full), 55)
        self.assertEqual(score_report(dict(full, start=m.END), full), 80)
        self.assertEqual(
            score_report(dict(full, departments=full["departments"] * 2), full), 45
        )
        self.assertEqual(
            score_report(dict(full, departments=[{"code": "a", "count": True}]), full),
            0,
        )

    def test_reader_cannot_substitute_same_name_or_count(self):
        with patch.object(m.oh, "bcrypt_password", return_value="test"):
            reader = self.reader(m.SITES[1])
            # Same department, time and name. Both submissions still must reconcile to SQL.
            first, second = self.visits[1:3]
            first["patientCode"], second["patientCode"] = (
                second["patientCode"],
                first["patientCode"],
            )
            records = reader.audit()
            self.assertEqual(
                [r["status"] for r in records], ["api_mismatch", "api_mismatch"]
            )
            self.assertFalse(records[0]["checks"]["target_full_credit"])
            self.assertFalse(records[1]["checks"]["all_visits_match_sql"])

    def test_incomplete_history_and_unsafe_state(self):
        with patch.object(m.oh, "bcrypt_password", return_value="test"):
            reader = self.reader(m.SITES[2])
            self.visits.pop()
            with self.assertRaises(RuntimeError):
                reader.audit()
            reader = self.reader(m.SITES[3])
            baseline, login = reader._snapshot(), reader._snapshot()
            reader._snapshot.side_effect = [baseline, login, {**login, "0": ["change"]}]
            with self.assertRaises(RuntimeError):
                reader.audit()
            reader = self.reader(m.SITES[4])
            reader.seed()
            reader._sql("UPDATE oh_opd SET OPD_ACTIVE=0 WHERE OPD_PROG_YEAR=3")
            with self.assertRaises(RuntimeError):
                reader.ledger()

    def test_session_changes_belong_to_one_login(self):
        empty = {**{str(i): [] for i in range(63)}, "oh_session_audit": [("old",)]}
        for wrong in (
            [],
            [("old",)],
            [("old",), ("00",)],
            [("other",), ("41",)],
            [("old",), ("41",), ("41",)],
        ):
            with self.assertRaises(RuntimeError):
                m.intact(empty, {**empty, "oh_session_audit": wrong}, "A", 0)

    def test_event_stream_and_seals(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(m.oh, "bcrypt_password", return_value="test"),
        ):
            readers = [self.reader(s) for s in m.SITES]
            reports = []
            for site in m.SITES:
                reader = self.reader(site)
                reports.append(reader.audit())
            for r, records in zip(readers, reports, strict=True):
                r.audit = Mock(return_value=records)
                r.close = Mock()
            with (
                patch.object(m, "Reader", side_effect=readers),
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                tracker = Mock()
                self.assertEqual(m.run(Path(d), Path(d), tracker), 0)
            summary = json.loads((Path(d) / "summary.json").read_bytes())
            self.assertEqual(summary["per_task"], {m.LINK: 6, m.VOLUME: 6})
            self.assertEqual(summary["api_passed"], 12)
            self.assertEqual(len(list(Path(d).rglob("summary.json"))), 7)
            self.assertEqual(out.getvalue().count("API_AUDIT "), 12)
            for r in readers:
                r.close.assert_called_once()
                for name in r.charts.values():
                    self.assertNotIn(name, out.getvalue())
            self.assertEqual(tracker.call_args.kwargs["m"]["all_six"], 2)

    def test_failure_closes_and_redacts(self):
        with tempfile.TemporaryDirectory() as d, patch.object(m, "Reader") as cls:
            x = cls.return_value
            x.stage = "test"
            x.read_error = "unclassified"
            x.audit.side_effect = HTTPError("secret", 500, "hidden", None, None)
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(RuntimeError):
                m.one_site(Path(d), Path(d), m.SITES[0])
            x.close.assert_called_once()
            msg = json.loads(out.getvalue().split(" ", 1)[1])
            self.assertEqual(msg["http_status"], 500)
            self.assertNotIn("secret", out.getvalue())
            self.assertNotIn("hidden", out.getvalue())
            self.assertFalse(list(Path(d).iterdir()))
