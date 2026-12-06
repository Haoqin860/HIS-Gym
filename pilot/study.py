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
ARMS = {"baseline", "seed-sft", "smoke-baseline", "smoke-seed-sft"}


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
        require(run == record["calibration_run"] == row.get("reference_run", run),
                "cohort reference run differs from registry")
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
    require(isinstance(arm, str) and arm in ARMS, "unknown contact study arm")
    sft = arm.endswith("seed-sft")
    allowed = {"study_arm", "checkpoint"} if sft else {"study_arm"}
    require(set(config) == allowed, "study arms only accept their declared checkpoint selection")
    checkpoint = config.get("checkpoint")
    if sft:
        validate_checkpoint(checkpoint)
    return arm_config(arm, checkpoint)


def arm_config(arm, checkpoint=None):
    smoke = arm.startswith("smoke-")
    study, study_digest, registry = load_study()
    names = [study["smoke_adapter"]] if smoke else list(HOLDOUT)
    effective = {key: study[key] for key in (
        "release", "manifest_sha256", "cohort_sha256", "attempts", "seed", "episode_seconds"
    )}
    model = dict(study["model"])
    if arm.endswith("seed-sft"):
        model["cohort_sha256"] = study["cohort_sha256"]
        if checkpoint is not None:
            model["checkpoint"] = dict(checkpoint)
        if smoke:
            model["allow_smoke_checkpoint"] = True
    effective.update(
        mode="model", study_arm=arm, study_sha256=study_digest, adapters=names, model=model,
        max_steps=study["smoke_max_steps"] if smoke else study["max_steps"],
        calibration_runs={name: registry["calibration_runs"][name] for name in names},
        split="development" if smoke else "heldout",
    )
    return effective


def audit_arm(path, arm, registry):
    config, _ = load_document(path / "config.json")
    request = {"study_arm": arm}
    if arm == "seed-sft":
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
            "protected_state": row["protected_state"],
        }
    return metrics


def compare_study(baseline, seed_sft):
    """Audit completed formal arms and return counts over all planned attempts."""
    _, _, registry = load_study()
    arms = {
        "baseline": audit_arm(Path(baseline), "baseline", registry),
        "seed-sft": audit_arm(Path(seed_sft), "seed-sft", registry),
    }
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
                   for name, trial in sorted(arms["baseline"])],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true", help="validate and print the frozen arm plans")
    parser.add_argument("baseline", type=Path, nargs="?")
    parser.add_argument("seed_sft", type=Path, nargs="?")
    args = parser.parse_args()
    if args.prepare and args.baseline is None and args.seed_sft is None:
        result = {arm: {
            "checkpoint_required": arm.endswith("seed-sft"),
            "planned_config": arm_config(arm),
        } for arm in sorted(ARMS)}
    elif not args.prepare and args.baseline is not None and args.seed_sft is not None:
        result = compare_study(args.baseline, args.seed_sft)
    else:
        parser.error("provide --prepare or evidence directories for both formal arms")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
