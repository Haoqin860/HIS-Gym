"""Command line for the public kit and the optional native bridge."""

import argparse
import json
import sys
from contextlib import ExitStack
from pathlib import Path

from .catalog import check, load, site_pins
from .fixtures import ALL_TASKS as TASKS
from .fixtures import VARIANTS, rule_for


def add_policy(cli):
    choice = cli.add_mutually_exclusive_group(required=True)
    choice.add_argument("--agent", help="Trusted local action process")
    choice.add_argument("--api-config", type=Path, help="Vision transport JSON without credentials")
    cli.add_argument(
        "--allow-remote", action="store_true", help="Opt in to HTTPS for synthetic practice only"
    )
    cli.add_argument("--manual", action="store_true", help="Include a brief UI guide with each observation")


def parse_args():
    parser = argparse.ArgumentParser(prog="hisgym")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="Verify the exported catalogs, checksums and joins")
    sub.add_parser("audit-rules", help="Check point loss and veto behavior for each rubric")
    matrix = sub.add_parser("coverage", help="Export task, deployment and site coverage with evidence")
    matrix.add_argument("--out", type=Path, required=True)
    sheet = sub.add_parser("sheet", help="Prepare a blank rubric or calculate a manual preview")
    sheet.add_argument("task_id")
    sheet.add_argument("--draft", action="store_true")
    sheet.add_argument("--facts", type=Path)
    review = sub.add_parser("recheck", help="Regrade practice or verify native episode receipts offline")
    review.add_argument("directory", type=Path)
    panel = sub.add_parser("review-forms", help="Prepare two independent 500-task content review sheets")
    panel.add_argument("--out", type=Path, required=True)
    reconcile = sub.add_parser(
        "review-pair", help="Measure paired agreement and identify tasks for adjudication"
    )
    reconcile.add_argument("first", type=Path)
    reconcile.add_argument("second", type=Path)
    reconcile.add_argument("--out", type=Path, required=True)
    materials = sub.add_parser("review-export", help="Export review tables and coverage by category")
    materials.add_argument("--out", type=Path, required=True)
    listing = sub.add_parser("list", help="Print matching JSON records, one per line")
    listing.add_argument(
        "table",
        choices=[
            "tasks",
            "hospitals",
            "environments",
            "native",
            "matched",
            "cards",
            "rules",
            "practice-rules",
            "review-rules",
            "designs",
        ],
    )
    listing.add_argument("--search", default="")
    listing.add_argument("--evidence", choices=["api", "business_only", "pending"])
    explorer = sub.add_parser("explore", help="Export a standalone, offline catalog browser")
    explorer.add_argument("--out", type=Path, required=True)
    batch = sub.add_parser("suite", help="One attempt per selected practice or native case")
    stage = batch.add_mutually_exclusive_group()
    stage.add_argument(
        "--plan-only",
        action="store_true",
        help="Validate settings and write a plan without any model or browser calls",
    )
    stage.add_argument(
        "--require-plan", type=Path, help="Refuse to run unless this saved plan matches exactly"
    )
    batch.add_argument("--track", choices=["practice", "native"], required=True)
    batch.add_argument("--cases", nargs="+", help="Default: all cases in the selected track")
    add_policy(batch)
    batch.add_argument("--case-seed", type=int, default=0)
    batch.add_argument("--variant", choices=[*VARIANTS, "both"], default="standard")
    batch.add_argument("--repeats", type=int, choices=range(1, 11), default=1)
    pair = sub.add_parser("compare", help="Audit matched UI-guide arms or two API models")
    pair.add_argument(
        "--plans-only", action="store_true", help="Check two preview directories before running"
    )
    pair.add_argument("left", type=Path)
    pair.add_argument("right", type=Path)
    pair.add_argument("--mode", choices=("guide", "models"), default="guide")
    batch.add_argument("--model-label", required=True)
    batch.add_argument("--steps", type=int, default=100)
    batch.add_argument("--seconds", type=int, default=420)
    batch.add_argument("--out", type=Path, required=True)
    batch.add_argument("--source", type=Path)
    batch.add_argument("--root", type=Path)
    batch.add_argument("--channel", choices=["chrome", "msedge"])
    operator = sub.add_parser("native-check", help="Check native source and optionally the site assets")
    operator.add_argument("--matched", action="store_true", help="Also pin the 12 chart starts")
    operator.add_argument("--source", type=Path, required=True)
    operator.add_argument("--bundle", type=Path)
    operator.add_argument("--hash", action="store_true")
    for key, help_text in (
        ("demo", "Run scripted practice controls"),
        ("run", "Evaluate a practice policy"),
        ("native", "Run a native policy on an approved deployment"),
    ):
        cli = sub.add_parser(key, help=help_text)
        cli.add_argument("--out", type=Path, required=True, help="A directory that does not yet exist")
        if key == "native":
            cli.add_argument("--source", type=Path, required=True)
            cli.add_argument("--root", type=Path, required=True)
            cli.add_argument("--case", required=True, help="A selector from list native")
        else:
            cli.add_argument(
                "--case",
                choices=list(TASKS) + (["all"] if key == "demo" else []),
                default="all" if key == "demo" else "contact",
            )
            cli.add_argument("--channel", choices=["chrome", "msedge"], help="Use an installed browser")
            cli.add_argument("--case-seed", type=int, default=0)
            cli.add_argument("--variant", choices=VARIANTS, default="standard")
            cli.add_argument("--headed", action="store_true")
        if key != "demo":
            add_policy(cli)
            cli.add_argument("--expected-policy", help=argparse.SUPPRESS)
        cli.add_argument("--steps", type=int, default=100 if key == "native" else 32)
        cli.add_argument("--seconds", type=int, default=420)
    args = parser.parse_args()
    seed = getattr(args, "case_seed", 0)
    if not 0 <= seed < 2**32 or (seed and getattr(args, "track", "practice") == "native"):
        parser.error("Use a 32-bit nonnegative case seed on practice only")
    if not 1 <= getattr(args, "steps", 1) <= 1000 or not 1 <= getattr(args, "seconds", 1) <= 3600:
        parser.error("Use 1–1000 steps and 1–3600 seconds")
    if getattr(args, "allow_remote", False) and (
        not args.api_config or args.command == "native" or getattr(args, "track", "practice") == "native"
    ):
        parser.error("Remote transport is opt-in for synthetic practice only")
    if getattr(args, "hash", False) and not args.bundle:
        parser.error("--hash requires --bundle")
    if getattr(args, "evidence", None) and args.table not in ("tasks", "cards", "designs"):
        parser.error("--evidence applies to tasks, cards and designs")
    return args


def records(args):
    if args.table == "matched":
        from .matched import registry
        rows = list(registry().values())
    elif args.table == "review-rules":
        rows = load("review_rules.jsonl")
    elif args.table == "designs":
        from .design import blueprints

        rows = blueprints()
    elif args.table == "practice-rules":
        rows = [dict(selector=k, **rule_for(k)) for k in TASKS]
    elif args.table == "environments":
        rows = [dict(environment=k, **v) for k, v in load("environments.json").items()]
    else:
        rows = load(
            {"native": "native_cases.csv", "cards": "cards.jsonl", "rules": "rubrics.jsonl"}.get(
                args.table, args.table + ".csv"
            )
        )
    for row in rows:
        text = json.dumps(row, ensure_ascii=False)
        if args.search.casefold() in text.casefold() and (
            not args.evidence or row["evidence"] == args.evidence
        ):
            print(text)


def main():
    args = parse_args()
    try:
        summary = check()
        if args.command == "coverage":
            from .coverage import export

            summary = export(args.out)
        if args.command == "audit-rules":
            from .rubric import audit_intervals, audit_rules

            summary = {
                "catalog": audit_rules(load("rubrics.jsonl")),
                "review": audit_rules(load("review_rules.jsonl")),
                "review_intervals": audit_intervals(load("review_rules.jsonl")),
                "practice": audit_rules(rule_for(k) for k in TASKS),
            }
        if args.command == "sheet":
            from .catalog import by_id
            from .protocol import decode
            from .rubric import score_sheet

            rule = by_id("review_rules.jsonl" if args.draft else "rubrics.jsonl").get(args.task_id)
            if not rule:
                raise ValueError("No such rubric for this task")
            summary = score_sheet(rule, decode(args.facts.read_bytes()) if args.facts else None)
        if args.command == "recheck":
            from .recheck import check_episode

            summary = check_episode(args.directory)
        if args.command == "review-forms":
            from .panel import forms

            summary = forms(args.out)
        if args.command == "review-pair":
            from .panel import compare as review_pair

            summary = review_pair(args.first, args.second, args.out)
        if args.command == "review-export":
            from .review import export

            summary = export(args.out)
        if args.command == "list":
            records(args)
            return 0
        if args.command == "explore":
            from .explorer import export

            export(args.out)
        if args.command == "native-check":
            from .bundle import audit
            from .native import load_source

            with ExitStack() as stack:
                summary["source_verified"] = len(load_source(args.source, stack, include_matched=args.matched)[1])
            if args.bundle:
                summary["bundle"] = audit(args.bundle, args.hash, site_pins())
                if summary["bundle"]["sites_intact"] != 54:
                    summary["status"] = "failed"
        if args.command in ("run", "demo"):
            from .desk import practice

            summary = practice(args)
        if args.command == "compare":
            from .suite import compare, compare_plans

            fn = compare_plans if args.plans_only else compare
            summary = fn(args.left, args.right, args.mode)
        if args.command == "suite":
            from .suite import suite

            summary = suite(args)
        if args.command == "native":
            from .native import run_native

            summary = run_native(args)
        print(json.dumps(summary, ensure_ascii=False))
        return int(summary.get("status") in ("failed", "unscorable", "agent_unavailable", "incomplete"))
    except (ValueError, FileExistsError, FileNotFoundError, ImportError) as exc:
        print(f"Cannot run: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
