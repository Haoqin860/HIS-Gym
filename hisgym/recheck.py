"""Recheck practice or native episode evidence without a browser, policy, or network."""

import json
from pathlib import Path

from .bundle import digest, require
from .fixtures import ALL_TASKS, stages, verify
from .protocol import validate
from .rubric import fingerprint, grade


def seal(folder):
    # All synthetic evidence is private in the operator directory. Bind file
    # names too, including a screenshot from a prediction that failed.
    return fingerprint(
        {p.name: digest(p) for p in sorted(folder.iterdir()) if p.name != "summary.json" and p.is_file()}
    )


def check_native(folder, report):
    # The disposable HIS has already been removed. Verify retained evidence and
    # reaggregate the captured checks without claiming a new database query.
    from .catalog import by_id

    folder = folder / "episode"
    require(report["evidence_sha256"] == seal(folder), "Native evidence digest mismatch")
    episode = json.loads((folder / "episode.json").read_bytes())
    receipt = json.loads((folder / "verifier.json").read_bytes())
    task = report["task"]
    from . import matched
    spec = matched.inventory()[report["selector"]]
    if report["selector"].startswith(matched.PREFIX):
        require(report.get("setup") == matched.check_setup(folder, report["selector"])
                and report["adapter_sha256"] == matched.ADAPTER, "Chart navigation receipt mismatch")
    else:
        require("setup" not in report and not (folder / "navigation.json").exists(), "Unexpected setup")
    require(
        spec["task"] == task
        and spec["site"] == report["site"]
        and episode["mode"] == "model"
        and episode["negative_control"] is False
        and episode["cleanup_complete"] is True
        and report["cleanup_complete"] is True
        and all(
            episode[k] == report[k] for k in ("initial_sha256", "status", "score", "steps", "gui_actions")
        )
        and type(episode["score"]) is int
        and episode["score"] in (0, 1)
        and episode["score"] == receipt["score"]
        and receipt["model_rubric"] == report["rubric"],
        "Native receipt mismatch",
    )
    steps = list(map(json.loads, (folder / "steps.jsonl").read_bytes().splitlines()))
    require(len(steps) == episode["steps"] <= report["step_budget"], "Native step count mismatch")
    stage = 0
    for i, item in enumerate(steps):
        frame = f"frame-{i:04d}.png"
        role = json.loads((folder / f"stage-{stage:02d}.json").read_bytes())["role"]
        require(
            item["step"] == i
            and item["stage"] == stage
            and item["role"] == role
            and item["screenshot"] == frame
            and digest(folder / frame) == item["sha256"],
            "Native frame or role mismatch",
        )
        stage += int(item["action"]["type"] == "finish")
    terminals = episode["terminal_sha256"]
    require(
        len(terminals)
        and len(steps) - stage == episode["gui_actions"]
        and (
            stage == len(terminals) or (len(steps) == report["step_budget"] and stage + 1 == len(terminals))
        )
        and {
            f"terminal-{i:02d}.png": digest(folder / f"terminal-{i:02d}.png") for i in range(len(terminals))
        }
        == terminals,
        "Native handoff or terminal mismatch",
    )
    rub = report["rubric"]
    points = grade(
        by_id("rubrics.jsonl")[task],
        {x["key"]: x["raw"] for x in rub["criteria"]},
        rub["safety_checks"],
        verified=True,
    )
    agreement = None if points["strict"] is None else points["strict"] == receipt["score"]
    require(
        all(k in rub and rub[k] == v for k, v in points.items()) and rub["agrees_with_native"] is agreement,
        "Native diagnostic mismatch",
    )
    return {
        "status": "verified",
        "scope": "native_receipts_only",
        "selector": report["selector"],
        "score": episode["score"],
        "steps": len(steps),
        "adjusted_points": points["adjusted_points"],
        "agrees_with_native": agreement,
    }


def check_episode(folder):
    folder = Path(folder)
    report = json.loads((folder / "summary.json").read_bytes())
    require(
        report["track"] in ("practice", "native")
        and report["status"] == "scored"
        and report["independent_score"] is True,
        "Expected independently scored evidence",
    )
    if report["track"] == "native":
        return check_native(folder, report)
    require(report["evidence_sha256"] == seal(folder), "Evidence digest mismatch")
    case, variant = report["case"], report["variant"]
    require(ALL_TASKS[case].task == report["objective"], "Task mismatch")
    roles = list(stages(case, variant, report["case_seed"]))
    trace = json.loads((folder / "trace.json").read_bytes())
    require(len(trace) == report["steps"] <= report["step_budget"], "Inconsistent trace length")
    answers = {}
    stage = 0
    for i, step in enumerate(trace):
        require(
            stage < len(roles) and step["role"] == roles[stage][0] and step["step"] == i,
            "Invalid role sequence",
        )
        frame = f"frame-{i:03}.png"
        require(step["frame"] == frame and step["sha256"] == digest(folder / frame), "Screenshot mismatch")
        action = validate(step["action"], 1200, 768)
        if action["type"] == "finish":
            answers[step["role"]] = action.get("answer", "")
            stage += 1
    require(stage == len(roles) or len(trace) == report["step_budget"], "Unfinished episode")
    require(report["gui_actions"] == len(trace) - stage, "Action count mismatch")
    recomputed = verify(folder / "records.db", case, answers, variant, report["case_seed"])
    require(
        recomputed == json.loads((folder / "verifier.json").read_bytes())
        and all(k in report and report[k] == value for k, value in recomputed.items()),
        "Scoring receipt mismatch",
    )
    return {
        "case": case,
        "variant": variant,
        "steps": len(trace),
        "score": recomputed["score"],
        "adjusted_points": recomputed["rubric"]["adjusted_points"],
        "gates": recomputed["rubric"]["violations"],
        "status": "verified",
    }
