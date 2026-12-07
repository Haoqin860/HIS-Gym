"""Measure native database visibility after GUI actions at the training hospital only."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import tempfile
import time

from .marley_site import CASES
from .model import to_pixels
from .runner import bounded_episode, dimensions, write_json
from .study import require
from tools.audit_gui_runs import audit_episode, json_lines, protected_state, read_json
from tools.build_seed_data import normalized_action

CASE = CASES[0]
MODES = ("raw", "normalized", "wait_before_save", "wrong", "unsubmitted")
TIMES = (0, 1, 3, 6)


class Probe:
    def __init__(self, native):
        self.native = native
        self.last_action = None

    def __getattr__(self, key):
        return getattr(self.native, key)

    def act(self, action):
        self.native.act(action)
        self.last_action = time.monotonic()

    def score(self, answers):
        samples = []
        for wait in TIMES:
            remaining = self.last_action + wait - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)
            elapsed = time.monotonic() - self.last_action
            result = self.native.score(answers)
            samples.append(
                {
                    "scheduled": wait,
                    "elapsed_seconds": round(elapsed, 3),
                    "score": result["score"],
                    "reason": result["reason"],
                    "protected": protected_state("marley", result),
                    "changed": result["integrity"]["target_changed"],
                }
            )
        result["visibility_samples"] = samples
        return result


@dataclass(frozen=True)
class ProbeFactory:
    roles = CASE.roles
    case_id = CASE.case_id

    def __call__(self, root, work):
        return Probe(CASE(root, work))


class Replay:
    def __init__(self, steps, mode):
        self.steps = steps
        self.mode = mode

    def start_role(self, role):
        self.index = 0

    def choose(self, role, instruction, png, size):
        if self.index == len(self.steps):
            return {"type": "finish", "answer": ""}
        a, sz = self.steps[self.index]
        require(tuple(size) == tuple(sz), "A development replay requires the same native viewport")
        if self.mode == "wait_before_save" and self.index == len(self.steps) - 1:
            time.sleep(2)
        if self.mode != "raw":
            # Match the public policy's normalized coordinate quantization and a short inference interval.
            a = to_pixels(normalized_action({"action": a}, *sz), sz)
            time.sleep(0.18)
        self.index += 1
        return a


def run(project, output, evidence, cfg, emit, *_):
    release = cfg["release"]
    ref = output / cfg["source_reference_run"]
    require(
        set(cfg) == {"mode", "release", "manifest_sha256", "source_reference_run"} and CASE.name == "p01-a",
        "This diagnosis must be limited to the first P01 support case",
    )
    emit(phase="preflight", step=0, of=1, unit="check")
    refsum = read_json(ref / "summary.json")
    name = "marley_site:" + CASE.name
    sc = refsum["cases"][name]
    require(
        refsum["mode"] == "reference"
        and refsum["release"] == release
        and sc["scores"] == [1, 0, 1]
        and sc["ready"]
        and sc["case_id"] == CASE.case_id,
        "Source reference not calibrated",
    )
    exports = {r["episode"]: r for r in json_lines((ref / "rollouts.jsonl").read_bytes())}
    examples = {}
    for suffix, score in (("01", 1), ("02", 0)):
        label = "marley_site--p01-a-" + suffix
        p = ref / label
        ep = read_json(p / "episode.json")
        rr, ver = audit_episode(p, ep, exports[label])
        require(
            ep["initial_sha256"] == sc["initial_sha256"]
            and rr["independent_score"] == score
            and protected_state("marley", ver) == "preserved",
            "Development control not independently verified",
        )
        trace = json_lines((p / "steps.jsonl").read_bytes())
        require(
            [r["action"]["type"] for r in trace] == ["click", "press", "type", "press", "click", "finish"],
            "Unexpected development action sequence",
        )
        examples[score] = [
            (r["action"], dimensions((p / r["screenshot"]).read_bytes())) for r in trace[:-1]
        ]
    write_json(
        evidence / "config.json",
        {
            **cfg,
            "source_case": CASE.case_id,
            "source_pins": sc,
            "terminal_offsets_seconds": TIMES,
            "modes": MODES,
        },
    )
    emit(step=1)
    emit(phase="rollout", step=0, of=len(MODES), unit="episodes")
    out = {}
    for i, mode in enumerate(MODES, 1):
        actions = examples[0 if mode == "wrong" else 1]
        if mode == "unsubmitted":
            actions = actions[:-1]
        with tempfile.TemporaryDirectory(prefix="hisg.", dir="/tmp") as scratch:
            base = Path(scratch)
            base.chmod(0o711)
            report = bounded_episode(
                ProbeFactory(),
                project,
                base / (mode + "-01"),
                evidence / mode,
                reference=False,
                negative=False,
                max_steps=12,
                time_limit=150,
                expected_initial=sc["initial_sha256"],
                split="development-commit-timing",
                policy=Replay(actions, mode),
            )
        require(
            report["status"] == "scored"
            and report["cleanup_complete"]
            and report["initial_sha256"] == sc["initial_sha256"],
            "Development timing probe could not be scored",
        )
        ver = read_json(evidence / mode / "verifier.json")
        rr, _ = audit_episode(evidence / mode, report, None)
        require(
            rr["independent_score"] == report["score"] and protected_state("marley", ver) == "preserved",
            "Development timing evidence incomplete",
        )
        samples = ver["visibility_samples"]
        out[mode] = {
            "gui_actions": report["gui_actions"],
            "samples": samples,
            "cleanup": report["cleanup_complete"],
        }
        print("timing_probe " + json.dumps({"mode": mode, **out[mode]}), flush=True)
        emit(step=i, m={"sampled_episodes": i})
    emit(phase="export", step=0, of=1, unit="report")
    write_json(
        evidence / "summary.json",
        {"mode": cfg["mode"], "results": out, "source_case": CASE.case_id, "reference_run": ref.name},
    )
    emit(step=1)
    print(
        "TIMING_SUMMARY " + json.dumps({k: [s["reason"] for s in v["samples"]] for k, v in out.items()}),
        flush=True,
    )
    return 0
