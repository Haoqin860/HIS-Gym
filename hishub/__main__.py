"""Command line for the public kit and the optional native bridge."""

import argparse
import json
import sys
from contextlib import ExitStack
from pathlib import Path

from . import __version__, catalog, metrics, rubric
from .catalog import check, load, site_pins
from .fixtures import TASKS


def parse_args():
    parser = argparse.ArgumentParser(
        prog="hishub",
        description="HIS-Hub · A GUI benchmark for hospital information systems",
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version=f"HIS-Hub {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="Verify the exported catalogs, checksums and joins")
    listing = sub.add_parser("list", help="Print matching JSON records, one per line")
    listing.add_argument(
        "table",
        choices=[
            "tasks",
            "categories",
            "workflows",
            "conditions",
            "hospitals",
            "environments",
            "native",
            "cards",
            "rules",
        ],
    )
    listing.add_argument("--search", default="")
    listing.add_argument("--category", choices=list("ABCDEFGHIJKL"), help="Filter tasks by category")
    listing.add_argument("--site", help="Limit conditions to a virtual hospital")
    show = sub.add_parser("show", help="Inspect one original task and the rules used at each site")
    show.add_argument("task")
    show.add_argument("--site")
    sub.add_parser(
        "audit-rules", help="Test dependencies and safety gates without connecting to an HIS"
    )
    sub.add_parser("example", help="Work through a 45/100 scheduling near miss using Boolean facts")
    sub.add_parser("fixture", help="Write 1,856 synthetic records for arithmetic tests").add_argument(
        "--out", type=Path, required=True
    )
    sub.add_parser("score", help="Aggregate a complete, de-identified condition ledger").add_argument(
        "input", type=Path
    )
    compare = sub.add_parser("compare", help="Paired comparison of two ledgers using the same protocol")
    compare.add_argument("left", type=Path)
    compare.add_argument("right", type=Path)
    sheet = sub.add_parser(
        "rubric", help="Create a blank fact sheet or preview the points for one rubric"
    )
    sheet.add_argument("unit", help="Condition ID from conditions.csv")
    sheet.add_argument("--input", type=Path)
    explorer = sub.add_parser("explore", help="Export a standalone, offline catalog browser")
    explorer.add_argument("--out", type=Path, required=True)
    batch = sub.add_parser(
        "suite", help="Run practice or the legacy native bridge, separate from the 500-task study"
    )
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
        ("native", "Run the legacy bridge on an authorized installation"),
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
    if getattr(args, "category", None) and args.table != "tasks":
        parser.error("--category applies to tasks")
    if args.command == "list" and args.site and args.table != "conditions":
        parser.error("--site applies to conditions")
    return args


def records(args):
    if args.table == "tasks":
        rows = catalog.tasks_with_labels()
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
        if (
            args.search.casefold() in text.casefold()
            and (not args.category or row["category"] == args.category)
            and (not args.site or row["site"] == args.site)
        ):
            print(text)


def example():
    item = catalog.show("UT-5E87757DC5AF", "dx24/openclinicga/com")
    (row,) = item["conditions"]
    rule = item["rubrics"][row["rule"]]
    mark = rubric.grade(
        rule,
        {"original": True, "day": True, "time": False, "listing": False},
        dict.fromkeys(rule["safety_gates"], True),
        verified=True,
    )
    return dict(
        kind="arithmetic_example",
        task=row["task"],
        site=row["site"],
        case="Right booking and day, wrong time. The calendar does not show the requested slot.",
        points=mark["adjusted_points"],
        strict=mark["strict"],
        safety=mark["safety"],
        earned={c["key"]: c["earned"] for c in mark["criteria"]},
    )


def main():
    args = parse_args()
    try:
        summary = check()
        if args.command == "list":
            records(args)
            return 0
        if args.command == "show":
            summary = catalog.show(args.task, args.site)
        if args.command == "example":
            summary = example()
        if args.command == "audit-rules":
            rules = load("rubrics.jsonl")
            summary = {
                "mutations": rubric.audit_rules(rules),
                "enumeration": rubric.audit_intervals(rules),
            }
        if args.command == "fixture":
            summary = metrics.fixture(args.out)
        if args.command == "score":
            summary = metrics.summarize(metrics.read(args.input))
        if args.command == "compare":
            summary = metrics.compare(metrics.read(args.left), metrics.read(args.right))
        if args.command == "rubric":
            record = catalog.by_id("conditions.csv", "unit").get(args.unit)
            if not record:
                raise ValueError("Unknown condition ID")
            rule = catalog.by_id("rubrics.jsonl", "rule")[record["rule"]]
            summary = rubric.score_sheet(rule, metrics.read(args.input) if args.input else None)
        if args.command == "explore":
            from .explorer import export

            export(args.out)
            summary = dict(
                path=str(args.out),
                tasks=summary["inventory"],
                conditions=summary["conditions"],
                offline=True,
            )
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
        print(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False))
        return int(summary.get("status") in ("failed", "unscorable", "agent_unavailable", "incomplete"))
    except (ValueError, OSError, ImportError) as exc:
        print(f"Cannot run: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
