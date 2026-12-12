"""Command line for the public kit and the optional native bridge."""

import argparse
import json
import sys
from contextlib import ExitStack
from pathlib import Path

from .catalog import check, load, site_pins
from .fixtures import TASKS


def parse_args():
    parser = argparse.ArgumentParser(prog="hisgym")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="Verify the exported catalogs, checksums and joins")
    listing = sub.add_parser("list", help="Print matching JSON records, one per line")
    listing.add_argument(
        "table", choices=["tasks", "hospitals", "environments", "native", "cards", "rules"]
    )
    listing.add_argument("--search", default="")
    listing.add_argument("--evidence", choices=["api", "business_only", "pending"])
    explorer = sub.add_parser("explore", help="Export a standalone, offline catalog browser")
    explorer.add_argument("--out", type=Path, required=True)
    batch = sub.add_parser("suite", help="One attempt per selected practice or native case")
    batch.add_argument("--track", choices=["practice", "native"], required=True)
    batch.add_argument("--cases", nargs="+", help="Default: all cases in the selected track")
    batch.add_argument("--agent", required=True)
    batch.add_argument("--model-label", required=True)
    batch.add_argument("--steps", type=int, default=100)
    batch.add_argument("--seconds", type=int, default=420)
    batch.add_argument("--out", type=Path, required=True)
    batch.add_argument("--source", type=Path)
    batch.add_argument("--root", type=Path)
    batch.add_argument("--channel", choices=["chrome", "msedge"])
    operator = sub.add_parser("native-check", help="Check native source and optionally the site assets")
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
            cli.add_argument("--headed", action="store_true")
        if key != "demo":
            cli.add_argument(
                "--agent", required=True, help="Trusted local command, launched once per action"
            )
        cli.add_argument("--steps", type=int, default=100 if key == "native" else 32)
        cli.add_argument("--seconds", type=int, default=420)
    args = parser.parse_args()
    if not 1 <= getattr(args, "steps", 1) <= 1000 or not 1 <= getattr(args, "seconds", 1) <= 3600:
        parser.error("Use 1–1000 steps and 1–3600 seconds")
    if getattr(args, "hash", False) and not args.bundle:
        parser.error("--hash requires --bundle")
    if getattr(args, "evidence", None) and args.table not in ("tasks", "cards"):
        parser.error("--evidence applies to tasks and cards")
    return args


def records(args):
    if args.table == "environments":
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
                summary["source_verified"] = len(load_source(args.source, stack)[1])
            if args.bundle:
                summary["bundle"] = audit(args.bundle, args.hash, site_pins())
                if summary["bundle"]["sites_intact"] != 54:
                    summary["status"] = "failed"
        if args.command in ("run", "demo"):
            from .desk import practice

            summary = practice(args)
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
