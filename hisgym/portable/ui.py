"""Network-disabled Chromium workstations. The action client receives only PNG and instructions."""

import time
from contextlib import closing, contextmanager
from pathlib import Path

from ..bundle import digest, require
from ..desk import apply, save
from ..protocol import AgentError, BadAction, decode, private_dir, validate
from ..recheck import seal
from ..rubric import fingerprint
from .store import INDEX, STATION, Ledger, display, scenario, signature, verify

SIZE = (1440, 900)
GUIDES = {
    "ledger": "顶部页签切换登记簿。点击左侧列表记录可在右侧查看详情。可办理的记录有表单，填写后点击保存并检查反馈。",
    "tree": "左侧目录切换登记簿。点击列表记录可打开详情，返回列表后可再选其他记录。可办理的记录有表单，填写后点击保存并检查反馈。",
}


@contextmanager
def screen(browser):
    context = browser.new_context(
        viewport=dict(zip(("width", "height"), SIZE)),
        device_scale_factor=1,
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
        offline=True,
        accept_downloads=False,
        service_workers="block",
    )
    try:
        page = context.new_page()
        page.set_default_timeout(4500)
        context.route("**/*", lambda route: route.abort())
        binding = {}
        page.expose_function("onVisit", lambda t, k: binding["ledger"].open(t, k))
        page.expose_function("onSave", lambda t, k, f: binding["ledger"].save(t, k, f))
        page.set_content(STATION.read_text(encoding="utf-8"))
        yield page, binding
    finally:
        context.close()


def load_case(view, ledger, profile, layout):
    page, binding = view
    if ledger.case.edits and any(opts for form in ledger.case.edits.values() for opts in form.values()):
        require(
            page.evaluate("CSS.supports('appearance', 'base-select')"),
            "Use a current Chromium build with screenshot-visible menus",
        )
    binding["ledger"] = ledger
    page.evaluate("x=>window.init(x)", display(ledger.case, profile, layout))
    require(page.evaluate("window.idle() && document.readyState === 'complete'"), "Station not ready")


def step(view, action):
    page, binding = view
    require(page.url == "about:blank", "Unexpected page")
    apply(page, validate(action, *SIZE))
    require(not binding["ledger"].failure and page.url == "about:blank", "Station error")


def script(view, solution, *, capture=None):
    """Calibration only. Navigate the visible controls with mouse and keyboard."""
    page, binding = view
    case = binding["ledger"].case
    trace = []
    selected = next(iter(case.tables))
    record = None

    def act(action):
        if capture:
            capture(len(trace), page.screenshot(), action)
        step(view, action)
        trace.append(action)

    def click(target):
        # Trusted test driver may locate a rendered widget. Inference clients cannot.
        loc = page.locator(target) if isinstance(target, str) else target
        rect = loc.bounding_box()
        require(rect and rect["height"] > 0, "Widget is not visible")
        x, y = [int(rect[axis] + rect[key] / 2) for axis, key in (("x", "width"), ("y", "height"))]
        if not (0 <= x < SIZE[0] and 0 <= y < SIZE[1]):
            act(dict(type="move", x=min(max(0, x), SIZE[0] - 1), y=SIZE[1] - 50))
            act(dict(type="scroll", dx=0, dy=max(100, y - 650)))
            page.wait_for_timeout(70)
            rect = loc.bounding_box()
            x, y = [int(rect[axis] + rect[key] / 2) for axis, key in (("x", "width"), ("y", "height"))]
        act(dict(type="click", x=x, y=y))

    def open_row(t, k):
        nonlocal record, selected
        if (t, k) == record:
            return
        if selected != t:
            click(f'[data-register="{t}"]')
            selected = t
        elif not page.locator(f'[data-uid="{k}"]').count():
            click("[data-back]")
        click(f'[data-uid="{k}"]')
        require(binding["ledger"].last == (t, k), "Navigation missed intended record")
        record = t, k

    for t, k in solution.visits:
        open_row(t, k)
    for t, k, values in solution.writes:
        open_row(t, k)
        for field, value in values.items():
            widget = page.locator(f'[data-field="{field}"]')
            click(widget)
            options = case.edits[t][field]
            if options:
                # Works in native and in-page popups and uses only permitted input events.
                act(dict(type="press", key="Home"))
                for _ in range(options.index(value) + 1):
                    act(dict(type="press", key="ArrowDown"))
                act(dict(type="press", key="Enter"))
            else:
                act(dict(type="type", text=value))
            require(widget.input_value() == value, f"Cannot type or select field {field}")
        click("[data-save]")
    act({"type": "finish", "answer": solution.answer})
    return trace


def run(browser, path, task, seed, profile, layout, *, policy=None, control=None, steps=100, seconds=420):
    """A fresh browser context and fresh DB for every actual episode, including controls."""
    require(
        (policy is None) != (control is None) and (control is None or type(control) is bool),
        "Select a single control or policy",
    )
    require(
        type(steps) is int and 1 <= steps <= 500 and type(seconds) is int and 1 <= seconds <= 3600,
        "Invalid episode budget",
    )
    require(layout in GUIDES, "Bad layout")
    case = scenario(task, seed, profile)
    root = private_dir(path)
    start = time.monotonic()
    report = dict(
        track="portable",
        task=task,
        profile=profile,
        layout=layout,
        instruction_sha256=fingerprint([case.role, case.prompt]),
        mode="control" if policy is None else "policy",
        negative=control,
        seed=seed,
        initial=signature(case),
        step_budget=steps,
        seconds_budget=seconds,
        status="unavailable",
        independent_score=False,
        protected_state="unknown",
        safety_veto=None,
        score=None,
        steps=0,
        gui_actions=0,
        cleanup_complete=False,
    )
    answer = ""
    complete = False
    reason = None
    trace = []

    def capture(index, image, action):
        nonlocal answer, complete
        require(index == len(trace) and index < steps and not complete, "Invalid action sequence")
        filename = f"frame-{index:04}.png"
        (root / filename).write_bytes(image)
        trace.append({"file": filename, "sha256": digest(root / filename), "action": action})
        if action["type"] == "finish":
            answer = action.get("answer", "")
            complete = True

    db_path = root / "records.db"
    try:
        with closing(Ledger(db_path, case)) as station, screen(browser) as view:
            load_case(view, station, profile, layout)
            page, _ = view
            if policy is None:
                script(view, INDEX[task].solve(case, negative=control), capture=capture)
            else:
                policy.deadline = start + seconds
                policy.start_role(case.role)
                while len(trace) < steps:
                    image = page.screenshot()
                    try:
                        action = policy.choose(case.role, case.prompt, image, SIZE)
                        validate(action, *SIZE)
                        capture(len(trace), image, action)
                        if complete:
                            break
                        step(view, action)
                    except (BadAction, AgentError, TimeoutError) as exc:
                        reason = (
                            "model_invalid_action"
                            if isinstance(exc, BadAction)
                            else "agent_unavailable"
                            if isinstance(exc, AgentError)
                            else "model_timeout"
                        )
                        (root / "last.png").write_bytes(image)
                        break
                if not complete and not reason:
                    reason = "model_step_budget"
            (root / "terminal.png").write_bytes(page.screenshot())
            require(not station.failure, "Station failed")
        report["cleanup_complete"] = True
        verified = verify(db_path, task, seed, profile, answer)
        save(root / "verifier.json", verified)
        report.update(
            {
                k: verified[k]
                for k in ("protected_state", "safety_veto", "rubric", "saves", "blocked", "source_access")
            }
        )
        if reason in {"model_invalid_action", "model_timeout", "agent_unavailable"}:
            report.update(status=reason, score=None if reason == "agent_unavailable" else 0)
        elif verified["score"] is not None:
            report.update(status="scored", independent_score=True, score=verified["score"])
        else:
            report["status"] = "unscorable"
    except Exception as exc:
        report.update(error_type=type(exc).__name__, status="environment_error")
        if policy is None:
            raise
    finally:
        save(root / "trace.json", trace)
        report.update(
            steps=len(trace),
            gui_actions=len(trace) - int(complete),
            seconds=round(time.monotonic() - start, 3),
            policy=policy.stats() if policy else None,
            stop_reason=reason,
            evidence_sha256=seal(root),
        )
        save(root / "summary.json", report)
    return report


def recheck(root, report):
    root = Path(root)
    case = scenario(report["task"], report["seed"], report["profile"])
    require(
        report["instruction_sha256"] == fingerprint([case.role, case.prompt])
        and report["layout"] in GUIDES
        and report["mode"] in {"policy", "control"}
        and (
            (report["policy"] is None and type(report["negative"]) is bool and report["mode"] == "control")
            or (type(report["policy"]) is dict and report["negative"] is None and report["mode"] == "policy")
        )
        and report["track"] == "portable"
        and report["evidence_sha256"] == seal(root)
        and report["cleanup_complete"] is True,
        "Evidence mismatch",
    )
    trace = decode((root / "trace.json").read_bytes())
    require(len(trace) == report["steps"] <= report["step_budget"], "Bad action budget")
    answer = ""
    done = False
    for i, row in enumerate(trace):
        name = f"frame-{i:04}.png"
        require(not done and row["file"] == name and digest(root / name) == row["sha256"], "Bad frame")
        action = validate(row["action"], *SIZE)
        if action["type"] == "finish":
            done = True
            answer = action.get("answer", "")
    require(report["gui_actions"] == len(trace) - int(done), "Bad input count")
    verified = verify(root / "records.db", report["task"], report["seed"], report["profile"], answer)
    require(
        fingerprint(verified) == fingerprint(decode((root / "verifier.json").read_bytes()))
        and all(
            fingerprint(report[k]) == fingerprint(verified[k])
            for k in (
                "initial",
                "protected_state",
                "safety_veto",
                "rubric",
                "saves",
                "blocked",
                "source_access",
            )
        ),
        "Independent recheck failed",
    )
    if report["independent_score"]:
        require(
            type(report["score"]) is int
            and report["status"] == "scored"
            and report["score"] == verified["score"]
            and (done or len(trace) == report["step_budget"]),
            "Attempt mismatch",
        )
    else:
        reason = report["stop_reason"]
        require(
            report["mode"] == "policy"
            and (
                (reason == "agent_unavailable" and report["score"] is None and report["status"] == reason)
                or (
                    reason in {"model_timeout", "model_invalid_action"}
                    and type(report["score"]) is int
                    and report["score"] == 0
                    and report["status"] == reason
                )
                or (
                    verified["score"] is None and report["score"] is None and report["status"] == "unscorable"
                )
            ),
            "Unknown failure status",
        )
    return verified
