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

from pilot import api_bahmni_vital as bahmni
from pilot import api_mrs_vital_p01 as bank
from pilot import mrs_vital_p01_worker as worker

vital = worker.vital


def mock_api(groups, codes=vital.CODES):
    resources = {}
    concept = {k: code for code, (k, _) in codes.items()}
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
        self.load_site(worker.OZONE)

    def load_site(self, profile):
        self.profile = profile
        self.people, self.groups = worker.scenario(profile)
        self.mock = mock_api(self.groups, codes=profile.codes)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.create_function("DATE_FORMAT", 2, lambda dt, fmt: dt[:16])
        self.db.executescript("""
          CREATE TABLE person(person_id,uuid,voided);
          CREATE TABLE patient(patient_id,voided);
          CREATE TABLE patient_identifier(patient_id,identifier,preferred,voided);
          CREATE TABLE visit(visit_id,uuid,patient_id,location_id,creator,date_started,date_stopped,voided);
          CREATE TABLE encounter_type(encounter_type_id,name,retired);
          CREATE TABLE encounter(encounter_id INTEGER PRIMARY KEY,encounter_type,patient_id,
            location_id,encounter_datetime,creator,date_created,voided,visit_id,uuid);
          CREATE TABLE concept(concept_id,uuid,retired);
          CREATE TABLE concept_numeric(concept_id,units);
          CREATE TABLE obs(person_id,concept_id,encounter_id,obs_datetime,location_id,
            value_numeric,creator,date_created,voided,uuid,status);
        """)
        self.db.execute(
            "INSERT INTO encounter_type VALUES(17,?,0)", (profile.encounter_type,)
        )
        for n, (code, (_, units)) in enumerate(profile.codes.items(), 12):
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
        vital.dictionary(self.query, codes=profile.codes)
        worker.prepare(self.query, self.groups, profile=profile)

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
                codes=self.profile.codes,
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

    def test_bahmni_profiles(self):
        self.assertEqual(len(bahmni.SITES), 5)
        self.assertEqual(len(bahmni.worker.PRIVILEGES), 14)
        self.assertEqual(
            set(bahmni.worker.PRIVILEGES) - set(worker.PRIVILEGES), {"Get Providers"}
        )
        self.assertEqual(len(bahmni.CHECKS), 31)
        self.assertFalse(bahmni.SETUP["original_g06_card"])
        self.assertTrue(bahmni.SETUP["synthetic_setup"])
        for s in ("H30-BAHMNI-P03", worker.SITE):
            with self.assertRaises(ValueError):
                bahmni.evidence_pins(s)
        pins = [bahmni.evidence_pins(s) for s in bahmni.SITES]
        for field in ("fixture_sha256", "derived_scenario_sha256", "input_sha256"):
            self.assertEqual(len({p[field] for p in pins}), 5)
        for s in bahmni.SITES:
            with self.subTest(site=s):
                profile = bahmni.worker.profile(s)
                self.load_site(profile)
                self.assertEqual(self.query("SELECT COUNT(*) FROM obs"), "10")
                self.assertEqual(self.query("SELECT COUNT(*) FROM encounter"), "3")
                sql = worker.sql_groups(self.query, self.groups, profile=profile)
                actual = self.read()
                points = {}
                checks = worker.compare(
                    self.groups, actual, sql, profile=profile, points=points
                )
                self.assertEqual(points, bahmni.HANDOFF_POINTS)
                self.assertEqual(set(checks) | worker.FIXTURE_CHECKS, bahmni.CHECKS)
                self.assertTrue(all(checks.values()))
                self.assertTrue(checks["equivalent_fahrenheit_accepted"])
                self.assertEqual(sql[0][4]["values"]["temperature"]["unit"], "F")
                with self.assertRaises(ValueError):
                    worker.compare(self.groups, actual, sql)
                with self.assertRaises(ValueError):
                    vital.review.check_reference(sql[0][4])
                swapped = deepcopy(actual[0][4])
                swapped["values"]["temperature"]["unit"] = "°C"
                self.assertEqual(vital.review.score(swapped, sql[0][4], scale="F"), 75)
                actual[0][4]["values"]["temperature"]["unit"] = "°C"
                with self.assertRaises(ValueError):
                    worker.compare(self.groups, actual, sql, profile=profile)
                self.db.execute(
                    "UPDATE concept_numeric SET units='DEG C' WHERE units='F'"
                )
                with self.assertRaises(ValueError):
                    vital.dictionary(self.query, codes=profile.codes)
                with self.assertRaises(ValueError):
                    worker.sql_groups(self.query, self.groups, profile=profile)

    def test_bahmni_binding_and_progress(self):
        site = bahmni.SITES[0]
        with patch.object(
            bank.launch,
            "bind_task",
            return_value=({"visit_template": "t"}, {"/cold/input.gz": Path("cold")}),
        ):
            extra, mounts = bahmni.bind_task(None, None, site, None)
            self.assertEqual(extra, {"visit_template": "t", "scenario": bahmni.VERSION})
            self.assertTrue(
                all(v.is_file() for k, v in mounts.items() if k.endswith(".py"))
            )
            self.assertEqual(
                mounts["/native_role_worker.py"].name, "mrs_bahmni_vital_worker.py"
            )
        events = []

        def trial(project, evidence, site, progress, bank):
            progress(7)
            if site == bahmni.SITES[1]:
                raise RuntimeError()
            return {"site": site}

        with (
            TemporaryDirectory() as d,
            patch.object(bank.launch, "one_site", side_effect=trial),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(bahmni.run(None, Path(d), lambda **e: events.append(e)), 1)
            self.assertEqual(
                json.loads((Path(d) / "summary.json").read_text())["failed_sites"],
                [bahmni.SITES[1]],
            )
        measurements = [r for r in events if r["phase"] == "eval" and "m" in r]
        self.assertEqual([r["m"]["checked"] for r in measurements], list(range(1, 6)))
        self.assertEqual(measurements[-1]["step"], 130)
        self.assertEqual(
            events[-1]["m"], {"checked": 5, "api_passed": 4, "site_errors": 1}
        )

    def test_closed_score_receipt(self):
        row = {
            "checks": dict.fromkeys(bahmni.CHECKS, True),
            "direct_grants": list(bahmni.worker.PRIVILEGES),
            "native_actor_verified": True,
            "read_only_role_verified": True,
            "protected_tables": 209,
            "changed_technical_tables": [],
            "handoff_points": bahmni.HANDOFF_POINTS.copy(),
        }
        raw = {
            "status": "PASS",
            "native_database_restored": True,
            "database_identity_verified": True,
            "native_login": True,
            "business_vital": True,
            "reset": True,
            "files_reset": True,
            "services_closed": True,
            "tables": 210,
            "baseline_sha256": "a" * 64,
            "trials": [row],
        }
        self.assertEqual(
            bank.launch.validate(raw, bahmni)["handoff_points"], bahmni.HANDOFF_POINTS
        )
        for bad in (False, 1, 25, None):
            row["handoff_points"]["adjacent_group"] = bad
            with self.assertRaises(ValueError):
                bank.launch.validate(raw, bahmni)
        del row["handoff_points"]
        with self.assertRaises(ValueError):
            bank.launch.validate(raw, bahmni)
