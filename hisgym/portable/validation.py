"""Executable release checks on synthetic workstations. No credentials, policy or remote service."""

import json
from contextlib import closing
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from ..bundle import digest, require
from ..desk import save
from ..protocol import private_dir
from ..rubric import fingerprint
from .store import INDEX, LAYOUTS, RULES, SITES, STATION, Ledger, scenario, verify
from .ui import load_case, screen, script


def inputs():
    """Pin both the generator and executable scoring code, including the screen."""
    package = STATION.parent
    files = [
        STATION,
        *(package / name for name in ("store.py", "spec.py", "ui.py", "validation.py")),
        *(Path(module.__file__) for module in set(INDEX.values())),
        *(
            package.parent / name
            for name in (
                "rubric.py",
                "identity.py",
                "protocol.py",
                "desk.py",
                "vitals.py",
                "period.py",
                "census.py",
                "missing_lab.py",
                "clinical_links.py",
                "bundle.py",
                "catalog.py",
            )
        ),
    ]
    return {p.relative_to(package.parent).as_posix(): digest(p) for p in sorted(files)} | {
        "review_rules": fingerprint({k: RULES[k] for k in INDEX})
    }


def triplet(browser, task, profile, layout, seed=11):
    """Disconnect and rebuild the DB and browser context before every control."""
    checks = []
    with TemporaryDirectory() as tmp:
        for n, negative in enumerate((False, True, False)):
            case = scenario(task, seed, profile)
            path = Path(tmp) / f"trial-{n}.sqlite"
            with closing(Ledger(path, case)) as db, screen(browser) as view:
                load_case(view, db, profile, layout)
                solution = INDEX[task].solve(case, negative=negative)
                trace = script(view, solution)
                require(
                    not db.failure and trace[-1]["type"] == "finish" and 1 < len(trace) <= 100,
                    "GUI calibration did not finish within budget",
                )
            result = verify(path, task, seed, profile, trace[-1]["answer"])
            require(
                type(result["score"]) is int and result["score"] == int(not negative),
                "Incorrect calibration score",
            )
            require(
                negative
                or (result["rubric"]["adjusted_points"] == 100 and result["rubric"]["safety"] == "intact"),
                "Unsafe positive control",
            )
            checks.append(
                dict(
                    score=result["score"],
                    points=result["rubric"]["adjusted_points"],
                    safety=result["rubric"]["safety"],
                    actions=len(trace) - 1,
                    initial=result["initial"],
                    events=result["events"],
                    final=result["final"],
                    trace=fingerprint(trace),
                )
            )
        # A pass must not be possible from the reset state alone.
        path = Path(tmp) / "empty.sqlite"
        with closing(Ledger(path, scenario(task, seed, profile))):
            pass
        noop = verify(path, task, seed, profile, "")
        require(noop["score"] == 0, "Empty trace passed")
    require(len({noop["initial"], *(row["initial"] for row in checks)}) == 1, "Reset drift")
    require(checks[0] == checks[2], "Replay changed after reset")
    return dict(task=task, profile=profile, layout=layout, seed=seed, checks=checks, empty=noop["score"])


def matrix(dest, *, tasks=None, profiles=None, seed=11):
    """A failed cell is kept and never replaced. This is a test, not a model result."""
    from playwright.sync_api import sync_playwright

    tasks = list(INDEX if tasks is None else tasks)
    profiles = list(range(1, len(SITES) + 1) if profiles is None else profiles)
    require(tasks and len(set(tasks)) == len(tasks) and set(tasks) <= set(INDEX), "Invalid task selection")
    require(
        profiles
        and len(set(profiles)) == len(profiles)
        and all(type(i) is int and 1 <= i <= len(SITES) for i in profiles),
        "Invalid profiles",
    )
    root = private_dir(dest)
    plan = [(t, i, v) for t in tasks for i in profiles for v in LAYOUTS]
    metadata = dict(
        kind="scripted_synthetic_gui_controls",
        inputs=inputs(),
        playwright=version("playwright"),
        tasks=tasks,
        profiles=profiles,
        layouts=LAYOUTS,
        seed=seed,
        planned=len(plan),
        models=0,
        API_calls=0,
    )
    passed, actions, scores = 0, [], []
    with sync_playwright() as toolkit:
        browser = toolkit.chromium.launch()
        try:
            save(root / "manifest.json", dict(metadata, chromium=browser.version))
            with (root / "controls.jsonl").open("x", encoding="utf-8") as stream:
                for task, i, v in plan:
                    try:
                        row = triplet(browser, task, i, v, seed)
                    except Exception as error:
                        row = dict(task=task, profile=i, layout=v, seed=seed, failed=type(error).__name__)
                    else:
                        passed += 1
                        actions.extend(c["actions"] for c in row["checks"])
                        scores.append(row["checks"][1]["points"])
                    print(json.dumps(row, ensure_ascii=False, sort_keys=True), file=stream, flush=True)
        finally:
            browser.close()
    report = dict(
        kind=metadata["kind"],
        planned=len(plan),
        verified=passed,
        missing=len(plan) - passed,
        tasks=len(tasks),
        profiles=len(profiles),
        layouts=len(LAYOUTS),
        verified_trials=3 * passed,
        empty_checks=passed,
        max_actions=max(actions, default=None),
        negative_points=sorted({p for p in scores if p is not None}),
        manifest_sha256=digest(root / "manifest.json"),
        checks_sha256=digest(root / "controls.jsonl"),
    )
    save(root / "audit.json", report)
    require(inputs() == metadata["inputs"] and passed == len(plan), "Calibration incomplete")
    return report
