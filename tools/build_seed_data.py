"""Build private Qwen imitation examples from explicitly selected positive GUI references."""

import argparse
import json
from pathlib import Path
import re
import sys

from pilot.model import to_pixels
from pilot.runner import EpisodeError, InvalidAction, checked_action, dimensions
from tools.audit_gui_runs import audit_episode, json_lines, read_json, require


RUN_ID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
SELECTOR = re.compile(r"[a-z][a-z0-9_]*(?::[a-z][a-z0-9_-]*)?")


def normalized_action(step, width, height):
    action = step["action"]
    if action == {"type": "finish"}:
        answer = step["answer"]
        require(isinstance(answer, str) and len(answer) <= 4096, "invalid public answer")
        return {"type": "finish", "answer": answer}
    checked_action(action, width, height)
    if action["type"] not in {"click", "move"}:
        return action
    normalized = dict(action)
    for field, size in zip(("x", "y"), (width, height)):
        normalized[field] = round(999 * action[field] / (size - 1)) if size > 1 else 0
    mapped = to_pixels(normalized, (width, height))
    require(all(abs(mapped[field] - action[field]) <= 1 for field in ("x", "y")),
            "native coordinate cannot be represented at policy precision")
    return normalized


def examples(folder, trace, seed):
    stages = {}
    history = {}
    for step in trace:
        role, stage_id = step["role"], step["stage"]
        if stage_id not in stages:
            stage = read_json(folder / f"stage-{stage_id:02d}.json")
            require(stage["role"] == role and isinstance(stage["instruction"], str)
                    and stage["instruction"].strip(), "invalid reference role instruction")
            stages[stage_id] = stage["role"], stage["instruction"]
        stage_role, instruction = stages[stage_id]
        require(stage_role == role, "trajectory role differs from its stage")
        past = history.setdefault(role, [])
        frame = folder / step["screenshot"]
        action = normalized_action(step, *dimensions(frame.read_bytes()))
        yield {
            "case_id": seed["case_id"], "role": role, "step": step["step"],
            "instruction": instruction, "history": past[-10:],
            "image": str(frame), "image_sha256": step["sha256"],
            "action": action, "reference_run": seed["reference_run"],
        }
        if action["type"] != "finish":
            past.append(action)


def build_examples(evidence, cohort):
    holdout = cohort["held_out_sites"]
    blocked_cases = {item["case_id"] for item in holdout}
    blocked_initials = {item["initial_sha256"] for item in holdout}
    blocked_modules = {item["adapter"].partition(":")[0] for item in holdout}
    seeds = cohort["training_seed"]
    require(holdout and seeds and len({item["case_id"] for item in seeds}) == len(seeds),
            "training cohort needs positive seeds, a holdout, and distinct cases")

    runs = {}
    rows = []
    for seed in seeds:
        selector, run_id = seed["adapter"], seed["reference_run"]
        require(SELECTOR.fullmatch(selector) and RUN_ID.fullmatch(run_id), "malformed reference identifier")
        require(seed["case_id"] not in blocked_cases and seed["initial_sha256"] not in blocked_initials
                and selector.partition(":")[0] not in blocked_modules,
                "training example shares a case, fixture or HIS module with holdout")
        require(seed["independent_reward"] == 1, "imitation requires a positive reference")
        directory = f"{selector.replace(':', '--')}-01"
        require(seed["episode"] == directory, "positive first reference is required")

        run = evidence / run_id
        if run_id not in runs:
            summary = read_json(run / "summary.json")
            require(summary["mode"] == "reference" and summary["release"] == cohort["release"],
                    "reference run release or mode differs")
            exports = json_lines((run / "rollouts.jsonl").read_bytes())
            index = {row["episode"]: row for row in exports}
            require(len(exports) == len(index) == summary["exported"], "reference export count differs")
            runs[run_id] = summary["cases"], index
        cases, exports = runs[run_id]
        case = cases[selector]
        require(case["ready"] is True and case["scores"] == [1, 0, 1]
                and case["case_id"] == seed["case_id"] and case["initial_sha256"] == seed["initial_sha256"],
                "seed differs from its calibrated reference")
        folder = run / directory
        episode = read_json(folder / "episode.json")
        require(episode["case_id"] == seed["case_id"] and episode["initial_sha256"] == seed["initial_sha256"]
                and episode["mode"] == "reference" and episode["negative_control"] is False
                and episode["status"] == "scored" and episode["score"] == 1 and episode["cleanup_complete"] is True,
                "seed episode is not a clean positive reference")
        metrics, _ = audit_episode(folder, episode, exports[directory])
        require(metrics["independent_score"] == 1 and episode["gui_actions"] == seed["gui_actions"] > 0,
                "seed score or action count differs")
        trace = json_lines((folder / "steps.jsonl").read_bytes())
        rows.extend(examples(folder, trace, seed))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("cohort", type=Path)
    args = parser.parse_args()
    try:
        rows = build_examples(args.evidence.resolve(strict=True), read_json(args.cohort))
    except (OSError, ValueError, KeyError, TypeError, EpisodeError, InvalidAction) as exc:
        parser.exit(1, f"Seed data validation failed ({type(exc).__name__})\n")
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))
    print(f"Generated {len(rows)} private training examples", file=sys.stderr)


if __name__ == "__main__":
    main()
