"""Audit the archived nursing handoffs with no browser, database, model or live service."""

from __future__ import annotations

import re
from collections import Counter
from hashlib import sha256
from pathlib import Path

from hisgym import qualification, study_plan
from hisgym.bundle import digest, require
from hisgym.protocol import decode
from hisgym.rubric import fingerprint
from tools import verify_rehearsal as prior
from tools.verify_rehearsal import count, same, stamp

ROOT = Path(__file__).resolve().parents[1]
PINS = ROOT / "research/native/nursing_sources.json"
NAMES = [f"occupancies:marley-p0{p}-{task}" for p in range(2, 7) for task in ("admit", "transfer")]
SCRIPT = "tools/nurse_loopback.py"
TAGS = ("NURSING_CONFIG", "NURSING_ROW", "NURSING_AUDIT", "BENCHMARK_STORAGE")
BASE = ("authorized", "preserved", "scope_safe", "opened", "bound", "available")
EFFECT = ("transition", "occupied", "exclusive")


def assignment(names):
    return [
        [n, i, i == 1, "responses" if n.endswith("-transfer") else "chat"] for n in names for i in range(3)
    ]


def reference(case, job):
    name, i, manual, fmt = job
    require(
        case["family"] == "occupancies"
        and case["product"] == "marley"
        and name == case["selector"]
        and case["start"] == "inpatient_records"
        and case["steps"][i] == case["gui_actions"][i] + 1,
        "Wrong control",
    )
    points = [100, 45 if name.endswith("-admit") else 15, 100]
    same(case["points"], points)
    return dict(
        selector=name,
        trial=i,
        manual=manual,
        format=fmt,
        phase="done",
        passed=True,
        status="scored",
        clean=True,
        requests=case["steps"][i],
        independent=True,
        protected="preserved",
        actions=case["gui_actions"][i],
        steps=case["steps"][i],
        points=points[i],
        score=int(i != 1),
        safety="intact",
        facts={**dict.fromkeys(BASE, True), **dict.fromkeys(EFFECT, i != 1)},
    )


def _failure(row, job):
    name, i, manual, fmt = job
    header = dict(selector=name, trial=i, manual=manual, format=fmt, passed=False)
    same({k: row[k] for k in header}, header)
    require(
        row["phase"]
        in {
            "reference",
            "launch",
            "replay",
            "wire",
            "business",
            "cleanup",
            "blocked",
            "worker",
            "sources",
            "factory",
            "installation",
            "runtime",
            "episode",
            "recheck",
            "attempt",
        }
        and row["status"]
        in {
            "error",
            "blocked",
            "scored",
            "unscorable",
            "unavailable",
            "model_step_budget",
            "model_timeout",
            "model_invalid_action",
        }
        and (type(row["clean"]) is bool or row["clean"] is None)
        and count(row["requests"]) <= 101,
        "Invalid interruption data",
    )
    extra = set(row) - header.keys() - {"phase", "status", "clean", "requests"}
    require(
        extra
        <= {
            "independent",
            "protected",
            "actions",
            "steps",
            "points",
            "score",
            "safety",
            "facts",
            "location",
            "error",
        },
        "Unexpected failure field",
    )
    for field in extra:
        val = row[field]
        if field == "facts":
            require(
                val.keys() == set(BASE + EFFECT) and all(type(v) is bool for v in val.values()), "Not boolean"
            )
        elif field == "location":
            require(
                re.fullmatch(r"(nurse_loopback|archived_actions|native_traffic):[1-9][0-9]{0,4}", val),
                "Invalid line reference",
            )
        elif field == "error":
            require(
                val
                in {
                    "ValueError",
                    "KeyError",
                    "FileNotFoundError",
                    "TypeError",
                    "AttributeError",
                    "IndexError",
                    "Other",
                },
                "Unknown category",
            )
        elif field == "independent":
            require(type(val) is bool, "Wrong score status")
        elif field in {"protected", "safety"}:
            require(val in {"preserved", "changed", "unknown", "intact", "violated"}, "Wrong state indicator")
        else:
            require(val is None or (type(val) is int and 0 <= val <= 100), "Out of range")


def validate(doc, *, active=False, root=ROOT):
    require(
        set(doc) == {"run", "config", "summary", "rows", "archive", "log_sha256"}, "Unexpected proof field"
    )
    prior._run_id(doc["run"])
    stamp(doc["log_sha256"])
    cfg, rows, archive = doc["config"], doc["rows"], doc["archive"]
    names = [job[0] for job in cfg["allocation"][::3]]
    require(names in (NAMES[:2], NAMES[2:], NAMES), "Different nursing set")
    cases = qualification.inventory()
    allocation = assignment(names)
    same(
        cfg,
        dict(
            schema="his/nursing-loopback/1",
            source=stamp(cfg["source"], 40),
            kit=stamp(cfg["kit"]),
            registry=stamp(cfg["registry"]),
            inputs=stamp(cfg["inputs"]),
            window=2,
            delay_ms=1250,
            allocation=allocation,
            controls=fingerprint([cases[n] for n in names]),
            operator=stamp(cfg["operator"]),
            model_requests=0,
        ),
    )
    stopped = False
    for r, job in zip(rows, allocation, strict=True):
        require((r["status"] == "blocked") == stopped, "Incorrect stop boundary")
        if r["passed"] is True:
            same(r, reference(cases[job[0]], job))
        else:
            _failure(r, job)
        stopped = stopped or r["clean"] is not True
    ok = sum(r["passed"] for r in rows)
    requests = sum(r["requests"] for r in rows)
    same(
        doc["summary"],
        dict(
            planned=len(rows),
            verified=ok,
            statuses=dict(Counter(r["status"] for r in rows)),
            requests=requests,
            external_requests=0,
            model_requests=0,
            all_clean=not stopped,
            rows_sha256=fingerprint(rows),
        ),
    )
    same(
        archive,
        dict(
            files=count(archive["files"], 1),
            bytes=count(archive["bytes"], 1),
            tree_sha256=stamp(archive["tree_sha256"]),
            project_copy_verified=True,
        ),
    )
    if active:
        require(ok == len(rows) and cfg["operator"] == digest(root / SCRIPT), "Incomplete or superseded test")
    return names


def reconstruct(run, raw, expected):
    require(sha256(raw).hexdigest() == stamp(expected), "Unrecognized handoff log")
    records = []
    for line in raw.splitlines():
        name, _, payload = line.partition(b" ")
        if name.startswith(b"NURSING_") or name == b"BENCHMARK_STORAGE":
            records.append((name.decode("ascii"), decode(payload)))
    require(
        len(records) >= 4
        and [t for t, _ in records] == [TAGS[0]] + [TAGS[1]] * (len(records) - 3) + list(TAGS[2:]),
        "Incomplete nursing log",
    )
    cfg = records[0][1]
    proof = dict(
        run=run,
        config=cfg,
        rows=[r for _, r in records[1:-2]],
        summary=records[-2][1],
        archive=records[-1][1],
        log_sha256=expected,
    )
    names = validate(proof)
    source = cfg["source"]
    for key, file in (
        ("registry", "hisgym/qualified.json"),
        ("kit", "hisgym/operator_sources.json"),
        ("operator", SCRIPT),
    ):
        require(sha256(prior._read_source(source, file)).hexdigest() == cfg[key], "Source version changed")
    same(decode(prior._read_source(source, "rehearsal-plan.json")), dict(kit=cfg["kit"], selectors=names))
    installed = {
        r["selector"]: r for r in decode(prior._read_source(source, "hisgym/qualified.json"))["cases"]
    }
    same(fingerprint([installed[n] for n in names]), cfg["controls"])
    return proof


def collection(folder, *, pins=PINS, logs=None, root=ROOT):
    entries = study_plan.read(pins)
    for run in entries:
        prior._run_id(run)
    require(
        not folder.is_symlink() and {p.name for p in folder.iterdir()} == {r + ".json" for r in entries},
        "Missing or extra handoff receipts",
    )
    chosen = []
    earlier = []
    trials = []
    for run, pin in entries.items():
        doc = study_plan.read(folder / (run + ".json"))
        require(doc["run"] == run and type(pin["active"]) is bool, "Bad handoff identity")
        same(pin, dict(log=doc["log_sha256"], proof=fingerprint(doc), active=pin["active"]))
        if logs is not None:
            same(doc, reconstruct(run, (logs / (run + ".log")).read_bytes(), pin["log"]))
        names = validate(doc, active=pin["active"], root=root)
        if pin["active"]:
            chosen.extend(names)
            trials.extend(doc["rows"])
        else:
            earlier.append(dict(run=run, **doc["summary"]))
    same(sorted(chosen), NAMES)
    return dict(
        conditions=len(chosen),
        verified=len(trials),
        positive=sum(r["score"] for r in trials),
        near_miss=sum(r["score"] == 0 for r in trials),
        requests=sum(r["requests"] for r in trials),
        images=sum(2 * r["requests"] - 1 for r in trials),
        external_requests=0,
        model_requests=0,
        prior=earlier,
    )
