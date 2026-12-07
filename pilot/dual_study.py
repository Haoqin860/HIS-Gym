"""Train one action vocabulary on eight source GUI demonstrations across two native layouts."""
import hashlib
import json
from pathlib import Path
from uuid import UUID

from .compact_study import SelectedPolicy, compare_layouts, selector as compact_name
from .gallery_study import BUDGET, example_rows, selector as standard_name
from .marley_compact import CASES as SMALL, CompactRequest, STANDARD
from .marley_compact_support import CASES as SOURCE_SMALL
from .model import REVISION
from .readout_study import Policy, cross_validate
from .replay_control import Replay
from .runner import dimensions, write_json
from .site_study import SUPPORT, digest, evaluate_groups
from .study import load_study, require, validate_checkpoint
from tools.audit_gui_runs import read_json
from tools.audit_marley_render import certify_render


def selector(case):
    return compact_name(case) if isinstance(case, CompactRequest) else standard_name(case)


class LayoutReplay:
    """One demonstrated sequence per training layout, chosen only from the current image size."""
    def __init__(self, sequences, markers):
        self.replays = {size: Replay(actions, markers) for size, actions in sequences.items()}

    def start_role(self, role):
        for replay in self.replays.values():
            replay.start_role(role)

    def choose(self, role, instruction, png, size):
        replay = self.replays.get(tuple(size))
        return replay.choose(role, instruction, png, size) if replay else {"type": "finish", "answer": ""}


def training_examples(project, wide_ref, small_ref, parent, test_initial):
    rows, group, sources, layouts, scripts, traces = [], [], {}, {}, {}, {}
    for label, cases, family, root in (("wide", SUPPORT, "marley_site", wide_ref),
                                       ("small", SOURCE_SMALL, "marley_compact_support", small_ref)):
        summary = read_json(root / "summary.json")
        require(summary["mode"] == "reference" and summary["all_cases_ready"]
                and summary["release"] == parent["release"], "Source reference did not finish")
        sources[label] = []
        for c in cases:
            item = summary["cases"][family + ":" + c.name]
            require(c.source_key == "p01-contact" and c.split == "support" and item["case_id"] == c.case_id
                    and item["scores"] == [1, 0, 1] and item["ready"]
                    and item["initial_sha256"] not in test_initial, "Source identity or native state overlaps")
            demo, trace = example_rows(root, c, item["initial_sha256"], family)
            size = dimensions(Path(demo[0]["image"]).read_bytes())
            require(len(demo) == 6 and len({r["role"] for r in demo}) == 1, "Unexpected source trajectory length")
            require(len({dimensions(Path(r["image"]).read_bytes()) for r in demo}) == 1,
                    "Training viewport changed inside a trajectory")
            require(size[0] == (1280 if label == "wide" else 1024), "Training window differs")
            rows.extend(demo)
            group.extend([c.name] * len(demo))
            sources[label].append(trace)
            if c.name == SUPPORT[0].name:
                require(size not in scripts, "Demonstration layouts coincide")
                scripts[size] = [r["action"] for r in demo]
                traces[label] = trace
            layouts[label] = list(size)
        if label == "wide":
            original = digest([[r["reference_run"], r["case_id"], r["step"], r["image_sha256"], r["action"]]
                               for r in rows])
            require(original == parent["training"]["training_sha256"], "Original training examples changed")
        else:
            certify_render(project, root, [family + ":" + c.name for c in cases])
    require(len(set(group)) == 4 and len(rows) == 48 and len(scripts) == 2,
            "Eight demonstrations of the four source orders are required")
    return rows, group, scripts, sources, traces, layouts


def run(project, output, evidence, config, emit, load_adapters, adapter_digests, calibration_initial_states):
    study, study_sha, _ = load_study()
    cp = config["original_checkpoint"]
    validate_checkpoint(cp)
    inputs = [config[k] for k in ("standard_reference_run", "compact_reference_run", "small_support_run")]
    require(set(config) == {"mode", "release", "manifest_sha256", "original_checkpoint", "standard_reference_run",
                            "compact_reference_run", "small_support_run"} and config["mode"] == "dual_layout"
            and config["release"] == study["release"] and config["manifest_sha256"] == study["manifest_sha256"]
            and all(str(UUID(v)) == v for v in inputs) and len(set(inputs)) == 3, "Invalid two-layout study inputs")
    std, compact, source_small = inputs
    emit(phase="preflight", step=0, of=3, unit="checks")
    previous = output / cp["run_id"]
    parent = read_json(previous / "config.json")
    parent_fit = read_json(previous / "checkpoint.json")
    require(parent_fit == parent["training"] and parent_fit["model_revision"] == REVISION
            and parent["study_sha256"] == study_sha and parent["release"] == study["release"]
            and parent_fit["reload_equal"] and parent_fit["source_trajectories"] == 4 and parent_fit["examples"] == 24
            and hashlib.sha256((previous / "action-readout.npz").read_bytes()).hexdigest()
            == cp["sha256"] == parent_fit["checkpoint_sha256"], "Parent source readout differs")
    cases = [c for pair in zip(STANDARD, SMALL) for c in pair]
    names = [selector(c) for c in cases]
    modules, factories = load_adapters(names)
    pins = adapter_digests(modules, names)
    references = {selector(c): compact if isinstance(c, CompactRequest) else std for c in cases}
    initial = calibration_initial_states(output, {"release": study["release"], "calibration_runs": references},
                                         factories, pins)
    layout = compare_layouts(project, output / std, output / compact)
    require({c.mobile for c in SUPPORT}.isdisjoint(c.mobile for c in cases)
            and all((a.name, a.mobile, a.source_key) == (b.name, b.mobile, b.source_key)
                    for a, b in zip(SUPPORT, SOURCE_SMALL)), "Source and test order identities differ")
    rows, groups, scripts, sources, traces, sizes = training_examples(
        project, output / parent["support_reference_run"], output / source_small, parent, set(initial.values()))
    require(sizes == {"wide": layout["screenshots"]["standard"], "small": layout["screenshots"]["compact"]},
            "Source and designated test layouts differ")
    emit(step=1)
    policy = Policy(project, study["model"], study["seed"])
    import numpy as np
    from .action_readout import Readout, screen_array

    emit(step=2)
    train_hash = digest([[r["reference_run"], r["case_id"], r["step"], r["image_sha256"], r["action"]]
                         for r in rows])
    emit(step=3)
    print("dual_layout_input " + json.dumps({"source_sites": 1, "source_orders": 4, "source_traces": 8,
                                           "training_decisions": len(rows), "test_sites": len(STANDARD)}), flush=True)
    emit(phase="train", step=0, of=len(rows) + 2, unit="steps")
    hidden, screens = [], []
    for i, row in enumerate(rows, 1):
        image = Path(row["image"]).read_bytes()
        require(hashlib.sha256(image).hexdigest() == row["image_sha256"], "Source image digest differs")
        h, _ = policy.encode_state(row["role"], row["instruction"], image, row["history"])
        hidden.append(h)
        screens.append(screen_array(image))
        emit(step=i)
    hidden, screens = np.stack(hidden), np.stack(screens)
    cv = cross_validate(rows, hidden, screens, groups)
    emit(step=len(rows) + 1, m={"source_cv_matched": cv["matched"]})
    head = Readout.fit(rows, hidden, screens)
    policy.head, checksum = head.save_and_reload(evidence)
    require(all(np.array_equal(head.features(h, None) @ head.weights, policy.head.features(h, None)
                               @ policy.head.weights) for h in hidden), "Reload logits differ")
    fit = {"source_sites": 1, "source_requests": 4, "source_trajectories": 8, "examples": len(rows),
           "model_revision": REVISION, "training_sha256": train_hash, "parameters": int(head.weights.size),
           "checkpoint_sha256": checksum, "reload_equal": True, "cross_validation": cv, "source_trace_sha256": sources,
           "source_runs": {"wide": parent["support_reference_run"], "small": source_small}, "source_sizes": sizes}
    write_json(evidence / "checkpoint.json", fit)
    policy.action_decisions, policy.abstentions = 0, 0
    arm_policy = SelectedPolicy(policy, LayoutReplay(scripts, policy.head.markers))
    common = {**parent["common"], "adapters": names, "initial_sha256": initial, "adapter_source_sha256": pins,
              "calibration_runs": references, "score_revision": layout["score_revision"], "split": "two-layout-paired"}
    common.pop("reference_run", None)
    require(common["max_steps"] == BUDGET and common["episode_seconds"] == study["episode_seconds"]
            and common["attempts"] == 1 and common["seed"] == study["seed"], "Evaluation budgets differ")
    arms = {"trained-readout": {"checkpoint_sha256": checksum}, "fixed-replay": {"source_trace_sha256": traces}}
    write_json(evidence / "config.json", {**config, "common": common, "layout": layout, "training": fit})
    emit(step=len(rows) + 2)
    scores = evaluate_groups(project, evidence, common, cases, selector, factories, arm_policy, arms,
                             arm_policy.select, emit)
    result = {"protocol": "pooled-two-native-layouts-v1", "training": fit, "layout": layout, "arms": scores,
              "original_checkpoint": cp, "readout_decisions": policy.action_decisions, "abstentions": policy.abstentions,
              "layout_matched_replay_sources": traces}
    write_json(evidence / "comparison.json", result)
    emit(step=3, m={"trained_readout_success": scores["trained-readout"]["success"],
                    "fixed_replay_success": scores["fixed-replay"]["success"]})
    print("TWO_LAYOUT_SUMMARY " + json.dumps({k: {n: v for n, v in val.items() if n != "by_case"}
                                            for k, val in scores.items()}), flush=True)
    return 0 if all(len(names) == a["independent_scores"] == a["cleanup"] for a in scores.values()) else 1
