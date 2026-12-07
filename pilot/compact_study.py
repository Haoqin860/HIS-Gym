"""Matched native GUI comparison after changing only the browser window size."""
import json
from uuid import UUID

from .gallery_study import BUDGET, SUPPORT_CASE, example_rows, selector as standard_name
from .marley import SCORE_REVISION
from .marley_compact import CASES, STANDARD
from .model import REVISION
from .readout_study import METHOD as FIT_METHOD, Policy
from .replay_control import Replay
from .runner import dimensions, write_json
from .site_study import evaluate_groups
from .study import load_study, require, validate_checkpoint
from tools.audit_gui_runs import json_lines, read_json
from tools.audit_marley_render import certify_render


def selector(case):
    return "marley_compact:" + case.name


def compare_layouts(project, standard, compact):
    summary_standard = read_json(standard / "summary.json")
    summary_compact = read_json(compact / "summary.json")
    standard_render = certify_render(project, standard, [standard_name(c) for c in STANDARD])
    compact_render = certify_render(project, compact, [selector(c) for c in CASES])
    require(standard_render["native_save_glyph_sha256"] == compact_render["native_save_glyph_sha256"]
            and standard_render["score_revision"] == compact_render["score_revision"] == SCORE_REVISION,
            "Layout font or final observation window differs")
    sizes = {"standard": set(), "compact": set()}
    for wide, small in zip(STANDARD, CASES):
        a, b = standard_name(wide), selector(small)
        require(wide.request_sha256 == small.request_sha256 and wide.case_id != small.case_id
                and summary_standard["cases"][a]["initial_sha256"] == summary_compact["cases"][b]["initial_sha256"],
                "Paired request, version or native state differs")
        for trial in range(1, 4):
            for layout, root, name in (("standard", standard, a), ("compact", compact, b)):
                episode = root / f"{name.replace(':', '--')}-{trial:02d}"
                v = read_json(episode / "verifier.json")["provenance"]
                require(v["request_sha256"] == small.request_sha256, "Reference request changed")
                trace = json_lines((episode / "steps.jsonl").read_bytes())
                observed = {dimensions((episode / row["screenshot"]).read_bytes()) for row in trace}
                require(len(observed) == 1 and all(w == (1024 if layout == "compact" else 1280)
                                                  for w, _ in observed), "Reference frame size differs")
                if layout == "compact":
                    require(v["native_outer_window"] == [1024, 768]
                            and tuple(v["screenshot_size"]) in observed, "Native viewport receipt differs")
                sizes[layout].update(observed)
    require(all(len(v) == 1 for v in sizes.values()), "Frame sizes changed within a layout")
    return {"screenshots": {k: list(next(iter(v))) for k, v in sizes.items()}, "outer_window": [1024, 768],
            "paired_cases": len(CASES), "compact_reference": compact.name, "standard_reference": standard.name,
            "score_revision": SCORE_REVISION, "save_glyph_sha256": standard_render["native_save_glyph_sha256"]}


class SelectedPolicy:
    def __init__(self, qwen, replay):
        self.qwen = qwen
        self.replay = replay
        self.active = qwen

    @property
    def last_usage(self):
        return getattr(self.active, "last_usage", None)

    def start_role(self, role):
        self.active.start_role(role)

    def choose(self, role, instruction, png, size):
        return self.active.choose(role, instruction, png, size)

    def select(self, arm):
        self.active = self.replay if arm == "fixed-replay" else self.qwen
        self.qwen.use_readout = arm == "trained-readout"


def run(project, output, evidence, config, emit, load_adapters, adapter_digests, calibration_initial_states):
    study, study_sha, _ = load_study()
    cp = config["checkpoint"]
    validate_checkpoint(cp)
    ref = config["compact_reference_run"]
    std = config["standard_reference_run"]
    require(set(config) == {"mode", "release", "manifest_sha256", "checkpoint", "compact_reference_run",
                            "standard_reference_run"}
            and config["mode"] == "compact_transfer"
            and config["release"] == study["release"] and config["manifest_sha256"] == study["manifest_sha256"]
            and ref != std and all(str(UUID(value)) == value for value in (ref, std)), "Invalid layout inputs")
    emit(phase="preflight", step=0, of=3, unit="checks")
    trained = output / cp["run_id"]
    parent = read_json(trained / "config.json")
    training = read_json(trained / "checkpoint.json")
    require(parent["protocol"] == FIT_METHOD and parent["training"] == training and training["reload_equal"]
            and training["checkpoint_sha256"] == cp["sha256"] and training["model_revision"] == REVISION
            and training["source_trajectories"] == 4 and training["examples"] == 24
            and parent["study_sha256"] == study_sha
            and parent["common"]["adapters"] == [standard_name(c) for c in STANDARD],
            "Source checkpoint protocol differs")
    names = [selector(c) for c in CASES]
    modules, factories = load_adapters(names)
    digests = adapter_digests(modules, names)
    initial = calibration_initial_states(output, {"release": study["release"], "calibration_run": ref},
                                         factories, digests)
    layout = compare_layouts(project, output / std, output / ref)
    require(list(initial.values()) == [parent["common"]["initial_sha256"][standard_name(c)] for c in STANDARD],
            "Paired source states differ")
    src = output / parent["support_reference_run"]
    src_name = "marley_site:" + SUPPORT_CASE.name
    source_initial = read_json(src / "summary.json")["cases"][src_name]["initial_sha256"]
    rows, trace_sha = example_rows(src, SUPPORT_CASE, source_initial)
    require(source_initial not in initial.values(), "Replay source overlaps test sites")
    emit(step=1)
    qwen = Policy(project, study["model"], study["seed"])
    from .action_readout import Readout

    qwen.head = Readout.load(trained / "action-readout.npz", cp["sha256"])
    qwen.action_decisions, qwen.abstentions = 0, 0
    policy = SelectedPolicy(qwen, Replay([row["action"] for row in rows], qwen.head.markers))
    emit(step=2)
    common = {**parent["common"], "adapters": names, "adapter_source_sha256": digests, "initial_sha256": initial,
              "reference_run": ref, "score_revision": SCORE_REVISION, "split": "compact-paired-test"}
    require(common["max_steps"] == BUDGET and common["attempts"] == 1 and common["seed"] == study["seed"]
            and common["episode_seconds"] == study["episode_seconds"], "Paired budgets differ")
    arms = {"frozen": {"checkpoint_sha256": None}, "trained-readout": {"checkpoint_sha256": cp["sha256"]},
            "fixed-replay": {"source_trace_sha256": trace_sha}}
    write_json(evidence / "config.json", {**config, "common": common, "layout": layout,
                                          "training": training, "source_trace_sha256": trace_sha})
    emit(step=3)
    scores = evaluate_groups(project, evidence, common, CASES, selector, factories, policy, arms, policy.select, emit)
    result = {"protocol": "paired-native-viewport-v1", "checkpoint": cp, "layout": layout, "arms": scores,
              "source_trace_sha256": trace_sha, "new_training_updates": 0, "abstentions": qwen.abstentions,
              "readout_decisions": qwen.action_decisions}
    write_json(evidence / "comparison.json", result)
    emit(step=4, m={arm.replace("-", "_") + "_success": r["success"] for arm, r in scores.items()})
    print("COMPACT_SUMMARY " + json.dumps({arm: {k: v for k, v in r.items() if k != "by_case"}
                                          for arm, r in scores.items()}), flush=True)
    return 0 if all(len(names) == r["independent_scores"] == r["cleanup"] for r in scores.values()) else 1
