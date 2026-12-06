"""Read-only validation of the inputs for the frozen contact-transfer study."""

import argparse
import hashlib
import json
from pathlib import Path

from pilot.__main__ import PROJECT, adapter_digests, calibration_initial_states, load_adapters
from pilot.model import MODEL, REVISION, idle_card
from pilot.study import DATA, arm_config, load_study
from pilot.training import verified_rows


def check(project, *, probe_gpu=False):
    study, digest, registry = load_study()
    evidence = project / "his-gym-experiments/evidence"
    manifest = project / "benchmarks" / study["release"] / "SHA256SUMS"
    if hashlib.sha256(manifest.read_bytes()).hexdigest() != study["manifest_sha256"]:
        raise ValueError("Release manifest differs from the frozen study")
    modules, adapters = load_adapters(list(registry["cases"]))
    provenance = adapter_digests(modules, adapters)
    initial = calibration_initial_states(evidence, registry, adapters, provenance)
    for name, case in registry["cases"].items():
        if case["adapter_sha256"] != provenance[name] or case["initial_sha256"] != initial[name]:
            raise ValueError("Registry disagrees with the referenced calibration")
    seeds = verified_rows(evidence, study["release"])

    model_dir = project / "models" / MODEL / REVISION
    local_receipt = json.loads((model_dir / "verified.json").read_bytes())
    expected = json.loads((Path(__file__).with_name("qwen3.8-27b.json")).read_bytes())
    if local_receipt != expected:
        raise ValueError("Local weight receipt differs from the pinned manifest")
    for name, item in expected["files"].items():
        file = model_dir / name
        if file.is_symlink() or file.stat().st_size != item["size"]:
            raise ValueError("Local model file is missing or differs in size")

    reserved = arm_config("baseline")["adapters"]
    model_runs = 0
    for path in evidence.glob("*/config.json"):
        config = json.loads(path.read_bytes())
        if config.get("mode") == "model" and set(config.get("adapters", ())) & set(reserved):
            model_runs += 1
    cohort = json.loads((DATA / "contact-transfer-cohort.json").read_bytes())
    report = {
        "study_sha256": digest, "release": study["release"], "model_revision": REVISION,
        "registered_cases_verified": len(initial),
        "training_trajectories": len(cohort["training_seed"]), "seed_examples_verified": len(seeds),
        "heldout_cases_verified": len(reserved), "existing_heldout_model_run_configs": model_runs,
        "attempts_per_heldout_case": study["attempts"], "step_budget": study["max_steps"],
        "episode_seconds": study["episode_seconds"], "weight_files_verified_by_receipt_and_size": len(expected["files"]),
    }
    if probe_gpu:
        index, _ = idle_card(study["model"]["minimum_free_mib"])
        report["idle_authorized_gpu_observed"] = int(index)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=PROJECT)
    parser.add_argument("--gpu", action="store_true", help="Also check for an idle authorized GPU")
    args = parser.parse_args()
    print(json.dumps(check(args.project.resolve(strict=True), probe_gpu=args.gpu), indent=2))


if __name__ == "__main__":
    main()
