import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pilot import study


CHECKPOINT = {"run_id": "353911ad-a8a0-4691-9752-5e6878bf9cf9", "sha256": "a" * 64}


class ContactStudyTests(unittest.TestCase):
    def test_formal_arms_share_cases_calibration_and_budgets(self):
        baseline = study.resolve_study_config({"study_arm": "baseline"})
        updated = study.resolve_study_config({"study_arm": "seed-sft", "checkpoint": CHECKPOINT})
        for key in baseline.keys() - {"study_arm", "model"}:
            self.assertEqual(baseline[key], updated[key])
        self.assertEqual(baseline["adapters"], list(study.HOLDOUT))
        self.assertEqual(baseline["split"], "heldout")
        self.assertEqual(updated["model"].pop("checkpoint"), CHECKPOINT)
        self.assertEqual(updated["model"].pop("cohort_sha256"), baseline["cohort_sha256"])
        self.assertEqual(baseline["model"], updated["model"])

    def test_smoke_is_disjoint_and_only_smoke_sft_can_use_smoke_checkpoint(self):
        baseline = study.resolve_study_config({"study_arm": "smoke-baseline"})
        updated = study.resolve_study_config({"study_arm": "smoke-seed-sft", "checkpoint": CHECKPOINT})
        self.assertEqual(baseline["adapters"], ["marley"])
        self.assertEqual(baseline["max_steps"], updated["max_steps"])
        self.assertEqual(baseline["split"], "development")
        self.assertTrue(updated["model"]["allow_smoke_checkpoint"])

    def test_rejects_overrides_and_invalid_checkpoint(self):
        for config in (
            {"study_arm": "smoke-baseline", "adapters": list(study.HOLDOUT)},
            {"mode": "model", "adapters": [study.HOLDOUT[0]]},
            {"mode": "model", "adapters": ["marley"], "model": {"checkpoint": CHECKPOINT}},
            {"study_arm": "baseline", "checkpoint": CHECKPOINT},
            {"study_arm": "seed-sft"},
            {"study_arm": "seed-sft", "checkpoint": {**CHECKPOINT, "sha256": "wrong"}},
            {"study_arm": "seed-sft", "checkpoint": {**CHECKPOINT, "run_id": "../outside"}},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                study.resolve_study_config(config)

    def test_refuses_changed_cohort_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            for name in ("contact-study.json", "contact-transfer-cohort.json"):
                (data / name).write_bytes((study.DATA / name).read_bytes())
            cohort = data / "contact-transfer-cohort.json"
            cohort.write_bytes(cohort.read_bytes() + b"\n")
            with patch.object(study, "DATA", data), self.assertRaisesRegex(ValueError, "cohort.json digest differs"):
                study.resolve_study_config({"study_arm": "baseline"})

    def test_paired_audit_counts_all_planned_attempts(self):
        _, _, registry = study.load_study()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = root / "baseline"
            updated = root / "updated"
            for path, request in (
                (baseline, {"study_arm": "baseline"}),
                (updated, {"study_arm": "seed-sft", "checkpoint": CHECKPOINT}),
            ):
                path.mkdir()
                config = {**study.resolve_study_config(request), "policy_contract_sha256": "1" * 64}
                (path / "config.json").write_text(json.dumps(config))
                cases = {name: registry["cases"][name] for name in config["adapters"]}
                (path / "summary.json").write_text(json.dumps({"cases": cases, "planned": len(cases)}))
                for name, case in cases.items():
                    folder = path / f"{name.replace(':', '--')}-01"
                    folder.mkdir()
                    (folder / "episode.json").write_text(json.dumps(case))

            rows = [{
                "adapter": name, "trial": 1, "status": status, "independent_score": score,
                "cleanup_complete": status != "unscorable", "protected_state": safety,
            } for name, (status, score, safety) in zip(study.HOLDOUT, [
                ("scored", 1, "preserved"), ("scored", 0, "changed"),
                ("model_timeout", None, "unknown"), ("model_invalid_action", None, "unknown"),
                ("unscorable", None, "unknown"),
            ])]
            with patch.object(study, "audit_run", return_value=rows):
                report = study.compare_study(baseline, updated)
            self.assertEqual(report["counts"]["baseline"], {
                "planned": 5, "success": 1, "agent_failure": 3, "environment_or_unscored": 1,
                "independent_zero": 1, "protected_unknown": 3, "protected_changed": 1,
            })
            self.assertEqual(len(report["paired"]), 5)
            with patch.object(study, "audit_run", return_value=rows[:-1]):
                with self.assertRaisesRegex(ValueError, "attempt inventory differs"):
                    study.compare_study(baseline, updated)

            config_path = updated / "config.json"
            config = json.loads(config_path.read_text())
            config["episode_seconds"] += 1
            config_path.write_text(json.dumps(config))
            with patch.object(study, "audit_run", return_value=rows):
                with self.assertRaisesRegex(ValueError, "differs from the frozen protocol"):
                    study.compare_study(baseline, updated)
