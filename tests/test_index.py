import unittest
from pathlib import Path

from tools.render_catalog import render


class Documentation(unittest.TestCase):
    def test_catalog_matches_release(self):
        self.assertEqual(render(), Path("docs/tasks.md").read_text(encoding="utf-8"))
