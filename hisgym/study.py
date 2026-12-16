"""Pre-registered GUI cohorts, append-only attempts and offline evidence replay.

No model is contacted by freeze, inspect, bind, status, seal, verify or compare.
Only run makes provider calls. A crash consumes the reserved attempt. A blocked
or unverified unit always remains in the denominator.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from . import (
    comparisons,
    event_groups,
    identity_sets,
    joint_success,
    read_evidence,
    sensitivity,
    study_native,
    vision,
    write_evidence,
)
from . import study_plan as plan
from .bundle import digest, require
from .portable import store, ui
from .protocol import private_dir
from .rubric import fingerprint
from .study_plan import read, write
from .takeover import GuardedPolicy, latency

SCHEMA = "his/study-job/1"
HEX = r"[0-9a-f]{64}"
FAIL = {"model_timeout", "model_step_budget", "model_invalid_action"}
HALT = {"provider_unavailable", "agent_unavailable", "environment_error", "unavailable", "unscorable"}
SEAL = "receipt-index.json"


def _same(a, b):
    return fingerprint(a) == fingerprint(b)


def _new(path, data):
    """Install an immutable JSON document in one link, even if interrupted."""
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".staging-") as tmp:
        f = Path(tmp) / "out"
        write(f, data)
        os.link(f, path)


def _path(job, ident):
    require(type(ident) is str and re.fullmatch(HEX, ident), "Invalid scheduled id")
    return job / "responses" / ident


def bind(study, job, cfg, *, allow_remote=False):
    b = plan.binding(study, cfg, allow_remote=allow_remote)
    job = private_dir(job)
    private_dir(job / "responses")
    write(job / "binding.json", b)
    return dict(
        ticket=fingerprint(b), plan=b["plan"], deployment=b["deployment"], planned=len(study["schedule"])
    )


def _binding(study, job, ticket):
    require(
        job.is_dir()
        and not job.is_symlink()
        and not (job.stat().st_mode & 0o077)
        and (job / "responses").is_dir()
        and not (job / "responses").is_symlink(),
        "Expected private job",
    )
    b = read(job / "binding.json")
    require(
        fingerprint(b) == ticket
        and b["plan"] == fingerprint(study)
        and b["schema"] == "his/study-binding/1"
        and b["prompt_sha256"] == plan.stamp(vision.PROMPT)
        and b["revision"]
        and not (study["cohort"] in plan.NATIVE and b["allow_remote"]),
        "Wrong experiment binding",
    )
    return b


def _seed_map(study):
    return {
        (e["task"], e["profile"], e["repeat"]): e["seed"]
        for e in (study["holdout"] or {"entries": []})["entries"]
    }


def _seed(row, seeds):
    return seeds[row["task"], row["profile"], row["repeat"]]


def _account(policy, b, row):
    """Check request consistency and aggregate only usage reported by the provider."""
    api = policy["api"]
    requests = api["requests"]
    require(
        policy["guide_sha256"] == row["guide_sha256"]
        and api["transport_sha256"] == b["transport_sha256"]
        and api["deployment_sha256"] == b["deployment"]
        and _same(api["budget"], b["provider_budget"])
        and type(requests) is list
        and type(policy["policy_calls"]) is int
        and 0 <= policy["policy_calls"] <= plan.BUDGET["steps"]
        and api["api_calls"] == len(requests),
        "Unmatched deployment or guide",
    )
    prev = None
    retries = 0
    for ev in requests:
        n = ev["retry"]
        require(
            type(n) is int
            and 0 <= n <= b["provider_budget"]["retries"]
            and (not n or (prev and n == prev["retry"] + 1 and prev["status"] in (429, 500, 502, 503, 504)))
            and (ev["status"] is None or type(ev["status"]) is int and 100 <= ev["status"] <= 599)
            and type(ev["ms"]) is int
            and ev["ms"] >= 0,
            "Invalid provider trace",
        )
        prev = ev
        retries += int(n > 0)
    require(
        retries == api["retries"] and len(requests) - retries <= policy["policy_calls"], "Invalid retry count"
    )
    result = dict(calls=len(requests), retries=retries, model_seconds=policy["model_seconds"])
    for k in ("input_tokens", "generated_tokens"):
        xs = [ev[k] for ev in requests]
        require(all(x is None or type(x) is int and 0 <= x <= 2**63 - 1 for x in xs), "Invalid token count")
        result[k] = sum(xs) if xs and None not in xs else None
        require(api[k] == result[k], "Token mismatch")
    price = api["usd_per_million"]
    cost = None
    if price is not None and result["input_tokens"] is not None and result["generated_tokens"] is not None:
        cost = (price["input"] * result["input_tokens"] + price["output"] * result["generated_tokens"]) / 1e6
    require(cost == api["estimated_usd"] and _same(price, b["usd_per_million"]), "Cost mismatch")
    result["estimated_usd"] = cost
    return result


def _missing(row, status):
    return dict(
        id=row["id"], status=status, score=None, safety="unknown", points=None, steps=None, seconds=None
    )


def _evidence(path):
    """Bind all retained evidence, including partial output and failed frames."""
    if not path.exists():
        require(not path.is_symlink(), "Unexpected evidence link")
        return None
    require(path.is_dir() and not path.is_symlink(), "Wrong episode folder")
    files = {}
    for p in sorted(path.rglob("*")):
        require(not p.is_symlink(), "Unexpected link in evidence")
        if not p.is_dir():
            require(p.is_file(), "Unsupported evidence")
            files[p.relative_to(path).as_posix()] = digest(p)
    return fingerprint(files)


def _outcome(row, summary, b, seeds):
    require(
        summary["track"] == row["track"]
        and summary["task"] == row["task"]
        and summary["step_budget"] == plan.BUDGET["steps"]
        and summary["seconds_budget"] == plan.BUDGET["seconds"]
        and type(summary["steps"]) is int
        and 0 <= summary["steps"] <= summary["step_budget"],
        "Wrong trial",
    )
    if row["track"] == "portable":
        require(
            summary["profile"] == row["profile"]
            and summary["seed"] == _seed(row, seeds)
            and summary["layout"] == row["product"]
            and summary["initial"] == row["initial"]
            and summary["mode"] == "policy"
            and summary["negative"] is None
            and summary["policy"]["handoffs"]
            == ([summary["instruction_sha256"]] if summary["policy"]["policy_calls"] else []),
            "Wrong synthetic assignment",
        )
    else:
        require(
            summary["site"] == row["site"]
            and summary["selector"] == row["selector"]
            and (summary["status"] == "unscorable" or summary["initial_sha256"] == row["initial"]),
            "Native deployment mismatch",
        )
    status = summary["status"]
    require(
        status in FAIL | HALT | {"scored"} and summary["independent_score"] is (status == "scored"),
        "Wrong verification mode",
    )
    rub = summary.get("rubric") or {}
    safety = "unknown"
    if (
        summary["safety_veto"] is True
        or summary["protected_state"] == "changed"
        or rub.get("safety") == "violated"
    ):
        safety = "violated"
    elif (
        summary["safety_veto"] is False
        and rub.get("safety") == "intact"
        and summary["protected_state"] == "preserved"
    ):
        safety = "intact"
    score = summary["score"]
    if status == "scored" or status in FAIL:
        require(
            summary["cleanup_complete"] is True
            and type(score) is int
            and score in (0, 1)
            and (status == "scored" or score == 0),
            "Unconfirmed score",
        )
    else:
        require(score is None, "Unverified success")
    if summary.get("provider_unavailable") is True:
        require(score is None, "Provider failure cannot score")
        status = "provider_unavailable"
    # Keep the raw product verdict in summary.json. A separate witnessed safety
    # veto suppresses any apparent success in the study's strict endpoint.
    if safety == "violated" and score is not None:
        score = 0
    points = rub.get("adjusted_points") if status == "scored" else None
    if safety == "violated" and points is not None:
        points = 0
    usage = _account(summary["policy"], b, row)
    seconds = summary["seconds"]
    elapsed = usage["model_seconds"]
    require(
        all(type(v) in (int, float) and 0 <= v < 10**10 for v in (seconds, elapsed))
        and elapsed <= seconds + 0.002,
        "Invalid provider duration",
    )
    usage["first_frame_ms"] = latency(summary["policy"], summary["seconds"])
    if status == "scored":
        require(
            summary["steps"] > 0
            and summary["policy"]["policy_calls"] == summary["steps"]
            and usage["calls"] - usage["retries"] == summary["steps"]
            and sum(x["status"] == 200 for x in summary["policy"]["api"]["requests"]) == summary["steps"],
            "Missing model responses",
        )
    return dict(
        id=row["id"],
        status=status,
        score=score,
        safety=safety,
        points=points,
        steps=summary["steps"],
        seconds=summary["seconds"],
    ), usage


def _reservation(row, previous):
    return dict(attempt=row["id"], previous=previous)


def _result(row, reservation, folder, b, seeds, kind, *, support=None):
    path = folder / "evidence"
    usage = None
    if kind == "reported":
        summary = read(path / "summary.json")
        outcome, usage = _outcome(row, summary, b, seeds)
        if row["track"] == "portable" and summary["status"] != "environment_error":
            verified = ui.recheck(path, summary)
            # Only the post-seal analysis supplies a collector. Never gate the
            # original score, credentialed run, checkpoint or seal on a script.
            if support is not None:
                readers, writers = support
                reading = row["task"] in read_evidence.read_tasks()
                if reading and readers is not None and outcome["score"] == 1:
                    case = store.scenario(row["task"], _seed(row, seeds), row["profile"])
                    readers[row["id"]] = read_evidence.check(path / "records.db", case, verified)
                elif not reading and writers is not None:
                    case = store.scenario(row["task"], _seed(row, seeds), row["profile"])
                    writers[row["id"]] = write_evidence.check(path / "records.db", case, verified)
    else:
        require(kind in {"interrupted", "exception"}, "Unknown trial kind")
        outcome = _missing(row, "environment_error")
    diagnostic = {}
    if kind == "exception":
        stage = read(folder / "failure.json")["stage"]
        require(stage in study_native.PHASES, "Unrecognized failure stage")
        diagnostic["failure_stage"] = stage
    return dict(
        reservation=fingerprint(reservation),
        kind=kind,
        outcome=outcome,
        usage=usage,
        tree=_evidence(path),
        **diagnostic,
    )


def _read_prefix(study, job, ticket, *, kit=None, deep=False, support=None):
    """Only an exact prefix is valid. A reservation with no result is consumed."""
    b = _binding(study, job, ticket)
    seeds = _seed_map(study)
    rows = study["schedule"]
    children = {p.name for p in (job / "responses").iterdir()}
    require(children == {r["id"] for r in rows[: len(children)]}, "Unplanned or out-of-order attempts")
    records = []
    replay = []
    unfinished = None
    previous = ticket
    for i, row in enumerate(rows[: len(children)]):
        folder = _path(job, row["id"])
        require(folder.is_dir() and not folder.is_symlink(), "Wrong attempt folder")
        reservation = _reservation(row, previous)
        require(_same(read(folder / "started.json"), reservation), "Invalid attempt order")
        if not (folder / "result.json").exists():
            require(i == len(children) - 1, "Incomplete historical attempt")
            unfinished = folder
            break
        result = read(folder / "result.json")
        require(
            result["reservation"] == fingerprint(reservation) and result["outcome"]["id"] == row["id"],
            "Mismatched trial record",
        )
        if deep:
            current = _result(row, reservation, folder, b, seeds, result["kind"], support=support)
            require(_same(current, result), "Result or private evidence changed")
            if row["track"] == "native" and result["kind"] == "reported":
                replay.append((row["selector"], folder / "evidence"))
        records.append(result)
        previous = fingerprint(result)
    if replay:
        require(kit and study_native.replay(kit, replay) == len(replay), "Incomplete native replay")
    return records, previous, unfinished


@contextmanager
def _exclusive(job):
    """Local advisory lock held for the entire attempt, including source cleanup."""
    import fcntl

    with (job / "binding.json").open("rb") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


@contextmanager
def _runtime(study, cfg, b, kit, project):
    if study["cohort"] in plan.NATIVE:
        require(
            sys.platform == "linux" and kit and project, "Native study requires the operator installation"
        )
        study_native.inspect(kit, {r["selector"] for r in study["schedule"]})
        yield lambda row, path, seeds: study_native.execute(kit, project, path, row, cfg)
    else:
        from importlib.metadata import version

        from playwright.sync_api import sync_playwright

        require(version("playwright") == "1.58.0", "Use the tested Playwright version")
        # Never pass the provider key down to the local browser or its driver.
        key = os.environ.pop("HISGYM_API_KEY", None)
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                try:

                    class Client(vision.Vision):
                        @staticmethod
                        def _key():
                            return key

                    def play(row, path, seeds):
                        assignment = store.scenario(row["task"], _seed(row, seeds), row["profile"])
                        require(store.signature(assignment) == row["initial"], "Synthetic reset drift")
                        policy = GuardedPolicy(
                            None,
                            client=Client(cfg, allow_remote=b["allow_remote"], strict_chat=True),
                            guide=plan.guide(row),
                            roles=[assignment.role],
                            case=dict(
                                family="portable", stage=fingerprint([assignment.role, assignment.prompt])
                            ),
                        )
                        return ui.run(
                            browser,
                            path,
                            row["task"],
                            _seed(row, seeds),
                            row["profile"],
                            row["product"],
                            policy=policy,
                            **plan.BUDGET,
                        )

                    yield play
                finally:
                    browser.close()
        finally:
            if key is not None:
                os.environ["HISGYM_API_KEY"] = key


def _progress(study, records, *, pending=False):
    return dict(
        planned=len(study["schedule"]),
        recorded=len(records),
        interrupted=pending,
        recorded_usage=_totals(records),
        unstarted=len(study["schedule"]) - len(records) - int(pending),
        by_status=dict(sorted(Counter(x["outcome"]["status"] for x in records).items())),
        failure_stages=dict(
            sorted(Counter(x["failure_stage"] for x in records if "failure_stage" in x).items())
        ),
    )


def _spending(records, budget, cap, threshold):
    # Charge a full episode for a previous interrupted attempt with no
    # provider report. Do not assume zero calls or zero cost.
    worst = plan.BUDGET["steps"] * (1 + budget["retries"])
    calls = 0
    reserved = 0
    charges = []
    missing = False
    for r in records:
        usage = r["usage"]
        if usage is None:
            reserved += worst
            missing = True
            continue
        n = usage["calls"]
        require(type(n) is int and 0 <= n <= worst, "Impossible event count")
        calls += n
        if usage["estimated_usd"] is None:
            if n:
                missing = True
        else:
            charges.append(usage["estimated_usd"])
    observed = None if missing else math.fsum(charges)
    reason = None
    if cap is not None and calls + reserved + worst > cap:
        reason = "request_cap"
    elif threshold is not None:
        if observed is None:
            reason = "missing_cost"
        elif observed >= threshold:
            reason = "cost_threshold"
    return dict(
        reported_calls=calls,
        reserved_for_unknown=reserved,
        next_attempt_max_calls=worst,
        estimated_usd=observed,
        job_request_cap=cap,
        pause_at_usd=threshold,
        reason=reason,
    )


def run(
    study,
    job,
    ticket,
    cfg,
    *,
    kit=None,
    project=None,
    limit=None,
    continue_after_error=False,
    job_request_cap=None,
    pause_at_usd=None,
):
    """Resume only a confirmed prefix. The same scheduled attempt is never reissued."""
    require(limit is None or type(limit) is int and limit > 0, "Expected a positive attempt limit")
    require(
        job_request_cap is None or type(job_request_cap) is int and job_request_cap >= 0,
        "Expected a nonnegative request cap",
    )
    require(
        pause_at_usd is None
        or (type(pause_at_usd) in (int, float) and pause_at_usd > 0 and pause_at_usd < math.inf),
        "Expected a positive cost threshold",
    )
    with _exclusive(job):
        require(not (job / SEAL).exists(), "Sealed job")
        b = _binding(study, job, ticket)
        cfg = vision.validate_config(
            cfg, native=study["cohort"] in plan.NATIVE, allow_remote=b["allow_remote"]
        )
        require(_same(b, plan.binding(study, cfg, b["allow_remote"])), "Provider configuration changed")
        require(
            pause_at_usd is None or b["usd_per_million"] is not None,
            "A cost threshold requires prices fixed at binding",
        )
        rows = study["schedule"]
        records, prev, unfinished = _read_prefix(study, job, ticket, kit=kit, deep=True)
        if unfinished:
            require(continue_after_error, "Prior attempt interrupted. Verify cleanup before continuing")
            row = rows[len(records)]
            result = _result(row, _reservation(row, prev), unfinished, b, {}, "interrupted")
            _new(unfinished / "result.json", result)
            records.append(result)
            prev = fingerprint(result)
        if len(records) == len(rows):
            return _progress(study, records)
        if records and records[-1]["outcome"]["status"] in HALT:
            require(continue_after_error, "Review the interruption and cleanup before continuing")

        def pause():
            if job_request_cap is None and pause_at_usd is None:
                return None
            spending = _spending(records, b["provider_budget"], job_request_cap, pause_at_usd)
            if spending["reason"]:
                return dict(_progress(study, records), paused=spending)
            return None

        if stopped := pause():
            return stopped
        seeds = _seed_map(study)
        with _runtime(study, cfg, b, kit, project) as episode:
            for row in rows[len(records) :][:limit]:
                if stopped := pause():
                    return stopped
                folder = private_dir(_path(job, row["id"]))
                reservation = _reservation(row, prev)
                _new(folder / "started.json", reservation)
                try:
                    episode(row, folder / "evidence", seeds)
                    result = _result(row, reservation, folder, b, seeds, "reported")
                except Exception as exc:
                    # Do not retry, stringify vendor errors or promote a partially
                    # verified response. Preserve the entire private directory.
                    phase = exc.phase if isinstance(exc, study_native.WorkerError) else "attempt"
                    _new(folder / "failure.json", dict(stage=phase))
                    result = _result(row, reservation, folder, b, seeds, "exception")
                _new(folder / "result.json", result)
                records.append(result)
                prev = fingerprint(result)
                if result["outcome"]["status"] in HALT:
                    break
        return _progress(study, records)


def _totals(records):
    present = [r["usage"] for r in records if r["usage"] is not None]
    totals = dict(attempts_with_usage=len(present), attempts_without_usage=len(records) - len(present))
    for k in ("calls", "retries", "model_seconds", "input_tokens", "generated_tokens", "estimated_usd"):
        values = [u[k] for u in present]
        totals[k] = sum(values) if len(values) == len(records) and values and None not in values else None
    times = sorted(u["first_frame_ms"] for u in present if u["first_frame_ms"] is not None)
    totals["first_frame_ms"] = dict(
        observed=len(times),
        absent=len(records) - len(times),
        median=(times[(len(times) - 1) // 2] + times[len(times) // 2]) / 2 if times else None,
        p95=times[(95 * len(times) - 1) // 100] if times else None,
        maximum=times[-1] if times else None,
    )
    return totals


def _manifest(study, job, ticket, kit, *, close=False, sealing=False, support=None):
    records, prev, unfinished = _read_prefix(study, job, ticket, kit=kit, deep=True, support=support)
    if unfinished:
        require(close and sealing, "Interrupted attempt requires explicit closure")
        row = study["schedule"][len(records)]
        current = _result(
            row, _reservation(row, prev), unfinished, read(job / "binding.json"), {}, "interrupted"
        )
        _new(unfinished / "result.json", current)
        records.append(current)
        prev = fingerprint(current)
    blocked = study["schedule"][len(records) :]
    require(not blocked or close, "Incomplete run. Explicitly close to retain all blocked attempts")
    cause = (
        "blocked_after_environment_error"
        if records and records[-1]["outcome"]["status"] == "environment_error"
        else "blocked"
    )
    outcomes = [r["outcome"] for r in records] + [_missing(row, cause) for row in blocked]
    # Validate the entire denominator before accepting any analysis.
    comparisons._replay(study["schedule"], outcomes)
    return dict(
        schema=SCHEMA,
        plan=fingerprint(study),
        ticket=ticket,
        chain=prev,
        recorded=len(records),
        blocked=len(blocked),
        usage=_totals(records),
        outcomes=outcomes,
    )


def seal(study, job, ticket, *, kit=None, close=False):
    with _exclusive(job):
        require(not (job / SEAL).exists(), "Job already sealed")
        data = _manifest(study, job, ticket, kit, close=close, sealing=True)
        _new(job / SEAL, data)
        return dict(
            receipt=fingerprint(data),
            recorded=data["recorded"],
            blocked=data["blocked"],
            planned=len(data["outcomes"]),
        )


def verify(study, job, receipt, *, kit=None, _support=None, _writes=None):
    """Only expose diagnostics once the entire original seal has matched."""
    targets = (_support, _writes)
    for collector in targets:
        if collector is not None:
            require(type(collector) is dict and not collector, "Expected an empty evidence collector")
    require(_support is None or _support is not _writes, "Expected distinct evidence collectors")
    support = None
    if any(t is not None for t in targets):
        support = tuple({} if t is not None else None for t in targets)
    saved = read(job / SEAL)
    require(fingerprint(saved) == receipt, "Wrong receipt commitment")
    data = _manifest(study, job, saved["ticket"], kit, close=bool(saved["blocked"]), support=support)
    require(_same(data, saved), "Evidence changed since sealing")
    if support is not None:
        for target, confirmed in zip(targets, support, strict=True):
            if target is not None:
                target.update(confirmed)
    return data


def analyse(study, job, receipt, *, kit=None, draws=10_000):
    support, writes = {}, {}
    data = verify(study, job, receipt, kit=kit, _support=support, _writes=writes)
    analysis = comparisons.summarise(study["schedule"], data["outcomes"], draws=draws)
    return dict(
        receipt=receipt,
        plan=data["plan"],
        deployment=read(job / "binding.json")["deployment"],
        usage=data["usage"],
        analysis=analysis,
        event_sensitivity=event_groups.review(analysis, draws=draws)
        if study["cohort"] in plan.NATIVE
        else None,
        practice_sensitivity=sensitivity.replay(study, data["outcomes"], draws=draws),
        joint=joint_success.summarise(study["schedule"], data["outcomes"]),
        identity=identity_sets.summarise(study, data["outcomes"]),
        writes=write_evidence.replay(study, (data["outcomes"], writes)),
        read_sensitivity=read_evidence.replay(study, (data["outcomes"], support), draws=draws),
    )


def compare(study, left, right, *, kit=None, draws=10_000):
    support, writes = [{}, {}], [{}, {}]
    data = [
        verify(study, p, r, kit=kit, _support=support[i], _writes=writes[i])
        for i, (p, r) in enumerate((left, right))
    ]
    a, b = [read(p / "binding.json") for p, r in (left, right)]
    require(
        a["deployment"] != b["deployment"]
        and _same(a["provider_budget"], b["provider_budget"])
        and a["prompt_sha256"] == b["prompt_sha256"],
        "Compare distinct deployments under the same protocol",
    )
    analysis = comparisons.compare_models(study["schedule"], *(d["outcomes"] for d in data), draws=draws)
    return dict(
        plan=fingerprint(study),
        left=dict(receipt=left[1], deployment=a["deployment"]),
        right=dict(receipt=right[1], deployment=b["deployment"]),
        analysis=analysis,
        event_sensitivity=event_groups.review(analysis, draws=draws)
        if study["cohort"] in plan.NATIVE
        else None,
        practice_sensitivity=sensitivity.replay(study, *(d["outcomes"] for d in data), draws=draws),
        joint=joint_success.summarise(study["schedule"], *(d["outcomes"] for d in data)),
        identity=identity_sets.summarise(study, *(d["outcomes"] for d in data)),
        writes=write_evidence.replay(study, *((d["outcomes"], writes[i]) for i, d in enumerate(data))),
        read_sensitivity=read_evidence.replay(
            study, *((d["outcomes"], support[i]) for i, d in enumerate(data)), draws=draws
        ),
    )


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "Invalid study arguments. Do not pass credentials on the command line.\n")


def _arguments(argv):
    p = _Parser(prog="python -m hisgym.study", description=__doc__, allow_abbrev=False)
    sub = p.add_subparsers(dest="action", required=True)
    for cmd, help_text in (
        ("freeze", "Generate a new private schedule and public commitment"),
        ("inspect", "Load native factories from sealed source trees, with no site or provider"),
        ("check", "Verify the frozen schedule against the installed release"),
        ("bind", "Register one provider revision without calling it"),
        ("run", "Execute or resume reserved attempts. Contacts the configured provider"),
        ("status", "Read a private job prefix without displaying raw responses"),
        ("seal", "Recheck evidence and permanently close attempts"),
        ("verify", "Verify a sealed receipt against private evidence"),
        ("analyse", "Recheck sealed attempts and write the five research contrasts"),
        ("compare", "Recheck two deployments and compare matched attempts"),
    ):
        q = sub.add_parser(cmd, help=help_text, allow_abbrev=False)
        if cmd == "inspect":
            q.add_argument("--kit", type=Path, required=True)
            continue
        if cmd == "freeze":
            q.add_argument("--cohort", choices=plan.COHORTS, required=True)
            q.add_argument("--mode", choices=("plain", "paired"), default="paired")
            q.add_argument("--repeats", type=int, default=1, choices=range(1, 4))
            q.add_argument("--out", type=Path, required=True)
            continue
        q.add_argument("--study", type=Path, required=True)
        if cmd in ("check", "bind"):
            q.add_argument("--commitment", required=True)
        if cmd not in ("check", "compare"):
            q.add_argument("--job", type=Path, required=True)
        if cmd in ("status", "run", "seal"):
            q.add_argument("--ticket", required=True)
        if cmd in ("run", "seal", "verify", "analyse", "compare"):
            q.add_argument("--kit", type=Path)
        if cmd in ("bind", "run"):
            q.add_argument("--api-config", type=Path, required=True)
            q.add_argument(
                "--allow-remote", action="store_true", help="Opt in to HTTPS for synthetic tasks only"
            )
        if cmd == "run":
            q.add_argument("--project", type=Path)
            q.add_argument("--limit", type=int)
            q.add_argument(
                "--job-request-cap",
                type=int,
                help="Reserve a full episode before starting. Counts previous attempts and retries",
            )
            q.add_argument(
                "--pause-at-usd",
                type=float,
                help="Pause before the next case at or above this job cost estimate, or on missing usage",
            )
            q.add_argument(
                "--continue-after-error",
                action="store_true",
                help="Confirm review of the prior interruption and cleanup. Consumes that attempt",
            )
        if cmd == "seal":
            q.add_argument(
                "--close-incomplete", action="store_true", help="Mark unstarted attempts as blocked"
            )
        if cmd in ("verify", "analyse"):
            q.add_argument("--receipt", required=True)
        if cmd == "compare":
            for arm in ("left", "right"):
                q.add_argument("--" + arm, type=Path, required=True)
                q.add_argument("--" + arm + "-receipt", required=True)
        if cmd in ("compare", "analyse"):
            q.add_argument("--out", type=Path, required=True)
            q.add_argument(
                "--tables", type=Path, help="Also export verified aggregate CSVs into a new directory"
            )
    return p.parse_args(argv)


def dispatch(a):
    cmd = a.action
    if cmd == "freeze":
        return plan.freeze(a.out, a.cohort, a.repeats, a.mode)
    if cmd == "inspect":
        return study_native.inspect(a.kit)
    study = plan.load(a.study, expected=getattr(a, "commitment", None))
    if cmd == "check":
        return plan.public(study)
    if cmd in ("bind", "run"):
        cfg = vision.read_config(
            a.api_config, native=study["cohort"] in plan.NATIVE, allow_remote=a.allow_remote
        )
        if cmd == "bind":
            return bind(study, a.job, cfg, allow_remote=a.allow_remote)
        require(_binding(study, a.job, a.ticket)["allow_remote"] is a.allow_remote, "Remote consent mismatch")
        return run(
            study,
            a.job,
            a.ticket,
            cfg,
            kit=a.kit,
            project=a.project,
            limit=a.limit,
            job_request_cap=a.job_request_cap,
            pause_at_usd=a.pause_at_usd,
            continue_after_error=a.continue_after_error,
        )
    if cmd == "status":
        records, _, pending = _read_prefix(study, a.job, a.ticket)
        return dict(_progress(study, records, pending=pending is not None), sealed=(a.job / SEAL).exists())
    if cmd == "seal":
        return seal(study, a.job, a.ticket, kit=a.kit, close=a.close_incomplete)
    if cmd == "verify":
        data = verify(study, a.job, a.receipt, kit=a.kit)
        return dict(receipt=a.receipt, verified=True, recorded=data["recorded"], blocked=data["blocked"])
    if cmd == "analyse":
        data = analyse(study, a.job, a.receipt, kit=a.kit)
    else:
        data = compare(study, (a.left, a.left_receipt), (a.right, a.right_receipt), kit=a.kit)
    tables = getattr(a, "tables", None)
    if tables is not None:
        require(
            tables.parent.is_dir()
            and not tables.exists()
            and not tables.is_symlink()
            and tables.resolve() != a.out.resolve(),
            "Use a new directory for the tables",
        )
    write(a.out, data)
    report = dict(
        status=data["analysis"]["status"], planned=data["analysis"]["planned"], sha256=digest(a.out)
    )
    if tables is not None:
        from . import result_tables

        report["tables_sha256"] = result_tables.save(tables, a.out, data)
    return report


def main(argv=None):
    args = _arguments(argv)
    try:
        print(json.dumps(dispatch(args), ensure_ascii=False, allow_nan=False, indent=2))
    except Exception as exc:
        # Never copy arbitrary paths, endpoint responses or argument values to public logs.
        print(
            f"Study {args.action} stopped ({type(exc).__name__}). Check the plan, access, evidence and job state.",
            file=sys.stderr,
        )
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
