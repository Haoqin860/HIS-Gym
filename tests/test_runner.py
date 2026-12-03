from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import multiprocessing
from pathlib import Path
import struct
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pilot.__main__ import calibration_initial_states, load_adapters
from pilot.runner import (EpisodeError, InvalidAction, bounded_episode, checked_action,
                          export_rollouts, run_episode, validate_score)
from pilot.model import to_pixels


PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 160, 80)
FINGERPRINT = hashlib.sha256(b"fixture").hexdigest()


class ToyAdapter:
    case_id = "test"
    roles = ("clerk",)

    def __init__(self, root, work):
        self.value = False

    def reset(self):
        self.value = False

    def fingerprint(self):
        return FINGERPRINT

    def enter(self, role):
        pass

    def instruction(self, role):
        return "Choose the matching record"

    def observe(self):
        return PNG_HEADER

    def act(self, action):
        self.value = action["x"] == 10

    def reference(self, role, perform, negative):
        perform({"type": "click", "x": 12 if negative else 10, "y": 20})

    def score(self, answers):
        return {"score": int(self.value), "reason": "fixture"}

    def close(self):
        pass


class RunnerTests(unittest.TestCase):
    def test_step_budget_still_scores_the_committed_last_action(self):
        for x in (10, 12):
            with self.subTest(x=x), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                policy = SimpleNamespace(start_role=lambda role: None,
                                         choose=lambda *_: {"type": "click", "x": x, "y": 20})
                report = run_episode(ToyAdapter, root, root / "scratch", root / "trace", reference=False,
                                     negative=False, max_steps=1, time_limit=3, policy=policy)
                self.assertEqual(report["status"], "scored")
                self.assertEqual(report["score"], int(x == 10))
                self.assertEqual(report["stop_reason"], "model_step_budget")
                self.assertEqual(export_rollouts(root, [("trace", report)]), 1)

    def test_step_budget_does_not_grade_an_unentered_second_role(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            factory = type("TwoRoles", (ToyAdapter,), {"roles": ("clerk", "reader")})
            policy = SimpleNamespace(start_role=lambda role: None,
                                     choose=lambda *_: {"type": "click", "x": 10, "y": 20})
            report = run_episode(factory, root, root / "scratch", root / "trace", reference=False,
                                 negative=False, max_steps=1, time_limit=3, policy=policy)
            self.assertEqual(report["status"], "model_step_budget")
            self.assertFalse((root / "trace" / "verifier.json").exists())
            self.assertEqual(export_rollouts(root, [("trace", report)]), 0)

    def test_case_selection_shares_module_and_keeps_distinct_identity(self):
        variant = type("Variant", (ToyAdapter,), {"case_id": "test:variant"})
        module = SimpleNamespace(Adapter=ToyAdapter, VARIANTS={"variant": variant})
        with patch("pilot.__main__.importlib.import_module", return_value=module) as load:
            modules, cases = load_adapters(["sample", "sample:variant"])
            load.assert_called_once_with("pilot.sample")
            self.assertEqual(modules, {"sample": module})
            self.assertEqual(cases, {"sample": ToyAdapter, "sample:variant": variant})
            for request in (["sample:missing"], ["sample:../variant"], ["sample", "sample"]):
                with self.subTest(request=request), self.assertRaises(SystemExit):
                    load_adapters(request)
            module.VARIANTS["duplicate"] = ToyAdapter
            with self.assertRaisesRegex(SystemExit, "duplicate case identities"):
                load_adapters(["sample", "sample:duplicate"])

    def test_separately_calibrated_cases_must_match_exact_evidence(self):
        cases = {"sample": ToyAdapter, "sample:variant": SimpleNamespace(case_id="variant")}
        digests = {name: "adapter-sha" for name in cases}
        configuration = {"release": "release", "calibration_runs": {
            "sample": "run-a", "sample:variant": "run-b"
        }}
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            for name, run_id in configuration["calibration_runs"].items():
                (output / run_id).mkdir()
                path = output / run_id / "summary.json"
                path.write_text(json.dumps({"release": "release", "mode": "reference", "cases": {
                    name: {"case_id": cases[name].case_id, "ready": True, "scores": [1, 0, 1],
                           "adapter_sha256": digests[name], "initial_sha256": FINGERPRINT}
                }}))
            self.assertEqual(calibration_initial_states(output, configuration, cases, digests),
                             dict.fromkeys(cases, FINGERPRINT))
            bad = json.loads(path.read_text())
            bad["cases"]["sample:variant"]["scores"] = [1, 1, 1]
            path.write_text(json.dumps(bad))
            with self.assertRaisesRegex(SystemExit, "verified calibration"):
                calibration_initial_states(output, configuration, cases, digests)

    def test_unsafe_action_shapes(self):
        for action in [
            {"type": "click", "x": True, "y": 2},
            {"type": "click", "x": 160, "y": 2},
            {"type": "type", "text": "x", "system": "unexpected"},
            {"type": "shell", "command": "echo"},
        ]:
            with self.subTest(action=action), self.assertRaises(InvalidAction):
                checked_action(action, 160, 80)
        self.assertEqual(to_pixels({"type": "click", "x": 999, "y": 999}, (160, 80)),
                         {"type": "click", "x": 159, "y": 79})

    def test_false_boolean_is_not_a_binary_score(self):
        with self.assertRaises(EpisodeError):
            validate_score({"score": False, "reason": "malformed"})

    def test_control_triad_retains_trace_and_matching_resets(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            rows = []
            for index, negative in enumerate([False, True, False]):
                name = f"sample-{index}"
                result = run_episode(ToyAdapter, base, base / f"work-{index}", base / name,
                                     reference=True, negative=negative, max_steps=4, time_limit=3,
                                     expected_initial=FINGERPRINT)
                rows.append((name, result))
            self.assertEqual([r["score"] for _, r in rows], [1, 0, 1])
            self.assertEqual(export_rollouts(base, rows), 3)
            (base / "sample-0" / "frame-0000.png").write_bytes(b"altered image")
            with self.assertRaisesRegex(EpisodeError, "digest differs"):
                export_rollouts(base, rows)

    def test_parallel_worker_can_restore_and_score(self):
        with tempfile.TemporaryDirectory() as temp, ProcessPoolExecutor(
            max_workers=2, mp_context=multiprocessing.get_context("spawn")
        ) as pool:
            root = Path(temp)
            work = [
                pool.submit(bounded_episode, ToyAdapter, root, root / f"work-{i}", root / f"trace-{i}",
                            reference=True, negative=wrong, max_steps=4, time_limit=3)
                for i, wrong in enumerate((False, True))
            ]
            self.assertEqual([f.result(timeout=10)["score"] for f in work], [1, 0])

    def test_reset_mismatch_stops_before_action(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            result = run_episode(ToyAdapter, base, base / "scratch", base / "evidence",
                                 reference=True, negative=False, max_steps=4, time_limit=3,
                                 expected_initial="1" * 64)
            self.assertEqual(result["error_phase"], "restore")
            self.assertIsNone(result["score"])
            self.assertTrue(result["cleanup_complete"])
            self.assertEqual(result["steps"], 0)


if __name__ == "__main__":
    unittest.main()
