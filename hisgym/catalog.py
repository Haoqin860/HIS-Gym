"""Join by stable identifiers. Native evidence never implies a Cartesian product."""

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

from .bundle import digest, require

DATA = Path(__file__).parent / "data"


def load(name):
    path = DATA / name
    with path.open(encoding="utf-8", newline="") as f:
        if name.endswith(".jsonl"):
            return list(map(json.loads, f))
        if name.endswith(".csv"):
            return list(csv.DictReader(f))
        return json.load(f)


def by_id(name, key="id"):
    rows = load(name)
    result = {row[key]: row for row in rows}
    require(len(rows) == len(result) and all(result), f"Missing or duplicate {key} in {name}")
    return result


def site_pins():
    return {k: v["component_manifest_sha256"] for k, v in by_id("hospitals.csv", "site").items()}


def check():
    pins = load("checksums.json")
    for name, sha in pins.items():
        require(digest(DATA / name) == sha, f"Digest mismatch for {name}")
    envs = load("environments.json")
    sites = by_id("hospitals.csv", "site")
    tasks = by_id("tasks.csv")
    evidenced = by_id("evidenced.csv")
    rules = by_id("rubrics.jsonl")
    cards = by_id("cards.jsonl")
    cases = by_id("native_cases.csv", "selector")
    sources = by_id("attribution.csv")
    issues = by_id("issues.csv")
    alternates = by_id("alternates.jsonl")
    require(len(issues) == 33 and issues.keys() <= tasks.keys() - evidenced.keys(), "Issue index")
    require(
        len(alternates) == 2
        and not alternates.keys() & tasks.keys()
        and all(
            x["replaces"] in issues and sum(c["points"] for c in x["checkpoints"]) == 100
            for x in alternates.values()
        ),
        "Alternate mapping",
    )
    updates = load("evidence_updates.json")
    supplements = {
        "EXP-MH-F01B874D": (
            "config",
            "Code System",
            "f0624452bbcff46ce9e45623a35723a9fe746eb12b4d54051f3cd65d06849f71",
            {
                "oid",
                "version",
                "unique_expected_key_for_uri",
                "custom",
                "operator_attributed",
                "uri",
                "status",
                "protected_scope_unchanged",
                "code_system",
                "native_reference_persists",
                "original_record_updated",
            },
        ),
        "EXP-MH-FD7A1D42": (
            "coverage",
            "Fee Validity",
            "351c0342a9d4a7573e9ad477aa3e36d00bccd7127ca2af1d363f2823b181ce54",
            {
                "settled_by_payment_for_same_customer",
                "submitted_paid_invoice_and_original_item",
                "protected_scope_unchanged",
                "appointments_match_including_controls",
                "correct_paid_target_and_department",
                "in_window_and_exact_remainder",
                "actual_closed_references_match",
            },
        ),
        "L08": (
            "reviewer",
            "Sales Invoice",
            "351c0342a9d4a7573e9ad477aa3e36d00bccd7127ca2af1d363f2823b181ce54",
            {
                "A_two_posted_sources_and_currency",
                "B_two_posted_sources_and_currency",
                "A_invoice_encounter_and_items",
                "A_correct_net_in_yuan",
                "B_correct_net_in_yuan",
                "protected_scope_unchanged",
                "A_draft_prior_and_late_excluded",
                "B_invoice_encounter_and_items",
                "B_draft_prior_and_late_excluded",
            },
        ),
    }
    require(updates.keys() == supplements.keys(), "Unexpected API supplement")
    for tid, update in updates.items():
        audit = update["observations"]
        require(
            update["current"] == tasks[tid]["evidence"] == "api"
            and update["previous"] == "pending"
            and tid not in issues
            and update["prior_issue_zh"]
            and update["cleanup"] is True
            and update["native_gui"] is False
            and update["least_privilege_tested"] is False
            and update["reset_triplet"] is False
            and audit["task"] == tid
            and audit["status"] == "api_pass"
            and audit["business_api"] is True
            and audit["independent_sql"] is True
            and audit["role"] == supplements[tid][0]
            and audit["model"] == supplements[tid][1]
            and update["summary_sha256"] == supplements[tid][2]
            and update["note_zh"].strip()
            and audit["checks"].keys() == supplements[tid][3]
            and all(value is True for value in audit["checks"].values()),
            "Incomplete API supplement",
        )
    bindings = load("frozen_bindings.csv")
    require(len(envs) == 9 and len({e["product"] for e in envs.values()}) == 8, "Environment count")
    require(len(sites) == 54 and set(envs) == {s["environment"] for s in sites.values()}, "Sites")
    for key, env in envs.items():
        members = {k for k, v in sites.items() if v["environment"] == key}
        require(
            set(env["sites"]) == members
            and len({sites[k]["profile"] for k in members}) == 6
            and all(sites[k]["product"] == env["product"] for k in members),
            "Profile binding",
        )
        require(
            set(env["native_gui_selectors"]) == {k for k, c in cases.items() if c["site"] in members},
            "Native environment mapping",
        )
    calculated = hashlib.sha256(json.dumps(site_pins(), sort_keys=True).encode()).hexdigest()
    require(calculated == load("integrity.json")["site_manifest_digest"], "Deployment mismatch")
    require(Counter(t["kind"] for t in tasks.values()) == {"goal": 458, "scenario": 42}, "Task inventory")
    from .design import OPERATIONS
    from .fixtures import ALL_TASKS, rule_for
    from .rubric import validate_rule

    drafts = by_id("review_rules.jsonl")
    foils = load("review_foils.json")
    finance = {k for k, t in tasks.items() if t["category"] == "J"}
    require(
        drafts.keys() == tasks.keys() == foils.keys()
        and sum(len(d["checkpoints"]) for d in drafts.values()) == 2001
        and len(finance) == 89
        and {tasks[k]["category"] for k in drafts} == set("ABCDEFGHIJKL"),
        "Review coverage",
    )
    for k, d in drafts.items():
        validate_rule(d)
        require(
            d["title_zh"] == tasks[k]["title_zh"]
            and d["version"].endswith("-draft")
            and isinstance(foils[k], list)
            and 0 < len(foils[k]) == len(set(foils[k]))
            and set(foils[k]) <= {c["key"] for c in d["checkpoints"]}
            and all(x["evidence"].strip() and "requires" in x for x in d["checkpoints"])
            and "task_specific_safety" in d["safety_gates"]
            and d["risk_zh"]
            and d["negative_zh"],
            "Review specification",
        )
    checks = by_id("workflow_checks.csv", "workflow")
    require(
        len(checks) == 73
        and checks.keys() == {t["workflow"] for t in tasks.values()}
        and all(
            set(r) == {"workflow", "bind_zh", "foil_zh", "boundary_zh", "preserve_zh"} and all(r.values())
            for r in checks.values()
        ),
        "Workflow review coverage",
    )
    require(OPERATIONS.keys() == {t["operation_zh"] for t in tasks.values()}, "Operation coverage")
    require(
        len(ALL_TASKS) == len({spec.task for spec in ALL_TASKS.values()})
        and all(
            rule_for(k)["id"] == spec.task
            and (spec.task in rules or spec.task in drafts)
            and spec.task in tasks
            for k, spec in ALL_TASKS.items()
        ),
        "Practice joins",
    )
    counts = Counter(t["evidence"] for t in tasks.values())
    require(counts == {"api": 327, "business_only": 12, "pending": 161}, "Evidence totals")
    require(
        evidenced == {k: v for k, v in tasks.items() if v["evidence"] != "pending"}
        and rules.keys() == evidenced.keys() == cards.keys(),
        "Evidence joins",
    )
    for k, rule in rules.items():
        validate_rule(rule)
        parts = rule["checkpoints"]
        require(
            sum(p["points"] for p in parts) == 100
            and all(p["pass_if"] for p in parts)
            and len({p["key"] for p in parts}) == len(parts)
            and rule["safety_gates"],
            "Rule " + k,
        )
        require(
            cards[k]["objective_zh"]
            and all(
                cards[k][attr] == tasks[k][attr] for attr in ("role_zh", "workflow", "evidence", "kind")
            ),
            "Card " + k,
        )
    require(len(sources) == 27 and sources.keys() <= tasks.keys(), "Attribution")
    require(len(bindings) == len({(b["id"], b["site"]) for b in bindings}) == 1380, "Frozen pairs")
    require(
        all(b["id"] in evidenced and b["site"] in sites and int(b["instances"]) > 0 for b in bindings),
        "Frozen binding",
    )
    for k, site in sites.items():
        bound = [b for b in bindings if b["site"] == k]
        require(
            len(bound) == int(site["frozen_goals"])
            and sum(int(b["instances"]) for b in bound) == int(site["frozen_instances"]),
            "Site totals",
        )
    per_task = Counter(c["task"] for c in cases.values())
    require(
        len(cases) == 20
        and len(per_task) == 7
        and per_task.keys() <= evidenced.keys()
        and all(
            c["site"] in sites and c["title_zh"] == tasks[c["task"]]["title_zh"] for c in cases.values()
        )
        and all(int(t["native_gui_cases"]) == per_task[k] for k, t in tasks.items()),
        "GUI index",
    )
    from . import coverage

    return {
        "coverage": coverage.check(),
        "environments": len(envs),
        "hospitals": len(sites),
        "inventory": len(tasks),
        "review_drafts": len(drafts),
        "workflow_reviews": len(checks),
        "practice_cases": len(ALL_TASKS),
        "practice_pending_business": sum(
            tasks[s.task]["evidence"] == "pending" for s in ALL_TASKS.values()
        ),
        "evidence": counts,
        "cards": len(cards),
        "separate_alternates": len(alternates),
        "native_selectors": len(cases),
        "native_task_ids": len(per_task),
        "native_sites": len({v["site"] for v in cases.values()}),
    }
