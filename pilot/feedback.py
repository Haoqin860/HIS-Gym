"""Select private, independently verified development actions for round two."""
import hashlib
import json
from pathlib import Path

from .study import load_study, resolve_study_config
from .training import COHORT_SHA, verify_full_seed
from tools.audit_gui_runs import audit_run, json_lines, read_json, require
from tools.build_seed_data import RUN_ID, examples


DATA = Path(__file__).with_name("data")


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _pinned(name, digest):
    raw = (DATA / name).read_bytes()
    require(_digest(raw) == digest, "feedback inventory digest differs")
    return json.loads(raw)


def select_feedback(output_root, rollout_run_id, seed_checkpoint, release):
    """Return training rows and a content-bound receipt without exporting raw fields."""
    try:
        return _select_feedback(output_root, rollout_run_id, seed_checkpoint, release)
    except Exception:
        raise RuntimeError("Development feedback evidence failed verification") from None


def _select_feedback(output_root, rollout_run_id, seed_checkpoint, release):
    require(isinstance(rollout_run_id, str) and RUN_ID.fullmatch(rollout_run_id),
            "invalid feedback run ID")
    verify_full_seed(output_root, seed_checkpoint, release)
    cohort = _pinned("contact-transfer-cohort.json", COHORT_SHA)
    study, _, registry = load_study()
    require(cohort["release"] == registry["release"] == release, "feedback release differs")
    seeds = {row["adapter"]: row for row in cohort["training_seed"]}
    calibrated = {name: registry["cases"][name] for name in seeds}
    run = output_root / rollout_run_id
    require(not run.is_symlink() and run.stat().st_mode & 0o077 == 0,
            "feedback run evidence is not private")
    config = read_json(run / "config.json")
    summary = read_json(run / "summary.json")
    model = config["model"]
    expected = resolve_study_config({"study_arm": "feedback-rollout", "checkpoint": seed_checkpoint})
    require(all(config.get(key) == value for key, value in expected.items()),
            "development rollout differs from the frozen study")
    require(config["mode"] == summary["mode"] == "model"
            and config["release"] == summary["release"] == release
            and config["split"] == "development" and config["study_arm"] == "feedback-rollout"
            and model["checkpoint"] == seed_checkpoint
            and model.get("checkpoint_arm", "seed-sft") == "seed-sft"
            and model["cohort_sha256"] == COHORT_SHA
            and model.get("allow_smoke_checkpoint", False) is False,
            "feedback model lineage or split differs")
    require(len(config["adapters"]) == len(seeds) and set(config["adapters"]) == set(seeds)
            and set(summary["cases"]) == set(seeds)
            and config["calibration_runs"] == {name: row["calibration_run"] for name, row in calibrated.items()}
            and config["adapter_source_sha256"] == {name: row["adapter_sha256"] for name, row in calibrated.items()},
            "feedback adapter or calibration inventory differs")
    for name, case in summary["cases"].items():
        require(all(case[key] == calibrated[name][key] for key in
                    ("case_id", "initial_sha256", "adapter_sha256"))
                and all(seeds[name][key] == case[key] for key in ("case_id", "initial_sha256")),
                "feedback case does not match its calibrated fixture")

    metrics = audit_run(run)
    require(type(config["attempts"]) is int and config["attempts"] > 0
            and summary["planned"] == len(seeds) * config["attempts"]
            and len(metrics) == summary["planned"], "feedback sampling is incomplete")
    exports_raw = (run / "rollouts.jsonl").read_bytes()
    exports = {row["episode"]: row for row in json_lines(exports_raw)}
    rows, eligible = [], []
    for row in metrics:
        if not (row["exported"] and row["status"] == "scored"
                and row["score"] == row["independent_score"] == 1
                and row["cleanup_complete"] is True and row["protected_state"] == "preserved"
                and row["gui_actions"] > 0):
            continue
        name = row["adapter"]
        directory = f"{name.replace(':', '--')}-{row['trial']:02d}"
        folder = run / directory
        export = exports[directory]
        require(export["source"] == "model" and export["split"] == "development"
                and export["initial_sha256"] == seeds[name]["initial_sha256"]
                and isinstance(export.get("episode_sha256"), str),
                "eligible export provenance differs")
        trace = (folder / "steps.jsonl").read_bytes()
        require(_digest(trace) == export["trace_sha256"], "feedback trace changed after audit")
        action_rows = list(examples(folder, json_lines(trace), {
            "case_id": seeds[name]["case_id"], "reference_run": rollout_run_id,
        }))
        require(action_rows, "eligible export contains no model actions")
        rows.extend(action_rows)
        eligible.append(directory)
    receipt = {
        "status": "ready" if rows else "insufficient_feedback",
        "release": release, "cohort_sha256": COHORT_SHA, "registry_sha256": study["registry_sha256"],
        "seed_checkpoint": seed_checkpoint, "rollout_run_id": rollout_run_id,
        "sampling_complete": True, "sampled_episodes": len(metrics),
        "eligible_episodes": len(eligible), "feedback_examples": len(rows),
        "exports_sha256": _digest(exports_raw),
    }
    selection = {"receipt": receipt, "episodes": eligible, "rows": rows}
    receipt["feedback_sha256"] = _digest(json.dumps(
        selection, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode())
    return rows, receipt
