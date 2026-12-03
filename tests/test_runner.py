from concurrent.futures import ProcessPoolExecutor
import hashlib
import multiprocessing
from pathlib import Path
import struct
import tempfile
import unittest

from pilot.runner import (EpisodeError, InvalidAction, bounded_episode, checked_action,
                          export_rollouts, run_episode, validate_score)
from pilot.model import screen_history, to_pixels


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
    def test_visual_history_detects_screen_return_and_unchanged_action(self):
        click_a = {"type": "click", "x": 2, "y": 3}
        click_b = {"type": "click", "x": 40, "y": 50}
        report = screen_history([(click_a, "A"), (click_b, "B"), (click_b, "B")], "A")
        self.assertEqual(report["actions_already_tried_on_this_screen"], [click_a])
        self.assertEqual([a["screen_changed"] for a in report["recent_actions"]], [True, False, True])
        self.assertEqual(screen_history([], "A"), {
            "recent_actions": [], "actions_already_tried_on_this_screen": []
        })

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
