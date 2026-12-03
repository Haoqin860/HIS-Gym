import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.audit_gui_runs import audit_episode, protected_state, sha256


class EvidenceAuditTest(unittest.TestCase):
    def test_verifies_committed_negative_and_rejects_a_tampered_frame(self):
        with TemporaryDirectory() as directory:
            episode_dir = Path(directory)
            frame = episode_dir / "frame-0000.png"
            frame.write_bytes(b"private screenshot")
            trace = {
                "step": 0, "stage": 0, "screenshot": frame.name,
                "sha256": sha256(frame.read_bytes()), "action": {"type": "click"},
            }
            (episode_dir / "steps.jsonl").write_text(json.dumps(trace) + "\n")
            (episode_dir / "verifier.json").write_text(json.dumps({
                "score": 0, "integrity": {
                    "other_patient_rows_unchanged": False,
                    "collateral_fields": [], "collateral_tables": [],
                },
            }))
            episode = {"steps": 1, "gui_actions": 1, "status": "scored", "score": 0}
            metrics, receipt = audit_episode(episode_dir, episode, None)
            self.assertEqual(metrics["independent_score"], 0)
            self.assertEqual(metrics["clicks"], 1)
            self.assertEqual(protected_state("openhospital", receipt), "changed")
            frame.write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "screenshot digest"):
                audit_episode(episode_dir, episode, None)

    def test_runner_zero_without_readback_keeps_protected_state_unknown(self):
        with TemporaryDirectory() as directory:
            episode = {"steps": 0, "gui_actions": 0, "status": "model_step_budget", "score": 0}
            metrics, receipt = audit_episode(Path(directory), episode, None)
            self.assertIsNone(metrics["independent_score"])
            self.assertEqual(protected_state("marley", receipt), "unknown")


if __name__ == "__main__":
    unittest.main()
