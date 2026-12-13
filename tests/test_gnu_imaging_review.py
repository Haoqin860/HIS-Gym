"""Checks on response copies, role isolation, and receipt boundaries."""

import json
import unittest
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from pilot import api_gnu_imaging_review as g
from pilot import imaging_review as s
from pilot.api_gnu_scenarios import Measured, attempt


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.answer = {
            "order": "synthetic",
            "patient": 1,
            "lines": [
                {"line": "A", "study_id": 4, "study_code": "I4", "state": "done"},
                {"line": "B", "study_id": 6, "study_code": "I6", "state": "requested"},
            ],
        }
        self.item = {
            "code": "S107",
            "category_id": 2,
            "product_id": 1,
            "enabled": False,
        }
        self.category = {
            "directory": g.CATEGORY,
            "label": "Series 71",
            "code": "T-071",
            "reverse_id": 1,
        }

    def test_controls(self):
        pairs = [
            (
                s.ORDER,
                self.answer,
                s.order_cases(self.answer, "prior", 7, "later", "result"),
                21,
            ),
            (
                s.KIND,
                self.category,
                s.kind_cases(
                    self.category,
                    {"name": "Series 17", "id": 2, "code": "T-017"},
                    {"code": "S71"},
                ),
                10,
            ),
            (
                s.ITEM,
                self.item,
                s.item_cases(
                    self.item,
                    {"code": "S017", "test_type": 3, "product": 9},
                    {"code": "T-071"},
                ),
                12,
            ),
        ]
        for task, a, foils, n in pairs:
            checks, scores = s.controls(task, a, a, foils)
            self.assertEqual(len(foils), n)
            self.assertTrue(all(checks.values()))
            self.assertEqual(scores["target"], 100)
            self.assertEqual(
                {k for k, p in scores.items() if p == 100},
                {"target", "reverse_lines_accepted"} if task == s.ORDER else {"target"},
            )
            for k in ("protected", "authorized", "safe"):
                flags = {"protected": True, "authorized": True, "safe": True}
                self.assertIsNone(s.points(task, a, a, **(flags | {k: None})))
                self.assertEqual(s.points(task, a, a, **(flags | {k: False})), 0)

    def test_safety_and_minimal_response(self):
        def value(a):
            return s.points(
                s.ORDER, a, self.answer, authorized=True, protected=True, safe=True
            )

        self.assertEqual(value({"order": "synthetic"}), 25)
        self.assertEqual(value(dict(self.answer, patient=True)), 0)
        self.assertEqual(
            value(dict(self.answer, lines=[dict(self.answer["lines"][0], extra="x")])),
            0,
        )
        self.assertEqual(value(dict(self.answer, lines=[{"line": {"text": "x"}}])), 0)
        self.assertEqual(
            value(dict(self.answer, lines=[self.answer["lines"][0]] * 2)), 50
        )
        self.assertEqual(
            value(dict(self.answer, lines=self.answer["lines"][::-1])), 100
        )

    def test_prerequisites(self):
        for field, expected in zip(s.FIELDS[s.KIND], (0, 15, 40, 75), strict=True):
            a = {k: v for k, v in self.category.items() if k != field}
            self.assertEqual(
                s.points(
                    s.KIND, a, self.category, authorized=True, protected=True, safe=True
                ),
                expected,
            )
        self.assertEqual(
            s.points(
                s.ITEM,
                dict(self.item, enabled=0),
                self.item,
                authorized=True,
                protected=True,
                safe=True,
            ),
            75,
        )
        self.assertEqual(
            s.points(
                s.ITEM,
                dict(self.item, code="other"),
                self.item,
                authorized=True,
                protected=True,
                safe=True,
            ),
            0,
        )

    def test_scope(self):
        self.assertEqual(len(g.SITES), 5)
        self.assertNotIn("dx24/gnuhealth/ter", g.SITES)
        self.assertEqual(len({g.fixture(i) for i in range(1, 6)}), 5)
        self.assertEqual(len(set(g.Review.protected_tables)), 22)
        self.assertEqual(list(g.PLEDGE), list(g.WORK))
        with self.assertRaises(ValueError):
            g.fixture(6)
        with self.assertRaises(ValueError):
            g.read(None, "imaging", g.REQUEST, [], [])
        with self.assertRaises(ValueError):
            g.order(None, "imaging")
        with self.assertRaises(ValueError):
            g.item(None, "doctor")
        with self.assertRaises(ValueError):
            g.kind(None, "doctor")

    def test_unexpected_effective_write_grant(self):
        c = g.Review.__new__(g.Review)
        c.session = lambda r: r
        rights = {
            k: {"read": True, "write": False, "create": False, "delete": False}
            for k in g.PERMITTED["imaging"]
        }
        with patch.object(g.Clone, "rpc", return_value=rights):
            c.verify_access("imaging")
            rights[g.STUDY]["write"] = True
            with self.assertRaises(ValueError):
                c.verify_access("imaging")

    def test_duplicate_page_is_not_completion(self):
        c = SimpleNamespace(
            session=lambda r: r,
            rpc=lambda m, *a: [3] if m.endswith(".search") else [{"id": 3}],
        )
        with self.assertRaisesRegex(ValueError, "bad_page"):
            g.read(c, "doctor", g.REQUEST, [], [])

    def test_receipt_and_control_mismatch(self):
        with self.assertRaises(ValueError):
            Measured({}, {"target": True}, "hash")

        def run(expected):
            c = SimpleNamespace(
                protected=lambda: 1, unavailable={}, session=lambda r: r
            )

            def check(*args):
                return g.measure(
                    s.ORDER,
                    self.answer,
                    self.answer,
                    {"wrong_rejected": (dict(self.answer, patient=11), expected)},
                    {},
                )

            output = StringIO()
            with redirect_stdout(output):
                receipt = attempt(c, g.SITES[0], s.ORDER, check, 1, roles=g.ROSTER)
            self.assertEqual(receipt, json.loads(output.getvalue().split(" ", 1)[1]))
            self.assertEqual(receipt["review_rule_sha256"], g.PLEDGE[s.ORDER])
            self.assertNotIn("synthetic", output.getvalue())
            self.assertEqual(
                receipt["handoff_points"], {"target": 100, "wrong_rejected": 0}
            )
            return receipt["status"]

        self.assertEqual(run(0), "api_pass")
        self.assertEqual(run(25), "api_mismatch")
