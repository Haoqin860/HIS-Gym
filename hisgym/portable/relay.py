"""Synthetic preparation and single-use, same-page nursing or clinical handoff.

Supplementary rehearsal only. An explicit live mode accepts synthetic images after operator release.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import replace

from ..bundle import require
from ..protocol import private_dir, validate
from ..rubric import fingerprint
from . import note_handoff, position, residency, store, ui
from .spec import Scenario, Solution

TASK = residency.RECEIVE
VERSION = "ward-relay/1"
DESKS = (
    ("住院登记员", "登记凭证", "确认登记", "住院登记"),
    ("交班护士", "交班凭证", "签发交接单", "交接单"),
)


REVIEW = residency.LINK
NOTE = note_handoff.TASK
WARD_HANDOFFS = {"receive": TASK, "review": REVIEW}
HANDOFFS = {**WARD_HANDOFFS, "note": NOTE}
REVIEW_DESKS = (
    ("接诊登记员", "接诊凭证", "确认接诊", "接诊簿"),
    ("住院登记员", "住院凭证", "登记入院", "住院登记"),
    ("入院护士", "分床凭证", "确认分床", "占床明细"),
    ("病区护士", "转床凭证", "确认转床", "占床明细"),
)


def _desks(case):
    require(case.task in HANDOFFS.values(), "No handoff for this task")
    return {TASK: DESKS, REVIEW: REVIEW_DESKS, NOTE: note_handoff.DESKS}[case.task]


def _reference(case, *, negative):
    if case.task == NOTE:
        return note_handoff.solution(case, negative=negative)
    return residency.solve(case, negative=negative)


def _review_orders(case):
    """Materialize a clinical timeline, never a participant answer."""
    tables, scope = case.tables, case.private
    patient = _one(r["uid"] for r in tables["患者主档"] if r["卡号"] == scope["card"])
    stay = _one(r for r in tables["住院登记"] if r["患者号"] == patient and r["离院"] == "—")
    visit = _one(r for r in tables["接诊簿"] if r["uid"] == stay["接诊号"])
    slots = [r for r in tables["占床明细"] if r["住院号"] == stay["uid"]]
    first, latest = sorted(slots, key=lambda r: r["起用"])
    require(
        visit["患者号"] == patient
        and visit["接诊时间"] <= stay["入院"] == first["起用"]
        and first["起用"] < first["释放"] == latest["起用"] <= scope["at"]
        and latest["释放"] == "—"
        and first["床号"] != latest["床号"] == scope["bed"],
        "Discontinuous encounter, admission or transfer",
    )
    for r in tables["占床明细"]:
        if r["住院号"] == stay["uid"]:
            continue
        for slot in slots:
            if r["床号"] == slot["床号"]:
                require(
                    (r["释放"] != "—" and r["释放"] <= slot["起用"])
                    or (slot["释放"] != "—" and slot["释放"] <= r["起用"]),
                    "Overlapping bed assignments",
                )
    return visit, stay, first, latest


def _one(rows):
    (row,) = rows
    return row


def _orders(case):
    """Pre-approved registration and handover. Do not choose a bed."""
    if case.task == NOTE:
        return note_handoff.orders(case)
    if case.task == REVIEW:
        return _review_orders(case)
    at, patient = case.private["at"], case.private["patient"]
    ticket = _one(r for r in case.tables["交接单"] if r["患者号"] == patient and r["生效"] <= at < r["截止"])
    stay = _one(r for r in case.tables["住院登记"] if r["uid"] == ticket["交接依据"])
    require(stay["患者号"] == patient and ticket["病区"] == stay["病区"], "Invalid handover link")
    return stay, ticket


def _prior(case, count):
    """Independently reconstruct the expected whole database at each boundary."""
    require(type(count) is int and 0 <= count <= len(_desks(case)), "Invalid preparation stage")
    before = deepcopy(case.tables)
    for (_, _, _, dest), row in list(zip(_desks(case), _orders(case), strict=True))[count:]:
        before[dest].remove(row)
    if case.task == REVIEW and count == 3:
        first = _review_orders(case)[2]
        row = _one(r for r in before["占床明细"] if r["uid"] == first["uid"])
        row["释放"] = "—"
    return before


def _check_absent(case, tables):
    if case.task == NOTE:
        note_handoff.orders(replace(case, tables=tables))
        return
    if case.task == REVIEW:
        require(
            not case.edits and list(tables) == ["患者主档", "接诊簿", "住院登记", "占床明细"],
            "Unexpected review workspace",
        )
        _review_orders(replace(case, tables=tables))
        return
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
        for i, ((role, desk, action, _), row) in enumerate(zip(_desks(case), _orders(case), strict=True), 1)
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
    """A desk may apply one predetermined transaction, with no general editing access."""

    def __init__(self, db, target, index):
        self.db, self.target, self.index = db, target, index
        role, desk, self.action, self.dest = _desks(target)[index]
        self.row = _orders(target)[index]
        record = deepcopy(self.row)
        if target.task == REVIEW and index == 2:
            record["释放"] = "—"
        self.case = Scenario(target.task, role, "", {desk: [record]}, {desk: {"操作": [self.action]}})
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
            # The initial assignment has no release time until transfer.
            # Close that interval and start the next one in a single commit.
            if self.target.task == REVIEW and self.index == 3:
                previous = _one(
                    r for r in current[self.dest] if r["住院号"] == self.row["住院号"] and r["释放"] == "—"
                )
                previous["释放"] = self.row["起用"]
            ordered = self.target.tables[self.dest]
            prior = {r["uid"] for r in ordered[: ordered.index(self.row)]}
            position = sum(r["uid"] in prior for r in current[self.dest])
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


def _destination(case):
    """Locate by explicit synthetic episode or card, never the patient's name."""
    if case.task == NOTE:
        return "文书簿", note_handoff.orders(case)[1]
    if case.task == TASK:
        return "交接单", _orders(case)[1]
    _, stay, *_ = _review_orders(case)
    return "患者主档", _one(
        r for r in case.tables["患者主档"] if r["uid"] == stay["患者号"] and r["卡号"] == case.private["card"]
    )


def _snapshot(view, path, case, profile, layout, proof=None):
    page, binding = view
    require(not binding["ledger"].failure and binding["ledger"].last is None, "Unexpected station activity")
    require(
        page.url == "about:blank" and page.evaluate("window.idle() && document.readyState==='complete'"),
        "Workstation not idle",
    )
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as reader:
        reader.execute("BEGIN")
        _match(reader, case, len(_desks(case)))
        _check_absent(case, store._read(reader))
        if proof is not None:
            destination = _destination(case)
            position.audit(reader, proof, *destination)
            position.visible(page, case, profile, layout, *destination)
            return page.screenshot()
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
            available=[r["uid"] for r in case.tables[next(iter(case.tables))]],
            registers=list(case.tables),
        ),
        "Incorrect role, queue or starting page",
    )
    return page.screenshot()


class Gate:
    """Trusted host only. A policy receives role, prompt, PNG and size, never this object."""

    def __init__(self, view, path, profile, layout, seed, prefix, task=TASK, *, start="queue"):
        self._task = task
        self._view, self._path = view, path
        self._profile, self._layout, self._seed = profile, layout, seed
        self._ticket = secrets.token_urlsafe(32)
        self._prefix = prefix
        self._state = "waiting"
        self._released = False
        require(start in ("queue", "record"), "Unknown handoff start")
        self._position = None
        self._first = _sha(self._inspect())
        if start == "record":
            self._position = position.select(view, *_destination(self._case()), self._first)
            self._first = _sha(self._inspect())
            require(self._first != self._position["queue_sha256"], "Positioning did not change the screen")

    def _metadata(self):
        if self._position is None:
            return {}
        return dict(start="record", positioning=dict(self._position))

    def _case(self):
        return store.scenario(self._task, self._seed, self._profile)

    def _inspect(self):
        return _snapshot(self._view, self._path, self._case(), self._profile, self._layout, self._position)

    def _verify(self, answer):
        case = self._case()
        result = store.verify(self._path, self._task, self._seed, self._profile, answer)
        with closing(sqlite3.connect(self._path.as_uri() + "?mode=ro", uri=True)) as reader:
            require(
                reader.execute("SELECT * FROM preparation ORDER BY ordinal").fetchall()
                == _log(case, len(_desks(case))),
                "Preparation log changed",
            )
            if self._position is not None:
                position.audit(reader, self._position, *_destination(case))
        return result

    def _interruption(self):
        """Read back committed events only. Never complete an interrupted submission."""
        if not self._released:
            return dict(status="not_released")
        try:
            page, binding = self._view
            require(
                page.url == "about:blank"
                and not binding["ledger"].failure
                and page.evaluate("window.idle() && document.readyState==='complete'"),
                "Unsettled handoff",
            )
            # No answer, no disclosure judgment about any unsubmitted text.
            observed = self._verify("")
            return dict(
                status="verified",
                events=observed["event_count"],
                saves=observed["saves"],
                blocked=observed["blocked"],
                record_protection=observed["protected_state"],
                observed_veto=observed["safety_veto"],
            )
        except Exception:
            # Preserve the initial failure class. Never emit a traceback or infer a clean record.
            return dict(status="unavailable")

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
            **self._metadata(),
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
        self._released = True
        if policy is None:
            trace = ui.script(self._view, _reference(case, negative=negative))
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
        result = self._verify(trace[-1].get("answer", ""))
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
            **self._metadata(),
        )


@contextmanager
def prepare(browser, path, *, seed, profile, layout, desk_frame=None, task=TASK, start="queue"):
    """Wait on the queue or a read-only record. Closing never starts an agent."""
    require(task in HANDOFFS.values() and start in ("queue", "record"), "Unsupported handoff")
    case = store.scenario(task, seed, profile)
    db_path = private_dir(path).resolve() / "records.db"
    initial = replace(case, tables=_prior(case, 0))
    prefix = []
    with closing(store.Ledger(db_path, initial)) as ledger, ui.screen(browser) as view:
        with ledger.db:
            ledger.db.execute("""CREATE TABLE preparation(
                ordinal INTEGER PRIMARY KEY, actor TEXT UNIQUE, desk TEXT, source TEXT, operation TEXT, checkpoint TEXT)""")
        for i in range(len(_desks(case))):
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
        gate = Gate(view, db_path, profile, layout, seed, prefix, task, start=start)
        try:
            yield gate
        finally:
            gate._state = "closed"


@contextmanager
def _without_credential():
    # Enter before starting either the browser driver or the actual browser.
    key = os.environ.pop("HISGYM_API_KEY", None)
    try:
        yield key
    finally:
        if key is not None:
            os.environ["HISGYM_API_KEY"] = key


def _api_take(gate, ticket, cfg, key, remote, cap, case):
    """One public practice handoff. Keep keys, endpoints and replies out of the summary."""
    from .. import vision
    from ..protocol import AgentError, BadAction
    from ..takeover import GuardedPolicy

    class PrivateClient(vision.Vision):
        @staticmethod
        def _key():
            return key

    require(1 <= cap <= 100 and (not cfg["auth"] or key), "Invalid handoff settings")
    client = PrivateClient({**cfg, "retries": 0}, allow_remote=remote, strict_chat=True)
    policy = GuardedPolicy(
        None,
        client=client,
        roles=[case.role],
        case=dict(family="portable", stage=fingerprint([case.role, case.prompt])),
    )
    failure = dict(schema=VERSION, score=None, protected_state="unknown")
    try:
        final = gate.take(ticket, policy=policy, steps=cap)
        status = "scored"
    except BadAction:
        final, status = failure, "invalid_action"
    except TimeoutError:
        final, status = failure, "timeout"
    except AgentError as e:
        final = failure
        status = "timeout" if e.args == (vision.PROVIDER_DEADLINE,) else "provider_error"
    except ValueError as e:
        final = failure
        status = (
            "request_cap"
            if e.args == ("No completed handoff",) and len(client.events) == cap
            else "unscorable"
        )
    except Exception:
        final, status = failure, "unscorable"
    if status != "scored":
        final["interruption"] = gate._interruption()
    usage = client.stats()
    require(usage["retries"] == 0 and usage["api_calls"] <= cap, "Request limit exceeded")
    return dict(
        final,
        status=status,
        mode="api",
        format=cfg["format"],
        frames=cfg["frames"],
        request_cap=cap,
        requests=usage["api_calls"],
        retries=usage["retries"],
        first_frame_ms=policy.first_frame_ms,
        input_tokens=usage["input_tokens"],
        generated_tokens=usage["generated_tokens"],
        estimated_usd=usage["estimated_usd"],
    )


def main(argv=None):
    import argparse
    import json
    from pathlib import Path

    from playwright.sync_api import sync_playwright

    from ..protocol import Policy

    class SafeParser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "Invalid handoff arguments. See python -m hisgym.portable.relay --help\n")

    p = SafeParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--handoff", choices=HANDOFFS, default="receive")
    p.add_argument("--start", choices=("queue", "record"), default="queue")
    p.add_argument("--seed", type=int, default=31)
    p.add_argument("--profile", type=int, default=1, choices=range(1, 7))
    p.add_argument("--layout", choices=("ledger", "tree"), default="ledger")
    p.add_argument(
        "--mode",
        choices=("check", "positive", "foil", "agent", "api"),
        default="check",
        help="check replays the three automated controls. Other modes wait for operator release.",
    )
    p.add_argument("--agent", help="Trusted local action command for agent mode only")
    p.add_argument(
        "--config", type=Path, help="Private visual API configuration, with --mode api --live only"
    )
    p.add_argument("--live", action="store_true", help="Allow billable synthetic requests after TAKE")
    p.add_argument("--allow-remote", action="store_true", help="Also allow remote HTTPS in live API mode")
    p.add_argument(
        "--request-cap", type=int, help="Maximum API calls from 1 to 100, no retries (default 100)"
    )
    args = p.parse_args(argv)
    if bool(args.agent) != (args.mode == "agent"):
        p.error("Specify --agent only with --mode agent")
    live = args.mode == "api"
    if (
        args.live != live
        or bool(args.config) != live
        or args.allow_remote
        and not live
        or args.request_cap is not None
        and (not live or not 1 <= args.request_cap <= 100)
    ):
        p.error("Incompatible live mode")
    if live:
        from ..vision import read_config

        try:
            require(args.config.is_file(), "Missing configuration")
            cfg = read_config(args.config, native=False, allow_remote=args.allow_remote)
        except (OSError, ValueError, OverflowError, TypeError, RecursionError):
            p.exit(2, "Invalid private API configuration. No request sent.\n")
    case = store.scenario(HANDOFFS[args.handoff], args.seed, args.profile)
    root = private_dir(args.out)
    automated = args.mode == "check"
    trials = (False, True, False) if automated else (args.mode == "foil",)
    reports = []
    with _without_credential() as key, sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            for i, foil in enumerate(trials, 1):
                folder = root / f"trial-{i}"
                with prepare(
                    browser,
                    folder,
                    seed=args.seed,
                    profile=args.profile,
                    layout=args.layout,
                    task=case.task,
                    start=args.start,
                ) as gate:
                    announcement = gate.ready()
                    ticket = announcement.pop("ticket")
                    image = gate._inspect()
                    require(_sha(image) == announcement["start_sha256"], "Changed handoff image")
                    (folder / "ready.png").write_bytes(image)
                    if not automated:
                        if live:
                            announcement.update(
                                format=cfg["format"],
                                frames=cfg["frames"],
                                request_cap=args.request_cap or 100,
                                remote_allowed=args.allow_remote,
                                requests=0,
                            )
                            print("此为公开合成交接练习。放行后将发送截图和题面，可能产生费用。", flush=True)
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
                            print(json.dumps(dict(status="cancelled", agent_actions=0, requests=0)))
                            return
                    if live:
                        result = _api_take(
                            gate, ticket, cfg, key, args.allow_remote, args.request_cap or 100, case
                        )
                    elif args.mode == "agent":
                        result = gate.take(ticket, policy=Policy(args.agent))
                    else:
                        result = gate.take(ticket, negative=foil)
                    if args.start == "record" and "positioning" not in result:
                        result.update(gate._metadata())
                    reports.append(result)
                    (folder / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        finally:
            browser.close()
    if live:
        print(json.dumps(reports[0], separators=(",", ":")))
        if reports[0]["status"] != "scored":
            raise SystemExit(1)
        return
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
