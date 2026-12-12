"""Only local, synthetic values. SQL and REST doubles are built independently."""

import json
import sqlite3
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pilot import api_mrs_vital_p01 as bank
from pilot import mrs_vital_p01_worker as worker

vital = worker.vital


def mock_api(groups):
    resources = {}
    concept = {k: code for code, (k, _) in vital.CODES.items()}
    for g in reversed(groups):
        v, clock = worker.lookup(g)
        time = clock.replace(" ", "T") + ":00.000+0000"
        pid, eid = g["patient"], g["encounter"]
        chart = g["answer"]["patient_identifier"]
        resources.setdefault(
            "visit/" + v,
            {"uuid": v, "patient": {"uuid": pid}, "encounters": [], "voided": False},
        )["encounters"].append(
            {"uuid": eid, "encounterDatetime": time, "voided": False}
        )
        resources["patient/" + pid] = {
            "uuid": pid,
            "voided": False,
            "identifiers": [{"identifier": chart, "preferred": True, "voided": False}],
        }
        resources["encounter/" + eid] = {
            "uuid": eid,
            "visit": {"uuid": v},
            "encounterDatetime": time,
            "voided": False,
            "patient": {"uuid": pid},
            "obs": [
                {
                    "uuid": oid,
                    "voided": False,
                    "person": {"uuid": pid},
                    "concept": {"uuid": concept[k]},
                    "obsDatetime": time,
                    "value": float(g["answer"]["values"][k]["value"]),
                }
                for k, oid in g["obs"].items()
            ],
        }
    return resources


class Outpatient(unittest.TestCase):
    def setUp(self):
        self.people, self.groups = worker.scenario()
        self.mock = mock_api(self.groups)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.create_function("DATE_FORMAT", 2, lambda dt, fmt: dt[:16])
        self.db.executescript("""
          CREATE TABLE person(person_id,uuid,voided);
          CREATE TABLE patient(patient_id,voided);
          CREATE TABLE patient_identifier(patient_id,identifier,preferred,voided);
          CREATE TABLE visit(visit_id,uuid,patient_id,location_id,creator,date_started,date_stopped,voided);
          CREATE TABLE encounter_type(encounter_type_id,name,retired);
          INSERT INTO encounter_type VALUES(17,'Vitals',0);
          CREATE TABLE encounter(encounter_id INTEGER PRIMARY KEY,encounter_type,patient_id,
            location_id,encounter_datetime,creator,date_created,voided,visit_id,uuid);
          CREATE TABLE concept(concept_id,uuid,retired);
          CREATE TABLE concept_numeric(concept_id,units);
          CREATE TABLE obs(person_id,concept_id,encounter_id,obs_datetime,location_id,
            value_numeric,creator,date_created,voided,uuid,status);
        """)
        for n, (code, (_, units)) in enumerate(vital.CODES.items(), 12):
            self.db.execute("INSERT INTO concept VALUES(?,?,0)", (n, code))
            self.db.execute("INSERT INTO concept_numeric VALUES(?,?)", (n, units))
        for n in range(2):
            self.db.execute("INSERT INTO patient VALUES(?,0)", (n,))
            self.db.execute(
                "INSERT INTO person VALUES(?,?,0)", (n, self.people["patients"][n])
            )
            self.db.execute(
                "INSERT INTO patient_identifier VALUES(?,?,1,0)",
                (n, self.people["charts"][n]),
            )
            self.db.execute(
                """INSERT INTO visit VALUES(?,?,?,3,42,
              '2026-03-08 09:00:00','2026-03-08 09:25:00',0)""",
                (n, self.people["visits"][n], n),
            )
        self.db.commit()
        vital.dictionary(self.query)
        worker.prepare(self.query, self.groups)

    def query(self, sql):
        if sql.startswith("START TRANSACTION;"):
            self.db.executescript(sql.replace("START TRANSACTION;", "BEGIN;"))
            return ""
        return "\n".join("\t".join(str(z) for z in row) for row in self.db.execute(sql))

    def read(self):
        return [
            vital.native(
                lambda path, view: self.mock[path],
                *worker.lookup(g),
                progress=lambda stage: None,
            )
            for g in self.groups
        ]

    def test_three_exact_observation_groups(self):
        self.assertEqual(
            self.query("SELECT count(*) FROM encounter WHERE encounter_type=17"), "3"
        )
        self.assertEqual(
            self.query("SELECT count(*) FROM obs WHERE status='FINAL'"), "10"
        )
        actual = self.read()
        truth = worker.sql_groups(self.query, self.groups)
        results = worker.compare(self.groups, actual, truth)
        self.assertTrue(all(results.values()))
        self.assertEqual(set(results), bank.CHECKS - worker.FIXTURE_CHECKS)
        self.assertTrue(worker.FOILS <= results.keys())
        self.assertEqual([len(row[3]) for row in truth], [2, 4, 4])
        # A four-item replay cannot silently stand in for an original two-measurement card.
        with self.assertRaises(ValueError):
            vital.oracle(self.query, *worker.lookup(self.groups[1]))

    def test_tamper_on_either_channel(self):
        truth = worker.sql_groups(self.query, self.groups)
        for g in self.groups:
            doc = self.mock["encounter/" + g["encounter"]]["obs"][0]
            old = doc["value"]
            doc["value"] += 1
            with self.assertRaises(ValueError):
                worker.compare(self.groups, self.read(), truth)
            doc["value"] = old
        self.db.execute("UPDATE obs SET value_numeric=20 WHERE concept_id=13")
        new = worker.sql_groups(self.query, self.groups)
        with self.assertRaises(ValueError):
            worker.compare(self.groups, self.read(), new)
        # Agreement alone is insufficient if both sides drift from the pinned scenario.
        with self.assertRaises(ValueError):
            worker.compare(self.groups, new, new)
        self.db.execute("UPDATE obs SET voided=1 WHERE concept_id=14")
        with self.assertRaises(ValueError):
            worker.sql_groups(self.query, self.groups)

    def test_plan_and_derived_binding(self):
        self.assertFalse(bank.SETUP["original_g06_card"])
        self.assertTrue(bank.SETUP["synthetic_setup"])
        self.assertFalse(set(bank.SITES).intersection(bank.original.SITES))
        self.assertNotEqual(
            self.people["patients"], worker.common.fixture(worker.SITE)["patients"]
        )
        self.assertEqual(len(set(bank.STAGES)), len(bank.STAGES))
        self.assertIn("derived_scenario_sha256", bank.evidence_pins(worker.SITE))
        with self.assertRaises(ValueError):
            bank.evidence_pins(bank.original.SITES[0])
        wrong = deepcopy(self.groups)
        wrong[0]["answer"]["missing"] = []
        with self.assertRaises(ValueError):
            worker.prepare(self.query, wrong)
        with patch.object(
            bank.launch,
            "bind_task",
            return_value=({"visit_template": "t"}, {"/cold/input.gz": Path("cold")}),
        ):
            extra, mounts = bank.bind_task(None, None, worker.SITE, None)
            self.assertEqual(extra, {"visit_template": "t", "scenario": bank.VERSION})
            self.assertTrue(
                all(v.is_file() for k, v in mounts.items() if k.endswith(".py"))
            )
            self.assertEqual(
                mounts["/native_role_worker.py"].name, "mrs_vital_p01_worker.py"
            )

    def test_unscorable_not_pass(self):
        events = []
        with (
            TemporaryDirectory() as d,
            patch.object(bank.launch, "one_site", side_effect=RuntimeError()),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(
                bank.run(None, Path(d), lambda **event: events.append(event)), 1
            )
            data = json.loads((Path(d) / "summary.json").read_text())
            self.assertEqual(data["failed_sites"], [worker.SITE])
            self.assertEqual(data["api_passed"], 0)
            self.assertEqual(events[-1]["m"]["site_errors"], 1)
