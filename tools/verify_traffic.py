"""Verify the public projection of read-only native action replays.

With the original logs and a local repository the operator can also repeat
extraction from the precise registered revision. Screens and actions stay at
the site. The first probe and the complete roster never share a denominator.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from hisgym import qualification, study_plan
from hisgym.bundle import digest, require
from hisgym.protocol import decode
from hisgym.rubric import fingerprint
from tools import native_traffic as audit
from tools import verify_rehearsal as prior

PINS = ROOT / "research/native/traffic_sources.json"
FILES = ("tools/archived_actions.py", "tools/native_traffic.py")
CATEGORIES = {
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
    "other",
}


def _digest(b):
    return sha256(b).hexdigest()


def _archive(data):
    # Identical canonical ordering to the single saved summary. Reconstruct
    # the full aggregate file digest before accepting any product statistics.
    content = (
        json.dumps(data, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode()
    line = (json.dumps(["aggregate.json", len(content), _digest(content)]) + "\n").encode()
    return dict(files=1, bytes=len(content), tree_sha256=_digest(line), project_copy_verified=True)


def _roster(cases, mode):
    return [
        dict(
            selector=name,
            sha256=fingerprint(cases[name]),
            **{k: cases[name][k] for k in ("family", "product", "initial", "steps")},
        )
        for name in audit.selected(cases, mode)
    ]


def _cases(cfg):
    snapshot = prior._read_source(cfg["source"], "hisgym/qualified.json")
    prior.same(_digest(snapshot), cfg["registry"])
    table = decode(snapshot)
    all_rows = [qualification._legacy(x) for x in table["legacy"]["cases"]] + table["cases"]
    cases = audit.complete({r["selector"]: r for r in all_rows})
    require(len(cases) == len(all_rows) == table["summary"]["conditions"], "Unexpected roster")
    prior.same(cfg["scripts"], {n: _digest(prior._read_source(cfg["source"], n)) for n in FILES})
    prior.same(
        prior._read_source(cfg["source"], "research/native/legacy_steps.json").decode("utf-8"),
        (ROOT / "research/native/legacy_steps.json").read_text(encoding="utf-8"),
    )
    return cases


def _historical_members(cases, cfg, *, current):
    """The sampling run preceded one declared P01 date-display alignment.

    Only the exact original registered triplet may explain its descriptor. A
    release-wide proof must always recheck the entire current inventory.
    """
    if (
        current
        or cfg["mode"] != "sample"
        or cfg["registry"] != ("f5e0f86e27f389cad722839edf59b1411707ebadbebd2394d812774888902356")
        or cfg["registry"] == qualification.PIN
    ):
        return cases
    key = "index:marley-p01-c04"
    (source,) = [
        {k: v for k, v in record.items() if k != "reason"}
        for record in qualification.evidence()["withheld"]
        if record["selector"] == key and record["reason"] == "earlier_user_date_display"
    ]
    prior.same(fingerprint(source), "946cee710481aea57d1f7b85b9fc7f1f130b9c1ca75a92d475d67cb22ac9eae3")
    for field in (
        "family",
        "product",
        "task",
        "start",
        "variant",
        "profile",
        "site",
        "stage",
        "condition",
        "points",
        "sql_digest",
    ):
        prior.same(source[field], cases[key][field])
    return {**cases, key: source}


def validate(proof, *, current=False, root=ROOT):
    require(
        proof.keys()
        == {
            "run",
            "log_sha256",
            "config",
            "members",
            "products",
            "issues",
            "summary",
            "aggregate_sha256",
            "archive",
        },
        "Unexpected trajectory evidence",
    )
    prior._run_id(proof["run"])
    prior.stamp(proof["log_sha256"])
    cfg = proof["config"]
    require(
        cfg.keys()
        == {"schema", "mode", "registry", "planned", "inputs", "scripts", "source", "roster", "arms"}
        and cfg["schema"] == audit.SCHEMA
        and cfg["mode"] in ("sample", "all"),
        "Unknown trajectory selection",
    )
    prior.stamp(cfg["source"], 40)
    for key in ("registry", "inputs", "roster"):
        prior.stamp(cfg[key])
    prior.same(cfg["arms"], len(audit.ARMS))
    require(cfg["scripts"].keys() == set(FILES), "Unexpected audit implementation")
    for name, value in cfg["scripts"].items():
        prior.stamp(value)
    members = proof["members"]
    require(type(members) is list and len(members) == prior.count(cfg["planned"], 1), "Roster length")
    registered = qualification.inventory()
    attested = _historical_members(audit.complete(registered, root), cfg, current=current)
    nominal = {}
    for m in members:
        require(
            m.keys() == {"selector", "family", "product", "sha256", "initial", "steps"}, "Bad case descriptor"
        )
        k = m["selector"]
        require(
            k in attested
            and k not in nominal
            and fingerprint(attested[k]) == m["sha256"]
            and all(attested[k][field] == m[field] for field in ("family", "product", "initial", "steps")),
            "Unknown or repeated trajectory",
        )
        prior.stamp(m["sha256"])
        require(
            type(m["steps"]) is list
            and len(m["steps"]) == 3
            and all(prior.count(v, 1) <= 100 for v in m["steps"]),
            "Invalid counts",
        )
        nominal[k] = m
    prior.same(list(nominal), sorted(nominal))
    prior.same(cfg["roster"], fingerprint(list(nominal)))
    issues = proof["issues"]
    require(type(issues) is list, "Missing issue ledger")
    observed = nominal.copy()
    for row in issues:
        require(
            row.keys() == {"selector", "error", "location", "trial"}
            and row["selector"] in observed
            and row["error"] in CATEGORIES
            and prior.count(row["trial"]) <= 3
            and (
                row["location"] == "other"
                or re.fullmatch(r"(archived_actions|native_traffic):[1-9][0-9]{0,4}", row["location"])
            ),
            "Unrecognized evidence failure",
        )
        observed.pop(row["selector"])
    if current:
        require(cfg["mode"] == "all" and not issues, "Incomplete reference transport")
        prior.same(cfg["registry"], qualification.PIN)
        prior.same(cfg["inputs"], study_plan._inputs("native-all"))
        prior.same(cfg["scripts"], {n: digest(root / n) for n in FILES})
        prior.same(members, _roster(audit.complete(registered, root), "all"))
    products = proof["products"]
    audit.check_products(products, observed)
    prior.same(proof["summary"], audit.total(products, len(nominal)))
    data = {k: proof[k] for k in ("config", "issues", "products", "summary")}
    prior.same(proof["aggregate_sha256"], fingerprint(data))
    prior.same(proof["archive"], _archive(data))
    return proof["summary"]


def reconstruct(run, raw, expected):
    prior._run_id(run)
    require(_digest(raw) == prior.stamp(expected), "Unexpected log")
    records = []
    for line in raw.splitlines():
        tag, _, payload = line.partition(b" ")
        if tag.startswith(b"TRACE_") or tag == b"BENCHMARK_STORAGE":
            records.append((tag, decode(payload)))
    require(
        len(records) >= 3
        and records[0][0] == b"TRACE_CONFIG"
        and records[-2][0] == b"TRACE_SUMMARY"
        and records[-1][0] == b"BENCHMARK_STORAGE",
        "Missing trajectory evidence",
    )
    cfg = records[0][1]
    cases = _cases(cfg)
    series = {}
    errs = []
    key = None
    for label, data in records[1:-2]:
        if label == b"TRACE_PRODUCT":
            key = data.pop("product")
            require(key not in series and not errs, "Double product record")
            series[key] = dict(data, arms=[])
        elif label == b"TRACE_VARIANT":
            require(data.pop("product") == key and key in series and not errs, "Unexpected traffic row")
            series[key]["arms"].append(data)
        else:
            require(label == b"TRACE_ISSUE", "Unknown log event")
            errs.append(data)
    summary = records[-2][1]
    stamp = summary.pop("sha256")
    proof = dict(
        run=run,
        log_sha256=expected,
        config=cfg,
        members=_roster(cases, cfg["mode"]),
        products=series,
        issues=errs,
        summary=summary,
        aggregate_sha256=stamp,
        archive=records[-1][1],
    )
    validate(proof)
    return proof


def collection(folder, *, pins=PINS, logs=None, root=ROOT):
    records = study_plan.read(pins)
    require(
        records
        and not folder.is_symlink()
        and {p.name for p in folder.iterdir()} == {k + ".json" for k in records},
        "Incomplete evidence series",
    )
    full = []
    history = []
    for run, entry in records.items():
        prior._run_id(run)
        proof = study_plan.read(folder / (run + ".json"))
        require(
            proof["run"] == run
            and proof["log_sha256"] == entry["log"]
            and fingerprint(proof) == entry["proof"],
            "Different published evidence",
        )
        if logs is not None:
            prior.same(proof, reconstruct(run, (logs / (run + ".log")).read_bytes(), entry["log"]))
        final = entry["full"]
        require(type(final) is bool, "Missing scope")
        info = validate(proof, current=final, root=root)
        if final:
            full.append(proof)
        else:
            history.append(dict(run=run, mode=proof["config"]["mode"], **info))
    require(len(full) == 1, "Need a single complete current reference")
    return full[0], history


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--logs", type=Path)
    args = ap.parse_args()
    proof, earlier = collection(args.folder, logs=args.logs)
    print(json.dumps(dict(current=proof["summary"], earlier=earlier), indent=2))


if __name__ == "__main__":
    main()
