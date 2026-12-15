"""Offline-gateway controls for a sealed Linux installation. No model is loaded.

This program runs only against authorized disposable native installations.
The response is constant, independent of the request. The localhost listener
retains digests only, enabling an exact comparison to private stage evidence.
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import ThreadingTCPServer
from threading import Thread

from hisgym import operator_kit, qualification, study, study_native, study_plan, vision
from hisgym.bundle import require
from hisgym.protocol import decode
from hisgym.rubric import fingerprint
from hisgym.study_plan import read, write
from tools.operator_snapshot import rebuild

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "his/native-rehearsal/2"
MODEL = "local-empty-control"
CONTROL = {"type": "finish", "answer": ""}
MAX_BODY = 20 * 1024 * 1024


def _inspect(raw, fmt):
    obj = decode(raw)
    chat = fmt == "chat"
    key = "messages" if chat else "input"
    tokens = "max_completion_tokens" if chat else "max_output_tokens"
    require(
        obj.keys() == {"model", "store", key, tokens}
        and obj["model"] == MODEL
        and obj["store"] is False
        and obj[tokens] == 512,
        "Invalid control payload",
    )
    (user,) = obj[key]
    text, image = user["content"]
    require(
        set(user) == {"role", "content"}
        and user["role"] == "user"
        and set(text) == {"type", "text"}
        and text["type"] == ("text" if chat else "input_text")
        and text["text"].startswith(vision.PROMPT + "\n")
        and image.keys() == {"type", "image_url"}
        and image["type"] == ("image_url" if chat else "input_image"),
        "Unexpected request structure",
    )
    msg = decode(text["text"][len(vision.PROMPT) + 1 :])
    require(
        set(msg) == {"role", "step", "history", "protocol", "instruction", "width", "height"}
        and msg["protocol"] == "hisgym/1"
        and msg["step"] == 0
        and msg["history"] == [],
        "Nonblank history",
    )
    u = image["image_url"]
    if chat:
        require(set(u) == {"url"}, "Unexpected image metadata")
        u = u["url"]
    prefix = "data:image/png;base64,"
    require(u.startswith(prefix), "Expected embedded screenshot")
    png = base64.b64decode(u[len(prefix) :], validate=True)
    require(
        png[:8] == b"\x89PNG\r\n\x1a\n"
        and len(png) > 32
        and int.from_bytes(png[16:20], "big") == msg["width"] > 0
        and int.from_bytes(png[20:24], "big") == msg["height"] > 0,
        "Screenshot size drift",
    )
    return dict(prompt=fingerprint([msg["role"], msg["instruction"]]), frame=sha256(png).hexdigest())


@contextmanager
def local_endpoint(fmt):
    require(fmt in vision.FORMATS, "Invalid wire format")
    requests = []
    text = json.dumps(CONTROL)
    body = (
        {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": text}}]}
        if fmt == "chat"
        else {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "status": "completed",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": text}],
                }
            ],
        }
    )
    data = json.dumps(body).encode()

    class Silent(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            try:
                self.connection.settimeout(5)
                size = int(self.headers.get("Content-Length", 0))
                require(
                    0 < size <= MAX_BODY
                    and self.path == "/v1" + vision.FORMATS[fmt]
                    and "Authorization" not in self.headers
                    and self.headers.get("Content-Type") == "application/json",
                    "Unexpected request",
                )
                requests.append(_inspect(self.rfile.read(size), fmt))
            except Exception:
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    class Listener(ThreadingTCPServer):
        def handle_error(self, *args):
            pass

    with Listener(("127.0.0.1", 0), Silent) as listener:
        task = Thread(target=listener.serve_forever, args=(0.04,), daemon=True)
        task.start()
        try:
            cfg = vision.validate_config(
                dict(
                    format=fmt,
                    model=MODEL,
                    revision="control-1",
                    base_url=f"http://127.0.0.1:{listener.server_address[1]}/v1",
                    timeout=10,
                    frames=1,
                    max_tokens=512,
                    retries=0,
                ),
                native=True,
                allow_remote=False,
            )
            yield cfg, requests
        finally:
            listener.shutdown()
            task.join()


def selection():
    """Cover each family, product, source build and task once, including multi-role work."""
    chosen = {}
    for name, case in sorted(qualification.inventory().items()):
        chosen.setdefault((operator_kit.key(case), case["product"], case["task"]), name)
    return sorted(chosen.values())


def _transport(folder, requests, guide):
    episode = folder / "episode"
    rows = (episode / "steps.jsonl").read_bytes().splitlines()
    require(len(rows) == len(requests) > 0, "Request count mismatch")
    stages = []
    for i, (record, observation) in enumerate(zip(rows, requests, strict=True)):
        step = decode(record)
        stage = read(episode / f"stage-{i:02}.json")
        question = stage["instruction"] + ("\nUI guide. " + guide if guide else "")
        require(
            observation == dict(prompt=fingerprint([stage["role"], question]), frame=step["sha256"])
            and step["action"] == {"type": "finish"}
            and step["answer"] == ""
            and step["stage"] == i
            and step["role"] == stage["role"]
            and step["step"] == i,
            "Different stage observation",
        )
        stages.append(fingerprint(stage))
    return stages


def control(kit, project, folder, row, plan, fmt):
    """Require zero GUI actions and a full private replay, even on a refusal."""
    report = dict(
        selector=row["selector"],
        format=fmt,
        manual=row["manual"],
        clean=False,
        passed=False,
        mock_requests=0,
        status="error",
    )
    try:
        with local_endpoint(fmt) as (cfg, requests):
            binding = study_plan.binding(plan, cfg)
            summary = study_native.execute(kit, project, folder, row, cfg)
            report["mock_requests"] = len(requests)
        status = summary["status"]
        require(
            status in {"scored", "unscorable", "model_timeout", "model_invalid_action", "model_step_budget"},
            "Bad control status",
        )
        report.update(
            status=status,
            score=summary["score"],
            clean=summary["cleanup_complete"] is True,
            protected=summary["protected_state"],
            actions=summary["gui_actions"],
            steps=summary["steps"],
            independent=summary["independent_score"] is True,
        )
        report["phase"] = "replay"
        require(study_native.replay(kit, [(row["selector"], folder)]) == 1, "Replay incomplete")
        report["phase"] = "outcome"
        result, usage = study._outcome(row, summary, binding, {})
        report["phase"] = "frames"
        stages = _transport(folder, requests, study_plan.guide(row))
        report["passed"] = bool(
            result["status"] == "scored"
            and result["score"] == summary["score"] == 0
            and usage["calls"] == len(requests) == summary["steps"] > 0
            and report["clean"]
            and report["protected"] == "preserved"
            and report["actions"] == 0
            and report["independent"]
        )
        if report["passed"]:
            report.update(stages=stages, first_frame_ms=usage["first_frame_ms"])
        report["phase"] = "done"
    except study_native.WorkerError as exc:
        report["phase"] = exc.phase
    except Exception:
        report.setdefault("phase", "local")
    if not report["passed"]:
        # For a failed recheck one may still have independent cleanup evidence.
        # Only report allowlisted classifications, never exception text.
        try:
            ep = read(folder / "episode" / "episode.json")
            if ep.get("cleanup_complete") is True:
                report["clean"] = True
            for field in ("error_type", "error_phase", "stop_reason"):
                if ep.get(field) in (
                    "AgentError",
                    "ValueError",
                    "EpisodeError",
                    "TimeoutError",
                    "InvalidAction",
                    "reset",
                    "enter",
                    "rollout",
                    "score",
                    "cleanup",
                    "model_step_budget",
                    "finish",
                ):
                    report[field] = ep[field]
        except Exception:
            pass
    return report


def _event(tag, data):
    print(tag, json.dumps(data, sort_keys=True), flush=True)


def _update(**kw):
    _event("::orx::", kw)


def main():
    from pilot import evidence_store
    from pilot.__main__ import PROJECT

    from native_ext.recovery import enforce_idle

    os.umask(0o077)
    os.environ.pop("HISGYM_API_KEY", None)
    enforce_idle()
    out = evidence_store.stage(os.environ["ORX_RUN_ID"])
    cases = qualification.inventory()
    plan = study_plan.prepare("native-all")
    grid = {(r["selector"], r["manual"]): r for r in plan["schedule"]}
    recipe = read(ROOT / "rehearsal-plan.json")
    names = recipe["selectors"]
    require(
        names
        and len(names) == len(set(names))
        and set(names) <= cases.keys()
        and recipe["kit"] == operator_kit.PIN,
        "Invalid rehearsal series",
    )
    jobs = [(name, i % 2 == 0, ("chat", "responses")[i // 2 % 2]) for i, name in enumerate(names)]
    config = dict(
        schema=SCHEMA,
        source=os.environ["ORX_COMMIT"],
        kit=operator_kit.PIN,
        registry=qualification.PIN,
        inputs=plan["inputs"],
        control=CONTROL,
        allocation=jobs,
        model_requests=0,
    )
    write(out / "plan.json", plan)
    _event("REHEARSAL_CONFIG", config)
    _update(phase="preflight", step=0, of=2, unit="checks")
    measures = []
    with tempfile.TemporaryDirectory(prefix="his-src-") as scratch:
        kit = rebuild(ROOT, ROOT / "locked_modules", Path(scratch) / "kit")
        _update(step=1, m=dict(planned=len(jobs)))
        checks = study_native.inspect(kit)
        require(checks["cases"] == len(cases), "Unverified source bundle")
        _update(step=2, m=dict(factories=checks["cases"]))
        _update(phase="rollout", step=0, of=len(jobs), unit="controls")
        stop = False
        for i, (name, manual, fmt) in enumerate(jobs, 1):
            result = dict(selector=name, status="blocked", clean=None, passed=False, mock_requests=0)
            if not stop:
                result = control(kit, PROJECT, out / f"case-{i:03}", grid[(name, manual)], plan, fmt)
                stop = not result["clean"]
                try:
                    enforce_idle()
                except Exception:
                    result.update(clean=False, passed=False, phase="cleanup")
                    stop = True
            measures.append(result)
            _event("REHEARSAL_ROW", result)
            _update(
                step=i,
                m=dict(
                    verified=sum(x["passed"] for x in measures),
                    blocked=sum(x["status"] == "blocked" for x in measures),
                ),
            )
        operator_kit.verify(kit)
    _update(phase="export", step=0, of=2, unit="checks")
    summary = dict(
        schema=SCHEMA,
        planned=len(jobs),
        verified=sum(r["passed"] for r in measures),
        statuses=dict(Counter(r["status"] for r in measures)),
        mock_requests=sum(r["mock_requests"] for r in measures),
        model_requests=0,
        all_clean=all(r["clean"] is True for r in measures),
        rows_sha256=fingerprint(measures),
        factories=checks["cases"],
    )
    write(out / "report.json", dict(config=config, summary=summary, rows=measures))
    _event("REHEARSAL_AUDIT", summary)
    _update(step=1, m={"controls_ok": summary["verified"]})
    storage = evidence_store.archive(out)
    _event("BENCHMARK_STORAGE", storage)
    _update(step=2, m={"project_copy_verified": int(storage["project_copy_verified"])})
    return int(summary["verified"] != len(measures) or not storage["project_copy_verified"])


if __name__ == "__main__":
    raise SystemExit(main())
