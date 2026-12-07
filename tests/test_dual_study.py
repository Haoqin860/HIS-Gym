import unittest

from pilot.dual_study import LayoutReplay


class LayoutReplayTest(unittest.TestCase):
    def test_only_registered_window_and_current_task_value(self):
        replay = LayoutReplay(
            {(1280, 766): [{"type": "type", "text": "demonstration"}],
             (1024, 604): [{"type": "press", "key": "Tab"}]},
            ("new[", "]save"),
        )
        for _ in range(2):
            replay.start_role("identity")
            self.assertEqual(replay.choose("identity", "new[current]save", b"", (1024, 604)),
                             {"type": "press", "key": "Tab"})
            self.assertEqual(replay.choose("identity", "new[current]save", b"", (1280, 766)),
                             {"type": "type", "text": "current"})
            self.assertEqual(replay.choose("identity", "new[current]save", b"", (1000, 600)),
                             {"type": "finish", "answer": ""})


class PromotionTest(unittest.TestCase):
    def test_an_update_needs_a_gain_on_complete_pairs_without_regression(self):
        from tools.compare_gui_checkpoints import decide

        def row(old, new, state="preserved"):
            return {"prior": old, "candidate": new, "candidate_protection": state}

        self.assertEqual(decide([row(0, 1), row(1, 1)])["decision"], "promote-on-tested-workflow")
        self.assertEqual(decide([row(1, 1), row(0, 0)])["decision"], "retain-prior")
        self.assertEqual(decide([row(0, 1), row(1, 0)])["decision"], "retain-prior")
        self.assertEqual(decide([row(0, 1), row(0, 0, "changed")])["decision"], "retain-prior")
        self.assertEqual(decide([row(0, 1), row(None, None, "unknown")])["decision"], "insufficient-evidence")
