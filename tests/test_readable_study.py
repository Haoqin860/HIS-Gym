import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from pilot.readable_study import training_lineage


class ReadableStudyTests(unittest.TestCase):
    def test_rejects_different_feedback_or_training_budget(self):
        checkpoints = {a: {"run_id":str(uuid4()),"sha256":str(i)*64}
                       for i,a in enumerate(("seed-sft","static-control","feedback"),start=1)}
        rollout = str(uuid4())
        study = {"seed":42,"release":"test","continuation_training":{"updates":56,"learning_rate":0.001}}
        selection = {"status":"ready","seed_checkpoint":checkpoints["seed-sft"],"rollout_run_id":rollout,
                     "eligible_episodes":1,"feedback_examples":8,"feedback_sha256":"a"*64}
        with TemporaryDirectory() as temp, patch("pilot.readable_study.training.verify_full_seed"):
            root = Path(temp)
            (root/rollout).mkdir()
            (root/rollout/"feedback-selection.json").write_text(json.dumps(selection))
            for arm in ("static-control","feedback"):
                p = root/checkpoints[arm]["run_id"]
                p.mkdir()
                feedback_steps = 28 if arm=="feedback" else 0
                result = {"mode":"continue_train","status":"complete","checkpoint_sha256":checkpoints[arm]["sha256"],
                          "weights_changed":True,"reload_equal":True,"feedback_selection":selection,
                          "continuation":{"arm":arm,"seed_checkpoint":checkpoints["seed-sft"],
                              "rollout_run_id":rollout,"feedback_sha256":selection["feedback_sha256"],
                              "updates":56,"seed":42,"learning_rate":0.001,"schedule":"alternating-v1",
                              "feedback_updates":feedback_steps,"seed_updates":56-feedback_steps}}
                (p/"summary.json").write_text(json.dumps(result))
            receipt = training_lineage(root,checkpoints,study,rollout)
            self.assertEqual(receipt["feedback_updates"],28)
            result["continuation"]["feedback_updates"] -= 1
            (p/"summary.json").write_text(json.dumps(result))
            with self.assertRaises(ValueError):
                training_lineage(root,checkpoints,study,rollout)
