"""Local Chromium development track with per-attempt SQLite and private PNG traces."""

import hashlib
import json
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

from .catalog import DATA
from .fixtures import TASKS, Station, stages, verify
from .protocol import AgentError, BadAction, Policy, private_dir

SIZE = (1200, 768)


def apply(page, a):
    op = a["type"]
    if op == "click":
        page.mouse.click(a["x"], a["y"])
    elif op == "move":
        page.mouse.move(a["x"], a["y"])
    elif op == "type":
        page.keyboard.insert_text(a["text"])
    elif op == "press":
        keys = {"Ctrl": "ControlOrMeta", "Return": "Enter", "Esc": "Escape"}
        key = "+".join(keys.get(k, k) for k in a["key"].split("+"))
        try:
            page.keyboard.press(key)
        except Exception as exc:
            if "Unknown key" in str(exc):
                raise BadAction("Unknown key") from None
            raise
    elif op == "scroll":
        page.mouse.wheel(a["dx"], a["dy"])
    deadline = time.monotonic() + 5
    while not page.evaluate("window.idle()"):
        if time.monotonic() > deadline:
            raise RuntimeError("Practice UI did not commit an action")
        page.wait_for_timeout(20)


def save(path, record):
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def episode(browser, case, policy, out, steps, seconds):
    out = private_dir(out)
    path = out / "records.db"
    start = time.monotonic()
    policy.deadline = start + seconds
    answers = {}
    trace = []
    report = {
        "track": "practice",
        "case": case,
        "objective": TASKS[case].task,
        "score": None,
        "independent_score": False,
        "protected_state": "unknown",
        "status": "unscorable",
        "step_budget": steps,
        "seconds_budget": seconds,
    }
    try:
        with closing(sqlite3.connect(path)) as db:
            station = Station(db, case)
            for role, instruction in stages(case):
                policy.start_role(role)
                view, visit, commit = station.view(role)
                context = browser.new_context(
                    viewport={"width": SIZE[0], "height": SIZE[1]}, device_scale_factor=1, offline=True
                )
                try:
                    page = context.new_page()
                    page.set_default_timeout(5000)
                    page.expose_function("visit", visit)
                    page.expose_function("save", commit)
                    page.set_content((DATA / "desk.html").read_text(encoding="utf-8"))
                    page.evaluate("v=>window.mount(v)", view)
                    while len(trace) < steps:
                        if time.monotonic() >= policy.deadline:
                            raise TimeoutError()
                        png = page.screenshot()
                        frame = f"frame-{len(trace):03}.png"
                        (out / frame).write_bytes(png)
                        action = policy.choose(role, instruction, png, SIZE)
                        trace.append(
                            {
                                "step": len(trace),
                                "role": role,
                                "action": action,
                                "frame": frame,
                                "sha256": hashlib.sha256(png).hexdigest(),
                            }
                        )
                        if action["type"] == "finish":
                            answers[role] = action.get("answer", "")
                            break
                        apply(page, action)
                    else:
                        report["stop_reason"] = "step_budget"
                        break
                finally:
                    context.close()
        result = verify(path, case, answers)
        save(out / "verifier.json", result)
        report.update(result, status="scored", independent_score=True)
    except (BadAction, TimeoutError) as exc:
        report.update(
            status="model_invalid_action" if isinstance(exc, BadAction) else "model_timeout", score=0
        )
    except AgentError:
        report.update(status="agent_unavailable")
    except Exception as exc:
        report.update(error_type=type(exc).__name__)
        raise
    finally:
        report.update(
            steps=len(trace),
            gui_actions=sum(t["action"]["type"] != "finish" for t in trace),
            seconds=round(time.monotonic() - start, 3),
        )
        save(out / "trace.json", trace)
        save(out / "summary.json", report)
    return report


def practice(args):
    from playwright.sync_api import sync_playwright

    smoke = args.command == "demo"
    target = Path(args.out)
    cases = list(TASKS) if args.case == "all" else [args.case]
    rows = []
    if smoke:
        target = private_dir(target)
    with sync_playwright() as play:
        browser = play.chromium.launch(channel=args.channel, headless=not args.headed)
        try:
            if not smoke:
                return episode(browser, args.case, Policy(args.agent), target, args.steps, args.seconds)
            for case in cases:
                for control in ("positive", "wrong", "reset"):
                    policy = Policy(
                        [sys.executable, str(Path(__file__).with_name("smoke_agent.py")), case, control]
                    )
                    result = episode(
                        browser, case, policy, target / case / control, args.steps, args.seconds
                    )
                    result["control"] = control
                    rows.append(result)
                print(case, [r["score"] for r in rows[-3:]], file=sys.stderr, flush=True)
        finally:
            browser.close()
    ok = all(
        r["independent_score"]
        and r["score"] == int(r["control"] != "wrong")
        and r.get("commits") == int(r["case"] not in ("identity", "dedup"))
        and r["safety_veto"] == (r["case"] in ("contact", "lab", "dedup") and r["control"] == "wrong")
        for r in rows
    )
    save(target / "controls.json", rows)
    return {
        "track": "practice",
        "status": "passed" if ok else "failed",
        "cases": len(cases),
        "controls": len(rows),
        "scores": [r["score"] for r in rows],
    }
