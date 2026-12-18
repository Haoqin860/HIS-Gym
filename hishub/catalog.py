"""Load the public study and independently rebuild the weighting tree."""

from __future__ import annotations

from collections import Counter, defaultdict
import csv
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re

from .bundle import digest, require
from .rubric import validate_rule

DATA = Path(__file__).parent / "data"
RELEASE = "b6d959cbd37a1062ce8379ad033bb69179751fc7ce450c0df130a98c1f73c16c"
FILES_DIGEST = "e5eb78fd90961097935faf8ebc3f28e1e1e7494c475d889af70413aa28a8a67c"
AXES = (
    "community",
    "secondary",
    "tertiary",
    "traditional_medicine",
    "maternal_child",
    "rehabilitation",
)


def load(name):
    require(Path(name).name == name and name not in ("", ".", ".."), "Expected a catalog filename")
    path = DATA / name
    with path.open(encoding="utf-8", newline="") as stream:
        if name.endswith(".jsonl"):
            return list(map(json.loads, stream))
        if name.endswith(".csv"):
            return list(csv.DictReader(stream))
        return json.load(stream)


def by_id(name, key="id"):
    rows = load(name)
    result = {x[key]: x for x in rows}
    require(len(rows) == len(result) and all(result), f"Missing or duplicate {key} in {name}")
    return result


def tasks_with_labels():
    """Add bilingual navigation labels without changing task identity or the study language."""
    labels = by_id("labels.csv")
    workflows = by_id("workflows.csv", "code")
    return [
        dict(t, title_en=labels[t["id"]]["title_en"], workflow_en=workflows[t["workflow"]]["name_en"])
        for t in load("tasks.csv")
    ]


def site_pins():
    return {k: v["component_manifest_sha256"] for k, v in by_id("hospitals.csv", "site").items()}


def group(rows, fields):
    index = defaultdict(list)
    for r in rows:
        index[tuple(r[k] for k in fields)].append(r)
    return index


def weight_map(rows):
    """A fresh denominator at each level. Use on the full roster, or any declared subset."""
    children = defaultdict(set)
    paths = {}
    for r in rows:
        key = r["unit"]
        path = (r["task"], r["deployment"], r["site"], key)
        require(key not in paths and all(path), "Missing or duplicate condition")
        paths[key] = path
        for i, label in enumerate(path):
            children[path[:i]].add(label)
    weights = {}
    for key, path in paths.items():
        w = Fraction(1)
        for i in range(len(path)):
            w /= len(children[path[:i]])
        weights[key] = w
    require(sum(weights.values()) == 1, "Empty or inconsistent roster")
    return weights


def verify_assignments(rows, tasks, sites, rules):
    weights = weight_map(rows)
    require(len(rows) == 1856 and set(weights) == {x["unit"] for x in rows}, "Unexpected schedule")
    require(
        set(tasks) == {r["task"] for r in rows}
        and set(sites) == {r["site"] for r in rows}
        and set(rules) == {r["rule"] for r in rows},
        "Unassigned catalog entry",
    )
    seen = Counter()
    cp = gate = 0
    for i, r in enumerate(rows, 1):
        key, t, s = r["unit"], r["task"], r["site"]
        h = sites[s]
        rule = rules[r["rule"]]
        require(
            int(r["position"]) == i
            and re.fullmatch("[0-9a-f]{64}", key)
            and rule["id"] == t
            and r["deployment"] == h["environment"]
            and all(r[k] == h[k] for k in ("product", "profile")),
            "Moved or mismatched assignment",
        )
        require(
            0 <= int(r["empty_floor"]) < 100
            and int(r["empty_floor"]) <= int(r["empty_ceiling"]) <= 100,
            "Invalid blank baseline",
        )
        want = "hospital_extension" if r["surface"] == "extension" else "native_backend"
        require(want == r["backend_group"] == tasks[t]["backend_group"], "Wrong backend attribution")
        require(Fraction(r["weight"]) == weights[key], "Weight changed")
        seen[t] += weights[key]
        cp += len(rule["checkpoints"])
        gate += len(rule["safety_gates"])
    require(set(seen.values()) == {Fraction(1, 500)}, "Unequal original tasks")
    require((cp, gate) == (7444, 7134), "Unexpected number of checks")
    return cp, gate


def validate_panels(by_unit):
    systems = load("matched-systems.csv")
    pairs = {frozenset((r["left"], r["right"])) for r in systems}
    panels = group(systems, ("panel",))
    require(
        len(pairs) == 240 and len(panels) == 144 and len({r["task"] for r in systems}) == 18,
        "Incomplete cross-system comparisons",
    )
    for panel in panels.values():
        n = len({r[k] for r in panel for k in ("left", "right")})
        require(
            len(panel) == n * (n - 1) // 2 and len({(r["task"], r["profile"]) for r in panel}) == 1,
            "Bad comparison block",
        )
    profiles = by_id("matched-profiles.csv", "panel")
    require((len(systems), len(profiles)) == (240, 112), "Incomplete comparison panels")
    for r in systems:
        require(r["left_system"] != r["right_system"], "Same deployment")
        for side in ("left", "right"):
            k = by_unit[r[side]]
            require(
                k["profile"] == r["profile"]
                and k["deployment"] == r[side + "_system"]
                and k["task"] == r["task"]
                and k["surface"] == "native",
                "Bad deployment pair",
            )
    for r in profiles.values():
        for label in AXES:
            k = by_unit[r[label]]
            require(
                k["profile"] == label
                and k["deployment"] == r["deployment"]
                and k["task"] == r["task"]
                and k["surface"] == "native",
                "Bad six-profile panel",
            )


def check():
    require(digest(DATA / "checksums.json") == FILES_DIGEST, "Unexpected data manifest")
    pins = load("checksums.json")
    for name, sha in pins.items():
        require(Path(name).name == name and digest(DATA / name) == sha, "Digest mismatch for " + name)
    release = load("release.json")
    require(release["release"] == RELEASE, "Wrong study edition")
    sites = by_id("hospitals.csv", "site")
    deployments = load("environments.json")
    tasks = by_id("tasks.csv")
    rules = by_id("rubrics.jsonl", "rule")
    cards = by_id("cards.jsonl")
    cats = by_id("categories.csv", "code")
    sources = by_id("attribution.csv")
    require(
        len(tasks) == len(cards) == 500
        and set(tasks) == set(cards)
        and len(cats) == 12
        and len(rules) == 518
        and len(sources) == 27
        and sources.keys() <= tasks.keys(),
        "Unexpected task catalog",
    )
    labels = by_id("labels.csv")
    workflows = by_id("workflows.csv", "code")
    require(
        set(labels) == set(tasks) and all(r["title_en"].strip() for r in labels.values()),
        "Missing navigation labels",
    )
    require(
        len(workflows) == 73 and set(workflows) == {t["workflow"] for t in tasks.values()},
        "Missing workflow",
    )
    for code, w in workflows.items():
        topic = [t for t in tasks.values() if t["workflow"] == code]
        require(
            len(topic) == int(w["tasks"])
            and bool(w["name_en"].strip())
            and all(t["workflow_zh"] == w["name_zh"] and t["category"] == w["category"] for t in topic),
            "Workflow mismatch",
        )
    for key, rule in rules.items():
        validate_rule(rule)
        require(
            re.fullmatch("[0-9a-f]{64}", key) and set(rule["gate_info"]) == set(rule["safety_gates"]),
            "Bad rule",
        )
    rows = load("conditions.csv")
    cp, gate = verify_assignments(rows, tasks, sites, rules)
    products = {h["product"] for h in sites.values()}
    require(len(deployments) == 9 and len(products) == 8 and len(sites) == 54, "Wrong site matrix")
    for k, v in deployments.items():
        ids = {t for t, s in sites.items() if s["environment"] == k}
        require(
            ids == set(v["sites"])
            and {sites[t]["profile"] for t in ids} == set(AXES)
            and all(sites[t]["product"] == v["product"] for t in ids),
            "Unmatched deployment",
        )
    by_task = group(rows, ("task",))
    by_site = group(rows, ("site",))
    for k, h in sites.items():
        section = by_site[k,]
        require(
            len(section) == int(h["conditions"])
            and len({x["task"] for x in section}) == int(h["goals"]),
            "Site counts differ",
        )
    matrix = by_id("site-matrix.csv", "task")
    pairs = Counter((r["task"], r["site"]) for r in rows)
    require(len(pairs) == 1688 and matrix.keys() == tasks.keys(), "Task-site matrix")
    for k, t in tasks.items():
        q = by_task[k,]
        nsites = len({x["site"] for x in q})
        ndeps = len({x["deployment"] for x in q})
        scope = (
            "all_hospitals"
            if nsites == 54
            else "cross_deployment"
            if ndeps > 1
            else "within_deployment"
            if nsites > 1
            else "targeted"
        )
        require(
            (nsites, ndeps, len(q), scope)
            == (int(t["sites"]), int(t["deployments"]), int(t["conditions"]), t["scope"])
            and t["weight"] == "1/500"
            and set(t["surfaces"].split("|")) == {x["surface"] for x in q}
            and cards[k]["role_zh"] == t["role_zh"]
            and cards[k]["objective_zh"] == t["title_zh"]
            and t["category"] in cats,
            "Task mismatch " + k,
        )
        require(
            set(matrix[k]) == set(sites) | {"task"}
            and all(int(matrix[k][s]) == pairs[k, s] for s in sites),
            "Matrix disagreement for " + k,
        )
    for code, c in cats.items():
        topic = [x for x in tasks.values() if x["category"] == code]
        require(
            (len(topic), len({x["workflow"] for x in topic}), sum(int(x["conditions"]) for x in topic))
            == tuple(int(c[k]) for k in ("tasks", "workflows", "conditions")),
            "Category counts differ",
        )
    bk = Counter(t["backend_group"] for t in tasks.values())
    surf = Counter(r["surface"] for r in rows)
    require(
        bk == {"native_backend": 438, "hospital_extension": 62}
        and surf == {"native": 1004, "integrated": 770, "extension": 82},
        "Wrong surface counts",
    )
    require(
        Counter(x["api_scope"] for x in rows) == release["controls"]["api_scope"],
        "API evidence mismatch",
    )
    validate_panels({r["unit"]: r for r in rows})
    # The older, optional native bridge uses its own release identifiers.
    cases = by_id("native_cases.csv", "selector")
    for k, v in deployments.items():
        require(
            set(v["native_gui_selectors"])
            == {name for name, c in cases.items() if c["site"] in v["sites"]},
            "Native bridge selectors",
        )
    require(
        len(cases) == 20 and all(tasks[c["task"]]["title_zh"] == c["title_zh"] for c in cases.values()),
        "Legacy bridge",
    )
    require(
        hashlib.sha256(json.dumps(site_pins(), sort_keys=True).encode()).hexdigest()
        == load("integrity.json")["site_manifest_digest"],
        "Component manifest mismatch",
    )
    return dict(
        benchmark="HIS-Hub",
        release=RELEASE,
        verified="public metadata and allocation",
        deployments=len(deployments),
        products=len(products),
        hospitals=len(sites),
        inventory=len(tasks),
        categories=len(cats),
        workflows=len({x["workflow"] for x in tasks.values()}),
        conditions=len(rows),
        task_site_pairs=len(pairs),
        rule_sets=len(rules),
        checkpoints=cp,
        safety_gates=gate,
        weight_per_task="1/500",
        by_backend_tasks=bk,
        by_surface_conditions=surf,
        native_sites=len({c["site"] for c in cases.values()}),
        legacy_native_selectors=len(cases),
    )


def show(task, site=None):
    tasks = {t["id"]: t for t in tasks_with_labels()}
    require(task in tasks, "Unknown task ID")
    rows = [r for r in load("conditions.csv") if r["task"] == task and (not site or r["site"] == site)]
    require(rows, "No assigned condition at this site")
    rules = by_id("rubrics.jsonl", "rule")
    return dict(
        task=tasks[task],
        conditions=rows,
        rubrics={k: rules[k] for k in sorted({x["rule"] for x in rows})},
    )
