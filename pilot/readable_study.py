"""Evaluate all frozen contact-learning arms on the same readable native GUI."""
from dataclasses import dataclass
import json
from uuid import UUID

from . import training
from .marley import GUI_REVISION
from .model import QwenPolicy
from .runner import write_json
from .site_study import evaluate_groups
from .study import HOLDOUT, load_study, require, validate_checkpoint
from tools.audit_gui_runs import read_json
from tools.audit_marley_render import certify_render

ARMS = ("baseline", "seed-sft", "static-control", "feedback")
METHOD = "readable-native-contact-feedback-v1"


@dataclass(frozen=True)
class Case:
    name: str
    case_id: str


def training_lineage(output, checkpoints, study, rollout):
    require(set(checkpoints) == set(ARMS[1:]), "All three trained checkpoints are required")
    for checkpoint in checkpoints.values():
        validate_checkpoint(checkpoint)
    require(len({p["run_id"] for p in checkpoints.values()}) == 3
            and len({p["sha256"] for p in checkpoints.values()}) == 3, "Checkpoint identities overlap")
    seed = checkpoints["seed-sft"]
    training.verify_full_seed(output, seed, study["release"])
    selection = read_json(output / rollout / "feedback-selection.json")
    require(selection["status"] == "ready" and selection["rollout_run_id"] == rollout
            and selection["seed_checkpoint"] == seed and selection["eligible_episodes"] > 0
            and selection["feedback_examples"] > 0, "Positive feedback evidence differs")
    budget = study["continuation_training"]
    for arm in ("static-control", "feedback"):
        p = checkpoints[arm]
        record = read_json(output / p["run_id"] / "summary.json")
        schedule = record["continuation"]
        expected_feedback_steps = budget["updates"] // 2 if arm == "feedback" else 0
        expected = {"arm": arm, "seed_checkpoint": seed, "rollout_run_id": rollout,
                    "feedback_sha256": selection["feedback_sha256"], "updates": budget["updates"],
                    "seed": study["seed"], "learning_rate": budget["learning_rate"],
                    "schedule": "alternating-v1", "feedback_updates": expected_feedback_steps,
                    "seed_updates": budget["updates"] - expected_feedback_steps}
        require(schedule == expected and record["feedback_selection"] == selection
                and record["status"] == "complete" and record["checkpoint_sha256"] == p["sha256"]
                and record["weights_changed"] and record["reload_equal"], "Continuation arms do not match")
    return {"seed_checkpoint": seed, "feedback_run": rollout, "selection_sha256": selection["feedback_sha256"],
            "eligible_episodes": selection["eligible_episodes"], "feedback_examples": selection["feedback_examples"],
            "additional_updates": budget["updates"], "feedback_updates": budget["updates"] // 2,
            "learning_rate": budget["learning_rate"]}


def run(project, output, evidence, config, emit, load_adapters, adapter_digests, calibration_initial_states):
    study, study_sha, old_registry = load_study()
    reference, rollout = config["reference_run"], config["rollout_run"]
    checkpoints = config["checkpoints"]
    require(set(config) == {"mode","release","manifest_sha256","reference_run","rollout_run","checkpoints"}
            and config["mode"] == "readable_transfer" and config["release"] == study["release"]
            and config["manifest_sha256"] == study["manifest_sha256"]
            and all(str(UUID(r)) == r for r in (reference,rollout)), "Readability comparison settings differ")
    print(f"readable_study={METHOD} arms={','.join(ARMS)} cases={len(HOLDOUT)} steps={study['max_steps']}", flush=True)
    emit(phase="preflight", step=0, of=3, unit="checks")
    lineage = training_lineage(output, checkpoints, study, rollout)
    names = list(HOLDOUT)
    modules, factories = load_adapters(names)
    shas = adapter_digests(modules, names)
    initial = calibration_initial_states(output, {"release":study["release"], "calibration_run":reference},
                                         factories, shas)
    cases = []
    for name in names:
        old = old_registry["cases"][name]
        require(initial[name] == old["initial_sha256"] and shas[name] != old["adapter_sha256"]
                and factories[name].case_id == old["case_id"] + "-" + GUI_REVISION,
                "Original held-out task, role or native restore differs")
        cases.append(Case(name, factories[name].case_id))
    render = certify_render(project, output / reference, names)
    emit(step=1)
    policy = QwenPolicy(project, study["model"], study["seed"])
    base = policy.model.lm_head
    heads = {"baseline": base}
    emit(step=2)
    for arm in ARMS[1:]:
        policy.model.lm_head = base
        heads[arm] = training.load_checkpoint(policy, output, checkpoints[arm], study["release"], expected_arm=arm)
    policy.model.lm_head = base
    common = {"mode":"model", "release":study["release"], "adapters":names, "split":"heldout-cjk-v1",
              "attempts":study["attempts"], "seed":study["seed"], "max_steps":study["max_steps"],
              "episode_seconds":study["episode_seconds"], "max_new_tokens":study["model"]["max_new_tokens"],
              "adapter_source_sha256":shas, "initial_sha256":initial, "reference_run":reference}
    policies = {arm:{"checkpoint_sha256":None if arm=="baseline" else checkpoints[arm]["sha256"]} for arm in ARMS}
    write_json(evidence / "config.json", {**config, "method":METHOD, "study_sha256":study_sha, "common":common,
                                         "lineage":lineage, "render_calibration":render})
    emit(step=3)

    def activate(arm):
        policy.model.lm_head = heads[arm]

    results = evaluate_groups(project, evidence, common, cases, lambda c: c.name, factories,
                              policy, policies, activate, emit)
    comparison = {"method":METHOD, "lineage":lineage, "render_calibration":render,
                  "checkpoints":checkpoints, "arms":results}
    write_json(evidence / "comparison.json", comparison)
    emit(step=len(ARMS)+1, m={arm.replace("-","_")+"_success":r["success"] for arm,r in results.items()})
    print("READABLE_SUMMARY "+json.dumps({a:{k:v for k,v in r.items() if k!="by_case"}
                                         for a,r in results.items()}), flush=True)
    return 0 if all(r["independent_scores"] == len(cases) and r["cleanup"] == len(cases)
                    for r in results.values()) else 1
