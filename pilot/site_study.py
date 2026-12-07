"""Matched native GUI experiment with one target-software demonstration site."""

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import random
import tempfile
from uuid import UUID

from . import training
from .marley import CJK_FONT_SHA, GUI_REVISION
from .marley_site import CASES, PROTOCOL
from .model import MODEL, REVISION, QwenPolicy
from .runner import bounded_episode, export_rollouts, write_json
from .study import load_study, require, validate_checkpoint
from tools.audit_gui_runs import audit_episode, audit_run, json_lines, protected_state, read_json
from tools.build_seed_data import examples
from tools.audit_marley_render import certify_render

ARMS = ("frozen", "source-only", "mixed")
SUPPORT = tuple(c for c in CASES if c.split == "support")
TEST = tuple(c for c in CASES if c.split == "test")
METHOD = "gui-site-mixture-cjk-v2"


def selector(case):
    return "marley_site:" + case.name


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                                     sort_keys=True).encode()).hexdigest()


def support_rows(reference, release, initial):
    summary = read_json(reference / "summary.json")
    require(summary["release"] == release and summary["mode"] == "reference"
            and summary["all_cases_ready"] and summary["planned"] == summary["exported"] == len(CASES) * 3,
            "Reference collection is incomplete")
    require({initial[selector(c)] for c in SUPPORT}.isdisjoint(initial[selector(c)] for c in TEST)
            and len({initial[selector(c)] for c in SUPPORT}) == 1
            and len({initial[selector(c)] for c in TEST}) == len(TEST)
            and len({c.mobile for c in CASES}) == len(CASES), "Sites or requests overlap")
    exported = json_lines((reference / "rollouts.jsonl").read_bytes())
    index = {row["episode"]: row for row in exported}
    require(len(index) == len(exported) == summary["exported"], "Invalid reference export index")
    result = []
    # Only successful GUI traces from the designated support hospital are read.
    for c in SUPPORT:
        name = selector(c)
        directory = name.replace(":", "--") + "-01"
        folder = reference / directory
        episode = read_json(folder / "episode.json")
        require(episode["case_id"] == c.case_id and episode["initial_sha256"] == initial[name]
                and episode["mode"] == "reference" and episode["negative_control"] is False
                and episode["cleanup_complete"] is True and episode["status"] == "scored"
                and episode["score"] == 1, "Support reference is not a verified positive")
        metrics, receipt = audit_episode(folder, episode, index[directory])
        require(metrics["independent_score"] == 1 and protected_state("marley_site", receipt) == "preserved"
                and receipt["reason"] == "contact_corrected" and receipt["integrity"]["target_saved_by_role"]
                and receipt["provenance"]["request_sha256"] == c.request_sha256
                and receipt["provenance"]["gui_revision"] == GUI_REVISION
                and receipt["provenance"]["staged_cjk_font_sha256"] == CJK_FONT_SHA
                and receipt["provenance"]["request_split"] == "support", "Support scorer or task identity differs")
        trace = json_lines((folder / "steps.jsonl").read_bytes())
        require(len(trace) == episode["gui_actions"] + 1 and trace[-1]["action"]["type"] == "finish",
                "Support action inventory differs")
        actions = list(examples(folder, trace, {"case_id": c.case_id, "reference_run": reference.name}))
        require([a["action"]["text"] for a in actions if a["action"]["type"] == "type"] == [c.mobile]
                and all(c.mobile in a["instruction"] for a in actions), "GUI action does not match its request")
        result.extend(actions)
    return result


def mixed_plan(source, support, seed):
    require(len(source) == 56 and support and
            {r["case_id"] for r in source}.isdisjoint(r["case_id"] for r in support),
            "Training inventories overlap or are incomplete")
    source_order = list(source)
    random.Random(seed).shuffle(source_order)
    support_order = training._sample_stream(support, seed + 1)
    return [next(support_order) if i % 2 else row for i, row in enumerate(source_order)]


def store_adapter(evidence, policy, base, head, probe, metadata):
    from safetensors import safe_open
    from safetensors.torch import save_file

    torch = policy.torch
    saved = evidence / "checkpoint.safetensors"
    tmp = saved.with_suffix(".tmp")
    save_file({"a": head.a.detach().cpu(), "b": head.b.detach().cpu()}, str(tmp), metadata=metadata)
    tmp.chmod(0o600)
    os.replace(tmp, saved)
    checksum = hashlib.sha256(saved.read_bytes()).hexdigest()
    reloaded = training._head(torch, base)
    with safe_open(str(saved), framework="pt", device="cpu") as sf, torch.no_grad():
        require(sf.metadata() == metadata and set(sf.keys()) == {"a", "b"}, "Checkpoint metadata differs")
        for key in ("a", "b"):
            original = getattr(head, key)
            tensor = sf.get_tensor(key)
            require(torch.equal(original.cpu(), tensor) and tensor.isfinite().all().item(),
                    "Checkpoint tensor differs")
            getattr(reloaded, key).copy_(tensor)
        expected = head(probe)
        require(not torch.equal(expected, base(probe).float())
                and torch.allclose(reloaded(probe), expected, rtol=1e-6, atol=1e-6),
                "Learning or checkpoint replay failed")
    write_json(evidence / "checkpoint.json", {**metadata, "sha256": checksum, "reload_equal": True})
    return reloaded.requires_grad_(False).eval(), checksum


def summarize_arm(folder, config, episodes, name_of):
    cases = {}
    accepted = []
    for case, directory, report in episodes:
        name = name_of(case)
        initial = config["initial_sha256"][name]
        valid_start = report["initial_sha256"] == initial and report["cleanup_complete"] is True
        ready = bool(valid_start and report["score"] is not None)
        cases[name] = {"case_id": case.case_id, "initial_sha256": initial, "scores": [report["score"]],
                       "adapter_sha256": config["adapter_source_sha256"][name], "ready": ready}
        if ready:
            accepted.append((directory, report))
    summary = {"release": config["release"], "mode": "model", "cases": cases,
               "all_cases_ready": all(c["ready"] for c in cases.values()), "planned": len(config["adapters"]),
               "scored": sum(r["score"] is not None for _, _, r in episodes),
               "exported": export_rollouts(folder, accepted)}
    write_json(folder / "summary.json", summary)
    rows = audit_run(folder)
    result = {"planned": len(rows), "independent_scores": sum(r["independent_score"] is not None for r in rows),
              "success": sum(r["independent_score"] == 1 for r in rows), "exported": summary["exported"],
              "cleanup": sum(r["cleanup_complete"] for r in rows),
              "protected": dict(Counter(r["protected_state"] for r in rows)),
              "gui_actions": sum(r["gui_actions"] for r in rows),
              "by_case": [{k: r[k] for k in ("adapter", "status", "independent_score", "protected_state",
                                              "gui_actions", "model_seconds", "episode_seconds", "generated_tokens")}
                          for r in rows]}
    return result


def evaluate_groups(project, evidence, common, test_cases, name_of, factories, policy, arm_settings, activate, emit):
    order = tuple(arm_settings)
    require(common["adapters"] == [name_of(case) for case in test_cases] and len(order) > 1,
            "Experimental arms or case order differ")
    groups = {arm: evidence / arm for arm in order}
    episodes = {arm: [] for arm in order}
    for arm, folder in groups.items():
        folder.mkdir(mode=0o700)
        write_json(folder / "config.json", {**common, "arm": arm, "model_revision": REVISION, **arm_settings[arm]})
    planned = len(test_cases) * len(order)
    done = 0
    emit(phase="rollout", step=0, of=planned, unit="episodes")
    for i, case in enumerate(test_cases):
        name = name_of(case)
        directory = name.replace(":", "--") + "-01"
        for arm in order[i % len(order):] + order[:i % len(order)]:
            activate(arm)
            with tempfile.TemporaryDirectory(prefix="hisg.", dir="/tmp") as temp:
                scratch = Path(temp)
                scratch.chmod(0o711)
                report = bounded_episode(factories[name], project, scratch / directory, groups[arm] / directory,
                                         reference=False, negative=False, max_steps=common["max_steps"],
                                         time_limit=common["episode_seconds"], expected_initial=common["initial_sha256"][name],
                                         split=common["split"], policy=policy)
            episodes[arm].append((case, directory, report))
            done += 1
            print("site_episode " + json.dumps({"arm": arm, "site": case.name, **{k: report.get(k) for k in
                  ("status", "score", "steps", "gui_actions", "seconds", "error_phase", "error_type",
                   "diagnostic", "cleanup_complete")}}), flush=True)
            emit(step=done, m={"native_scores": sum(r["status"] == "scored" for items in episodes.values()
                                                   for _, _, r in items)})
    emit(phase="export", step=0, of=len(order) + 1, unit="reports")
    arms = {}
    for step, arm in enumerate(order, 1):
        arms[arm] = summarize_arm(groups[arm], common, episodes[arm], name_of)
        emit(step=step)
    return arms


def run(project, output, evidence, config, emit, load_adapters, adapter_digests, calibration_initial_states):
    study, study_sha, _ = load_study()
    reference_run = config["reference_run"]
    source_checkpoint = config["source_checkpoint"]
    validate_checkpoint(source_checkpoint)
    require(set(config) == {"mode", "release", "manifest_sha256", "reference_run", "source_checkpoint"}
            and str(UUID(reference_run)) == reference_run and config["mode"] == "site_transfer"
            and config["manifest_sha256"] == study["manifest_sha256"] and config["release"] == study["release"],
            "Unexpected experimental inputs")
    print(f"site_study={METHOD} arms={','.join(ARMS)} support_requests={len(SUPPORT)} test_sites={len(TEST)} "
          f"updates=56 source_updates=28 support_updates=28 seed={study['seed']}", flush=True)
    emit(phase="preflight", step=0, of=3, unit="checks")
    names = [selector(c) for c in CASES]
    modules, factories = load_adapters(names)
    adapter_shas = adapter_digests(modules, names)
    initial = calibration_initial_states(output, {"release": study["release"], "calibration_run": reference_run},
                                        factories, adapter_shas)
    render = certify_render(project, output / reference_run, names)
    training.verify_full_seed(output, source_checkpoint, study["release"])
    original_training = read_json(output / source_checkpoint["run_id"] / "config.json")
    require(original_training["study_arm"] == "train-seed" and original_training["training"] == study["seed_training"]
            and original_training["study_sha256"] == study_sha and original_training["seed"] == study["seed"]
            and original_training["model"] == study["model"], "Invalid equal-update source comparator")
    emit(step=1)
    source = training.verified_rows(output, study["release"])
    support = support_rows(output / reference_run, study["release"], initial)
    plan = mixed_plan(source, support, study["seed"])
    require({r["case_id"] for r in plan}.isdisjoint(c.case_id for c in TEST), "Test case in update plan")
    order_hash = digest([[r["reference_run"], r["case_id"], r["step"], r["image_sha256"], r["action"]]
                         for r in plan])
    settings = {"method": METHOD, "protocol": PROTOCOL, "render_calibration": render, "seed": study["seed"], "learning_rate": 0.001,
                "updates": len(plan), "source_updates": 28, "support_updates": 28,
                "support_examples": len(support), "support_requests": len(SUPPORT), "support_sites": 1,
                "update_order_sha256": order_hash, "model": MODEL, "revision": REVISION,
                "control_checkpoint": source_checkpoint, "reference_run": reference_run,
                "study_sha256": study_sha, "source_examples_sha256": training.EXAMPLES_SHA,
                "role_inputs": "task, screenshot, last 10 actions"}
    write_json(evidence / "config.json", {**config, **settings, "commit": os.environ.get("ORX_COMMIT")})
    emit(step=2)
    policy = QwenPolicy(project, study["model"], study["seed"])
    policy.model.requires_grad_(False)
    torch = policy.torch
    base = policy.model.lm_head
    frozen_probe = base.weight.detach()[::4096, ::128].clone()
    head = training._head(torch, base)
    emit(step=3)
    losses, probe = training._fit(policy, head, plan, settings["learning_rate"], emit)
    require(torch.equal(frozen_probe, base.weight.detach()[::4096, ::128])
            and not any(p.requires_grad for p in policy.model.parameters()), "Frozen comparator was modified")
    metadata = {"format": METHOD, "model": MODEL, "revision": REVISION, "reference_run": reference_run,
                "source_examples_sha256": training.EXAMPLES_SHA, "update_order_sha256": order_hash,
                "rank": str(training.RANK), "alpha": str(training.ALPHA)}
    mixed, checksum = store_adapter(evidence, policy, base, head, probe, metadata)
    source_head = training.load_checkpoint(policy, output, source_checkpoint, study["release"])
    heads = {"frozen": base, "source-only": source_head, "mixed": mixed}
    print(f"site_training_complete updates={len(losses)} reload_equal=true mixed_sha256={checksum}", flush=True)
    names = [selector(c) for c in TEST]
    common = {"mode": "model", "release": study["release"], "adapters": names, "split": "site-transfer-test",
              "attempts": 1, "seed": study["seed"], "max_steps": study["max_steps"],
              "episode_seconds": study["episode_seconds"], "max_new_tokens": study["model"]["max_new_tokens"],
              "adapter_source_sha256": {n: adapter_shas[n] for n in names},
              "initial_sha256": {n: initial[n] for n in names}, "reference_run": reference_run}
    arm_settings = {arm: {"checkpoint_sha256": value} for arm, value in (
        ("frozen", None), ("source-only", source_checkpoint["sha256"]), ("mixed", checksum))}

    def activate(arm):
        policy.model.lm_head = heads[arm]

    arms = evaluate_groups(project, evidence, common, TEST, selector, factories, policy, arm_settings,
                           activate, emit)
    result = {"method": METHOD, "reference_run": reference_run, "source_checkpoint": source_checkpoint,
              "mixed_checkpoint_sha256": checksum, "training": settings, "arms": arms,
              "first_loss": losses[0], "last_loss": losses[-1]}
    write_json(evidence / "comparison.json", result)
    emit(step=4, m={arm.replace("-", "_") + "_success": v["success"] for arm, v in arms.items()})
    print("SITE_SUMMARY " + json.dumps({arm: {k: v for k, v in values.items() if k != "by_case"}
                                         for arm, values in arms.items()}), flush=True)
    return 0 if all(a["cleanup"] == len(TEST) and a["independent_scores"] == len(TEST) for a in arms.values()) else 1
