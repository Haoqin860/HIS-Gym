"""Paired GUI re-evaluation of the immutable policy after changing only the observation time."""

import json
from uuid import UUID

from .marley import SCORE_REVISION
from .model import REVISION
from .readout_study import BUDGET, EVALUATION, METHOD as FIT_METHOD, Policy, evaluation_name
from .runner import write_json
from .site_study import evaluate_groups
from .study import load_study, require, validate_checkpoint
from tools.audit_gui_runs import read_json
from tools.audit_marley_render import certify_render


METHOD = "stored-gui-action-readout-persistence-v2"


def run(
    project, output, evidence, config, emit, load_adapters, adapter_digests, calibration_initial_states
):
    study, study_sha, _ = load_study()
    reference = config["test_reference_run"]
    checkpoint = config["checkpoint"]
    validate_checkpoint(checkpoint)
    require(
        set(config) == {"mode", "release", "manifest_sha256", "test_reference_run", "checkpoint"}
        and config["mode"] == "action_readout_retest"
        and str(UUID(reference)) == reference
        and config["release"] == study["release"]
        and config["manifest_sha256"] == study["manifest_sha256"],
        "Stored readout evaluation settings differ",
    )
    emit(phase="preflight", step=0, of=3, unit="checks")
    previous = output / checkpoint["run_id"]
    parent = read_json(previous / "config.json")
    parent_result = read_json(previous / "comparison.json")
    training = read_json(previous / "checkpoint.json")
    names = [evaluation_name(c) for c in EVALUATION]
    common = dict(parent["common"])
    require(
        parent["protocol"] == parent_result["protocol"] == FIT_METHOD
        and training == parent["training"] == parent_result["training"]
        and training["checkpoint_sha256"] == checkpoint["sha256"]
        and training["reload_equal"]
        and training["examples"] == 24
        and training["source_trajectories"] == 4
        and training["model_revision"] == REVISION
        and common["adapters"] == names
        and common["seed"] == study["seed"]
        and common["attempts"] == 1
        and common["max_steps"] == BUDGET
        and common["episode_seconds"] == study["episode_seconds"]
        and parent["study_sha256"] == study_sha
        and parent["release"] == study["release"]
        and all(
            a["planned"] == a["independent_scores"] == len(names) for a in parent_result["arms"].values()
        ),
        "The previous trained checkpoint and evaluation must be complete",
    )
    modules, factories = load_adapters(names)
    shas = adapter_digests(modules, names)
    initial = calibration_initial_states(
        output, {"release": study["release"], "calibration_run": reference}, factories, shas
    )
    require(
        initial == common["initial_sha256"]
        and all(common["adapter_source_sha256"][n] != shas[n] for n in names),
        "Expected identical native initial states and the versioned scorer",
    )
    render = certify_render(project, output / reference, names)
    require(render["score_revision"] == SCORE_REVISION, "Incorrect terminal observation protocol")
    emit(step=1)
    policy = Policy(project, study["model"], study["seed"])
    from .action_readout import Readout

    emit(step=2)
    policy.head = Readout.load(previous / "action-readout.npz", checkpoint["sha256"])
    policy.action_decisions, policy.abstentions = 0, 0
    common.update(reference_run=reference, adapter_source_sha256=shas, score_revision=SCORE_REVISION)
    arms = {
        "frozen": {"checkpoint_sha256": None},
        "trained-readout": {"checkpoint_sha256": checkpoint["sha256"]},
    }
    write_json(
        evidence / "config.json",
        {
            **config,
            "protocol": METHOD,
            "common": common,
            "training": training,
            "study_sha256": study_sha,
            "render": render,
        },
    )
    print(
        "stored_readout "
        + json.dumps(
            {
                "checkpoint_sha256": checkpoint["sha256"],
                "training_updates_in_this_run": 0,
                "score_revision": SCORE_REVISION,
                "test_sites": len(names),
            }
        ),
        flush=True,
    )
    emit(step=3)

    def activate(arm):
        policy.use_readout = arm == "trained-readout"

    scores = evaluate_groups(
        project, evidence, common, EVALUATION, evaluation_name, factories, policy, arms, activate, emit
    )
    result = {
        "protocol": METHOD,
        "checkpoint": checkpoint,
        "training": training,
        "render": render,
        "arms": scores,
        "new_training_updates": 0,
        "readout_decisions": policy.action_decisions,
        "abstentions": policy.abstentions,
    }
    write_json(evidence / "comparison.json", result)
    emit(
        step=3,
        m={
            "frozen_success": scores["frozen"]["success"],
            "trained_readout_success": scores["trained-readout"]["success"],
        },
    )
    print(
        "READOUT_RETEST_SUMMARY "
        + json.dumps({arm: {k: v for k, v in r.items() if k != "by_case"} for arm, r in scores.items()}),
        flush=True,
    )
    return 0 if all(r["independent_scores"] == r["cleanup"] == len(names) for r in scores.values()) else 1
