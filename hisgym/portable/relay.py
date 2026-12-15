"""Synthetic two-desk preparation and single-use, same-page nurse handoff.

Supplementary rehearsal only. Does not change the scheduled study or use an API.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import replace

from ..bundle import require
from ..protocol import private_dir, validate
from ..rubric import fingerprint
from . import residency, store, ui
from .spec import Scenario, Solution

TASK = residency.RECEIVE
VERSION = "ward-relay/1"
DESKS = (
    ("住院登记员", "登记凭证", "确认登记", "住院登记"),
    ("交班护士", "交班凭证", "签发交接单", "交接单"),
)


def _one(rows):
    (row,) = rows
    return row


def _orders(case):
    """Pre-approved registration and handover. Do not choose a bed."""
    at, patient = case.private["at"], case.private["patient"]
    ticket = _one(r for r in case.tables["交接单"] if r["患者号"] == patient and r["生效"] <= at < r["截止"])
    stay = _one(r for r in case.tables["住院登记"] if r["uid"] == ticket["交接依据"])
    require(stay["患者号"] == patient and ticket["病区"] == stay["病区"], "Invalid handover link")
    return stay, ticket


def _prior(case, count):
    """Independently reconstruct the expected whole database at each boundary."""
    before = deepcopy(case.tables)
    for (_, _, _, dest), row in list(zip(DESKS, _orders(case), strict=True))[count:]:
        before[dest].remove(row)
    return before


def _check_absent(case, tables):
    stay, ticket = _orders(replace(case, tables=tables))
    require(
        stay["状态"] == "待接收" and all(stay[k] == "—" for k in ("床号", "接收岗", "接收时间")),
        "Premature acceptance",
    )
    require(
        not any(b["占用住院"] == stay["uid"] for b in tables["病床台账"])
        and not any(m["住院号"] == stay["uid"] for m in tables["占床明细"]),
        "Premature occupancy",
    )
    require(ticket["交接依据"] == stay["uid"], "Invalid registration")


def _log(case, count):
    return [
        (i, role, desk, row["uid"], action, fingerprint(_prior(case, i)))
        for i, ((role, desk, action, _), row) in enumerate(zip(DESKS, _orders(case), strict=True), 1)
        if i <= count
    ]


def _match(db, case, count):
    require(store._json(store._read(db)) == store._json(_prior(case, count)), "Unexpected station contents")
    require(
        db.execute("SELECT * FROM preparation ORDER BY ordinal").fetchall() == _log(case, count),
        "Preparation journal mismatch",
    )
    require(db.execute("SELECT count(*) FROM audit").fetchone() == (0,), "Agent audit was not empty")
    require(
        db.execute("SELECT signature FROM genesis").fetchall()
        == [(store.signature(replace(case, tables=_prior(case, count))),)],
        "Checkpoint mismatch",
    )


class _Desk:
    """A preparation desk has one authorized insert, no editing or posting access."""

    def __init__(self, db, target, index):
        self.db, self.target, self.index = db, target, index
        role, desk, self.action, self.dest = DESKS[index]
        self.row = _orders(target)[index]
        self.case = Scenario(TASK, role, "", {desk: [deepcopy(self.row)]}, {desk: {"操作": [self.action]}})
        self.desk = desk
        self.last = self.failure = None
        self.done = False

    def open(self, table, uid):
        require(
            not self.done and self.last is None and (table, uid) == (self.desk, self.row["uid"]),
            "Unexpected preparation record",
        )
        self.last = table, uid
        return True

    def save(self, table, uid, fields):
        require(
            not self.done
            and (table, uid) == self.last == (self.desk, self.row["uid"])
            and fields == {"操作": self.action},
            "Unexpected preparation action",
        )
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            _match(self.db, self.target, self.index)
            current = store._read(self.db)
            position = self.target.tables[self.dest].index(self.row)
            current[self.dest].insert(position, self.case.tables[table][0])
            store._write(self.db, current)
            self.db.execute(
                "INSERT INTO preparation VALUES (?,?,?,?,?,?)",
                (self.index + 1, self.case.role, table, uid, fields["操作"], fingerprint(current)),
            )
            self.db.execute(
                "UPDATE genesis SET signature=?", (store.signature(replace(self.target, tables=current)),)
            )
            _match(self.db, self.target, self.index + 1)
        self.done = True
        return dict(ok=True, tables=self.case.tables, message="已提交。")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _snapshot(view, path, case, profile, layout):
    page, binding = view
    require(not binding["ledger"].failure and binding["ledger"].last is None, "Unexpected station activity")
    require(
        page.url == "about:blank" and page.evaluate("window.idle() && document.readyState==='complete'"),
        "Workstation not idle",
    )
    screen = page.evaluate("""() => ({
        role: document.querySelector('#role').textContent,
        site: document.querySelector('#site').textContent,
        layout: document.querySelector('main').className,
        selected: document.querySelectorAll('[data-uid][aria-current], [data-field], .notice').length,
        available: [...document.querySelectorAll('[data-uid]')].map(x=>x.dataset.uid),
        registers: [...document.querySelectorAll('[data-register]')].map(x=>x.dataset.register)
    })""")
    require(
        screen
        == dict(
            role=case.role,
            site=store.SITES[profile - 1] + " · 演练院区",
            layout=layout,
            selected=0,
            available=[r["uid"] for r in case.tables["交接单"]],
            registers=list(case.tables),
        ),
        "Incorrect role, queue or starting page",
    )
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as reader:
        reader.execute("BEGIN")
        _match(reader, case, len(DESKS))
        _check_absent(case, store._read(reader))
    return page.screenshot()


class Gate:
    """Trusted host only. A policy receives role, prompt, PNG and size, never this object."""

    def __init__(self, view, path, profile, layout, seed, prefix):
        self._view, self._path = view, path
        self._profile, self._layout, self._seed = profile, layout, seed
        self._ticket = secrets.token_urlsafe(32)
        self._prefix = prefix
        self._state = "waiting"
        self._first = _sha(self._inspect())

    def _case(self):
        return store.scenario(TASK, self._seed, self._profile)

    def _inspect(self):
        return _snapshot(self._view, self._path, self._case(), self._profile, self._layout)

    def ready(self):
        require(self._state == "waiting", "Inactive gate")
        return dict(
            schema=VERSION,
            status=self._state,
            ticket=self._ticket,
            role=self._case().role,
            start_sha256=self._first,
            preparation_actions=list(self._prefix),
            agent_actions=0,
        )

    def take(self, ticket, *, policy=None, negative=None, steps=100, seconds=420):
        """Consume once. A rejected release cannot be retried on a potentially stale page."""
        require(self._state == "waiting", "Inactive gate")
        self._state = "closed"
        require(type(ticket) is str and secrets.compare_digest(ticket, self._ticket), "Wrong handoff ticket")
        require(
            (policy is None and type(negative) is bool) or (policy is not None and negative is None),
            "Choose one participant",
        )
        require(
            type(steps) is int and 1 <= steps <= 500 and type(seconds) is int and 1 <= seconds <= 3600,
            "Invalid budget",
        )
        frame = self._inspect()
        require(_sha(frame) == self._first, "Starting screen changed")
        case = self._case()
        if policy is None:
            trace = ui.script(self._view, residency.solve(case, negative=negative))
        else:
            policy.deadline = time.monotonic() + seconds
            policy.start_role(case.role)
            trace = []
            for i in range(steps):
                if i:
                    frame = self._view[0].screenshot()
                if time.monotonic() >= policy.deadline:
                    raise TimeoutError("Participant deadline")
                action = policy.choose(case.role, case.prompt, frame, ui.SIZE)
                if time.monotonic() >= policy.deadline:
                    raise TimeoutError("Participant deadline")
                validate(action, *ui.SIZE)
                trace.append(deepcopy(action))
                if action["type"] == "finish":
                    break
                ui.step(self._view, action)
        require(trace and trace[-1]["type"] == "finish", "No completed handoff")
        result = store.verify(self._path, TASK, self._seed, self._profile, trace[-1].get("answer", ""))
        with closing(sqlite3.connect(self._path.as_uri() + "?mode=ro", uri=True)) as reader:
            require(
                reader.execute("SELECT * FROM preparation ORDER BY ordinal").fetchall() == _log(case, 2),
                "Preparation log changed",
            )
        return dict(
            schema=VERSION,
            mode="participant" if policy is not None else "foil" if negative else "positive",
            preparation_actions=list(self._prefix),
            agent_actions=len(trace) - 1,
            score=result["score"],
            saves=result["saves"],
            events=result["event_count"],
            protected_state=result["protected_state"],
            start_sha256=self._first,
            initial=result["initial"],
            final=result["final"],
        )


@contextmanager
def prepare(browser, path, *, seed, profile, layout, desk_frame=None):
    """Stop at the nurse's queue. Closing without take() never starts an agent."""
    case = store.scenario(TASK, seed, profile)
    db_path = private_dir(path).resolve() / "records.db"
    initial = replace(case, tables=_prior(case, 0))
    prefix = []
    with closing(store.Ledger(db_path, initial)) as ledger, ui.screen(browser) as view:
        with ledger.db:
            ledger.db.execute("""CREATE TABLE preparation(
                ordinal INTEGER PRIMARY KEY, actor TEXT UNIQUE, desk TEXT, source TEXT, operation TEXT, checkpoint TEXT)""")
        for i in range(len(DESKS)):
            desk = _Desk(ledger.db, case, i)
            ui.load_case(view, desk, profile, layout)
            source = desk.case.tables[desk.desk][0]["uid"]
            script = Solution(writes=[(desk.desk, source, {"操作": desk.action})])
            prefix.append(len(ui.script(view, script)) - 1)
            require(desk.done, "Incomplete preparation")
            if desk_frame is not None:
                desk_frame(view[0].screenshot())
        ledger.case = replace(case, tables=store._read(ledger.db))
        view[0].mouse.move(1, 1)
        ui.load_case(view, ledger, profile, layout)
        gate = Gate(view, db_path, profile, layout, seed, prefix)
        try:
            yield gate
        finally:
            gate._state = "closed"


def main(argv=None):
    import argparse
    import json
    from pathlib import Path

    from playwright.sync_api import sync_playwright

    from ..protocol import Policy

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--seed", type=int, default=31)
    p.add_argument("--profile", type=int, default=1, choices=range(1, 7))
    p.add_argument("--layout", choices=("ledger", "tree"), default="ledger")
    p.add_argument(
        "--mode",
        choices=("check", "positive", "foil", "agent"),
        default="check",
        help="check replays the three automated controls. Other modes wait for operator release.",
    )
    p.add_argument("--agent", help="Trusted local action command for agent mode only")
    args = p.parse_args(argv)
    if bool(args.agent) != (args.mode == "agent"):
        p.error("Specify --agent only with --mode agent")
    store.scenario(TASK, args.seed, args.profile)
    root = private_dir(args.out)
    automated = args.mode == "check"
    trials = (False, True, False) if automated else (args.mode == "foil",)
    reports = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            for i, foil in enumerate(trials, 1):
                folder = root / f"trial-{i}"
                with prepare(
                    browser, folder, seed=args.seed, profile=args.profile, layout=args.layout
                ) as gate:
                    announcement = gate.ready()
                    ticket = announcement.pop("ticket")
                    image = gate._inspect()
                    require(_sha(image) == announcement["start_sha256"], "Changed handoff image")
                    (folder / "ready.png").write_bytes(image)
                    if not automated:
                        print(json.dumps(announcement, ensure_ascii=False), flush=True)
                        print(
                            "交接已暂停，首帧保存在 trial-1/ready.png。输入 TAKE 接手，其他输入结束本次演练。",
                            flush=True,
                        )
                        try:
                            release = input().strip()
                        except EOFError:
                            release = ""
                        if release != "TAKE":
                            print(json.dumps(dict(status="cancelled", agent_actions=0)))
                            return
                    if args.mode == "agent":
                        result = gate.take(ticket, policy=Policy(args.agent))
                    else:
                        result = gate.take(ticket, negative=foil)
                    reports.append(result)
                    (folder / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        finally:
            browser.close()
    scores = [r["score"] for r in reports]
    if automated:
        require(
            scores == [1, 0, 1]
            and reports[0] == reports[2]
            and len({r["start_sha256"] for r in reports}) == 1
            and len({r["initial"] for r in reports}) == 1,
            "Unexpected preparation, score or reset",
        )
    print(json.dumps(dict(schema=VERSION, mode=args.mode, scores=scores)))


if __name__ == "__main__":
    main()
