"""Development feedback gates and matched round-two training checks."""
import importlib.util
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pilot.feedback import DATA, select_feedback
from pilot.runner import export_rollouts
from pilot.study import resolve_study_config
from pilot.training import continue_train, load_checkpoint, train, verify_full_seed


PARENT = {"run_id": "00000000-0000-0000-0000-000000000001", "sha256": "a" * 64}
ROLLOUT = "00000000-0000-0000-0000-000000000002"


class FeedbackTests(unittest.TestCase):
    def test_changed_protected_state_yields_no_feedback_and_no_update(self):
        cohort = json.loads((DATA / "contact-transfer-cohort.json").read_text())
        registry = json.loads((DATA / "calibration-registry.json").read_text())
        names = [row["adapter"] for row in cohort["training_seed"]]
        cases = {name: registry["cases"][name] for name in names}
        release = cohort["release"]
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            run = root / ROLLOUT
            run.mkdir(mode=0o700)
            config = resolve_study_config({"study_arm": "feedback-rollout", "checkpoint": PARENT})
            config["adapter_source_sha256"] = {name: row["adapter_sha256"] for name, row in cases.items()}
            samples = []
            for name, case in cases.items():
                case.update(ready=True, scores=[1])
                directory = f"{name.replace(':', '--')}-01"
                folder = run / directory
                folder.mkdir()
                episode = {
                    "case_id": case["case_id"], "initial_sha256": case["initial_sha256"],
                    "mode": "model", "split": "development", "status": "scored",
                    "negative_control": False, "cleanup_complete": True, "score": 1,
                    "gui_actions": 1, "steps": 1, "seconds": 1,
                }
                png = bytes.fromhex("89504e470d0a1a0a0000000d494844520000006400000064")
                (folder / "frame-0000.png").write_bytes(png)
                (folder / "steps.jsonl").write_text(json.dumps({
                    "step": 0, "stage": 0, "role": "tester", "screenshot": "frame-0000.png",
                    "sha256": hashlib.sha256(png).hexdigest(), "action": {"type": "press", "key": "Enter"},
                }) + "\n")
                (folder / "stage-00.json").write_text(json.dumps({
                    "role": "tester", "instruction": "Test action",
                }))
                (folder / "episode.json").write_text(json.dumps(episode))
                (folder / "verifier.json").write_text(json.dumps({
                    "score": 1, "reason": "test", "integrity": {
                        "other_patient_rows_unchanged": False,
                        "collateral_fields": [], "collateral_tables": [],
                    },
                }))
                samples.append((directory, episode))
            summary = {
                "mode": "model", "release": release, "cases": cases, "planned": 7,
                "scored": 7, "exported": export_rollouts(run, samples),
            }
            (run / "config.json").write_text(json.dumps(config))
            (run / "summary.json").write_text(json.dumps(summary))
            with (
                patch("pilot.feedback.verify_full_seed"),
                patch("pilot.training.QwenPolicy") as model,
            ):
                rows, receipt = select_feedback(root, ROLLOUT, PARENT, release)
                self.assertEqual(rows, [])
                self.assertEqual(receipt["status"], "insufficient_feedback")
                self.assertTrue(receipt["sampling_complete"])
                (run / "feedback-selection.json").write_text(json.dumps(receipt))
                for arm in ("static-control", "feedback"):
                    training = {
                        "mode": "continue_train", "release": release, "seed": 42, "model": {},
                        "training": {"arm": arm, "updates": 2, "seed_checkpoint": PARENT,
                                     "rollout_run_id": ROLLOUT},
                    }
                    result = continue_train(root, root, root, training, lambda **kwargs: None)
                    self.assertEqual(result["updates"], 0)
                    self.assertNotIn("checkpoint_sha256", result)
                model.assert_not_called()
                verifier = run / samples[0][0] / "verifier.json"
                positive = json.loads(verifier.read_text())
                positive["integrity"]["other_patient_rows_unchanged"] = True
                verifier.write_text(json.dumps(positive))
                with self.assertRaisesRegex(RuntimeError, "failed verification"):
                    select_feedback(root, ROLLOUT, PARENT, release)
                export_rollouts(run, samples)
                rows, receipt = select_feedback(root, ROLLOUT, PARENT, release)
                self.assertEqual(receipt["eligible_episodes"], 1)
                self.assertEqual([row["action"] for row in rows], [{"type": "press", "key": "Enter"}])
                config["model"]["checkpoint"] = {**PARENT, "sha256": "b" * 64}
                (run / "config.json").write_text(json.dumps(config))
                with self.assertRaisesRegex(RuntimeError, "failed verification"):
                    select_feedback(root, ROLLOUT, PARENT, release)

    @unittest.skipUnless(
        importlib.util.find_spec("torch") and importlib.util.find_spec("safetensors"),
        "requires the training dependencies",
    )
    def test_round_two_uses_same_parent_and_update_count(self):
        import torch

        def make_policy(*args):
            torch.manual_seed(123)
            model = torch.nn.Module()
            model.lm_head = torch.nn.Linear(5, 12, bias=False, dtype=torch.bfloat16)
            return SimpleNamespace(torch=torch, model=model)

        seed_rows = [{"kind": "seed"}] * 56
        observed = []

        def features(policy, row):
            observed.append(row["kind"])
            label = 1 if row["kind"] == "seed" else 3
            return torch.ones((1, 2, 5), dtype=torch.bfloat16), torch.tensor([[label, 2]])

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            parent_path = root / PARENT["run_id"]
            parent_path.mkdir(mode=0o700)
            rollout = root / ROLLOUT
            rollout.mkdir(mode=0o700)
            selection = {"rollout_run_id": ROLLOUT, "feedback_sha256": "c" * 64}
            (rollout / "feedback-selection.json").write_text(json.dumps(selection))
            config = {"mode": "train", "training": {"smoke": False},
                      "seed": 42, "release": "test-release", "model": {}}
            with (
                patch("pilot.training.verified_rows", return_value=seed_rows),
                patch("pilot.training.QwenPolicy", side_effect=make_policy),
                patch("pilot.training._features", side_effect=features),
                patch("pilot.feedback.select_feedback", return_value=(
                    [{"kind": "feedback"}], selection,
                )),
            ):
                summary = train(root, root, parent_path, config, lambda **kwargs: None)
                parent = {**PARENT, "sha256": summary["checkpoint_sha256"]}
                verify_full_seed(root, parent, config["release"])
                for index, (arm, expected) in enumerate((
                    ("static-control", ["seed"] * 2), ("feedback", ["seed", "feedback"]),
                ), 10):
                    observed.clear()
                    path = root / f"00000000-0000-0000-0000-{index:012d}"
                    path.mkdir(mode=0o700)
                    config.update(mode="continue_train", training={
                        "arm": arm, "updates": 2, "seed_checkpoint": parent, "rollout_run_id": ROLLOUT,
                    })
                    result = continue_train(root, root, path, config, lambda **kwargs: None)
                    self.assertEqual(observed, expected)
                    self.assertEqual(result["updates"], 2)
                    self.assertEqual(result["continuation"]["seed_checkpoint"], parent)
                    checkpoint = {"run_id": path.name, "sha256": result["checkpoint_sha256"]}
                    with self.assertRaisesRegex(RuntimeError, "scope"):
                        load_checkpoint(make_policy(), root, checkpoint, config["release"])
                    load_checkpoint(make_policy(), root, checkpoint, config["release"], expected_arm=arm)
