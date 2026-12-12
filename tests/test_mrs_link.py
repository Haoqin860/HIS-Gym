"""Independent local fixtures for the OpenMRS visit reader, grader and receipt gates."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pilot import api_mrs_link as bank
from pilot import mrs_link_worker as w
from pilot.opd_review import handoff, link_tests


def receipt():
    return dict.fromkeys(
        (
            "native_database_restored",
            "database_identity_verified",
            "native_login",
            "business_link",
            "reset",
            "files_reset",
            "services_closed",
        ),
        True,
    ) | {
        "tables": 401,
        "status": "PASS",
        "baseline_sha256": "0" * 64,
        "trials": [
            {
                "checks": dict.fromkeys(bank.CHECKS, True),
                "read_only_role_verified": True,
                "native_actor_verified": True,
                "direct_grants": list(w.PRIVILEGES),
                "protected_tables": 396,
                "changed_technical_tables": ["user_property"],
            }
        ],
    }


class VisitLinks(unittest.TestCase):
    def test_schema_and_identity_perturbations(self):
        data = w.fixture(bank.SITES[0])
        other = w.fixture(bank.SITES[1])
        self.assertFalse(set(data["visits"]) & set(other["visits"]))
        self.assertEqual(
            len({bank.canonical(w.fixture(k)) for k in bank.PINS["sites"]}), 12
        )
        with self.assertRaises(ValueError):
            w.fixture("H30-OZONE-P07")
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.executescript("""
        CREATE TABLE visit(patient_id INTEGER,visit_type_id INTEGER,location_id INTEGER,date_started TEXT,
            uuid TEXT,voided INTEGER);
        CREATE TABLE patient(patient_id INTEGER, voided INTEGER);
        CREATE TABLE person(person_id INTEGER,uuid TEXT,voided INTEGER);
        CREATE TABLE person_name(person_id INTEGER,given_name TEXT,family_name TEXT,voided INTEGER,preferred INTEGER);
        CREATE TABLE patient_identifier(patient_id INTEGER,identifier TEXT,voided INTEGER,preferred INTEGER);
        """)
        for n in range(2):
            conn.execute("INSERT INTO patient VALUES (?,0)", (n,))
            conn.execute("INSERT INTO person VALUES (?,?,0)", (n, data["patients"][n]))
            conn.execute("INSERT INTO person_name VALUES (?,'A','B',0,1)", (n,))
            conn.execute(
                "INSERT INTO patient_identifier VALUES (?,?,0,1)",
                (n, data["charts"][n]),
            )
        for n, visit in enumerate(data["visits"]):
            conn.execute(
                "INSERT INTO visit VALUES (?,1,2,?,?,0)",
                (int(n == 1), "09:30" if n == 2 else "07:30", visit),
            )

        def query(sql):
            return "\n".join("\t".join(map(str, r)) for r in conn.execute(sql))

        target, twin, later = w.oracle(query, data)
        self.assertEqual(
            target, handoff(data["visits"][0], data["patients"][0], data["charts"][0])
        )
        tests = link_tests(target, target, twin, later)
        self.assertTrue(all(tests.values()))
        self.assertEqual(sum(k.endswith("_rejected") for k in tests), 9)
        for change in (
            "UPDATE visit SET patient_id=0",
            "UPDATE patient SET voided=1",
            "UPDATE person_name SET given_name='Q' WHERE person_id=0",
            "UPDATE visit SET date_started='07:30'",
            "INSERT INTO patient_identifier SELECT * FROM patient_identifier",
        ):
            conn.execute("SAVEPOINT mutate")
            conn.execute(change)
            with self.assertRaises(ValueError):
                w.oracle(query, data)
            conn.execute("ROLLBACK TO mutate")
            conn.execute("RELEASE mutate")

    @patch.object(w, "mark")
    def test_api_requires_unique_live_identifier(self, _mark):
        item = w.fixture(bank.SITES[0])
        v, p, code = [item[k][0] for k in ("visits", "patients", "charts")]
        good = {"identifier": code, "preferred": True, "voided": False}
        records = {
            "visit/" + v: {"uuid": v, "voided": False, "patient": {"uuid": p}},
            "patient/" + p: {
                "uuid": p,
                "voided": False,
                "identifiers": [good, dict(good, voided=True)],
            },
        }
        calls = []

        def get(path, view):
            calls.append(path)
            return records[path]

        self.assertEqual(w.native(get, v), handoff(v, p, code))
        self.assertEqual(calls, ["visit/" + v, "patient/" + p])
        for values in (
            [good, good],
            [dict(good, preferred=False)],
            [dict(good, voided=True)],
            [],
        ):
            records["patient/" + p]["identifiers"] = values
            with self.assertRaises(ValueError):
                w.native(get, v)
        records["visit/" + v]["voided"] = True
        with self.assertRaises(ValueError):
            w.native(get, v)

    def test_state_and_receipt_gates(self):
        state = dict.fromkeys(w.EXPECTED, "1") | {"user_session": "1"}
        self.assertEqual(
            w.protected(state, dict(state, user_session="2")),
            (len(w.EXPECTED), ["user_session"]),
        )
        for changed in (
            dict(state, patient="2"),
            dict(state, user_role="3"),
            dict(state, extra="4"),
        ):
            with self.assertRaises(ValueError):
                w.protected(state, changed)
        self.assertTrue(bank.validate(receipt())["native_actor_verified"])
        for edit in (
            lambda r: r.update(reset=1),
            lambda r: r.update(files_reset=False),
            lambda r: r.update(services_closed=False),
            lambda r: r.update(database_identity_verified=False),
            lambda r: r["trials"][0].update(native_actor_verified=1),
            lambda r: r["trials"][0]["checks"].update(wrong_master_rejected=False),
            lambda r: r["trials"][0]["checks"].pop("all_three_chains_match_sql"),
            lambda r: r["trials"][0].update(changed_technical_tables=["patient"]),
            lambda r: r["trials"][0]["direct_grants"].append("Edit Visits"),
            lambda r: r["trials"][0].update(protected_tables=10),
        ):
            r = receipt()
            edit(r)
            with self.assertRaises(ValueError):
                bank.validate(r)

    def test_partial_batch_does_not_credit_other_product(self):
        signals = []
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(
                bank, "one_site", side_effect=[RuntimeError(), {"site": bank.SITES[1]}]
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(
                bank.run(None, Path(folder), lambda **k: signals.append(k)), 1
            )
            result = json.loads((Path(folder) / "summary.json").read_bytes())
            self.assertEqual(result["failed_sites"], [bank.SITES[0]])
            self.assertEqual(result["api_passed"], 1)
            self.assertFalse(result["all_clean"])
            self.assertEqual(signals[-1]["m"]["site_errors"], 1)
