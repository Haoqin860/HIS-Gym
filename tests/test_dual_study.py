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
