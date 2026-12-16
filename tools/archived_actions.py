"""Operator entry to inspect the sealed, previously recorded native controls.

No HIS is started. No controller payload or individual response is exported.
The sole output directory is a new private run containing the aggregate audit.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

from hisgym import qualification, study_plan
from hisgym.bundle import digest, require
from hisgym.rubric import fingerprint
from tools import native_traffic as traffic

ROOT = Path(__file__).resolve().parents[1]
FILES = ("tools/archived_actions.py", "tools/native_traffic.py")


def decode_sorted(doc):
    """Allow the logged projection to reconstruct the private one-file digest."""
    return json.loads(json.dumps(doc, sort_keys=True, ensure_ascii=False, allow_nan=False))


def _progress(**data):
    print("::orx:: " + json.dumps(data), flush=True)


def _emit(key, obj):
    print(key + " " + json.dumps(obj, sort_keys=True, separators=(",", ":")), flush=True)


def _directory(store, case):
    ref = case["run"]
    require(re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", ref), "Invalid run key")
    # The onsite staging tree and the registered project copy both retain
    # the exact signed episode. Never search arbitrary folders for substitutes.
    for base in (store.LOCAL, store.ARCHIVE):
        root = store._run_path(base, ref)
        if not root.exists():
            continue
        store._private(base, local=base == store.LOCAL)
        store._private(root, local=base == store.LOCAL)
        return root
    raise FileNotFoundError("No retained control")


def _locations(store, case, seen):
    root = _directory(store, case)
    name = case["selector"]
    if case["family"] == "legacy":
        require(re.fullmatch("[a-z0-9:_-]+", name), "Invalid registered selector")
        if root not in seen:
            seen[root] = store._inventory(root)["tree_sha256"]
        require(seen[root] == case["reference_tree_sha256"], "Historical directory differs")
        return [root / f"{name.replace(':', '--')}-{i + 1:02}" for i in range(3)]
    plan = traffic._load(root, "plan.json")
    old = case["family"] == "index"
    names = plan["names" if old else "selectors"]
    require(
        plan["commit"] == case["commit"] and type(names) is list and names.count(name) == 1,
        "Case not in the specified control plan",
    )
    order = names.index(name)
    base = root / (f"case-{order:03}" if old else f"case-{order:02}")
    return [base / (f"stage-{i}" if old else f"trial-{i}") for i in range(3)]


def _failure(exc, selector, trial):
    # Only source locations within the two pinned audit modules. Exception
    # messages can contain private UIDs, prompts or paths and are not retained.
    trace = exc.__traceback__
    location = "other"
    while trace:
        path = Path(trace.tb_frame.f_code.co_filename)
        if path.name in ("archived_actions.py", "native_traffic.py"):
            location = path.stem + ":" + str(trace.tb_lineno)
        trace = trace.tb_next
    category = type(exc).__name__
    if category not in {
        "ValueError",
        "TypeError",
        "KeyError",
        "IndexError",
        "AttributeError",
        "OSError",
        "PermissionError",
        "FileNotFoundError",
        "BadAction",
        "TimeoutError",
        "RuntimeError",
    }:
        category = "other"
    return dict(selector=selector, trial=trial, location=location, error=category)


def evaluate(store, cases, names):
    groups = defaultdict(list)
    verified = {}
    issues = []
    seen = {}
    for j, name in enumerate(names, 1):
        case = cases[name]
        trial = 0
        try:
            folders = _locations(store, case, seen)
            rows = []
            for trial, folder in enumerate(folders, 1):
                rows.append(traffic.replay(folder, case, trial - 1))
            groups[case["product"]].append(rows)
            verified[name] = case
        except Exception as exc:
            issues.append(_failure(exc, name, trial))
        _progress(step=j, m=dict(checked=len(verified), incomplete=len(issues)))
    products = {p: traffic.aggregate(rows) for p, rows in sorted(groups.items())}
    traffic.check_products(products, verified)
    return products, issues


def _no_network(event, args):
    if event.startswith("socket.") or event == "subprocess.Popen":
        raise RuntimeError("No network or child processes during playback")


def main():
    from pilot import evidence_store

    os.umask(0o077)
    os.environ.pop("HISGYM_API_KEY", None)
    sys.addaudithook(_no_network)
    _progress(phase="preflight", step=0, of=2, unit="checks")
    out = evidence_store.stage(os.environ["ORX_RUN_ID"])
    cases = traffic.complete(qualification.inventory())
    choice = study_plan.read(ROOT / "trajectory-plan.json")
    mode = choice["mode"]
    names = traffic.selected(cases, mode)
    require(choice == dict(mode=mode, registry=qualification.PIN, selectors=names), "Different roster")
    sources = {n: digest(ROOT / n) for n in FILES}
    config = dict(
        schema=traffic.SCHEMA,
        mode=mode,
        source=os.environ["ORX_COMMIT"],
        scripts=sources,
        inputs=study_plan._inputs("native-all"),
        registry=qualification.PIN,
        roster=fingerprint(names),
        planned=len(names),
        arms=len(traffic.ARMS),
    )
    _emit("TRACE_CONFIG", config)
    _progress(step=1, m=dict(planned=len(names)))
    _progress(step=2, m=dict(variants=len(traffic.ARMS)))
    _progress(phase="rollout", step=0, of=len(names), unit="conditions")
    products, issues = evaluate(evidence_store, cases, names)
    _progress(phase="export", step=0, of=2, unit="checks")
    summary = traffic.total(products, len(names))
    result = dict(config=config, issues=issues, products=products, summary=summary)
    study_plan.write(out / "aggregate.json", decode_sorted(result))
    # Split the records to keep each individual console line small.
    for p, region in products.items():
        _emit("TRACE_PRODUCT", dict(product=p, **{k: v for k, v in region.items() if k != "arms"}))
        for arm in region["arms"]:
            _emit("TRACE_VARIANT", dict(product=p, **arm))
    for issue in issues:
        _emit("TRACE_ISSUE", issue)
    _emit("TRACE_SUMMARY", dict(**summary, sha256=fingerprint(result)))
    _progress(step=1, m=dict(checked_conditions=summary["verified"], verified_actions=summary["requests"]))
    storage = evidence_store.archive(out)
    _emit("BENCHMARK_STORAGE", storage)
    _progress(step=2, m=dict(project_copy_verified=int(storage["project_copy_verified"])))
    require(storage["project_copy_verified"] is True, "No verified copy")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        _emit("TRACE_STOP", _failure(exc, "preflight_or_export", 0))
        raise SystemExit(1) from None
