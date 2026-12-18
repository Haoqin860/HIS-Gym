"""One attempt per selector, with the plan saved before the first browser starts."""

import hashlib
import json
import subprocess
import sys
from collections import Counter

from .bundle import digest, require
from .catalog import DATA, by_id
from .fixtures import TASKS
from .protocol import private_dir


def summarize(rows):
    require(bool(rows), "No attempts")
    verified = [r for r in rows if r.get("independent_score") is True]
    successes = [r for r in verified if r["score"] == 1]
    safety = Counter(r.get("protected_state", "unknown") for r in rows)
    failures = sum(
        r["status"] in ("model_timeout", "model_invalid_action", "model_step_budget") for r in rows
    )
    unavailable = len(rows) - len(verified) - failures
    return {
        "planned": len(rows),
        "independent_scores": len(verified),
        "successes": len(successes),
        "success_per_planned": len(successes) / len(rows),
        "independent_zeros": len(verified) - len(successes),
        "model_errors": failures,
        "unavailable": unavailable,
        "protection": safety,
        "explicit_vetoes": sum(r.get("safety_veto") is True for r in rows),
        "success_actions": [r["gui_actions"] for r in successes],
        "success_seconds": [r["seconds"] for r in successes],
        "status": "incomplete" if unavailable else "completed",
    }


def suite(args):
    native = args.track == "native"
    catalog = by_id("native_cases.csv", "selector") if native else TASKS
    names = args.cases or list(catalog)
    require(len(names) == len(set(names)) and set(names) <= set(catalog), "Invalid suite selection")
    require(
        bool(args.model_label.strip()) and bool(args.agent.strip()), "Supply a model label and command"
    )
    if native:
        require(
            args.root and args.source and not args.channel, "Native suites need --root and --source"
        )
    else:
        require(not args.root and not args.source, "Use --track native with a native deployment")
    out = private_dir(args.out)
    plan = {
        "track": args.track,
        "model": args.model_label,
        "steps": args.steps,
        "seconds": args.seconds,
        "selectors": names,
        "catalog_sha256": digest(DATA / "checksums.json"),
        "agent_command_sha256": hashlib.sha256(args.agent.encode()).hexdigest(),
    }
    (out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    rows = []
    with (out / "attempts.jsonl").open("x") as stream:
        for index, name in enumerate(names):
            directory = out / f"attempt-{index + 1:03d}"
            cmd = [
                sys.executable,
                "-m",
                "hishub",
                "native" if native else "run",
                "--case",
                name,
                "--out",
                str(directory),
                "--steps",
                str(args.steps),
                "--seconds",
                str(args.seconds),
                "--agent",
                args.agent,
            ]
            if native:
                cmd.extend(["--source", str(args.source), "--root", str(args.root)])
            elif args.channel:
                cmd.extend(["--channel", args.channel])
            code = subprocess.run(cmd, stdout=subprocess.DEVNULL, check=False).returncode
            report = directory / "summary.json"
            row = {
                "status": "unavailable",
                "score": None,
                "independent_score": False,
                "protected_state": "unknown",
            }
            if report.is_file():
                row = json.loads(report.read_bytes())
            row.update(selector=name, exit_code=code)
            rows.append(row)
            print(json.dumps(row), file=stream, flush=True)
            print(
                f"[{index + 1}/{len(names)}] {name}  {row['status']}  {row['score']}", file=sys.stderr
            )
            if native and not row.get("cleanup_complete"):
                # A possible cleanup failure must not lead to more native processes.
                for remaining in names[index + 1 :]:
                    row = {
                        "selector": remaining,
                        "status": "blocked_after_environment_error",
                        "score": None,
                    }
                    rows.append(row)
                    print(json.dumps(row), file=stream, flush=True)
                break
    stats = dict(track=args.track, **summarize(rows))
    (out / "summary.json").write_text(json.dumps(stats, indent=2) + "\n")
    return stats
