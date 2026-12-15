"""Verify the controlled Linux deployment. All actions are fixed, never inference.

Run in the operator build containing the locked pilot source. Authentication,
frames and answers stay in the private evidence tree. No patient-level outputs.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from hisgym import matched
from hisgym.bundle import RELEASE, audit, digest, require
from hisgym.catalog import check, load, site_pins
from hisgym.recheck import check_episode
from hisgym.rubric import fingerprint
from pilot import evidence_store
from pilot.__main__ import PROJECT

SEALS = {
    "58785a41-b740-41a4-b761-032ca8678a7f": "03972fe3c0bed535a5fd0f59463aa4734b1561f0101240c2cb8d6aaaa39b9e02",
    "7aa1aa78-ca50-4dcf-88e7-c7ae8095178c": "78135cbf7f01f758f8ac2a17099e7c378c58a6b9c236ee84f2e09398635b9b04",
    matched.CALIBRATION: "ff87c121ae2097d2a49b70743794ddaf936bd3cce846e10ddd9a62fd9d483ea0",
}
BASE = Path(__file__).resolve().parents[1]


def progress(**values):
    print("::orx:: " + json.dumps(values), flush=True)


def event(name, values):
    print(name, json.dumps(values, sort_keys=True), flush=True)


def process(args, evidence):
    env = {k: os.environ[k] for k in ("PATH", "LANG", "TZ", "LC_ALL", "HOME", "PYTHONDONTWRITEBYTECODE",
                                      "HIS_GYM_XVFB", "HIS_GYM_BROWSER") if k in os.environ}
    with evidence.open("xb") as stream:
        return subprocess.run([sys.executable, "-B", "-m", "hisgym", *map(str, args)],
                              cwd=BASE, env=env, stdout=subprocess.PIPE, stderr=stream, check=False)


def preflight(root, out):
    progress(phase="preflight", step=0, of=3, unit="checks")
    require(sys.platform == "linux" and sys.version_info >= (3, 11), "Linux Python 3.11+ required")
    check()
    source = process(["native-check", "--source", BASE, "--matched"], out / "preflight.log")
    require(source.returncode == 0 and json.loads(source.stdout)["source_verified"] == len(matched.inventory()),
            "Source verification failed")
    progress(step=1, m={"source_pins": len(matched.inventory())})
    assets = audit(root / "benchmarks" / RELEASE, True, site_pins())
    event("ASSETS", assets)
    require(assets == load("integrity.json"), "Recovery assets differ")
    progress(step=2, m={"sites_intact": assets["sites_intact"], "files_intact": assets["ok"]})
    checked = {}
    for key, sha in SEALS.items():
        folder = evidence_store.ARCHIVE / key
        evidence_store._private(folder)
        checked[key] = evidence_store._inventory(folder)
        require(checked[key]["tree_sha256"] == sha, "Historical GUI archive differs")
    event("HISTORY", checked)
    progress(step=3, m={"archive_pins": len(checked)})
    return assets


def control(selector, dest, index):
    folder = dest / f"episode-{index:03d}"
    proc = process(["native", "--source", BASE, "--root", PROJECT, "--case", selector,
                    "--steps", "100", "--seconds", "420", "--agent", f"{sys.executable} examples/finish.py",
                    "--out", folder], dest / f"control-{index:03d}.log")
    row = {"selector": selector, "exit": proc.returncode, "ready": False, "clean": False}
    path = folder / "summary.json"
    if not path.exists():
        row["reason"] = "missing_receipt"
        return row
    report = json.loads(path.read_bytes())
    episode = json.loads((folder / "episode/episode.json").read_bytes())
    row.update(status=report["status"], score=report["score"], clean=report["cleanup_complete"],
               protected=report["protected_state"], independent=report["independent_score"],
               error=episode.get("error_type"), phase=episode.get("error_phase"), location=episode.get("location"),
               receipt=digest(path), policy_calls=report["policy"]["policy_calls"],
               actions=report["gui_actions"], start=report["initial_sha256"], setup=report.get("setup"))
    if report["independent_score"] is True and report["status"] == "scored":
        verified = check_episode(folder)
        row.update(diagnostic_agreement=verified["agrees_with_native"], diagnostic_points=verified["adjusted_points"])
        row["ready"] = (proc.returncode == 0 and row["clean"] is True and verified["score"] == 0
                        and row["protected"] == "preserved" and row["actions"] == 0
                        and report["policy"]["api"] is None and row["policy_calls"] == report["steps"] > 0
                        and report["selector"] == selector and report["site"] == matched.inventory()[selector]["site"])
    return row


def main():
    os.umask(0o077)
    out = evidence_store.stage(os.environ["ORX_RUN_ID"])
    names = list(matched.inventory())
    # Early examples cover every product and the restricted chart start.
    head = [*matched.pairs()[0], "gnuhealth", "openhospital_dedup", "marley_note", "openhospital_lab"]
    names = head + [n for n in names if n not in head]
    cfg = dict(revision=os.environ["ORX_COMMIT"], command="empty_finish", models=0, requests=0,
               cohort=names, num_cases=len(names), seconds=420, step_budget=100, full_hash=True)
    (out / "config.json").write_text(json.dumps(cfg))
    event("BRIDGE_CONFIG", cfg)
    assets = preflight(PROJECT, out)
    progress(phase="rollout", step=0, of=len(names), unit="controls")
    rows, stop = [], False
    for i, name in enumerate(names, 1):
        if stop:
            row = dict(selector=name, ready=False, status="blocked_after_uncertain_cleanup")
        else:
            try:
                row = control(name, out, i)
            except Exception as exc:
                import traceback
                (out / f"failure-{i}.log").write_text(traceback.format_exc())
                row = dict(selector=name, ready=False, status="control_error", error=type(exc).__name__)
            stop = not row.get("clean")
        event("CONTROL", row)
        rows.append(row)
        progress(step=i, m={"control_passes": sum(x["ready"] for x in rows)})
    progress(phase="export", step=0, of=2, unit="checks")
    valid = {x["selector"]: x for x in rows if x["ready"]}
    paired = sum(a in valid and b in valid and
                 valid[a]["setup"]["instruction_sha256"] == valid[b]["setup"]["instruction_sha256"]
                 for a, b in matched.pairs())
    data = dict(planned=len(names), controls_ok=len(valid), matched_prompts=paired,
                unscored=sum(r.get("independent") is not True for r in rows),
                protected=sum(r.get("protected") == "preserved" for r in rows),
                initial_keys=len({r["start"] for r in rows if r.get("start")}),
                task_ids=len({matched.inventory()[k]["task"] for k in valid}),
                model_requests=0, rows_sha256=fingerprint(rows))
    (out / "audit.json").write_text(json.dumps({"controls": rows, "summary": data, "assets": assets}))
    event("BRIDGE_AUDIT", data)
    progress(step=1, m={"verified_cases": len(valid), "paired_profiles": paired})
    storage = evidence_store.archive(out)
    event("BENCHMARK_STORAGE", storage)
    progress(step=2, m={"project_copy_verified": int(storage["project_copy_verified"])})
    return int(len(names) != len(valid) or paired != 6 or not storage["project_copy_verified"])


if __name__ == "__main__":
    raise SystemExit(main())
