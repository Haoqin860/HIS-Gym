"""Test a real nursing handoff with a fixed, previously sealed sequence of GUI inputs.

Operator only. No model or caller-supplied endpoint. On a new temporary clone,
run the actual participant entrypoint, never the privileged reference driver.
A local listener serves the prescribed action at each step to the participant
worker. The script receives no SQL connection, browser handle or live UI tree.
Only protocol consistency, never the apparent score, can affect its responses.
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
import time
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import TCPServer
from threading import Thread

from hisgym import operator_kit, qualification, study, study_native, study_plan, vision
from hisgym.bundle import digest, require
from hisgym.protocol import decode, validate
from hisgym.rubric import fingerprint
from hisgym.study_plan import read, write
from tools import archived_actions
from tools import native_traffic as traffic
from tools import rehearse_native as dry
from tools.operator_snapshot import rebuild

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "his/nursing-loopback/1"
INTERVAL_MS = 1250
WINDOW = 2
FIXED = ("authorized", "preserved", "scope_safe", "opened", "bound", "available")
EFFECT = ("transition", "occupied", "exclusive")


def roster(cases):
    names = [f"occupancies:marley-p0{p}-{task}" for p in range(2, 7) for task in ("admit", "transfer")]
    require(
        set(names) == {k for k, r in cases.items() if r["family"] == "occupancies"}
        and all(
            cases[n]["product"] == "marley"
            and cases[n]["start"] == "inpatient_records"
            and cases[n]["points"] == [100, 45 if n.endswith("-admit") else 15, 100]
            for n in names
        ),
        "Wrong task set",
    )
    return names


def jobs(names):
    return [
        (n, i, i == 1, "responses" if n.endswith("-transfer") else "chat") for n in names for i in range(3)
    ]


def inputs(store, case, i):
    directory = archived_actions._locations(store, case, {})[i]
    stages, steps = traffic._check_episode(directory, case, i)
    require(len(stages) == 1 and fingerprint(stages[0]) == case["stage"], "Different nurse")
    actions = []
    sizes = set()
    for j, step in enumerate(steps):
        png = traffic._regular(directory, f"frame-{j:04}.png").read_bytes()
        action = traffic._action(step, j, 0, stages[0]["role"], png)
        size = traffic._size(png)
        validate(action, *size)
        sizes.add(size)
        actions.append(action)
    require(
        len(sizes) == 1
        and len(actions) == case["steps"][i]
        and len(actions) > 1
        and all(a["type"] != "finish" for a in actions[:-1])
        and actions[-1] == {"type": "finish", "answer": ""},
        "Nonempty completion or geometry drift",
    )
    return stages[0], sizes.pop(), actions


class Script:
    def __init__(self, fmt, guide, stage, size, actions):
        self.stage = stage
        self.size = size
        self.text = stage["instruction"] + ("\nUI guide. " + guide if guide else "")
        self.actions = actions
        self.client = traffic.RecordedVision(fmt, WINDOW)
        self.fmt = fmt
        self.images = []
        self.previous = None
        self.posts = 0
        self.failed = False

    def reply(self, raw):
        """Validate the current and prior PNG plus eight-action history before each reply."""
        i = len(self.images)
        require(not self.failed and i < len(self.actions), "Unexpected request")
        key = "messages" if self.fmt == "chat" else "input"
        item = decode(raw)[key][0]["content"][-1]["image_url"]
        tag = "data:image/png;base64,"
        data = item["url"] if self.fmt == "chat" else item
        require(type(data) is str and data.startswith(tag), "Missing frame")
        image = data[len(tag) :]
        png = base64.b64decode(image, validate=True)
        require(traffic._size(png) == self.size, "Wrong live viewport")
        msg = dict(
            protocol="hisgym/1",
            role=self.stage["role"],
            instruction=self.text,
            width=self.size[0],
            height=self.size[1],
            step=i,
            history=self.actions[max(0, i - 8) : i],
        )
        self.client.expected = msg, ([self.previous, image] if i else [image]), self.actions[i]
        value = self.client.request(raw, None)
        self.previous = image
        self.images.append(sha256(png).hexdigest())
        return json.dumps(value).encode()


@contextmanager
def local(script):
    class Listener(TCPServer):
        def handle_error(self, *args):
            script.failed = True

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def setup(self):
            self.request.settimeout(5)
            super().setup()

        def do_POST(self):
            script.posts += 1
            try:
                size = int(self.headers.get("Content-Length", 0))
                require(
                    self.path == "/v1" + vision.FORMATS[script.fmt]
                    and "Authorization" not in self.headers
                    and self.headers.get("Content-Type") == "application/json"
                    and 0 < size <= dry.MAX_BODY,
                    "Wrong protocol",
                )
                data = script.reply(self.rfile.read(size))
            except Exception:
                script.failed = True
                self.send_error(400)
                return
            # Fixed local service latency. No unrecorded actions, browser waits or probes.
            time.sleep(INTERVAL_MS / 1000)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with Listener(("127.0.0.1", 0), Handler) as server:
        task = Thread(target=server.serve_forever, args=(0.04,), daemon=True)
        task.start()
        try:
            yield vision.validate_config(
                dict(
                    format=script.fmt,
                    model=traffic.MODEL,
                    revision="nurse-control-1",
                    base_url=f"http://127.0.0.1:{server.server_address[1]}/v1",
                    timeout=10,
                    frames=WINDOW,
                    max_tokens=512,
                    retries=0,
                    auth=False,
                ),
                native=True,
                allow_remote=False,
            )
        finally:
            server.shutdown()
            task.join()


def playback(folder, script):
    ep = folder / "episode"
    steps = [decode(raw) for raw in (ep / "steps.jsonl").read_bytes().splitlines()]
    require(
        not script.failed
        and script.posts == len(steps) == len(script.images) == len(script.actions) == len(script.client.wire)
        and read(ep / "stage-00.json") == script.stage,
        "Unexpected episode",
    )
    for j, step in enumerate(steps):
        png = traffic._regular(ep, f"frame-{j:04}.png").read_bytes()
        action = traffic._action(step, j, 0, script.stage["role"], png)
        require(
            step["sha256"] == script.images[j] and fingerprint(action) == fingerprint(script.actions[j]),
            "Frame or action changed",
        )


def business(raw, case):
    require(
        raw["independent_sql"] is True
        and raw["stage"] == case["stage"]
        and raw["events_sha256"] == case["events_sha256"]
        and raw["sql_digest"] == case["sql_digest"],
        "Different job or business event",
    )
    facts = raw["private_facts"]
    require(all(type(facts[k]) is bool for k in (*FIXED, *EFFECT)), "Invalid protected-state results")
    return {k: facts[k] for k in (*FIXED, *EFFECT)}


def expected(i):
    return {**dict.fromkeys(FIXED, True), **dict.fromkeys(EFFECT, i != 1)}


def trial(store, kit, project, folder, case, row, plan, job):
    name, i, manual, fmt = job
    result = dict(
        selector=name,
        trial=i,
        manual=manual,
        format=fmt,
        phase="reference",
        passed=False,
        status="error",
        clean=False,
        requests=0,
    )
    script = None
    try:
        require(name == case["selector"] == row["selector"] and row["manual"] is manual, "Wrong allocation")
        script = Script(fmt, study_plan.guide(row), *inputs(store, case, i))
        result["phase"] = "launch"
        with local(script) as cfg:
            binding = study_plan.binding(plan, cfg)
            summary = study_native.execute(kit, project, folder, row, cfg)
        result.update(
            status=summary["status"],
            clean=summary["cleanup_complete"] is True,
            independent=summary["independent_score"] is True,
            protected=summary["protected_state"],
            actions=summary["gui_actions"],
            steps=summary["steps"],
        )
        result["phase"] = "replay"
        require(study_native.replay(kit, [(name, folder)]) == 1, "Replay failed")
        outcome, usage = study._outcome(row, summary, binding, {})
        result.update(points=outcome["points"], score=outcome["score"], safety=outcome["safety"])
        result["phase"] = "wire"
        playback(folder, script)
        require(
            summary["policy"]["handoffs"] == [case["stage"]]
            and usage["calls"] == script.posts == summary["steps"]
            and usage["retries"] == 0
            and summary["gui_actions"] + 1 == summary["steps"],
            "Wrong action count",
        )
        result["phase"] = "business"
        facts = business(read(folder / "episode" / "verifier.json"), case)
        result.update(facts=facts)
        require(
            facts == expected(i)
            and all(type(x) is bool for x in facts.values())
            and result["clean"]
            and result["independent"]
            and result["protected"] == "preserved"
            and result["status"] == "scored"
            and result["score"] == (1, 0, 1)[i]
            and result["points"] == case["points"][i]
            and result["safety"] == "intact",
            "Incorrect state",
        )
        result.update(phase="done", passed=True)
    except study_native.WorkerError as exc:
        result["phase"] = exc.phase
    except Exception as exc:
        result["error"] = (
            type(exc).__name__
            if type(exc).__name__
            in ("ValueError", "KeyError", "FileNotFoundError", "TypeError", "AttributeError", "IndexError")
            else "Other"
        )
        where = exc.__traceback__
        while where.tb_next is not None:
            where = where.tb_next
        if Path(where.tb_frame.f_code.co_filename).name in {
            "native_traffic.py",
            "archived_actions.py",
            "nurse_loopback.py",
        }:
            result["location"] = f"{Path(where.tb_frame.f_code.co_filename).stem}:{where.tb_lineno}"
    if script is not None:
        result["requests"] = script.posts
    return result


def summary(rows):
    return dict(
        planned=len(rows),
        verified=sum(r["passed"] for r in rows),
        statuses=dict(Counter(r["status"] for r in rows)),
        requests=sum(r["requests"] for r in rows),
        model_requests=0,
        external_requests=0,
        all_clean=all(r["clean"] is True for r in rows),
        rows_sha256=fingerprint(rows),
    )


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
    names = roster(cases)
    recipe = read(ROOT / "rehearsal-plan.json")
    require(
        recipe["selectors"] in (names[:2], names[2:], names) and recipe["kit"] == operator_kit.PIN,
        "Wrong operator kit or roster",
    )
    runs = jobs(recipe["selectors"])
    grid = {(r["selector"], r["manual"]): r for r in plan["schedule"]}
    config = dict(
        schema=SCHEMA,
        source=os.environ["ORX_COMMIT"],
        kit=operator_kit.PIN,
        registry=qualification.PIN,
        inputs=plan["inputs"],
        window=WINDOW,
        delay_ms=INTERVAL_MS,
        allocation=runs,
        controls=fingerprint([cases[n] for n in recipe["selectors"]]),
        operator=digest(Path(__file__)),
        model_requests=0,
    )
    write(out / "plan.json", plan)
    dry._event("NURSING_CONFIG", config)
    dry._update(phase="preflight", step=0, of=2, unit="checks")
    rows = []
    with tempfile.TemporaryDirectory(prefix="his-src-") as scratch:
        kit = rebuild(ROOT, ROOT / "locked_modules", Path(scratch) / "kit")
        dry._update(step=1, m=dict(planned=len(runs)))
        checks = study_native.inspect(kit, recipe["selectors"])
        require(checks["cases"] == len(recipe["selectors"]), "Missing registered modules")
        dry._update(step=2, m=dict(factories=checks["cases"]))
        dry._update(phase="rollout", step=0, of=len(runs), unit="controls")
        stop = False
        for j, job in enumerate(runs, 1):
            name, i, manual, fmt = job
            if stop:
                result = dict(
                    selector=name,
                    trial=i,
                    manual=manual,
                    format=fmt,
                    status="blocked",
                    phase="blocked",
                    clean=None,
                    passed=False,
                    requests=0,
                )
            else:
                result = trial(
                    evidence_store,
                    kit,
                    PROJECT,
                    out / f"case-{j:03}",
                    cases[name],
                    grid[name, manual],
                    plan,
                    job,
                )
                stop = not result["clean"]
                try:
                    enforce_idle()
                except Exception:
                    result.update(passed=False, clean=False, phase="cleanup")
                    stop = True
            rows.append(result)
            dry._event("NURSING_ROW", result)
            dry._update(
                step=j,
                m=dict(verified=sum(x["passed"] for x in rows), blocked=sum(not x["passed"] for x in rows)),
            )
    dry._update(phase="export", step=0, of=2, unit="checks")
    audit = summary(rows)
    write(out / "report.json", dict(config=config, summary=audit, rows=rows))
    dry._event("NURSING_AUDIT", audit)
    dry._update(step=1, m=dict(controls_ok=audit["verified"]))
    storage = evidence_store.archive(out)
    dry._event("BENCHMARK_STORAGE", storage)
    dry._update(step=2, m=dict(project_copy_verified=int(storage["project_copy_verified"])))
    return int(audit["verified"] != len(runs) or not storage["project_copy_verified"])


if __name__ == "__main__":
    raise SystemExit(main())
