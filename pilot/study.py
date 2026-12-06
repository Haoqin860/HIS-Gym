"""Frozen first contact-transfer study and its paired evidence audit."""

import argparse
import hashlib
import json
import re
from pathlib import Path
from uuid import UUID

from tools.audit_gui_runs import audit_run

DATA = Path(__file__).with_name("data")
HOLDOUT = tuple(f"marley:p{site:02d}-contact" for site in range(2, 7))
CONTINUATION_ARMS = ("static-control", "feedback")
CHECKPOINT_ARMS = {"seed-sft", "smoke-seed-sft", "feedback-rollout", *CONTINUATION_ARMS}
ARMS = {"baseline", "smoke-baseline", *CHECKPOINT_ARMS}
TRAINING_ARMS = {"train-seed", "continue-static-control", "continue-feedback"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load_document(path, expected_digest=None):
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    require(expected_digest is None or digest == expected_digest, f"{path.name} digest differs")
    return json.loads(raw), digest


def load_study():
    study, study_digest = load_document(DATA / "contact-study.json")
    cohort, _ = load_document(DATA / "contact-transfer-cohort.json", study["cohort_sha256"])
    registry, _ = load_document(DATA / "calibration-registry.json", study["registry_sha256"])
    require(study["release"] == registry["release"] == cohort["release"], "study release differs")

    seeds = cohort["training_seed"]
    controls = cohort["training_reward_controls"]
    diagnostics = cohort["diagnostic_only"]
    holdout = cohort["held_out_sites"]
    require(tuple(row["adapter"] for row in holdout) == HOLDOUT, "held-out selectors differ")
    require(len(seeds) == len(controls) == 7, "training inventory differs")
    for seed, control in zip(seeds, controls):
        require(seed["adapter"].partition(":")[0] == "openhospital"
                and seed["adapter"] == control["adapter"]
                and seed["independent_reward"] == 1 and control["independent_reward"] == 0
                and seed["episode"] != control["episode"], "invalid training positive or control")
    for field in ("adapter", "case_id", "initial_sha256"):
        seen = {row[field] for row in seeds + diagnostics + holdout}
        require(len(seen) == len(seeds) + len(diagnostics) + len(holdout), f"overlapping study {field}")
    require(study["smoke_adapter"] == "marley"
            and any(row["adapter"] == "marley" for row in diagnostics), "invalid smoke case")
    for row in seeds + controls + diagnostics + holdout:
        record = registry["cases"][row["adapter"]]
        require(all(row[field] == record[field] for field in ("case_id", "initial_sha256")),
                "cohort case differs from registry")
        run = registry["calibration_runs"][row["adapter"]]
        require(run == record["calibration_run"], "inconsistent runtime calibration in registry")
        if "reference_run" in row:
            require(str(UUID(row["reference_run"])) == row["reference_run"],
                    "invalid sealed seed reference run")
    return study, study_digest, registry


def validate_checkpoint(checkpoint):
    require(isinstance(checkpoint, dict) and set(checkpoint) == {"run_id", "sha256"},
            "checkpoint must identify an exact run and SHA-256")
    run_id = checkpoint["run_id"]
    digest = checkpoint["sha256"]
    require(isinstance(run_id, str) and str(UUID(run_id)) == run_id
            and isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest),
            "invalid checkpoint run ID or SHA-256")


def resolve_study_config(config):
    """Expand a study arm and reject overrides of its frozen parameters."""
    if "study_arm" not in config:
        if config.get("mode") == "model":
            require(not set(config.get("adapters", ())).intersection(HOLDOUT),
                    "held-out cases require a formal contact study arm")
            require("checkpoint" not in config.get("model", {}),
                    "updated checkpoints require a contact study arm")
        return config
    arm = config["study_arm"]
    require(isinstance(arm, str) and arm in ARMS | TRAINING_ARMS, "unknown contact study arm")
    if arm in TRAINING_ARMS:
        return training_config(config)
    sft = arm in CHECKPOINT_ARMS
    allowed = {"study_arm", "checkpoint"} if sft else {"study_arm"}
    require(set(config) == allowed, "study arms only accept their declared checkpoint selection")
    checkpoint = config.get("checkpoint")
    if sft:
        validate_checkpoint(checkpoint)
    return arm_config(arm, checkpoint)


def training_config(request):
    arm = request["study_arm"]
    study, digest, _ = load_study()
    config = {key: study[key] for key in ("release", "manifest_sha256", "cohort_sha256", "seed", "model")}
    config.update(study_arm=arm, study_sha256=digest)
    if arm == "train-seed":
        require(set(request) == {"study_arm"}, "seed training schedule is frozen")
        return {**config, "mode": "train", "training": dict(study["seed_training"])}
    require(set(request) == {"study_arm", "checkpoint", "rollout_run_id"},
            "continuation requires the seed checkpoint and one development rollout run")
    validate_checkpoint(request["checkpoint"])
    rollout = request["rollout_run_id"]
    require(isinstance(rollout, str) and str(UUID(rollout)) == rollout, "invalid feedback rollout run")
    return {**config, "mode": "continue_train", "training": {
        **study["continuation_training"], "arm": arm.removeprefix("continue-"),
        "seed_checkpoint": dict(request["checkpoint"]), "rollout_run_id": rollout,
    }}


def arm_config(arm, checkpoint=None):
    smoke = arm.startswith("smoke-")
    study, study_digest, registry = load_study()
    feedback_rollout = arm == "feedback-rollout"
    if feedback_rollout:
        cohort, _ = load_document(DATA / "contact-transfer-cohort.json", study["cohort_sha256"])
        names = [row["adapter"] for row in cohort["training_seed"]]
    else:
        names = [study["smoke_adapter"]] if smoke else list(HOLDOUT)
    effective = {key: study[key] for key in (
        "release", "manifest_sha256", "cohort_sha256", "attempts", "seed", "episode_seconds"
    )}
    model = dict(study["model"])
    if arm in CHECKPOINT_ARMS:
        model["cohort_sha256"] = study["cohort_sha256"]
        if checkpoint is not None:
            model["checkpoint"] = dict(checkpoint)
        if smoke:
            model["allow_smoke_checkpoint"] = True
        if arm in CONTINUATION_ARMS:
            model["checkpoint_arm"] = arm
    effective.update(
        mode="model", study_arm=arm, study_sha256=study_digest, adapters=names, model=model,
        max_steps=study["smoke_max_steps"] if smoke else study["max_steps"],
        calibration_runs={name: registry["calibration_runs"][name] for name in names},
        split="development" if smoke or feedback_rollout else "heldout",
    )
    return effective


def audit_arm(path, arm, registry):
    config, _ = load_document(path / "config.json")
    request = {"study_arm": arm}
    if arm in CHECKPOINT_ARMS:
        request["checkpoint"] = config["model"].get("checkpoint")
    expected = resolve_study_config(request)
    require(all(config.get(key) == value for key, value in expected.items()),
            f"{arm} evidence config differs from the frozen protocol")
    summary, _ = load_document(path / "summary.json")
    for selector in expected["adapters"]:
        calibrated = registry["cases"][selector]
        case = summary["cases"][selector]
        require(all(case[key] == calibrated[key] for key in ("case_id", "initial_sha256", "adapter_sha256")),
                f"{arm} summary case differs from calibration")
    planned = {(name, trial) for name in expected["adapters"] for trial in range(1, expected["attempts"] + 1)}
    rows = audit_run(path)
    indexed = {(row["adapter"], row["trial"]): row for row in rows}
    require(set(indexed) == planned and len(rows) == len(planned) == summary["planned"],
            f"{arm} attempt inventory differs from the frozen plan")
    metrics = {}
    for key, row in indexed.items():
        name, trial = key
        folder = path / f"{name.replace(':', '--')}-{trial:02d}"
        episode, _ = load_document(folder / "episode.json")
        status = row["status"]
        independent = row["independent_score"]
        if status == "scored":
            require(row["cleanup_complete"] is True, "scored attempt has incomplete cleanup")
            outcome = "success" if independent == 1 else "agent_failure"
        elif status in {"model_step_budget", "model_invalid_action", "model_timeout"}:
            outcome = "agent_failure"
        else:
            outcome = "environment_or_unscored"
        if outcome != "environment_or_unscored":
            require(episode["initial_sha256"] == registry["cases"][name]["initial_sha256"],
                    "classified attempt starts from a different fixture")
        metrics[key] = {
            "outcome": outcome, "independent_score": independent,
            "protected_state": row["protected_state"], "gui_actions": row.get("gui_actions"),
            "episode_seconds": row.get("episode_seconds"), "model_seconds": row.get("model_seconds"),
            "generated_tokens": row.get("generated_tokens"),
        }
    return metrics


def continuation_lineage(evidence, arm):
    run_config, _ = load_document(evidence / "config.json")
    checkpoint = run_config["model"]["checkpoint"]
    validate_checkpoint(checkpoint)
    checkpoint_run = evidence.parent / checkpoint["run_id"]
    saved = checkpoint_run / "checkpoint.safetensors"
    receipt, _ = load_document(checkpoint_run / "summary.json")
    require(not checkpoint_run.is_symlink() and not saved.is_symlink()
            and hashlib.sha256(saved.read_bytes()).hexdigest() == checkpoint["sha256"]
            and receipt.get("checkpoint_sha256") == checkpoint["sha256"]
            and receipt.get("mode") == "continue_train" and receipt.get("status") == "complete",
            "continuation checkpoint lacks a completed receipt")
    continuation = receipt["continuation"]
    require(continuation["arm"] == arm
            and receipt["feedback_selection"]["feedback_sha256"] == continuation["feedback_sha256"],
            "continuation feedback lineage differs")
    return {key: continuation[key] for key in (
        "seed_checkpoint", "rollout_run_id", "feedback_sha256", "updates", "seed",
        "learning_rate", "schedule",
    )}


def compare_study(baseline, seed_sft, *, continuation=False):
    """Audit matched formal arms over all planned attempts."""
    _, _, registry = load_study()
    inputs = (Path(baseline), Path(seed_sft))
    names = CONTINUATION_ARMS if continuation else ("baseline", "seed-sft")
    configs = [load_document(path / "config.json")[0] for path in inputs]
    contract = configs[0].get("policy_contract_sha256")
    require(isinstance(contract, str) and re.fullmatch(r"[a-f0-9]{64}", contract)
            and configs[1].get("policy_contract_sha256") == contract,
            "formal arms must use the same model and scoring implementation")
    arms = {name: audit_arm(path, name, registry) for name, path in zip(names, inputs)}
    if continuation:
        control, updated = (continuation_lineage(path, name) for name, path in zip(names, inputs))
        require(control == updated, "continuation arms differ in their parent, evidence, or update schedule")
    counts = {}
    for arm, rows in arms.items():
        counts[arm] = {
            "planned": len(rows),
            **{outcome: sum(row["outcome"] == outcome for row in rows.values())
               for outcome in ("success", "agent_failure", "environment_or_unscored")},
            "independent_zero": sum(row["independent_score"] == 0 for row in rows.values()),
            "protected_unknown": sum(row["protected_state"] == "unknown" for row in rows.values()),
            "protected_changed": sum(row["protected_state"] == "changed" for row in rows.values()),
        }
    return {
        "counts": counts,
        "paired": [{"adapter": name, "trial": trial, **{arm: rows[name, trial] for arm, rows in arms.items()}}
                   for name, trial in sorted(arms[names[0]])],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true", help="validate and print the frozen arm plans")
    parser.add_argument("--continuation", action="store_true", help="compare fixed-seed and new-feedback arms")
    parser.add_argument("baseline", type=Path, nargs="?")
    parser.add_argument("seed_sft", type=Path, nargs="?")
    args = parser.parse_args()
    if args.prepare and args.baseline is None and args.seed_sft is None:
        result = {arm: {
            "checkpoint_required": arm in CHECKPOINT_ARMS,
            "planned_config": arm_config(arm),
        } for arm in sorted(ARMS)}
        result["train-seed"] = {"planned_config": training_config({"study_arm": "train-seed"})}
        study, _, _ = load_study()
        for arm in CONTINUATION_ARMS:
            result[f"continue-{arm}"] = {
                "checkpoint_required": True, "development_rollout_required": True,
                "updates": study["continuation_training"]["updates"],
            }
    elif not args.prepare and args.baseline is not None and args.seed_sft is not None:
        result = compare_study(args.baseline, args.seed_sft, continuation=args.continuation)
    else:
        parser.error("provide --prepare or evidence directories for both formal arms")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
