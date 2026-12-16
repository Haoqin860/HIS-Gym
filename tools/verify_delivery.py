"""Reconstruct the controlled P02 handoff checks without opening any native record."""

from __future__ import annotations

from collections import Counter
from hashlib import sha256
from pathlib import Path

from hisgym import operator_kit, qualification, study_plan
from hisgym.bundle import digest, require
from hisgym.protocol import decode
from hisgym.rubric import fingerprint
from tools import verify_rehearsal as prior
from tools.verify_nursing import _failure
from tools.verify_rehearsal import count, same, stamp

ROOT = Path(__file__).resolve().parents[1]
PINS = ROOT / "research/native/delivery_sources.json"
SOURCES = (
    "native_delivery nurse_loopback archived_actions native_traffic rehearse_native operator_snapshot".split()
)
TRIALS = ("DELIVERY_CONFIG", "DELIVERY_ROW", "DELIVERY_AUDIT", "BENCHMARK_STORAGE")
MATRIX = {
    "index:gnuhealth-p02-c01": ("S017", "candidate_list", 65),
    "index:marley-p02-c01": ("S017", "candidate_list", 65),
    "index:openhospital-p02-c01": ("S017", "candidate_list", 65),
    "recordings:marley-p02": ("UT-AE1BBAEEC438", "encounter_chart", 40),
    "recordings:openhospital-p02": ("UT-2188DC1CD77F", "main_menu", 75),
    "reservations:gnuhealth-p02-reserve": ("UT-25466A1D0886", "appointment_list", 0),
    "reservations:marley-p02-reserve": ("UT-25466A1D0886", "appointment_list", 75),
}
NAMES = list(MATRIX)


def sources(fn):
    return fingerprint({f"tools/{name}.py": fn(f"tools/{name}.py") for name in SOURCES})


def assignment(names):
    """Allow separate read/write experiments. Never synthesize a triplet from partial trials."""
    require(
        names in [NAMES, NAMES[:3], NAMES[3:]] or (len(names) == 1 and names[0] in NAMES),
        "Invalid handoff selection",
    )
    return [[n, i, i == 2, ["chat", "chat", "responses"][i]] for n in names for i in range(3)]


def reference(case, job):
    name, i, manual, fmt = job
    task, start, foil = MATRIX[name]
    same(
        [case["selector"], case["task"], case["start"], case["profile"], case["points"]],
        [name, task, start, 2, [100, foil, 100]],
    )
    actions = count(case["gui_actions"][i], 1)
    same(case["steps"][i], actions + 1)
    return dict(
        selector=name,
        trial=i,
        manual=manual,
        format=fmt,
        phase="done",
        passed=True,
        status="scored",
        clean=True,
        requests=actions + 1,
        independent=True,
        protected="preserved",
        actions=actions,
        steps=actions + 1,
        points=foil if i == 1 else 100,
        score=int(i != 1),
        safety="intact",
    )


def validate(doc, *, active=False, root=ROOT):
    same(sorted(doc), sorted("run config rows summary archive log_sha256".split()))
    prior._run_id(doc["run"])
    stamp(doc["log_sha256"])
    cfg, rows, archive = doc["config"], doc["rows"], doc["archive"]
    names = [j[0] for j in cfg["allocation"][::3]]
    schedule = assignment(names)
    cases = qualification.inventory()
    same(
        cfg,
        dict(
            schema="his/native-delivery/1",
            source=stamp(cfg["source"], 40),
            kit=stamp(cfg["kit"]),
            registry=stamp(cfg["registry"]),
            inputs=stamp(cfg["inputs"]),
            window=2,
            delay_ms=1250,
            allocation=schedule,
            controls=fingerprint([cases[n] for n in names]),
            operator=stamp(cfg["operator"]),
            model_requests=0,
        ),
    )
    stopped = False
    for r, j in zip(rows, schedule, strict=True):
        require((r["status"] == "blocked") == stopped, "Incorrect stopping boundary")
        if r["passed"] is True:
            same(r, reference(cases[j[0]], j))
        else:
            require("facts" not in r, "Unexpected disclosure")
            _failure(r, j)
        stopped = stopped or r["clean"] is not True
    same(
        doc["summary"],
        dict(
            planned=len(rows),
            verified=sum(r["passed"] for r in rows),
            statuses=dict(Counter(r["status"] for r in rows)),
            requests=sum(r["requests"] for r in rows),
            model_requests=0,
            external_requests=0,
            all_clean=all(r["clean"] is True for r in rows),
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
        same(cfg["operator"], sources(lambda name: digest(root / name)))
        same(cfg["kit"], operator_kit.PIN)
        same(cfg["registry"], qualification.PIN)
        same(cfg["inputs"], study_plan._inputs("native-all"))
        require(all(r["passed"] for r in rows), "Incomplete delivery")
    return names


def reconstruct(run, raw, expected):
    require(sha256(raw).hexdigest() == stamp(expected), "Log changed")
    records = []
    for line in raw.splitlines():
        key, _, s = line.partition(b" ")
        if key.startswith(b"DELIVERY_") or key == b"BENCHMARK_STORAGE":
            records.append((key.decode("ascii"), decode(s)))
    require(len(records) >= 4, "Truncated delivery")
    same([k for k, _ in records], [TRIALS[0]] + [TRIALS[1]] * (len(records) - 3) + list(TRIALS[2:]))
    cfg = records[0][1]
    proof = dict(
        run=run,
        config=cfg,
        rows=[s for _, s in records[1:-2]],
        summary=records[-2][1],
        archive=records[-1][1],
        log_sha256=expected,
    )
    names = validate(proof)

    def src(name):
        return prior._read_source(cfg["source"], name)

    same(cfg["operator"], sources(lambda name: sha256(src(name)).hexdigest()))
    same(cfg["kit"], sha256(src("hisgym/operator_sources.json")).hexdigest())
    blob = src("hisgym/qualified.json")
    same(cfg["registry"], sha256(blob).hexdigest())
    by_name = {r["selector"]: r for r in decode(blob)["cases"]}
    same(cfg["controls"], fingerprint([by_name[n] for n in names]))
    same(decode(src("rehearsal-plan.json")), dict(kit=cfg["kit"], selectors=names))
    return proof


def collection(folder, *, pins=PINS, logs=None, root=ROOT):
    prev = []
    selected = []
    trials = []
    entries = study_plan.read(pins)
    for key in entries:
        prior._run_id(key)
    require(
        not folder.is_symlink() and {p.name for p in folder.iterdir()} == {k + ".json" for k in entries},
        "Unexpected delivery proof set",
    )
    for key, pin in entries.items():
        path = folder / (key + ".json")
        require(not path.is_symlink() and path.is_file(), "Missing proof")
        doc = study_plan.read(path)
        require(doc["run"] == key and type(pin["active"]) is bool, "Ambiguous delivery")
        same(pin, dict(log=doc["log_sha256"], proof=fingerprint(doc), active=pin["active"]))
        if logs is not None:
            same(doc, reconstruct(key, (logs / (key + ".log")).read_bytes(), pin["log"]))
        names = validate(doc, active=pin["active"], root=root)
        if pin["active"]:
            selected.extend(names)
            trials.extend(doc["rows"])
        else:
            prev.append(dict(run=key, **doc["summary"]))
    same(sorted(selected), sorted(NAMES))
    return dict(
        profile=2,
        conditions=len(selected),
        verified=len(trials),
        positive=sum(t["score"] for t in trials),
        near_miss=sum(t["score"] == 0 for t in trials),
        requests=sum(t["requests"] for t in trials),
        images=sum(2 * t["requests"] - 1 for t in trials),
        external_requests=0,
        model_requests=0,
        prior=prev,
    )
