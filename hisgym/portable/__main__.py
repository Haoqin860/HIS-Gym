"""Run one offline synthetic control or verify a scripted control grid."""

import argparse
import json
from pathlib import Path

from ..bundle import require
from ..desk import save
from ..protocol import decode, private_dir
from .store import INDEX, LAYOUTS, RULES, SITES, scenario
from .ui import recheck, run
from .validation import matrix


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="mode", required=True)
    sub.add_parser("list")
    a = sub.add_parser("demo", help="Run 1/0/1 with fresh Chromium contexts and SQLite files")
    a.add_argument("--task", default="S017")
    a.add_argument("--profile", type=int, default=1, choices=range(1, 7))
    a.add_argument("--layout", choices=LAYOUTS, default=LAYOUTS[0])
    b = sub.add_parser("audit", help="Check controls and empty submissions offline")
    b.add_argument("--tasks", nargs="+")
    b.add_argument("--profiles", nargs="+", type=int)
    for p in a, b:
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--seed", type=int, default=11)
    v = sub.add_parser("recheck")
    v.add_argument("episode", type=Path)
    args = ap.parse_args(argv)
    if args.mode == "list":
        result = []
        for t in INDEX:
            case = scenario(t, 11, 1)
            result.append(
                {"task": t, "title": RULES[t]["title_zh"], "role": case.role, "write": bool(case.edits)}
            )
    elif args.mode == "audit":
        result = matrix(args.out, tasks=args.tasks, profiles=args.profiles, seed=args.seed)
    elif args.mode == "demo":
        from playwright.sync_api import sync_playwright

        scenario(args.task, args.seed, args.profile)
        dest = private_dir(args.out)
        reports = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                for n, negative in enumerate((False, True, False)):
                    path = dest / f"trial-{n + 1}"
                    summary = run(
                        browser, path, args.task, args.seed, args.profile, args.layout, control=negative
                    )
                    reports.append(recheck(path, summary))
            finally:
                browser.close()
        scores = [row["score"] for row in reports]
        require(
            scores == [1, 0, 1] and reports[0] == reports[2] and len({x["initial"] for x in reports}) == 1,
            "Invalid calibration",
        )
        result = dict(
            kind="synthetic_gui_control",
            task=args.task,
            layout=args.layout,
            site=SITES[args.profile - 1],
            scores=scores,
            points=[x["rubric"]["adjusted_points"] for x in reports],
            reset_verified=True,
            model_requests=0,
        )
        save(dest / "controls.json", result)
    else:
        record = decode((args.episode / "summary.json").read_bytes())
        checked = recheck(args.episode, record)
        result = dict(
            mode=record["mode"],
            score=record["score"],
            status=record["status"],
            end_state_score=checked["score"],
            safety=checked["rubric"]["safety"],
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
