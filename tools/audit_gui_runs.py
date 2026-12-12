"""Audit private GUI run evidence and export only aggregate episode metrics."""

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import re
import sys


FIELDS = (
    "run_id", "mode", "split", "adapter", "case_id", "trial", "negative_control",
    "status", "stop_reason", "score", "independent_score", "protected_state", "steps",
    "gui_actions", "clicks", "typed_inputs", "key_presses", "scrolls", "moves",
    "repeated_frames", "restore_seconds", "model_seconds", "input_tokens", "generated_tokens",
    "episode_seconds", "cleanup_complete",
    "exported",
)


def read_json(path):
    return json.loads(path.read_bytes())


def json_lines(raw):
    return [json.loads(line) for line in raw.splitlines()]


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, issue):
    if not condition:
        raise ValueError(issue)


def native_selector(adapter):
    """The chart protocol narrows the starting surface, not the SQL checks."""
    match = re.fullmatch(r"contact_pair:(openhospital|marley)-(p0[1-6])", adapter)
    if not match:
        return adapter
    product, profile = match.groups()
    return product if profile == "p01" else f"{product}:{profile}-contact"


def protected_state(adapter, receipt):
    """Report only protected-state observations provided by this adapter."""
    adapter = native_selector(adapter)
    if adapter != "gnuhealth:no-show":
        adapter = adapter.partition(":")[0]
    checks = receipt.get("integrity", {})
    if not isinstance(checks, dict):
        return "unknown"
    if adapter in ("gnuhealth", "gnuhealth:no-show"):
        flags = [checks.get("protected_records")]
        if adapter == "gnuhealth":
            flags.append(checks.get("doctor_stage_read_only"))
    elif adapter == "marley_note":
        flags = [checks.get("protected_business_state_preserved")]
    elif adapter == "openhospital_dedup":
        flags = [checks.get("business_and_other_audit_preserved")]
    elif adapter in {"openhospital_identity", "openhospital_lab"}:
        flags = [checks.get("protected_state_intact"), checks.get("other_session_audit_rows_unchanged")]
        changed = checks.get("collateral_tables")
        flags.append(not changed if isinstance(changed, list) else None)
    elif adapter == "marley":
        flags = [checks.get(key) for key in (
            "target_immutable_fields_preserved", "linked_contact_and_phone_history_preserved",
            "protected_business_state_preserved",
        )]
    elif adapter == "openhospital":
        # Unique target/actor are checked by the task verifier. The historical
        # protection contract covers collateral fields, rows and tables.
        flags = [checks.get("other_patient_rows_unchanged")]
        for key in ("collateral_fields", "collateral_tables"):
            changed = checks.get(key)
            flags.append(not changed if isinstance(changed, list) else None)
    else:
        flags = []
    if any(flag is False for flag in flags):
        return "changed"
    if flags and all(flag is True for flag in flags):
        return "preserved"
    return "unknown"


def audit_episode(folder, episode, export):
    trace_path = folder / "steps.jsonl"
    trace = trace_path.read_bytes() if trace_path.is_file() else b""
    steps = json_lines(trace)
    require(len(steps) == episode["steps"], "episode and trace step counts differ")
    seen_frames = set()
    counts = Counter()
    for index, step in enumerate(steps):
        frame = f"frame-{index:04d}.png"
        require(step["step"] == index and step["screenshot"] == frame, "trace frame order differs")
        digest = sha256((folder / frame).read_bytes())
        require(step["sha256"] == digest, "trace screenshot digest differs")
        seen_frames.add((step["stage"], digest))
        kind = step["action"]["type"]
        require(kind in {"click", "move", "type", "press", "scroll", "finish"}, "unknown GUI action kind")
        counts[kind] += 1
    actions = len(steps) - counts["finish"]
    require(0 <= episode.get("gui_actions", 0) <= actions, "episode GUI action count differs")
    verifier_path = folder / "verifier.json"
    verifier = verifier_path.read_bytes() if verifier_path.is_file() else b""
    receipt = json.loads(verifier) if verifier else {}
    reward = receipt.get("score")
    require(reward is None or type(reward) is int and reward in (0, 1), "invalid independent score")
    if episode["status"] == "scored":
        require(type(episode["score"]) is int and reward is not None and reward == episode["score"],
                "independent score differs")
        require(episode["gui_actions"] == actions, "scored episode GUI action count differs")
        if "terminal_sha256" in episode:
            expected_frames = {f"terminal-{int(path.stem.removeprefix('stage-')):02d}.png"
                               for path in folder.glob("stage-*.json")}
            require(expected_frames and expected_frames == set(episode["terminal_sha256"]),
                    "scored episode terminal inventory differs")
    for frame, digest in episode.get("terminal_sha256", {}).items():
        require(re.fullmatch(r"terminal-\d{2,}\.png", frame)
                and sha256((folder / frame).read_bytes()) == digest, "terminal screenshot digest differs")
    if export is not None:
        require(episode["status"] == "scored" and episode["cleanup_complete"] is True
                and trace and verifier, "invalid exported episode")
        for key, expected in {
            "case_id": episode["case_id"], "source": episode["mode"], "reward": reward,
            "initial_sha256": episode["initial_sha256"], "trace": f"{folder.name}/steps.jsonl",
            "evidence": f"{folder.name}/episode.json", "trace_sha256": sha256(trace),
            "verifier_sha256": sha256(verifier), "split": episode.get("split", "calibration"),
        }.items():
            require(export.get(key) == expected, "export linkage or digest differs")
        if "terminal_sha256" in episode or "episode_sha256" in export:
            require(export.get("episode_sha256") == sha256((folder / "episode.json").read_bytes()),
                    "export episode receipt digest differs")
    return {
        "independent_score": reward, "clicks": counts["click"], "moves": counts["move"],
        "typed_inputs": counts["type"], "key_presses": counts["press"], "scrolls": counts["scroll"],
        "repeated_frames": len(steps) - len(seen_frames), "exported": export is not None,
    }, receipt


def audit_run(run):
    config = read_json(run / "config.json")
    summary = read_json(run / "summary.json")
    mode = summary["mode"]
    split = config.get("split", "calibration")
    require(mode in {"reference", "model"} and mode == config["mode"]
            and summary["release"] == config["release"], "run provenance differs")
    controls = [False, True, False] if mode == "reference" else [False] * config["attempts"]
    exports = json_lines((run / "rollouts.jsonl").read_bytes())
    index = {row["episode"]: row for row in exports}
    require(len(index) == len(exports) == summary["exported"], "run exports differ in count or identity")
    require(set(config["adapters"]) == set(summary["cases"]), "run case inventory differs")
    rows = []
    for selector, case in summary["cases"].items():
        require(re.fullmatch(r"[a-z][a-z0-9_]*(?::[a-z][a-z0-9_-]*)?", selector), "invalid selector")
        require(case["adapter_sha256"] == config["adapter_source_sha256"][selector], "adapter digest differs")
        require(len(case["scores"]) == len(controls), "run trial count differs")
        for trial, (negative, score) in enumerate(zip(controls, case["scores"]), 1):
            folder = run / f"{selector.replace(':', '--')}-{trial:02d}"
            episode = read_json(folder / "episode.json")
            require(episode["case_id"] == case["case_id"] and episode["mode"] == mode
                    and episode["score"] == score and episode["negative_control"] is negative
                    and episode.get("split", "calibration") == split,
                    "episode receipt differs from run summary")
            if case["ready"]:
                require(episode["initial_sha256"] == case["initial_sha256"], "ready episode fingerprint differs")
            metrics, receipt = audit_episode(folder, episode, index.pop(folder.name, None))
            require(metrics["exported"] == (case["ready"] and episode["status"] == "scored" and episode["steps"] > 0),
                    "export eligibility differs")
            rows.append({
                "run_id": run.name, "adapter": selector, "trial": trial,
                "split": split,
                "episode_seconds": episode["seconds"],
                "protected_state": protected_state(selector, receipt),
                **{key: episode.get(key) for key in (
                    "mode", "case_id", "negative_control", "status", "stop_reason", "score", "steps",
                    "gui_actions", "restore_seconds", "cleanup_complete", "model_seconds",
                    "input_tokens", "generated_tokens",
                )},
                **metrics,
            })
    require(not index and len(rows) == summary["planned"], "unexpected episode export or planned total")
    require(sum(row["score"] is not None for row in rows) == summary["scored"], "scored total differs")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, metavar="RUN_EVIDENCE", nargs="+")
    args = parser.parse_args()
    rows = []
    for run in args.runs:
        try:
            rows.extend(audit_run(run))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            parser.exit(1, f"{run.name} evidence validation failed ({type(exc).__name__})\n")
    writer = csv.DictWriter(sys.stdout, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(rows)


if __name__ == "__main__":
    main()
