import hashlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
from pilot.gallery_study import ARMS, BUDGET, CASES, ExamplePolicy, SUPPORT_CASE, render_example, selector
from pilot.site_study import SUPPORT, TEST, evaluate_groups


class GalleryTests(unittest.TestCase):
    def test_only_source_clicks_are_annotated_and_example_value_is_removed(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "frame.png"
            Image.new("RGB", (120, 80), "white").save(path)
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            actions = [{"type": "click", "x": 200, "y": 250}, {"type": "type", "text": "source-literal"},
                       {"type": "click", "x": 800, "y": 750}, {"type": "finish", "answer": "private-example"}]
            rows = [{"action": a, "image": str(path), "image_sha256": sha,
                     "instruction": "set source-literal in training site"} for a in actions]
            sheet, caption = render_example(rows)
            self.assertEqual(sheet.size, (246, 80))
            self.assertIn("200", caption)
            self.assertIn("value requested in that task", caption)
            self.assertNotIn("source-literal", caption)
            self.assertNotIn("private-example", caption)
            rows[0]["image_sha256"] = "f"*64
            with self.assertRaises(ValueError):
                render_example(rows)

    def test_policy_only_adds_the_historical_example_to_the_same_live_prompt(self):
        class Processor:
            def apply_chat_template(self, messages, **kwargs):
                self.messages = messages
                return SimpleNamespace(to=lambda device: messages)
        policy = ExamplePolicy.__new__(ExamplePolicy)
        policy.image, policy.processor, policy.model = Image, Processor(), SimpleNamespace(device="cpu")
        policy.example_caption = "historical training example"
        policy.example_sheet = Image.new("RGB", (20, 40), "green")
        buffer = io.BytesIO()
        Image.new("RGB", (77, 63), "white").save(buffer, format="PNG")
        results = []
        for policy.show_example in (False, True):
            messages = policy.encode_prompt("synthetic-role", "new-task", buffer.getvalue(), [])
            results.append(messages)
            self.assertEqual(messages[1]["content"][-1]["image"].size, (77, 63))
        self.assertEqual(results[0][0], results[1][0])
        self.assertEqual(results[0][1]["content"][0], results[1][1]["content"][-2])
        self.assertEqual([v["type"] for v in results[1][1]["content"]], ["text", "image", "text", "image"])
        self.assertEqual(len(results[0][1]["content"]), 2)

    def test_prospective_cases_and_equal_reset_between_every_arm(self):
        self.assertIn(SUPPORT_CASE, SUPPORT)
        self.assertEqual(len(set(c.mobile for c in (*CASES, *SUPPORT, *TEST))), 14)
        order = []
        names = [selector(case) for case in CASES[:2]]
        configs = {"adapters": names, "max_steps": BUDGET, "episode_seconds": 420,
                   "initial_sha256": {n: "cold-"+n for n in names}, "split": "new-test"}
        def run(factory, project, work, evidence, **kwargs):
            self.assertFalse(kwargs["reference"])
            self.assertEqual(kwargs["max_steps"], BUDGET)
            self.assertEqual(kwargs["expected_initial"], configs["initial_sha256"][factory])
            self.assertFalse(work.exists())
            return {"status": "scored", "score": 0, "cleanup_complete": True}
        with TemporaryDirectory() as temp, patch("pilot.site_study.bounded_episode", side_effect=run), \
                patch("pilot.site_study.summarize_arm", return_value={"success": 0}):
            result = evaluate_groups(Path(temp), Path(temp), configs, CASES[:2], selector,
                                     dict(zip(names, names)), object(), dict.fromkeys(ARMS, {}),
                                     order.append, lambda **kwargs: None)
        self.assertEqual(order, [*ARMS, *ARMS[1:], ARMS[0]])
        self.assertEqual(tuple(result), ARMS)

    def test_loaded_checkpoint_is_bound_to_its_verified_training_run(self):
        try:
            import torch
            import safetensors
        except ImportError:
            self.skipTest("requires training runtime")
        from pilot import training
        from pilot.gallery_study import load_mixed
        from pilot.model import MODEL, REVISION
        from pilot.site_study import METHOD, store_adapter
        from pilot.runner import write_json
        base = torch.nn.Linear(4, 12, dtype=torch.bfloat16, bias=False).requires_grad_(False)
        policy = SimpleNamespace(torch=torch, model=SimpleNamespace(lm_head=base))
        head = training._head(torch, base)
        with torch.no_grad():
            head.b.fill_(0.1)
        probe = torch.ones(1, 1, 4, dtype=torch.bfloat16)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            meta = {"format": METHOD, "model": MODEL, "revision": REVISION, "reference_run": "training-reference",
                    "source_examples_sha256": training.EXAMPLES_SHA, "rank": str(training.RANK),
                    "alpha": str(training.ALPHA), "update_order_sha256": "a"*64}
            write_json(folder / "config.json", {"source_updates":28,"support_updates":28,"updates":56,
                                               "update_order_sha256":meta["update_order_sha256"]})
            _, sha = store_adapter(folder, policy, base, head, probe, meta)
            loaded = load_mixed(policy, folder, sha, "training-reference")
            self.assertTrue(torch.equal(loaded.a, head.a))
            self.assertIs(policy.model.lm_head, base)
            with self.assertRaises(ValueError):
                load_mixed(policy, folder, sha, "other-reference")
            with self.assertRaises(ValueError):
                load_mixed(policy, folder, "f"*64, "training-reference")
