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
    require(len(issues) == 35 and issues.keys() <= tasks.keys() - evidenced.keys(), "Issue index")
    require(
        len(alternates) == 2
        and not alternates.keys() & tasks.keys()
        and all(
            x["replaces"] in issues and sum(c["points"] for c in x["checkpoints"]) == 100
            for x in alternates.values()
        ),
        "Alternate mapping",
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
    counts = Counter(t["evidence"] for t in tasks.values())
    require(counts == {"api": 320, "business_only": 16, "pending": 164}, "Evidence totals")
    require(
        evidenced == {k: v for k, v in tasks.items() if v["evidence"] != "pending"}
        and rules.keys() == evidenced.keys() == cards.keys(),
        "Evidence joins",
    )
    for k, rule in rules.items():
        parts = rule["checkpoints"]
        require(
            sum(p["points"] for p in parts) == 100
            and all(p["pass_if"] for p in parts)
            and len({p["key"] for p in parts}) == len(parts)
            and rule["safety_gates"],
            "Rule " + k,
        )
        require(cards[k]["objective_zh"] and cards[k]["role_zh"] == tasks[k]["role_zh"], "Card " + k)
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
    return {
        "environments": len(envs),
        "hospitals": len(sites),
        "inventory": len(tasks),
        "evidence": counts,
        "cards": len(cards),
        "separate_alternates": len(alternates),
        "native_selectors": len(cases),
        "native_task_ids": len(per_task),
        "native_sites": len({v["site"] for v in cases.values()}),
    }
