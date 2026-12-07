"""Regression checks for closed-vocabulary GUI imitation on synthetic, nonmedical pixels."""

from pathlib import Path
import tempfile
import unittest

import numpy as np

from pilot.action_readout import GRID, Readout, copy_value, ground_pointer, learn_slot
from pilot.readout_study import cross_validate


class ReadoutTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(11)
        self.rows = []
        self.screens = []
        self.hidden = []
        states = rng.integers(0, 255, (4, GRID[1], GRID[0]), dtype=np.uint8)
        for case, word in enumerate(("iris", "sand", "reed", "aloe")):
            actions = [
                {"type": "click", "x": 430, "y": 570},
                {"type": "press", "key": "Ctrl+a"},
                {"type": "type", "text": word},
                {"type": "finish", "answer": "submitted"},
            ]
            for i, action in enumerate(actions):
                self.rows.append(
                    {
                        "case_id": str(case),
                        "history": actions[:i],
                        "action": action,
                        "instruction": f"Use the value [{word}] in the form.",
                    }
                )
                self.screens.append(states[i])
                self.hidden.append(np.eye(4)[i] + rng.normal(0, 0.002, 4))
        self.screens = np.stack(self.screens)
        self.hidden = np.stack(self.hidden)

    def test_unseen_instruction_value_and_ambiguous_input(self):
        spans = learn_slot(self.rows)
        self.assertEqual(copy_value("Use the value [fresh] in the form.", spans), "fresh")
        self.assertIsNone(copy_value("no matching field", spans))
        self.assertIsNone(
            copy_value("Use the value [X] in the form. Use the value [Y] in the form.", spans)
        )

    def test_grounding_moves_with_pixels_and_refuses_wrong_screen(self):
        screen = self.screens[0]
        moved = np.zeros_like(screen)
        moved[3:, 6:] = screen[:-3, :-6]
        match = ground_pointer(moved, screen, 430, 570)
        self.assertIsNotNone(match)
        self.assertAlmostEqual(match[1] - 430, 6 * 999 / (GRID[0] - 1), delta=1.1)
        self.assertAlmostEqual(match[2] - 570, 3 * 999 / (GRID[1] - 1), delta=1.1)
        self.assertIsNone(ground_pointer(np.zeros_like(screen), screen, 430, 570))

    def test_group_holdout_and_reload(self):
        result = cross_validate(self.rows, self.hidden, self.screens)
        self.assertEqual(
            result,
            {
                "folds": 4,
                "decisions": 16,
                "matched": 16,
                "blank_screens_rejected": 16,
                "shifted_clicks": 4,
                "shifted_clicks_localized": 4,
            },
        )
        head = Readout.fit(self.rows, self.hidden, self.screens)
        with tempfile.TemporaryDirectory() as directory:
            restored, checksum = head.save_and_reload(directory)
            self.assertEqual(len(checksum), 64)
            stored = Path(directory) / "action-readout.npz"
            with self.assertRaises(ValueError):
                Readout.load(stored, "0" * 64)
            a, label = restored.choose(
                self.hidden[2], self.screens[2], "press/Ctrl+a", "Use the value [fresh] in the form."
            )
            self.assertEqual((a, label), ({"type": "type", "text": "fresh"}, "type"))
