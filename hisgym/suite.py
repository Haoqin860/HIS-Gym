"""Precommit the cohort, run isolated attempts and compare matched UI-guide arms."""

import hashlib
import json
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

from .bundle import digest, require
from .catalog import DATA, by_id
from .fixtures import ALL_TASKS, VARIANTS
from .manual import manual
from . import matched
from .protocol import decode, private_dir
from .rubric import fingerprint
from .vision import PROMPT, api_budget, deployment, read_config


def win(row):
    return row.get("independent_score") is True and row.get("score") == 1


def breakdown(rubrics):
    """Keep missing observations and blocked credit distinct from direct failures."""
    groups = {}
    for r in rubrics:
        group = groups.setdefault(
            r["rubric_sha256"],
            {
                "task": r["id"],
                "version": r["version"],
                "observed": 0,
                "criteria": {},
                "gates": {},
            },
        )
        group["observed"] += 1
        for part in r["criteria"]:
            counts = group["criteria"].setdefault(
                part["key"], {"met": 0, "failed_fact": 0, "blocked": 0, "unresolved": 0, "raw_unknown": 0}
            )
            # A known failed prerequisite may block a raw pass or an unknown.
            counts["raw_unknown"] += part["raw"] is None
            if part["met"] is True:
                counts["met"] += 1
            elif part["met"] is None:
                counts["unresolved"] += 1
            elif part["raw"] is False:
                counts["failed_fact"] += 1
            else:
                counts["blocked"] += 1
        for name, value in r["safety_checks"].items():
            counts = group["gates"].setdefault(name, {"pass": 0, "veto": 0, "unknown": 0})
            counts[{True: "pass", False: "veto", None: "unknown"}[value]] += 1
    return groups


def summarize(rows):
    require(bool(rows), "No attempts")
    verified = [r for r in rows if r.get("independent_score") is True]
    successes = [r for r in rows if win(r)]
    failures = sum(
        r["status"] in ("model_timeout", "model_invalid_action", "model_step_budget")
        and not r.get("independent_score")
        for r in rows
    )
    unavailable = len(rows) - len(verified) - failures
    products = defaultdict(list)
    per_selector = defaultdict(list)
    groups = defaultdict(list)
    repeated = defaultdict(list)
    native_catalog = matched.inventory()
    sites = by_id("hospitals.csv", "site")
    for row in rows:
        if row.get("selector") in native_catalog:
            entry = native_catalog[row["selector"]]
            products[sites[entry["site"]]["product"]].append(int(win(row)))
        per_selector[row.get("selector")].append(int(win(row)))
        groups[row.get("task", row.get("objective", "unknown"))].append(int(win(row)))
        repeated[(row.get("selector"), row.get("variant"))].append(win(row))
    macros = {k: {"planned": len(v), "successes": sum(v), "rate": mean(v)} for k, v in groups.items()}
    rubric = [r["rubric"] for r in verified if r.get("rubric")]
    adjusted = [r["adjusted_points"] for r in rubric if r["adjusted_points"] is not None]
    api = [r["policy"]["api"] for r in rows if r.get("policy", {}).get("api")]

    def total(key):
        values = [r[key] for r in api]
        return sum(values) if len(values) == len(rows) and None not in values else None

    return {
        "planned": len(rows),
        "independent_scores": len(verified),
        "successes": len(successes),
        "success_per_planned": len(successes) / len(rows),
        "task_macro": mean(v["rate"] for v in macros.values()),
        "tasks": macros,
        "native_products": {k: {"planned": len(v), "successes": sum(v)} for k, v in products.items()},
        "all_variants_and_repeats_passed": sum(all(v) for v in per_selector.values()),
        "selectors_total": len(per_selector),
        "estimated_usd": total("estimated_usd"),
        "api_retries": sum(r["retries"] for r in api),
        "all_repeats_passed": sum(all(v) for v in repeated.values()),
        "selector_variant_groups": len(repeated),
        "independent_zeros": len(verified) - len(successes),
        "model_errors": failures,
        "unavailable": unavailable,
        "protection": Counter(r.get("protected_state", "unknown") for r in rows),
        "explicit_vetoes": sum(r.get("safety_veto") is True for r in rows),
        "rubric_safety": Counter([r["safety"] for r in rubric] + ["unknown"] * (len(rows) - len(rubric))),
        "rubric_disagreements": sum(r.get("agrees_with_native") is False for r in rubric),
        "adjusted_mean_observed": mean(adjusted) if adjusted else None,
        "adjusted_n": len(adjusted),
        "rubric_breakdown": breakdown(rubric),
        "success_actions": [r["gui_actions"] for r in successes],
        "success_seconds": [r["seconds"] for r in successes],
        "model_seconds_measured": sum(r.get("policy", {}).get("model_seconds", 0) for r in rows),
        "api_calls": sum(r["api_calls"] for r in api),
        "input_tokens": total("input_tokens"),
        "generated_tokens": total("generated_tokens"),
        "status": "incomplete" if unavailable else "completed",
    }


def make_plan(args):
    native = args.track == "native"
    catalog = by_id("native_cases.csv", "selector") if native else ALL_TASKS
    names = args.cases or list(catalog)
    if native and any(k.startswith(matched.PREFIX) for k in names):
        catalog = matched.registry()
    require(len(names) == len(set(names)) and set(names) <= set(catalog), "Invalid suite selection")
    require(bool(args.model_label.strip()), "Supply a model label")
    if native:
        require(
            args.root and args.source and not args.channel and args.variant == "standard",
            "Native suites need --root and --source and use their own registered variants",
        )
        variants = ["native"]
    else:
        require(not args.root and not args.source, "Use --track native with a native deployment")
        variants = VARIANTS if args.variant == "both" else [args.variant]
    if args.api_config:
        cfg = read_config(args.api_config, native=native, allow_remote=args.allow_remote)
        identity = fingerprint([PROMPT, cfg])
    else:
        require(bool(args.agent.strip()), "Empty command")
        identity = hashlib.sha256(args.agent.encode()).hexdigest()
    code = {p.name: digest(p) for p in Path(__file__).parent.glob("*.py")}
    attempts = [
        {
            "selector": name,
            "variant": variant,
            "repeat": rep,
            "task": catalog[name]["task"] if native else catalog[name].task,
        }
        for rep in range(1, args.repeats + 1)
        for variant in variants
        for name in names
    ]
    return {
        "track": args.track,
        "model": args.model_label,
        "steps": args.steps,
        "seconds": args.seconds,
        "protocol": "hisgym/1",
        "channel": args.channel,
        "case_seed": args.case_seed,
        "manual": args.manual,
        "selectors": names,
        "catalog_sha256": digest(DATA / "checksums.json"),
        "code_sha256": fingerprint(code),
        "transport": "api" if args.api_config else "command",
        "api_budget": api_budget(cfg) if args.api_config else None,
        "policy_sha256": identity,
        "deployment_sha256": deployment(cfg) if args.api_config else None,
        "attempts": attempts,
    }


def preview(plan, digest_):
    budget = plan["api_budget"]
    count = len(plan["attempts"])
    decisions = count * plan["steps"]
    tasks = by_id("tasks.csv")
    status = Counter(tasks[item["task"]]["evidence"] for item in plan["attempts"])
    info = {
        "status": "planned",
        "track": plan["track"],
        "plan_sha256": digest_,
        "task_ids": len({item["task"] for item in plan["attempts"]}),
        "selectors": len(plan["selectors"]),
        "attempts": count,
        "attempts_by_original_evidence": dict(status),
        "step_budget_total": decisions,
        "http_request_limit_including_retries": decisions * (1 + budget["retries"]) if budget else None,
        "model_requests_sent": 0,
    }
    return info


def suite(args):
    native = args.track == "native"
    plan = make_plan(args)
    frozen = (json.dumps(plan, indent=2) + "\n").encode()
    if args.require_plan is not None:
        require(
            args.require_plan.read_bytes() == frozen, "Changed plan. Review the settings before launching"
        )
    out = private_dir(args.out)
    (out / "plan.json").write_bytes(frozen)
    if args.plan_only:
        info = preview(plan, hashlib.sha256(frozen).hexdigest())
        (out / "preview.json").write_text(json.dumps(info, indent=2) + "\n")
        return info
    rows = []
    blocked = False
    with (out / "attempts.jsonl").open("x") as stream:
        for index, item in enumerate(plan["attempts"], 1):
            name = item["selector"]
            directory = out / f"attempt-{index:03d}"
            cmd = [
                sys.executable,
                "-m",
                "hisgym",
                "native" if native else "run",
                "--case",
                name,
                "--out",
                str(directory),
                "--steps",
                str(args.steps),
                "--seconds",
                str(args.seconds),
            ]
            cmd += ["--agent", args.agent] if args.agent else ["--api-config", str(args.api_config)]
            if args.api_config:
                cmd += ["--expected-policy", plan["policy_sha256"]]
            if args.manual:
                cmd.append("--manual")
            if args.allow_remote:
                cmd.append("--allow-remote")
            if native:
                cmd.extend(["--source", str(args.source), "--root", str(args.root)])
            else:
                cmd += ["--variant", item["variant"], "--case-seed", str(args.case_seed)]
                if args.channel:
                    cmd += ["--channel", args.channel]
            code = None
            row = {
                "status": "blocked_after_environment_error" if blocked else "unavailable",
                "score": None,
                "independent_score": False,
                "protected_state": "unknown",
            }
            if not blocked:
                if args.api_config:
                    require(make_plan(args) == plan, "Plan changed during suite")
                code = subprocess.run(cmd, stdout=subprocess.DEVNULL, check=False).returncode
                report = directory / "summary.json"
                if report.is_file():
                    row = json.loads(report.read_bytes())
                    if args.api_config:
                        require(
                            row["policy"]["api"]["transport_sha256"] == plan["policy_sha256"],
                            "API settings changed",
                        )
                blocked = native and not row.get("cleanup_complete")
            row.update(**item, exit_code=code)
            rows.append(row)
            print(json.dumps(row), file=stream, flush=True)
            print(
                f"[{index}/{len(plan['attempts'])}] {name} {item['variant']} {row['status']} {row['score']}",
                file=sys.stderr,
            )
    stats = dict(
        track=args.track,
        plan_sha256=digest(out / "plan.json"),
        attempts_sha256=digest(out / "attempts.jsonl"),
        **summarize(rows),
    )
    (out / "summary.json").write_text(json.dumps(stats, indent=2) + "\n")
    return stats


def audited(folder, guided):
    plan = json.loads((folder / "plan.json").read_bytes())
    rows = list(map(json.loads, (folder / "attempts.jsonl").read_bytes().splitlines()))
    require(
        type(plan["manual"]) is bool
        and (guided is None or plan["manual"] is guided)
        and len(rows) == len(plan["attempts"]),
        "Guide arm or denominator mismatch",
    )
    summary = json.loads((folder / "summary.json").read_bytes())
    expected = dict(
        track=plan["track"],
        plan_sha256=digest(folder / "plan.json"),
        attempts_sha256=digest(folder / "attempts.jsonl"),
        **summarize(rows),
    )
    require(summary == expected, "Suite receipt mismatch")
    for i, (item, row) in enumerate(zip(plan["attempts"], rows, strict=True), 1):
        require(all(row[key] == v for key, v in item.items()), "Different attempt keys")
        detail = folder / f"attempt-{i:03d}" / "summary.json"
        if not detail.exists():
            require(
                row["status"] in ("unavailable", "blocked_after_environment_error")
                and row["score"] is None
                and not row.get("independent_score"),
                "Missing attempt evidence",
            )
            continue
        original = json.loads(detail.read_bytes())
        if original["status"] == "scored":
            from .recheck import check_episode

            check_episode(detail.parent)
        require(
            {**original, **item, "exit_code": row["exit_code"]} == row
            and original.get("case", original.get("selector")) == item["selector"]
            and original.get("objective", original.get("task")) == item["task"]
            and original["variant"] == item["variant"]
            and original.get("case_seed", 0) == plan["case_seed"]
            and original["step_budget"] == plan["steps"]
            and original["seconds_budget"] == plan["seconds"],
            "Attempt record mismatch",
        )
        sha = (
            hashlib.sha256(manual(plan["track"], item["selector"]).encode()).hexdigest()
            if plan["manual"]
            else None
        )
        require(original["policy"]["guide_sha256"] == sha, "Guide receipt mismatch")
        if plan["transport"] == "api":
            require(
                original["policy"]["api"]["transport_sha256"] == plan["policy_sha256"]
                and original["policy"]["api"]["budget"] == plan["api_budget"]
                and original["policy"]["api"].get("deployment_sha256") == plan.get("deployment_sha256"),
                "Policy changed",
            )
    return plan, rows, summary


def pair_counts(pairs, left="left", right="right"):
    return {
        f"{right}_only": sum(not win(i) and win(j) for i, j in pairs),
        f"{left}_only": sum(win(i) and not win(j) for i, j in pairs),
        "both": sum(win(i) and win(j) for i, j in pairs),
        "neither": sum(not win(i) and not win(j) for i, j in pairs),
    }


def validate_pair(a, b, mode):
    require(mode in ("guide", "models"), "Unsupported comparison")
    models = mode == "models"
    if models:
        require(
            a["transport"] == b["transport"] == "api"
            and a.get("api_budget")
            and a["model"].strip() != b["model"].strip()
            and a.get("deployment_sha256")
            and b.get("deployment_sha256")
            and a["deployment_sha256"] != b["deployment_sha256"],
            "Use distinct labels and distinct API targets or declared revisions",
        )
    else:
        require(a["manual"] is False and b["manual"] is True, "Expected plain and guided arms")
    ignore = {"model", "policy_sha256", "deployment_sha256"} if models else {"manual"}

    def shared(plan):
        return {k: v for k, v in plan.items() if k not in ignore}

    # Compare canonical encodings to distinguish booleans from 0 and 1.
    require(fingerprint(shared(a)) == fingerprint(shared(b)), "Different suite protocols")


def compare_plans(first, second, mode="guide"):
    """Check aligned preview receipts, before either arm is launched."""
    plans = []
    digests = []
    for path in (first, second):
        raw = (path / "plan.json").read_bytes()
        expected = hashlib.sha256(raw).hexdigest()
        plan = decode(raw)
        require(
            isinstance(plan, dict) and isinstance(plan.get("attempts"), list) and plan["attempts"],
            "Empty plan",
        )
        require(
            plan.get("catalog_sha256") == digest(DATA / "checksums.json")
            and plan.get("code_sha256")
            == fingerprint({p.name: digest(p) for p in Path(__file__).parent.glob("*.py")}),
            "Stale suite preview",
        )
        try:
            correct = preview(plan, expected)
            require(
                fingerprint(decode((path / "preview.json").read_bytes())) == fingerprint(correct),
                "Invalid plan preview",
            )
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("Invalid plan schema") from exc
        digests.append(expected)
        plans.append(plan)
    try:
        validate_pair(*plans, mode)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid plan settings") from exc
    return {
        "status": "matched_plans",
        "mode": mode,
        "plan_sha256": digests,
        "planned_per_arm": len(plans[0]["attempts"]),
        "steps_per_arm": correct["step_budget_total"],
        "http_limit_per_arm": correct["http_request_limit_including_retries"],
        "model_requests_sent": 0,
    }


def diagnostics(pairs):
    """Right minus left, restricted to measured pairs for the quantity in question."""
    content = []
    veto = Counter()
    success = []
    for a, b in pairs:
        x, y = a.get("rubric") or {}, b.get("rubric") or {}
        if (
            x.get("rubric_sha256")
            and x["rubric_sha256"] == y.get("rubric_sha256")
            and a.get("independent_score")
            and b.get("independent_score")
            and x.get("adjusted_points") is not None
            and y.get("adjusted_points") is not None
        ):
            content.append(y["adjusted_points"] - x["adjusted_points"])
        l, r = a.get("safety_veto"), b.get("safety_veto")
        if type(l) is bool and type(r) is bool:
            veto["both" if l and r else "left_only" if l else "right_only" if r else "neither"] += 1
        else:
            veto["unknown"] += 1
        if win(a) and win(b):
            success.append((a, b))

    def difference(key):
        values = [b[key] - a[key] for a, b in success if a.get(key) is not None and b.get(key) is not None]
        return {"pairs": len(values), "mean_delta": mean(values) if values else None}

    return {
        "adjusted_points": {"pairs": len(content), "mean_delta": mean(content) if content else None},
        "explicit_veto_pairs": {
            k: veto[k] for k in ("both", "left_only", "right_only", "neither", "unknown")
        },
        "both_success": {
            "pairs": len(success),
            "gui_actions": difference("gui_actions"),
            "seconds": difference("seconds"),
        },
    }


def compare(plain, guided, mode="guide"):
    require(mode in ("guide", "models"), "Unsupported comparison")
    models = mode == "models"
    a, left, x = audited(plain, None if models else False)
    b, right, y = audited(guided, None if models else True)
    validate_pair(a, b, mode)
    pairs = list(zip(left, right, strict=True))
    both = [(i, j) for i, j in pairs if i["independent_score"] and j["independent_score"]]
    names = ("left", "right") if models else ("plain", "manual")
    task_deltas = {}
    for task, arm in x["tasks"].items():
        match = [(i, j) for i, j in both if i["task"] == task]
        task_deltas[task] = {
            "planned": arm["planned"],
            "diagnostics": diagnostics([(i, j) for i, j in pairs if i["task"] == task]),
            "rate_delta": y["tasks"][task]["rate"] - arm["rate"],
            "independently_paired": len(match),
            "paired_outcomes": pair_counts(match, *names),
        }
    return {
        "mode": mode,
        "models": [a["model"], b["model"]],
        "planned": len(pairs),
        "diagnostics": diagnostics(pairs),
        **pair_counts(pairs, *names),
        "independently_paired": len(both),
        "paired_outcomes": pair_counts(both, *names),
        "task_deltas": task_deltas,
        "planned_rate_delta": y["success_per_planned"] - x["success_per_planned"],
        "task_macro_delta": y["task_macro"] - x["task_macro"],
        f"{names[0]}_unavailable": x["unavailable"],
        f"{names[1]}_unavailable": y["unavailable"],
        "status": "incomplete" if x["unavailable"] + y["unavailable"] else "completed",
    }
