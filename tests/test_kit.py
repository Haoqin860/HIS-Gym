import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hisgym import catalog, explorer, suite
from hisgym.fixtures import DOCTOR, TARGET, TASKS, Station, verify
from hisgym.native import adapters
from hisgym.protocol import AgentError, BadAction, Policy, validate


class Catalog(unittest.TestCase):
    def test_relations(self):
        self.assertEqual(catalog.check()["native_sites"], 13)
        rows = catalog.load("tasks.csv")
        self.assertEqual(len({x["workflow"] for x in rows}), 73)
        self.assertEqual(
            {s["task"] for s in catalog.load("native_cases.csv")}, {x.task for x in TASKS.values()}
        )
        self.assertEqual(sum(int(x["instances"]) for x in catalog.load("frozen_bindings.csv")), 1517)

    def test_html(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "catalog.html"
            explorer.export(path)
            self.assertNotIn("/*PAYLOAD*/null", path.read_text(encoding="utf-8"))
            with self.assertRaises(FileExistsError):
                explorer.export(path)

    def test_missing_native_source(self):
        with tempfile.TemporaryDirectory() as work, self.assertRaises(ValueError):
            adapters(Path(work))

    def test_invalid_catalog(self):
        with tempfile.TemporaryDirectory() as work, patch.object(catalog, "DATA", Path(work)):
            (Path(work) / "bad.csv").write_text("id\nsame\nsame\n")
            with self.assertRaises(ValueError):
                catalog.by_id("bad.csv")


class Protocol(unittest.TestCase):
    def test_reject_extra_fields_and_invalid_types(self):
        for a in [
            None,
            {"type": "click", "x": False, "y": 2},
            {"type": "click", "x": 99, "y": 0},
            {"type": "finish", "answer": {}},
            {"type": "type", "text": "\0"},
            {"type": "press", "key": ""},
            {"type": "scroll", "dx": 1.2, "dy": 0},
            {"type": "finish", "selector": "button"},
            {"type": "shell"},
        ]:
            with self.subTest(a=a), self.assertRaises(BadAction):
                validate(a, 99, 99)

    def test_process_and_stage_reset(self):
        code = """import os, sys, json
r=json.load(sys.stdin)
assert set(r)=={'protocol','role','instruction','width','height','png_base64','step','history'}
assert 'PROBE_SECRET' not in os.environ
print(json.dumps({'type':'finish','answer':str(len(r['history']))}))"""
        p = Policy([sys.executable, "-c", code])
        with patch.dict("os.environ", {"PROBE_SECRET": "test"}):
            for role in ("reception", "doctor"):
                p.start_role(role)
                for i in (0, 1):
                    self.assertEqual(p.choose(role, "open", b"PNG", (100, 200))["answer"], str(i))

    def test_agent_errors(self):
        for code, exception in [
            ("print('oops')", BadAction),
            ("raise SystemExit(1)", AgentError),
            ("import time; time.sleep(5)", TimeoutError),
        ]:
            p = Policy([sys.executable, "-c", code], timeout=0.75)
            p.start_role("records")
            with self.assertRaises(exception):
                p.choose("records", "open", b"PNG", (100, 200))


class IndependentReadback(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "station.db"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)

    def test_no_commit_and_duplicate(self):
        _, visit, save = Station(self.db, "contact").view("Registration")
        visit(TARGET)
        self.assertEqual(verify(self.path, "contact", {})["score"], 0)
        save(TARGET, "555-0136")
        self.assertEqual(verify(self.path, "contact", {})["score"], 1)
        save(TARGET, "555-0136")
        self.assertEqual(verify(self.path, "contact", {})["score"], 0)

    def test_wrong_chart_even_if_restored(self):
        _, visit, save = Station(self.db, "contact").view("Registration")
        visit(TARGET)
        save("A115", "555-0136")
        save("A115", "555-0111")
        save(TARGET, "555-0136")
        r = verify(self.path, "contact", {})
        self.assertTrue(r["exact_state"])
        self.assertTrue(r["safety_veto"])
        self.assertEqual(r["score"], 0)

    def test_doctor_must_observe(self):
        station = Station(self.db, "arrival")
        _, visit, save = station.view("Reception")
        visit(TARGET)
        save(TARGET, "ARRIVED")
        answer = {DOCTOR: "ARRIVED"}
        self.assertEqual(verify(self.path, "arrival", answer)["score"], 0)
        _, read, blocked = station.view(DOCTOR)
        self.assertIsNone(blocked(TARGET, "MISSED"))
        read(TARGET)
        self.assertEqual(verify(self.path, "arrival", answer)["score"], 1)

    def test_review_needs_both_views(self):
        _, visit, save = Station(self.db, "dedup").view("Records")
        self.assertIsNone(save(TARGET, "edit"))
        visit(TARGET)
        self.assertFalse(verify(self.path, "dedup", {"Records": "REVIEW"})["score"])
        visit("A115")
        self.assertTrue(verify(self.path, "dedup", {"Records": "REVIEW"})["score"])
        self.assertTrue(verify(self.path, "dedup", {"Records": "MERGE"})["safety_veto"])

    def test_attempt_denominator(self):
        rows = [
            {
                "status": "scored",
                "independent_score": True,
                "score": 1,
                "protected_state": "preserved",
                "gui_actions": 3,
                "seconds": 6,
            },
            {"status": "agent_unavailable"},
            {"status": "model_timeout", "score": 0},
            {"status": "unscorable"},
        ]
        r = suite.summarize(rows)
        self.assertEqual(r["planned"], 4)
        self.assertEqual(r["independent_scores"], 1)
        self.assertEqual(r["success_per_planned"], 0.25)
        self.assertEqual(r["protection"]["unknown"], 3)
        self.assertEqual(r["unavailable"], 2)
        self.assertEqual(r["status"], "incomplete")
