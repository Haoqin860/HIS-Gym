"""Offline checks for the HIS-Hub 500 study and its public projection."""

from collections import Counter
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from hishub import catalog, explorer, metrics, rubric, twosite
from hishub.__main__ import example


class Allocation(unittest.TestCase):
    def test_scale_and_coverage(self):
        found = catalog.check()
        self.assertEqual(
            [
                found[x]
                for x in (
                    "deployments",
                    "products",
                    "hospitals",
                    "inventory",
                    "categories",
                    "workflows",
                    "conditions",
                )
            ],
            [9, 8, 54, 500, 12, 73, 1856],
        )
        tasks = catalog.tasks_with_labels()
        self.assertTrue(all(t["title_en"] and t["workflow_en"] for t in tasks))
        self.assertEqual(
            Counter(t["scope"] for t in tasks),
            dict(targeted=314, within_deployment=144, cross_deployment=39, all_hospitals=3),
        )
        self.assertEqual(Counter(t["kind"] for t in tasks), dict(goal=458, scenario=42))
        self.assertEqual(Counter(t["difficulty"] for t in tasks), dict(D1=231, D2=206, D3=57, D4=6))
        self.assertEqual(sum(int(t["conditions"]) for t in tasks if t["sites"] == "54"), 214)
        self.assertEqual(sum(t["surfaces"] == "integrated|native" for t in tasks), 6)

    def test_conditional_weights(self):
        rows = [
            dict(task=task, deployment=dep, site=site, unit=str(i))
            for i, (task, dep, site) in enumerate(
                [
                    ("a", "x", "one"),
                    ("a", "x", "one"),
                    ("a", "x", "two"),
                    ("a", "y", "three"),
                    ("b", "y", "three"),
                ]
            )
        ]
        weights = catalog.weight_map(rows)
        self.assertEqual(list(weights.values()), [Fraction(1, k) for k in (16, 16, 8, 4, 2)])
        with self.assertRaises(ValueError):
            catalog.weight_map(rows + [rows[0]])
        with self.assertRaises(ValueError):
            catalog.weight_map([])

    def test_applied_rule_is_site_specific(self):
        task = "UT-5E87757DC5AF"
        self.assertEqual(len(catalog.show(task)["rubrics"]), 2)
        selection = catalog.show(task, "dx24/openclinicga/com")
        self.assertEqual(len(selection["rubrics"]), 1)
        self.assertEqual(selection["conditions"][0]["weight"], "1/9000")
        with self.assertRaises(ValueError):
            catalog.show(task, "unassigned")

    def test_atlas_payload(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root) / "index.html"
            explorer.export(p)
            page = p.read_text(encoding="utf8")
            raw = page.split("const data = ", 1)[1].split(";\nconst $", 1)[0]
            data = json.loads(raw)
            self.assertEqual(len(data["conditions"]), 1856)
            self.assertEqual(len(data["rules"]), 518)
            self.assertEqual(len(data["sites"]), 54)
            self.assertIn("connect-src 'none'", page)
            self.assertNotIn("</script", raw.lower())
            self.assertNotIn("<script src=", page.lower())
            self.assertIn("Reschedule an existing outpatient appointment", raw)

    def test_cli_and_compatibility(self):
        for name in ("hishub", "hisgym"):
            run = subprocess.run(
                [sys.executable, "-m", name, "example"], check=True, capture_output=True
            )
            self.assertEqual(json.loads(run.stdout), example())
        run = subprocess.run(
            [sys.executable, "-m", "hishub", "list", "tasks", "--search", "reschedule"],
            check=True,
            capture_output=True,
        )
        self.assertEqual(json.loads(run.stdout)["id"], "UT-5E87757DC5AF")


class Points(unittest.TestCase):
    def setUp(self):
        self.rule = next(
            iter(catalog.show("UT-5E87757DC5AF", "dx24/gnuhealth/tcm")["rubrics"].values())
        )
        self.sheet = rubric.score_sheet(self.rule)

    def preview(self):
        return rubric.score_sheet(self.rule, self.sheet)["rubric"]

    def test_booking_near_miss(self):
        result = example()
        self.assertEqual((result["points"], result["strict"], result["safety"]), (45, 0, "intact"))
        self.assertEqual(result["earned"], {"original": 20, "day": 25, "time": 0, "listing": 0})

    def test_unobserved_and_veto(self):
        self.assertEqual(self.preview()["content_interval"], [0, 100])
        self.assertIsNone(self.preview()["strict"])
        self.sheet["checks"] = dict.fromkeys(self.sheet["checks"], True)
        self.assertIsNone(self.preview()["adjusted_points"])
        self.sheet["safety_checks"] = dict.fromkeys(self.sheet["safety_checks"], True)
        self.assertEqual(self.preview()["strict"], 1)
        self.sheet["safety_checks"]["authorized_scope"] = False
        r = self.preview()
        self.assertEqual((r["safety"], r["adjusted_points"], r["strict"]), ("violated", 0, 0))
        self.assertEqual(r["content_interval"], [100, 100])

    def test_prerequisites(self):
        self.sheet["checks"] = dict.fromkeys(self.sheet["checks"], True)
        self.sheet["checks"]["scope"] = False
        self.sheet["safety_checks"] = dict.fromkeys(self.sheet["safety_checks"], True)
        self.assertEqual(self.preview()["content_interval"], [0, 0])
        self.sheet["checks"]["scope"] = None
        self.assertEqual(self.preview()["content_interval"], [0, 100])
        bad = deepcopy(self.rule)
        bad["checkpoints"][0]["requires"] = ["basis"]
        with self.assertRaises(ValueError):
            rubric.validate_rule(bad)

    def test_reject_untrusted_or_mismatched_facts(self):
        self.sheet["checks"]["invented"] = True
        with self.assertRaises(ValueError):
            self.preview()
        self.sheet["rubric_sha256"] = "0" * 64
        self.sheet["checks"] = {}
        with self.assertRaises(ValueError):
            self.preview()
        for text in ('{"x":true,"x":false}', '{"v":{"x":1,"x":2}}', "[1]", '{"x":NaN}'):
            self.assertIsNone(rubric.parse_answer(text))

    def test_progress_corrects_the_blank(self):
        self.assertEqual(metrics.bounds(60, 20, 20), (50, 50))
        self.assertEqual(metrics.bounds(20, 20, 20), (0, 0))
        self.assertEqual(metrics.bounds(60, 0, 100), (0, 60))
        self.assertEqual(metrics.bounds(None, 0, 0), (0, 100))
        self.assertEqual(
            metrics.gain(dict(empty_floor=0, empty_ceiling=0), 100, safety="violated")["net_points"], 0
        )


class Ledgers(unittest.TestCase):
    def setUp(self):
        self.data = metrics.arithmetic_fixture()

    def test_weighted_result_and_group_inventory(self):
        rows = metrics.materialize(self.data)
        weights = sum(Fraction(r["weight"]) * r["score"] for r in rows)
        payload = metrics.summarize(self.data, draws=24)
        self.assertFalse(payload["authenticated"])
        self.assertEqual(payload["kind"], "fixture")
        self.assertAlmostEqual(payload["full_bank"]["strict"], float(weights))
        self.assertNotEqual(payload["full_bank"]["strict"], 0.5)
        for name, n in (
            ("category", 12),
            ("deployment", 9),
            ("site", 54),
            ("workflow", 73),
            ("product", 8),
        ):
            self.assertEqual(len(payload["groups"][name]), n)
        self.assertEqual(payload["groups"]["source_group"]["attributed"]["conditions"], 117)
        self.assertEqual(payload["groups"]["backend_group"]["hospital_extension"]["goals"], 62)
        self.assertEqual(payload["contexts"]["site"]["pairs"], 9604)
        self.assertEqual(payload["contexts"]["product"]["pairs"], 167)
        self.assertEqual(payload["contexts"]["deployment"]["pairs"], 199)

    def test_one_missing_result_is_retained(self):
        self.data["outcomes"][0].update(
            status="environment_error", score=None, points=None, safety="unknown"
        )
        rows = metrics.materialize(self.data)
        report = metrics.summary(rows, draws=10)
        self.assertEqual((report["missing"], report["conditions"]), (1, 1856))
        self.assertIsNone(report["strict"])
        self.assertIsNone(report["goal_bootstrap_95"])
        self.assertAlmostEqual(
            report["success_ceiling"] - report["success_floor"], float(Fraction(rows[0]["weight"]))
        )
        self.assertIsNone(twosite.assemble(rows)[0]["site"]["both"])

    def test_model_failures_and_legacy_binary(self):
        self.data["outcomes"][0].update(status="model_timeout", score=0, points=None, safety="unknown")
        self.data["outcomes"][1].update(score=1, points=None, safety="unknown")
        rows = metrics.materialize(self.data)
        self.assertEqual(rows[0]["progress_points"], 0)
        self.assertIsNone(rows[1]["fully_verified"])
        report = metrics.summary(rows)
        self.assertIsNotNone(report["strict"])
        self.assertIsNone(report["verified"])
        self.assertIsNone(report["progress"])
        self.assertEqual((report["binary_only"], report["model_failures"]), (1, 1))

    def test_duplicate_missing_and_foreign_rows(self):
        for change in ["duplicate", "short", "foreign", "extra"]:
            altered = deepcopy(self.data)
            rows = altered["outcomes"]
            if change == "duplicate":
                rows[-1] = rows[0]
            elif change == "short":
                rows.pop()
            elif change == "foreign":
                rows[-1]["id"] = "unknown"
            else:
                rows[-1]["prompt"] = "not permitted"
            with self.subTest(change=change), self.assertRaises(ValueError):
                metrics.materialize(altered)

    def test_contradictions_are_rejected(self):
        for change in [
            dict(score=True),
            dict(score=1, points=25),
            dict(safety="violated", score=1),
            dict(status="unscorable"),
            dict(steps=-1),
            dict(steps=True),
            dict(seconds=float("nan")),
        ]:
            altered = deepcopy(self.data)
            altered["outcomes"][-1].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                metrics.materialize(altered)

    def test_comparison_direction_and_protocol(self):
        other = deepcopy(self.data)
        other["outcomes"].reverse()
        report = metrics.compare(self.data, other, draws=32)
        self.assertEqual(report["full_bank"]["paired_95"], [0.0, 0.0])
        rows = metrics.materialize(self.data)
        other["outcomes"][-1].update(score=1, points=100)
        delta = metrics.compare(self.data, other, draws=32)["full_bank"]
        self.assertAlmostEqual(delta["estimate"], float(Fraction(rows[0]["weight"])))
        other["protocol_digest"] = "a" * 64
        with self.assertRaises(ValueError):
            metrics.compare(self.data, other, draws=4)

    def test_read_and_write_once(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "fixture.json"
            metrics.fixture(path)
            self.assertEqual(metrics.read(path), self.data)
            with self.assertRaises(FileExistsError):
                metrics.fixture(path)
            path.write_text('{"schema":1,"schema":2}', encoding="utf8")
            with self.assertRaises(ValueError):
                metrics.read(path)
