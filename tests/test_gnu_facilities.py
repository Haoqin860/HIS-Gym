"""Local contract tests. Only checks against the installed site can earn API evidence."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pilot import api_gnu_facilities as g
from pilot import facilities as s


class FacilitiesTest(unittest.TestCase):
    def setUp(self):
        self.bed = {
            "bed_id": 1,
            "number": "12",
            "ward_id": 6,
            "ward_name": "A",
            "institution": 3,
            "product_id": 1,
            "state": "to_clean",
        }
        self.ward = {
            "ward_id": 6,
            "institution": 3,
            "campus": "north",
            "reverse_ward_id": 6,
        }
        self.unit = {
            "unit_id": 1,
            "unit_code": "R2",
            "institution": 3,
            "campus": "north",
        }
        self.flags = {"authorized": True, "protected": True, "safe": True}

    def test_bed_score(self):
        b = self.bed
        adjacent = dict(b, bed_id=4, number="11", product_id=5, state="free")
        namesake = dict(b, bed_id=2, institution=2, ward_id=5, product_id=3)
        other = dict(b, bed_id=3, ward_id=7, ward_name="B", product_id=6, state="free")
        checks, outcomes = s.controls(
            s.BED, b, b, s.bed_cases(b, adjacent, namesake, other)
        )
        self.assertEqual(len(outcomes), 20)
        self.assertTrue(all(checks.values()))
        self.assertEqual(outcomes["scope_only_rejected"], 25)
        self.assertEqual(outcomes["neighbor_service_rejected"], 75)
        self.assertEqual(outcomes["wrong_ward_and_status_rejected"], 50)
        self.assertEqual(s.points(s.BED, dict(b, bed_id=True), b, **self.flags), 0)
        self.assertEqual(s.points(s.BED, dict(b, number=12), b, **self.flags), 0)

    def test_sequential_dependencies(self):
        w, u = self.ward, self.unit
        twin = dict(w, ward_id=7, institution=4, campus="south", reverse_ward_id=7)
        twin_unit = dict(u, unit_id=2, unit_code="S1", institution=4, campus="south")
        for task, a, cases in [
            (s.WARD, w, s.ward_cases(w, twin, dict(w, ward_id=8))),
            (
                s.UNIT,
                u,
                s.unit_cases(u, twin_unit, dict(u, unit_id=3, unit_code="R1"), "6"),
            ),
        ]:
            checks, values = s.controls(task, a, a, cases)
            self.assertEqual(len(values), 15)
            self.assertTrue(all(checks.values()))
            for idx, points in enumerate((0, 15, 40, 75)):
                field = s.GROUPS[task][idx][0]
                self.assertEqual(
                    s.points(task, s.omit(a, field), a, **self.flags), points
                )
        self.assertIsNone(s.points(s.WARD, w, dict(w, reverse_ward_id=7), **self.flags))

    def test_unobserved_scope_or_missing_truth(self):
        for task, a in [(s.BED, self.bed), (s.WARD, self.ward), (s.UNIT, self.unit)]:
            for field in a:
                self.assertIsNone(s.points(task, a, s.omit(a, field), **self.flags))
            for key in self.flags:
                for v in (None, 1, "true"):
                    self.assertIsNone(s.points(task, a, a, **(self.flags | {key: v})))
                self.assertEqual(s.points(task, a, a, **(self.flags | {key: False})), 0)
            self.assertEqual(s.points(task, dict(a, extra="x"), a, **self.flags), 0)
            self.assertEqual(
                s.points(task, dict(a, campus={"x": 1}), a, **self.flags), 0
            )

    def test_denied_or_extra_permissions(self):
        c = g.Review.__new__(g.Review)
        c.session = lambda role: "session"
        rights = {
            m: {"read": 1, "write": 0, "create": 0, "delete": 0}
            for m in g.PERMITTED["nurse"]
        }
        with patch.object(g.Clone, "rpc", return_value=rights):
            c.verify_access("nurse")
            for action in rights[g.BED]:
                rights[g.BED][action] = 1 - rights[g.BED][action]
                with self.assertRaises(ValueError):
                    c.verify_access("nurse")
                rights[g.BED][action] = 1 - rights[g.BED][action]
        with self.assertRaises(ValueError):
            g.read(c, "nurse", "gnuhealth.patient", [], ["name"])

    def test_missing_reverse_membership(self):
        c = SimpleNamespace(keys={"ward": 6})
        rows = [
            {"id": i, "name": label, "institution": site}
            for i, label, site in [
                (5, "neighbor", 3),
                (6, "same", 3),
                (7, "same", 4),
                (8, "neighbor", 4),
            ]
        ]
        with (
            patch.object(g, "institutions", return_value={3: "north", 4: "south"}),
            patch.object(g, "page", return_value=rows),
            patch.object(g, "read", return_value=[rows[0], rows[2]]),
            self.assertRaisesRegex(ValueError, "ambiguous_control"),
        ):
            g.relation(c, "nurse", s.WARD)

    def test_grid_reports_each_site_once(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from pathlib import Path
        from tempfile import TemporaryDirectory

        progress = []

        def execute(project, evidence, site):
            return [{"site": site, "status": "api_pass", "task": k} for k in g.WORK]

        with (
            TemporaryDirectory() as root,
            patch.object(
                g,
                "one_site",
                side_effect=lambda project, evidence, site, **kwargs: execute(
                    project, evidence, site
                ),
            ),
            redirect_stdout(StringIO()),
        ):
            result = g.run(None, Path(root), lambda **event: progress.append(event))
        self.assertEqual(result, 0)
        self.assertEqual(
            [
                event["m"]["api_passed"]
                for event in progress
                if event["phase"] == "eval" and event.get("m")
            ],
            [3, 6, 9, 12, 15],
        )
        self.assertEqual(progress[-1]["m"], {"all_five": 3})

    def test_plan(self):
        with patch.object(g, "run_grid", return_value=0) as grid:
            self.assertEqual(g.run(None, None, None), 0)
        self.assertEqual(len(grid.call_args.kwargs["sites"]), 5)
        self.assertEqual(list(g.WORK), [s.BED, s.WARD, s.UNIT])
        self.assertEqual(len(set(g.Review.protected_tables)), 21)
        self.assertNotIn("dx24/gnuhealth/reh", g.SITES)
        with self.assertRaises(ValueError):
            g.fixture(3)
        sql = [g.fixture(n) for n in (1, 2, 4, 5, 6)]
        self.assertEqual(len(set(sql)), 5)
        self.assertTrue(all("@" not in v and v.endswith("COMMIT;\n") for v in sql))
