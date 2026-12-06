"""CPU checks for the private adapter update and checkpoint contract."""
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pilot.training import load_checkpoint, train


@unittest.skipUnless(
    importlib.util.find_spec("torch") and importlib.util.find_spec("safetensors"),
    "requires the training dependencies",
)
class TrainingTests(unittest.TestCase):
    def test_smoke_updates_and_reloads_private_adapter(self):
        import torch

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_id = "00000000-0000-0000-0000-000000000001"
            evidence = root / run_id
            evidence.mkdir(mode=0o700)
            model = torch.nn.Module()
            model.lm_head = torch.nn.Linear(5, 12, bias=False, dtype=torch.bfloat16)
            frozen_weights = model.lm_head.weight.detach().clone()
            policy = SimpleNamespace(torch=torch, model=model)
            hidden = torch.ones((1, 2, 5), dtype=torch.bfloat16)
            target = torch.tensor([[1, 2]])
            config = {
                "mode": "train", "training": {"smoke": True},
                "seed": 42, "release": "test-release", "model": {},
            }
            with (
                patch("pilot.training.verified_rows", return_value=[{}] * 56),
                patch("pilot.training.QwenPolicy", return_value=policy),
                patch("pilot.training._features", return_value=(hidden, target)),
            ):
                summary = train(root, root, evidence, config, lambda **kwargs: None)
            self.assertEqual(summary["updates"], 1)
            self.assertTrue(summary["reload_equal"])
            self.assertTrue(summary["weights_changed"])
            self.assertTrue(torch.equal(model.lm_head.base.weight, frozen_weights))
            self.assertEqual(summary, json.loads((evidence / "summary.json").read_text()))
            checkpoint = {"run_id": run_id, "sha256": summary["checkpoint_sha256"]}
            model.lm_head = model.lm_head.base
            with self.assertRaisesRegex(RuntimeError, "lineage"):
                load_checkpoint(policy, root, checkpoint, config["release"])
            with self.assertRaisesRegex(RuntimeError, "digest"):
                load_checkpoint(policy, root, {**checkpoint, "sha256": "0" * 64},
                                config["release"], allow_smoke=True)
            adapter = load_checkpoint(policy, root, checkpoint, config["release"], allow_smoke=True)
            self.assertGreater(adapter.b.count_nonzero().item(), 0)
