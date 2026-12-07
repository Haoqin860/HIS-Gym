import importlib.util
from pathlib import Path
import pickle
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pilot import marley, training
from pilot.marley_site import CASES
from pilot.site_study import mixed_plan, store_adapter


class SiteStudyTests(unittest.TestCase):
    def test_source_only_and_mixture_share_alternating_updates(self):
        import random
        source = [{"case_id": "source", "step": i} for i in range(56)]
        support = [{"case_id": "support", "step": i} for i in range(24)]
        control = list(source)
        random.Random(42).shuffle(control)
        mixed = mixed_plan(source, support, 42)
        self.assertEqual(mixed[::2], control[::2])
        self.assertEqual({r["case_id"] for r in mixed[1::2]}, {"support"})
        self.assertEqual(len({r["step"] for r in mixed[1::2]}), 24)
        with self.assertRaises(ValueError):
            mixed_plan(source, source[:1], 42)

    def test_order_binds_both_gui_and_native_scorer(self):
        self.assertEqual(len({c.mobile for c in CASES}), 9)
        self.assertEqual(len({c.request_sha256 for c in CASES}), 9)
        for c in CASES:
            self.assertEqual(pickle.loads(pickle.dumps(c)), c)
            a = c(Path("/tmp"), Path("/tmp/test"))
            a.target, a.expected = "example", "source-order"
            with patch.object(marley.Adapter, "_call", return_value="cold") as call:
                self.assertEqual(a._call("restore", case_key=c.source_key, target="example",
                                         expected="source-order"), "cold")
                self.assertEqual(call.call_args.kwargs["expected"], c.mobile)
                self.assertIn(c.mobile, a.instruction("identity"))
                with self.assertRaises(ValueError):
                    a._call("restore", case_key=c.source_key, target="wrong", expected=c.mobile)

    @unittest.skipUnless(importlib.util.find_spec("torch") and importlib.util.find_spec("safetensors"),
                         "requires the training dependencies")
    def test_reload_reproduces_only_mixed_head(self):
        import torch
        base = torch.nn.Linear(4, 12, bias=False, dtype=torch.bfloat16).requires_grad_(False)
        probe = torch.ones(1, 1, 4, dtype=torch.bfloat16)
        policy = SimpleNamespace(torch=torch)
        head = training._head(torch, base)
        with torch.no_grad():
            head.b.fill_(0.1)
        with TemporaryDirectory() as d:
            reload, sha = store_adapter(Path(d), policy, base, head, probe, {"format": "test"})
            self.assertEqual(len(sha), 64)
            self.assertTrue(torch.allclose(head(probe), reload(probe)))
            self.assertFalse(torch.equal(head(probe), base(probe).float()))
