"""The isolated G06 reader and score use only these invented records in local tests."""

import gzip
import io
import json
import sqlite3
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID

from pilot import api_mrs_vital as v
from pilot import mrs_vital_worker as w
from pilot import vital_review as r

VISIT, PID, EID, TEMP, RESP, OTHER = (str(UUID(int=i)) for i in range(1, 7))
CLOCK = v.EXAMPLE[r.CLOCK]
STAMP = CLOCK.replace(" ", "T") + ":00.000+0000"
CONCEPT = {key: code for code, (key, units) in w.CODES.items()}


def mock_records():
    visit = {
        "uuid": VISIT,
        "patient": {"uuid": PID},
        "voided": False,
        "encounters": [
            {
                "uuid": OTHER,
                "encounterDatetime": "2020-01-02T12:32:00.000+0000",
                "voided": False,
            },
            {"uuid": EID, "encounterDatetime": STAMP, "voided": False},
        ],
    }
    patient = {
        "uuid": PID,
        "voided": False,
        "identifiers": [{"identifier": "DEMO", "preferred": True, "voided": False}],
    }
    e = {
        "uuid": EID,
        "visit": {"uuid": VISIT},
        "patient": {"uuid": PID},
        "encounterDatetime": STAMP,
        "voided": False,
        "obs": [
            {
                "uuid": obs,
                "concept": {"uuid": CONCEPT[key]},
                "person": {"uuid": PID},
                "voided": False,
                "obsDatetime": STAMP,
                "value": n,
            }
            for key, obs, n in [
                ("temperature", TEMP, 36.0),
                ("respiratory_rate", RESP, 17),
            ]
        ],
    }
    return {"visit/" + VISIT: visit, "patient/" + PID: patient, "encounter/" + EID: e}


def mock_card(site, layers, digest):
    data = mock_records()
    events = [{"method": "GET", "http_status": 200, "response": {}} for _ in range(7)]
    for idx, value in zip((3, 2, 6), data.values()):
        events[idx]["response"] = value
    return {
        "hospital_id": site,
        "task_id": site + "--G06-CONTEXT-VITALS-COMPLETENESS-REVIEW--C001",
        "events": events,
        "workflow": {"variables": {"fixture_uuid_1": {"value": VISIT}}},
        "raw_hash": digest,
        "sql_layers": layers,
        "answer": deepcopy(v.EXAMPLE),
    }


class Vital(unittest.TestCase):
    def test_expected_partial_credit_and_refusal(self):
        ref = deepcopy(v.EXAMPLE)
        self.assertTrue(all(r.controls(ref, ref).values()))
        other = deepcopy(ref)
        other["values"]["temperature"]["value"] = "36.00"
        self.assertEqual(r.score(other, ref), 100)
        other["values"]["temperature"]["unit"] = "F"
        self.assertEqual(r.score(other, ref), 75)
        other["patient_identifier"] = "different chart"
        self.assertEqual(r.score(other, ref), 0)
        for bad in (0, False, None, {}, ["temperature"], "NaN", "Inf", "0e0"):
            proposal = deepcopy(ref)
            proposal["values"]["temperature"]["value"] = bad
            self.assertLess(r.score(proposal, ref), 100)
        ref["missing"] = ["diastolic_bp"] * 2
        with self.assertRaises(ValueError):
            r.score(v.EXAMPLE, ref)

    @patch.object(w, "mark")
    def test_isolated_gets_and_source_binding(self, _):
        doc = mock_records()

        def get(path, view):
            return doc[path]

        pid, eid, _, keys, answer = w.native(get, VISIT, CLOCK)
        self.assertEqual(r.score(answer, v.EXAMPLE), 100)
        self.assertEqual(answer, dict(v.EXAMPLE, missing=sorted(v.EXAMPLE["missing"])))
        site = v.SITES[0]
        pin = v.PINS[site]
        card = mock_card(site, pin["layers"], pin["raw"])
        info = v.original_lookup(site, card, pin)
        self.assertEqual(info["lookup"], [VISIT, CLOCK])
        signed = w.signature(answer, VISIT, pid, eid, keys)
        self.assertEqual(info["original_signature"], signed)
        self.assertNotIn("DEMO", json.dumps(info))
        self.assertNotEqual(
            w.signature(
                answer, VISIT, pid, eid, {"temperature": RESP, "respiratory_rate": TEMP}
            ),
            signed,
        )
        with self.assertRaises(ValueError):
            v.original_lookup(v.SITES[-1], card, pin)
        for change in (
            {"voided": True},
            {"person": {"uuid": OTHER}},
            {"obsDatetime": "2020-01-02T12:32:00+00:00"},
            {"value": True},
            {"concept": {"uuid": CONCEPT["respiratory_rate"]}},
        ):
            doc = mock_records()
            doc["encounter/" + EID]["obs"][0].update(change)
            with self.assertRaises(ValueError):
                w.native(get, VISIT, CLOCK)
        doc = mock_records()
        doc["visit/" + VISIT]["encounters"][0]["encounterDatetime"] = STAMP
        with self.assertRaises(ValueError):
            w.native(get, VISIT, CLOCK)
        self.assertEqual(w.utc(STAMP), w.utc("2020-01-02T20:34:00+08:00"))

    @patch.object(w, "mark")
    def test_real_sql_scope_and_units(self, _):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.create_function("DATE_FORMAT", 2, lambda dt, _: dt[:16])
        db.executescript("""
        CREATE TABLE visit(visit_id,uuid,patient_id,voided);
        CREATE TABLE encounter(encounter_id,uuid,visit_id,patient_id,voided,encounter_datetime);
        CREATE TABLE person(person_id,uuid,voided);
        CREATE TABLE patient(patient_id,voided);
        CREATE TABLE patient_identifier(patient_id,identifier,preferred,voided);
        CREATE TABLE concept(concept_id,uuid,retired);
        CREATE TABLE concept_numeric(concept_id,units);
        CREATE TABLE obs(encounter_id,uuid,person_id,obs_datetime,concept_id,value_numeric,voided);
        INSERT INTO patient VALUES(10,0);
        INSERT INTO patient_identifier VALUES(10,'DEMO',1,0);
        """)
        db.execute("INSERT INTO visit VALUES(1,?,10,0)", (VISIT,))
        db.execute("INSERT INTO person VALUES(10,?,0)", (PID,))
        db.execute("INSERT INTO encounter VALUES(2,?,1,10,0,?)", (EID, CLOCK + ":00"))
        for code, (name, unit) in w.CODES.items():
            db.execute("INSERT INTO concept VALUES(?,?,0)", (name, code))
            db.execute("INSERT INTO concept_numeric VALUES(?,?)", (name, unit))
        for key, obs, n in [
            ("temperature", TEMP, 36.0),
            ("respiratory_rate", RESP, 17),
        ]:
            db.execute(
                "INSERT INTO obs VALUES(2,?,10,?,?,?,0)", (obs, CLOCK + ":00", key, n)
            )

        def query(text):
            return "\n".join("\t".join(str(z) for z in row) for row in db.execute(text))

        w.dictionary(query)
        records = mock_records()
        self.assertEqual(
            w.oracle(query, VISIT, CLOCK),
            w.native(lambda k, view: records[k], VISIT, CLOCK),
        )
        for mutation in (
            "UPDATE patient SET voided=1",
            "UPDATE obs SET obs_datetime='2020-01-02 12:34:01'",
            "UPDATE concept_numeric SET units='F'",
            "INSERT INTO obs SELECT * FROM obs",
            "UPDATE obs SET voided=1 WHERE concept_id='temperature'",
            "INSERT INTO patient_identifier VALUES (10,'Other',1,0)",
        ):
            db.execute("SAVEPOINT x")
            db.execute(mutation)
            with self.assertRaises(ValueError):
                w.oracle(query, VISIT, CLOCK)
            db.execute("ROLLBACK TO x")

    def test_two_layer_pin_and_restored_bytes(self):
        site = v.SITES[0]
        self.assertEqual(set(v.PINS), set(v.SITES))
        self.assertEqual(len({v.fixture_pin(s) for s in v.SITES}), 4)
        with TemporaryDirectory() as d:
            root = Path(d)
            private = root / "openmrs-bulk/oracles-private"
            inputs = root / "openmrs-bulk/inputs"
            private.mkdir(parents=True)
            inputs.mkdir()
            keys = []
            for data in (b"first", b"second"):
                compressed = gzip.compress(data, mtime=0)
                keys.append(sha256(compressed).hexdigest())
                (inputs / (keys[-1] + ".sql.gz")).write_bytes(compressed)
            digest = sha256(b"first\nsecond").hexdigest()
            raw = json.dumps(mock_card(site, keys, digest)).encode()
            fname = "a" * 22 + ".json"
            (private / fname).write_bytes(raw)
            pin = {
                "source": fname,
                "layers": keys,
                "oracle": sha256(raw).hexdigest(),
                "raw": digest,
            }
            with patch.dict(v.PINS, {site: pin}):
                extra, mounts = v.bind_task(None, root, site, root)
                self.assertEqual(
                    gzip.decompress(mounts["/cold/input.gz"].read_bytes()),
                    b"first\nsecond",
                )
                self.assertEqual(set(extra), {"lookup", "original_signature"})
                (inputs / (keys[-1] + ".sql.gz")).write_bytes(b"corrupt")
                with self.assertRaises(ValueError):
                    v.bind_task(None, root, site, root)

    def test_summary_excludes_unscored(self):
        events = []
        with (
            TemporaryDirectory() as d,
            patch.object(
                v.launch, "one_site", side_effect=[RuntimeError(), {}, {}, {}]
            ),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(
                v.run(None, Path(d), lambda **data: events.append(data)), 1
            )
            record = json.loads((Path(d) / "summary.json").read_text())
            self.assertEqual(record["failed_sites"], [v.SITES[0]])
            self.assertEqual(record["per_task"], {r.TASK: 3})
            self.assertEqual(
                events[-1]["m"], {"checked": 4, "api_passed": 3, "site_errors": 1}
            )

    def test_receipt_rejects_unknown_protection_or_role_drift(self):
        raw = dict.fromkeys(
            (
                "business_vital",
                "native_database_restored",
                "database_identity_verified",
                "native_login",
                "reset",
                "files_reset",
                "services_closed",
            ),
            True,
        )
        raw.update(
            status="PASS",
            tables=228,
            baseline_sha256="a" * 64,
            trials=[
                {
                    "checks": dict.fromkeys(v.CHECKS, True),
                    "direct_grants": list(w.PRIVILEGES),
                    "native_actor_verified": True,
                    "read_only_role_verified": True,
                    "protected_tables": 221,
                    "changed_technical_tables": ["user_property"],
                }
            ],
        )
        self.assertTrue(v.launch.validate(raw, v)["read_only_role_verified"])
        for delta in (
            {"changed_technical_tables": ["obs"]},
            {"protected_tables": 1},
            {"checks": {}},
            {"native_actor_verified": False},
            {"direct_grants": [*w.PRIVILEGES, "Add Observations"]},
        ):
            record = deepcopy(raw)
            record["trials"][0].update(delta)
            with self.assertRaises(ValueError):
                v.launch.validate(record, v)
        with self.assertRaises(ValueError):
            v.launch.validate(dict(raw, reset=False), v)
