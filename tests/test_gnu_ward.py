"""Unit doubles only. Never count a local score as site feasibility."""

import unittest
from unittest.mock import patch

from test_gnu_census import Site, rights

from pilot import api_gnu_ward as w


class Ward(Site, w.WardSite):
    def __init__(self, n):
        self.matched_input = {"control_points": {}}
        super().__init__(n)

    def session(self, role):
        assert role in self.role_logins
        return "test-session"


class WardTests(unittest.TestCase):
    def setup_site(self, n=1):
        site = Ward(n)
        self.addCleanup(site.connection.close)
        return site

    def test_native_projection_and_independent_sql(self):
        for n, (site, tasks) in enumerate(w.PLAN.items(), 1):
            c = self.setup_site(n)
            for task in tasks:
                with self.subTest(site=site, task=task):
                    s = w.scenario(n)
                    value = w.observe(c, w.ROLES[task], task, s)
                    self.assertEqual(value, w.reference(c, task, s))
                    self.assertTrue(w.exact(value, w.reference(c, task, s)))

    def test_all_planned_scores_and_exclusions(self):
        n_cases = 0
        with patch.object(w.Clone, "rpc", return_value=rights()):
            for n, tasks in enumerate(w.PLAN.values(), 1):
                c = self.setup_site(n)
                for task in tasks:
                    checks = w.evaluate(c, w.ROLES[task], task=task)
                    self.assertTrue(all(x is True for x in checks.values()), checks)
                    values = c.matched_input["control_points"][task]
                    self.assertEqual(values["target"], 100)
                    if task == w.HISTORY:
                        self.assertEqual(values["skip_short_bed_rejected"], 45)
                        self.assertEqual(values["missing_event_rejected"], 75)
                    if task == w.REG:
                        self.assertEqual(values["previous_admission_rejected"], 0)
                        self.assertEqual(values["previous_bed_rejected"], 75)
                    if task == w.BEDS:
                        self.assertEqual(values["missing_free_bed_rejected"], 0)
                        self.assertEqual(values["other_stay_disclosure_rejected"], 0)
                        self.assertEqual(values["unreported_issue_rejected"], 75)
                    n_cases += 1
                if n == 3:
                    self.assertEqual(tasks, (w.BEDS,))
                    for t in (w.REG, w.HISTORY):
                        with self.assertRaisesRegex(ValueError, "unplanned_task"):
                            w.evaluate(c, w.NURSE, task=t)
                self.assertTrue(
                    all(action in ("read", "search") for _, action in c.calls)
                )
        self.assertEqual(n_cases, 16)

    def test_unexpected_grants_or_role_fail_before_read(self):
        c = self.setup_site()
        for grant in ("create", "write", "delete", "read"):
            bad = rights()
            bad[w.MOVE][grant] = int(grant != "read")
            with (
                patch.object(w.Clone, "rpc", return_value=bad),
                self.assertRaisesRegex(ValueError, "unexpected_nurse_rights"),
            ):
                w.evaluate(c, w.NURSE, task=w.HISTORY)
        with self.assertRaisesRegex(ValueError, "unplanned_task"):
            w.evaluate(c, w.NURSE, task=w.BEDS)
        self.assertFalse(c.calls)

    def test_independent_failures(self):
        with patch.object(w.Clone, "rpc", return_value=rights()):
            c = self.setup_site()
            item = next(r for r in c.data[w.STAY] if r["name"] == w.scenario(1)["stay"])
            item["admission_type"] = "routine"
            report = w.evaluate(c, w.NURSE, task=w.REG)
            self.assertFalse(report["api_matches_independent_sql"])
            self.assertFalse(report["target_full_credit"])
            self.assertEqual(c.matched_input["control_points"][w.REG]["target"], 75)
            c.data[w.MOVE] = [
                r for r in c.data[w.MOVE] if r["registration"] != item["id"]
            ]
            with self.assertRaisesRegex(ValueError, "transfer_count"):
                w.evaluate(c, w.NURSE, task=w.HISTORY)
            c.data[w.BED] = [r for r in c.data[w.BED] if r["state"] != "free"]
            with self.assertRaisesRegex(ValueError, "ward_inventory"):
                w.evaluate(c, w.base.ROLE, task=w.BEDS)
            c = self.setup_site()
            c.connection.execute("UPDATE gnuhealth_bed_transfer SET bed_to=bed_from")
            with self.assertRaisesRegex(ValueError, "installed_chain"):
                w.evaluate(c, w.NURSE, task=w.HISTORY)

    def test_change_after_read_cannot_pass(self):
        from pilot.api_gnu_scenarios import attempt

        c = self.setup_site()
        c.unavailable = {}
        with (
            patch.object(w.Clone, "rpc", return_value=rights()),
            patch.object(c, "protected", side_effect=["old", "changed"]),
            patch("builtins.print"),
            self.assertRaisesRegex(RuntimeError, "changed_protection"),
        ):
            attempt(
                c,
                next(iter(w.PLAN)),
                w.BEDS,
                w.partial(w.evaluate, task=w.BEDS),
                "old",
                roles=w.ROLES,
            )

    def test_grid_rejects_omission_and_counts_only_passes(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import Mock

        def fake(project, evidence, site, *, work, **kwargs):
            return [
                {
                    "site": site,
                    "task": k,
                    "status": "api_mismatch" if i == 1 else "api_pass",
                }
                for i, k in enumerate(work)
            ]

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(w, "one_site", side_effect=fake),
            patch("builtins.print"),
        ):
            track = Mock()
            self.assertEqual(w.run(None, Path(tmp), track), 1)
            self.assertEqual(
                track.call_args.kwargs["m"],
                {"checked": 16, "api_passed": 11, "all_planned": 2},
            )
        with (
            patch.object(w, "one_site", return_value=[]),
            patch("builtins.print"),
            self.assertRaisesRegex(ValueError, "grid_mismatch"),
        ):
            w.run(None, None, Mock())
