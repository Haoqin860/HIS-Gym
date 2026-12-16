"""Check retained, model-free native handoffs and their public summaries.

The private operator can reconstruct the summary against the pinned source
revision and the full execution log. Anyone can check its arithmetic, binding to
the released inventory and controls without access to screenshots or a server.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from hisgym import operator_kit, qualification, study_plan
from hisgym.bundle import require
from hisgym.protocol import decode
from hisgym.rubric import fingerprint
from hisgym.study_native import PHASES

SCHEMA = "his/native-rehearsal/1"
CURRENT = "his/native-rehearsal/2"
MEASURED = "his/native-rehearsal/3"
ENTRY = "his/native-rehearsal/4"
PINS = ROOT / "research/native/rehearsal_sources.json"
TAGS = ("REHEARSAL_CONFIG", "REHEARSAL_ROW", "REHEARSAL_AUDIT", "BENCHMARK_STORAGE")
EMPTY = {"type": "finish", "answer": ""}
BASE = {"selector", "status", "passed", "clean", "mock_requests"}
ALLOWED = {
    "error_type": {"AgentError", "ValueError", "EpisodeError", "TimeoutError", "InvalidAction"},
    "error_phase": {"reset", "enter", "rollout", "score", "cleanup"},
    "stop_reason": {"model_step_budget", "finish"},
    "phase": PHASES | {"local", "cleanup", "replay", "outcome", "frames", "done"},
    "protected": {"preserved", "changed", "unknown", "violated", "unavailable", None},
}
RESOLVED = {"score", "actions", "steps", "independent", "protected"}
STATES = {"scored", "unscorable", "model_timeout", "model_invalid_action", "model_step_budget"}


def same(a, b):
    require(fingerprint(a) == fingerprint(b), "Rehearsal evidence differs")


def stamp(s, width=64):
    require(type(s) is str and re.fullmatch(r"[0-9a-f]{%d}" % width, s), "Invalid rehearsal hash")
    return s


def count(n, minimum=0):
    require(type(n) is int and n >= minimum, "Invalid rehearsal counter")
    return n


def _run_id(value):
    require(str(UUID(value)) == value, "Invalid run id")


def jobs(names):
    return [[s, i % 2 == 0, ("chat", "responses")[i // 2 % 2]] for i, s in enumerate(names)]


def frame_volume(wire):
    require(
        type(wire) is dict and set(wire) == {"width", "height", "png_bytes", "body_bytes"},
        "Unexpected single-image request fields",
    )
    require(
        count(wire["width"], 1) <= 16384
        and count(wire["height"], 1) <= 16384
        and 4 * ((count(wire["png_bytes"], 33) + 2) // 3) < count(wire["body_bytes"], 1) <= 20 * 1024 * 1024,
        "Invalid single-image request size",
    )
    return wire


def _row(r, job, stopped, timed=False, measured=False):
    name, manual, fmt = job
    require(
        type(r) is dict and BASE <= r.keys() and r["selector"] == name and type(r["passed"]) is bool,
        "Unexpected selector",
    )
    count(r["mock_requests"])
    if stopped:
        same(r, dict(selector=name, status="blocked", clean=None, passed=False, mock_requests=0))
        return True
    observation = {}
    if timed and r["passed"]:
        stages = r.get("stages")
        require(
            type(stages) is list
            and 0 < len(stages) == r["mock_requests"]
            and count(r.get("first_frame_ms")) < study_plan.BUDGET["seconds"] * 1000 + 1,
            "Invalid series of role handoffs",
        )
        observation.update(stages=[stamp(s) for s in stages], first_frame_ms=r["first_frame_ms"])
        if measured:
            sizes = r.get("wire")
            require(type(sizes) is list and len(sizes) == len(stages), "Missing role request size")
            observation["wire"] = [frame_volume(size) for size in sizes]
    require(
        r.keys() <= BASE | RESOLVED | {"format", "manual"} | set(ALLOWED) | set(observation)
        and r.get("manual") is manual
        and r.get("format") == fmt
        and type(r["clean"]) is bool
        and r["status"] in STATES | {"error"}
        and "phase" in r,
        "Unexpected live entry",
    )
    for key, options in ALLOWED.items():
        require(key not in r or r[key] in options, "Unrecognized diagnostic")
    if r["status"] in STATES:
        require(RESOLVED <= r.keys() and type(r["independent"]) is bool, "Incomplete control")
        count(r["actions"])
        count(r["steps"])
        v = r["score"]
        require(v is None or type(v) is int and v in {0, 1}, "Invalid result")
    else:
        require(not r.keys() & RESOLVED, "Unresolved entry carried a score")
    if r["passed"]:
        same(
            r,
            dict(
                selector=name,
                format=fmt,
                manual=manual,
                status="scored",
                phase="done",
                clean=True,
                passed=True,
                mock_requests=count(r["mock_requests"], 1),
                independent=True,
                protected="preserved",
                actions=0,
                steps=r["mock_requests"],
                score=0,
                **observation,
            ),
        )
    else:
        require(
            not (
                r["phase"] == "done"
                and r["status"] == "scored"
                and r["clean"]
                and r["score"] == 0
                and r["independent"]
                and r["protected"] == "preserved"
                and r["actions"] == 0
                and r["mock_requests"] == r["steps"] > 0
            ),
            "Incorrect failure",
        )
    return not r["clean"]


def _first_entry(row, job):
    name, manual, fmt = job
    prior = row["first_entry"]
    require(
        type(prior) is dict and row.get("status") != "blocked" and prior.get("phase") in ("frames", "done"),
        "Unexpected initialization failure",
    )
    same(
        prior,
        dict(
            selector=name,
            format=fmt,
            manual=manual,
            status="unscorable",
            clean=True,
            passed=False,
            score=None,
            protected="unknown",
            steps=0,
            actions=0,
            mock_requests=0,
            independent=False,
            error_phase="enter",
            error_type="EpisodeError",
            phase=prior["phase"],
            frames=0,
            stages=0,
            initial_sha256=stamp(prior.get("initial_sha256")),
            episode_sha256=stamp(prior.get("episode_sha256")),
        ),
    )


def validate(proof, *, current=False, full=False):
    """Validate a public proof. A full release must bind every current selector."""
    require(
        set(proof) == {"run", "log_sha256", "config", "rows", "summary", "archive"}, "Unknown proof fields"
    )
    _run_id(proof["run"])
    stamp(proof["log_sha256"])
    cfg, rows, s, archive = [proof[k] for k in ("config", "rows", "summary", "archive")]
    require(type(rows) is list and rows, "No observations")
    names = [r["selector"] for r in rows]
    require(
        all(type(n) is str and re.fullmatch("[a-zA-Z0-9_:-]{1,128}", n) for n in names)
        and len(set(names)) == len(names),
        "Malformed selector list",
    )
    plan = jobs(names)
    schema = cfg["schema"]
    require(schema in (SCHEMA, CURRENT, MEASURED, ENTRY), "Unknown handoff schema")
    timed = schema in (CURRENT, MEASURED, ENTRY)
    same(
        cfg,
        dict(
            schema=schema,
            source=stamp(cfg["source"], 40),
            kit=stamp(cfg["kit"]),
            registry=stamp(cfg["registry"]),
            control=EMPTY,
            allocation=plan,
            **({"inputs": stamp(cfg.get("inputs"))} if timed else {}),
            model_requests=0,
        ),
    )
    stopped = False
    for row, job in zip(rows, plan, strict=True):
        terminal = row
        if schema == ENTRY and "first_entry" in row:
            require(not stopped, "Entry after a cleanup failure")
            _first_entry(row, job)
            terminal = {k: v for k, v in row.items() if k != "first_entry"}
        stopped = _row(terminal, job, stopped, timed, schema in (MEASURED, ENTRY))
    extra = (
        dict(
            extra_entries=sum("first_entry" in row for row in rows),
            passed_first=sum(row["passed"] and "first_entry" not in row for row in rows),
        )
        if schema == ENTRY
        else {}
    )
    checked = sum(row["passed"] for row in rows)
    factories = count(s["factories"], len(rows))
    same(
        s,
        dict(
            schema=schema,
            planned=len(rows),
            verified=checked,
            statuses=dict(Counter(r["status"] for r in rows)),
            mock_requests=sum(r["mock_requests"] for r in rows),
            model_requests=0,
            all_clean=not stopped,
            rows_sha256=fingerprint(rows),
            **extra,
            factories=factories,
        ),
    )
    same(
        archive,
        dict(
            tree_sha256=stamp(archive["tree_sha256"]),
            files=count(archive["files"], 1),
            bytes=count(archive["bytes"], 1),
            project_copy_verified=True,
        ),
    )
    if current or full:
        inv = qualification.inventory()
        require(
            cfg["kit"] == operator_kit.PIN
            and cfg["registry"] == qualification.PIN
            and factories == len(inv)
            and set(names) <= inv.keys(),
            "Stale rehearsal",
        )
        if schema == ENTRY:
            for row in rows:
                if "first_entry" in row:
                    same(row["first_entry"]["initial_sha256"], inv[row["selector"]]["initial"])
        if timed:
            same(cfg["inputs"], study_plan._inputs("native-all"))
        if full:
            require(schema in (MEASURED, ENTRY), "The release requires timed handoffs and request sizes")
            require(set(names) == inv.keys() and checked == len(inv), "Incomplete native rehearsal")
    return dict(
        planned=len(rows),
        passed=checked,
        factories=factories,
        calls=s["mock_requests"],
        formats=dict(Counter(row[2] for row in plan)),
        guided=sum(job[1] for job in plan),
        all_clean=not stopped,
        model_requests=0,
        **extra,
    )


def calibrated_stages(doc, cases):
    """Derive the complete early-role digest table from a separate blank-only run."""
    checks = validate(doc)
    early = {n: c for n, c in cases.items() if c["family"] in {"legacy", "agenda"}}
    require(
        doc["config"]["schema"] == CURRENT
        and checks["all_clean"]
        and checks["passed"] == len(early) == checks["planned"]
        and {row["selector"] for row in doc["rows"]} == early.keys(),
        "Unverified early roles",
    )
    return {row["selector"]: (early[row["selector"]]["initial"], tuple(row["stages"])) for row in doc["rows"]}


def check_handoffs(proof, pins, cases):
    """A second run must agree with both the early seals and the full-role controls."""
    for row in proof["rows"]:
        name = row["selector"]
        case = cases[name]
        require(row["passed"], "Missing accepted handoff")
        if case["family"] in {"legacy", "agenda"}:
            same(pins[name], [case["initial"], row["stages"]])
        elif case["family"] in {"index", "contact_v4"}:
            # These controls pin the bare instruction or indented bytes. Both
            # encodings are checked on the private episode before each request.
            require(len(row["stages"]) == 1, "Wrong role count")
        else:
            same(row["stages"], [case["stage"]])


def _read_source(source, path):
    return subprocess.check_output(
        ["git", "-C", str(ROOT), "show", stamp(source, 40) + ":" + path], stderr=subprocess.DEVNULL
    )


def reconstruct(run, raw, expected):
    _run_id(run)
    require(sha256(raw).hexdigest() == stamp(expected), "Unrecognized log")
    entries = []
    for line in raw.splitlines():
        tag, _, payload = line.partition(b" ")
        if tag.startswith(b"REHEARSAL_") or tag == b"BENCHMARK_STORAGE":
            entries.append((tag.decode("ascii"), decode(payload)))
    require(
        len(entries) >= 4
        and [t for t, _ in entries] == [TAGS[0]] + [TAGS[1]] * (len(entries) - 3) + list(TAGS[2:]),
        "Truncated log or unknown event",
    )
    cfg = entries[0][1]
    proof = dict(
        run=run,
        log_sha256=expected,
        config=cfg,
        rows=[r for _, r in entries[1:-2]],
        summary=entries[-2][1],
        archive=entries[-1][1],
    )
    validate(proof)
    source = cfg["source"]
    registry = _read_source(source, "hisgym/qualified.json")
    operator = _read_source(source, "hisgym/operator_sources.json")
    require(
        sha256(registry).hexdigest() == cfg["registry"] and sha256(operator).hexdigest() == cfg["kit"],
        "Rehearsal revision drift",
    )
    ledger = decode(registry)
    selectors = {r["selector"] for r in ledger["cases"] + ledger["legacy"]["cases"]}
    if cfg["schema"] == ENTRY:
        initial = {r["selector"]: r["initial"] for r in ledger["cases"] + ledger["legacy"]["cases"]}
        for row in proof["rows"]:
            if "first_entry" in row:
                same(row["first_entry"]["initial_sha256"], initial.get(row["selector"]))
    names = [r["selector"] for r in proof["rows"]]
    require(
        set(names) <= selectors and len(selectors) == proof["summary"]["factories"],
        "Selector missing in source",
    )
    same(decode(_read_source(source, "rehearsal-plan.json")), dict(kit=cfg["kit"], selectors=names))
    return proof


def verify(folder, pins=PINS):
    """Verify exact public records against a separately trusted source tree."""
    sources = decode(pins.read_bytes())
    require(
        sources and {p.name for p in folder.iterdir()} == {run + ".json" for run in sources},
        "Unexpected rehearsal set",
    )
    checks = {}
    for run, pin in sources.items():
        _run_id(run)
        path = folder / (run + ".json")
        require(path.is_file() and not path.is_symlink(), "Invalid rehearsal artifact")
        doc = decode(path.read_bytes())
        require(
            doc["run"] == run and fingerprint(doc) == pin["proof"] and doc["log_sha256"] == pin["log"],
            "Proof changed",
        )
        checks[run] = validate(doc)
    return checks


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument(
        "--logs", type=Path, help="Private operator only. Rebuild public proofs in a new folder."
    )
    args = cli.parse_args()
    if args.logs:
        args.folder.mkdir(parents=True, exist_ok=False)
        for run, pin in decode(PINS.read_bytes()).items():
            _run_id(run)
            obj = reconstruct(run, (args.logs / (run + ".log")).read_bytes(), pin["log"])
            require(fingerprint(obj) == pin["proof"], "Rebuilt proof differs")
            (args.folder / (run + ".json")).write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(verify(args.folder), indent=2))
