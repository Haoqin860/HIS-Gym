"""Procedural source-demonstration control for the fixed-layout transfer comparison."""

import json
from pathlib import Path
import tempfile
import sys

from .gallery_study import BUDGET, CASES, SUPPORT_CASE, example_rows, selector
from .marley import SCORE_REVISION
from .model import to_pixels
from .runner import bounded_episode, write_json
from .site_study import summarize_arm
from .study import load_study, require, validate_checkpoint
from tools.audit_gui_runs import read_json
from tools.audit_marley_render import certify_render


class Replay:
    def __init__(self, actions, markers):
        self.actions = actions
        self.markers = markers

    def start_role(self, role):
        self.index = 0

    def choose(self, role, instruction, png, size):
        from .action_readout import copy_value

        action = self.actions[self.index].copy()
        self.index += 1
        if action["type"] == "type":
            value = copy_value(instruction, self.markers)
            if value is None:
                return {"type": "finish", "answer": ""}
            action["text"] = value
        if action["type"] == "finish":
            return {"type": "finish", "answer": ""}
        return to_pixels(action, size)


def run(
    project, output, evidence, config, emit, load_adapters, adapter_digests, calibration_initial_states
):
    study, _, _ = load_study()
    cp = config["checkpoint"]
    validate_checkpoint(cp)
    ref = config["test_reference_run"]
    require(
        set(config) == {"mode", "release", "manifest_sha256", "test_reference_run", "checkpoint"}
        and config["mode"] == "fixed_replay"
        and config["release"] == study["release"]
        and config["manifest_sha256"] == study["manifest_sha256"],
        "Fixed-layout control settings differ",
    )
    emit(phase="preflight", step=0, of=2, unit="checks")
    old = output / cp["run_id"]
    old_cfg = read_json(old / "config.json")
    fit = read_json(old / "checkpoint.json")
    require(
        fit["checkpoint_sha256"] == cp["sha256"]
        and fit == old_cfg["training"]
        and fit["reload_equal"]
        and fit["source_trajectories"] == 4,
        "Copy span source differs",
    )
    reference = output / old_cfg["support_reference_run"]
    name = "marley_site:" + SUPPORT_CASE.name
    initial_source = read_json(reference / "summary.json")["cases"][name]["initial_sha256"]
    rows, trace = example_rows(reference, SUPPORT_CASE, initial_source)
    names = [selector(c) for c in CASES]
    modules, factories = load_adapters(names)
    shas = adapter_digests(modules, names)
    baseline = calibration_initial_states(
        output, {"release": config["release"], "calibration_run": ref}, factories, shas
    )
    require(
        baseline == old_cfg["common"]["initial_sha256"] and initial_source not in baseline.values(),
        "Native case split or state differs",
    )
    render = certify_render(project, output / ref, names)
    require(render["score_revision"] == SCORE_REVISION, "Scoring observation window differs")
    emit(step=1)
    sys.path.insert(0, str(project / "envs/qwen35-4b-v1/site-packages"))
    from .action_readout import Readout

    markers = Readout.load(old / "action-readout.npz", cp["sha256"]).markers
    actions = [r["action"] for r in rows]
    require(
        all(a["type"] in {"click", "press", "type", "finish"} for a in actions), "Unsupported replay action"
    )
    policy = Replay(actions, markers)
    settings = {
        **old_cfg["common"],
        "adapter_source_sha256": shas,
        "initial_sha256": baseline,
        "reference_run": ref,
        "score_revision": SCORE_REVISION,
        "arm": "fixed-replay",
    }
    require(
        settings["max_steps"] == BUDGET and settings["seed"] == study["seed"],
        "Replay control budget differs",
    )
    write_json(
        evidence / "config.json",
        {
            **config,
            "method": "fixed-source-gui-replay-v1",
            "common": settings,
            "render": render,
            "source_trace_sha256": trace,
            "source_case": SUPPORT_CASE.case_id,
        },
    )
    arm = evidence / "fixed-replay"
    arm.mkdir(mode=0o700)
    write_json(arm / "config.json", settings)
    emit(step=2)
    episodes = []
    emit(phase="rollout", step=0, of=len(CASES), unit="episodes")
    for i, case in enumerate(CASES, 1):
        name = selector(case)
        directory = name.replace(":", "--") + "-01"
        with tempfile.TemporaryDirectory(prefix="hisg.", dir="/tmp") as temp:
            work = Path(temp)
            work.chmod(0o711)
            report = bounded_episode(
                factories[name],
                project,
                work / directory,
                arm / directory,
                reference=False,
                negative=False,
                max_steps=BUDGET,
                time_limit=study["episode_seconds"],
                expected_initial=baseline[name],
                split=settings["split"],
                policy=policy,
            )
        episodes.append((case, directory, report))
        print(
            "replay_control "
            + json.dumps({k: report[k] for k in ("status", "score", "gui_actions", "cleanup_complete")}),
            flush=True,
        )
        emit(step=i, m={"native_scores": sum(r["status"] == "scored" for _, _, r in episodes)})
    emit(phase="export", step=0, of=1, unit="report")
    result = summarize_arm(arm, settings, episodes, selector)
    write_json(
        evidence / "comparison.json",
        {
            "arm": "fixed-replay",
            "result": result,
            "source_trace_sha256": trace,
            "checkpoint": cp,
            "render": render,
        },
    )
    emit(step=1, m={"replay_success": result["success"]})
    print("REPLAY_SUMMARY " + json.dumps({k: v for k, v in result.items() if k != "by_case"}), flush=True)
    return 0 if result["independent_scores"] == result["cleanup"] == len(CASES) else 1
