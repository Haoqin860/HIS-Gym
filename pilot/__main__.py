"""Fixed entry point for reference calibration and model sampling."""
from contextlib import ExitStack
import hashlib
import importlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import signal
import tempfile

from .runner import export_rollouts, run_episode, write_json


PROJECT = Path("/data/L202500121/qinhao/Hospital_Sandboxes/qinhao")


def emit(**fields):
    print("::orx:: " + json.dumps(fields, ensure_ascii=False), flush=True)


def timeout(_signal, _frame):
    raise TimeoutError("episode deadline exceeded")


def stop(_signal, _frame):
    raise KeyboardInterrupt


def main():
    config = json.loads(Path(__file__).with_name("config.json").read_text())
    run_id = os.environ.get("ORX_RUN_ID", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", run_id):
        raise SystemExit("Start via the configured experiment entry point")
    reference = config["mode"] == "reference"
    if not reference and config["mode"] != "model":
        raise SystemExit("Unknown policy mode")
    output = PROJECT / "his-gym-experiments" / "evidence"
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    if output.resolve() != output or output.stat().st_mode & 0o077:
        raise SystemExit("Invalid private evidence directory")
    evidence = output / run_id
    evidence.mkdir(mode=0o700)
    manifest = PROJECT / "benchmarks" / config["release"] / "SHA256SUMS"
    emit(phase="preflight")
    if hashlib.sha256(manifest.read_bytes()).hexdigest() != config["manifest_sha256"]:
        raise SystemExit("The release manifest differs from the pinned snapshot")
    names = config["adapters"]
    if not names or not all(re.fullmatch(r"[a-z][a-z0-9_]+", n) for n in names) or len(set(names)) != len(names):
        raise SystemExit("Invalid adapter inventory")
    if "openhospital" in names and not (os.getenv("HIS_GYM_XVFB") or shutil.which("Xvfb")):
        from .display import prepare_xvfb

        os.environ["HIS_GYM_XVFB"] = str(prepare_xvfb(PROJECT))
    adapters = {name: importlib.import_module(f"pilot.{name}").Adapter for name in names}
    provenance = {
        name: hashlib.sha256(Path(importlib.import_module(f"pilot.{name}").__file__).read_bytes()).hexdigest()
        for name in names
    }
    write_json(evidence / "config.json", {
        **config, "orx_commit": os.environ.get("ORX_COMMIT"), "adapter_source_sha256": provenance
    })
    print(f"pilot mode={config['mode']} release={config['release']} "
          f"adapters={','.join(names)} step_budget={config['max_steps']}")

    policy = None
    controls = [False, True, False] if reference else [False] * config["attempts"]
    parents = {}
    if not reference:
        from .model import QwenPolicy

        baseline_id = config["calibration_run"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", baseline_id):
            raise SystemExit("Invalid calibration identity")
        result = json.loads((output / baseline_id / "summary.json").read_text())
        if result["release"] != config["release"] or not result["all_cases_ready"]:
            raise SystemExit("A calibration receipt for this release is required")
        for name, digest in provenance.items():
            parent = result["cases"].get(name, {})
            if parent.get("ready") is not True or parent.get("adapter_sha256") != digest:
                raise SystemExit("Adapter differs from the verified calibration")
            parents[name] = parent["initial_sha256"]
        random.seed(config["seed"])
        policy = QwenPolicy(PROJECT, config["model"], config["seed"])

    summary = {"release": config["release"], "mode": config["mode"], "cases": {}, "planned": len(names) * len(controls)}
    rows = []
    accepted = []
    signal.signal(signal.SIGALRM, timeout)
    signal.signal(signal.SIGTERM, stop)
    emit(phase="rollout", step=0, of=summary["planned"], unit="episodes")
    with ExitStack() as resources:
        tmp_root = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix="hisg.", dir="/tmp")))
        tmp_root.chmod(0o711)
        for name, factory in adapters.items():
            scratch = tmp_root
            if name == "marley":
                scratch = Path(resources.enter_context(tempfile.TemporaryDirectory(
                    prefix="marley.", dir=PROJECT / "his-gym-experiments"
                )))
            first = parents.get(name)
            attempts = []
            for index, negative in enumerate(controls, 1):
                directory = f"{name}-{index:02d}"
                signal.alarm(int(config["episode_seconds"]) + 15)
                try:
                    report = run_episode(
                        factory, PROJECT, scratch / directory, evidence / directory,
                        reference=reference, negative=negative, max_steps=config["max_steps"],
                        time_limit=config["episode_seconds"], policy=policy, expected_initial=first,
                    )
                finally:
                    signal.alarm(0)
                if index == 1:
                    first = report["initial_sha256"]
                attempts.append((directory, report))
                rows.append((directory, report))
                safe = {k: report[k] for k in ("status", "score", "steps", "seconds", "error_phase", "error_type", "location", "diagnostic") if k in report}
                print("episode " + json.dumps({"adapter": name, "trial": index, **safe}, ensure_ascii=False), flush=True)
                emit(step=len(rows), m={"scored": sum(row["status"] == "scored" for _, row in rows)})
            scores = [a["score"] for _, a in attempts]
            eligible = all(a["cleanup_complete"] and a["initial_sha256"] == first for _, a in attempts)
            if reference:
                ready = bool(first and eligible and scores == [1, 0, 1] and
                             all(a["status"] == "scored" and a["steps"] > 0 for _, a in attempts))
            else:
                ready = bool(first and eligible and all(a["score"] is not None for _, a in attempts))
            summary["cases"][name] = {
                "case_id": factory.case_id, "scores": scores, "initial_sha256": first,
                "adapter_sha256": provenance[name], "ready": ready,
            }
            if ready:
                accepted.extend(attempts)
    emit(phase="export")
    summary["all_cases_ready"] = all(c["ready"] for c in summary["cases"].values())
    summary["exported"] = export_rollouts(evidence, accepted)
    summary["scored"] = sum(a["score"] is not None for _, a in rows)
    write_json(evidence / "summary.json", summary)
    emit(m={"ready_cases": sum(c["ready"] for c in summary["cases"].values()),
            "exported_rollouts": summary["exported"]})
    print("PILOT_SUMMARY " + json.dumps(summary, ensure_ascii=False), flush=True)
    return 0 if summary["all_cases_ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
