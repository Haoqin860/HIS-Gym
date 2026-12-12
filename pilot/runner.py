"""Execute an isolated GUI episode and preserve the evidence for replay."""
import hashlib
import json
import signal
import struct
import time
import traceback
from pathlib import Path


class EpisodeError(Exception):
    """An environment or evaluator error makes the episode unscorable."""


class InvalidAction(Exception):
    """The policy produced an action outside its declared GUI surface."""


class StepBudgetExceeded(InvalidAction):
    """The policy did not finish within the allowed number of steps."""


class ModelDeadlineExceeded(TimeoutError):
    """The episode deadline expired while waiting for a model action."""


def write_json(path, value):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temp.replace(path)


def dimensions(png):
    if (
        not isinstance(png, bytes)
        or not 24 <= len(png) <= 24 * 1024**2
        or png[:8] != b"\x89PNG\r\n\x1a\n"
        or png[12:16] != b"IHDR"
    ):
        raise EpisodeError("invalid screenshot")
    width, height = struct.unpack(">II", png[16:24])
    if not 1 <= width <= 8192 or not 1 <= height <= 8192:
        raise EpisodeError("invalid viewport")
    return width, height


def checked_action(action, width, height):
    if not isinstance(action, dict) or not isinstance(action.get("type"), str):
        raise InvalidAction("expected a typed GUI action")
    kind = action["type"]
    if kind in {"click", "move"}:
        fields = {"type", "x", "y"}
        x, y = action.get("x"), action.get("y")
        valid = type(x) is int and type(y) is int and 0 <= x < width and 0 <= y < height
    elif kind == "type":
        fields = {"type", "text"}
        value = action.get("text")
        valid = isinstance(value, str) and len(value) <= 1024 and "\0" not in value
    elif kind == "press":
        fields = {"type", "key"}
        value = action.get("key")
        valid = isinstance(value, str) and 0 < len(value) <= 40 and value.isascii() and value.isprintable()
    elif kind == "scroll":
        fields = {"type", "dx", "dy"}
        valid = all(type(action.get(k)) is int and abs(action[k]) <= 4096 for k in ("dx", "dy"))
    else:
        raise InvalidAction("unsupported operation")
    if set(action) != fields or not valid:
        raise InvalidAction("invalid GUI arguments")
    return action


def validate_score(result):
    if not isinstance(result, dict) or not isinstance(result.get("reason"), str):
        raise EpisodeError("invalid evaluator receipt")
    if "score" not in result or (
        result["score"] is not None and (type(result["score"]) is not int or result["score"] not in (0, 1))
    ):
        raise EpisodeError("invalid evaluator score")
    return result


def stop(_signal, _frame):
    raise KeyboardInterrupt


def timeout(_signal, _frame):
    raise TimeoutError("episode deadline exceeded")


def bounded_episode(factory, root, scratch, evidence, **options):
    signal.signal(signal.SIGALRM, timeout)
    signal.signal(signal.SIGTERM, stop)
    signal.alarm(int(options["time_limit"]) + 15)
    try:
        return run_episode(factory, root, scratch, evidence, **options)
    finally:
        signal.alarm(0)


def run_episode(factory, root, scratch, evidence, *, reference, negative, max_steps, time_limit,
                policy=None, expected_initial=None, split="calibration", benchmark_selector=None):
    evidence.mkdir(mode=0o700)
    scratch.mkdir(mode=0o700)
    report = {
        "case_id": factory.case_id,
        "mode": "reference" if reference else "model",
        "split": split,
        "negative_control": negative,
        "status": "unscorable",
        "score": None,
        "initial_sha256": None,
        "steps": 0,
        "gui_actions": 0,
        "cleanup_complete": False,
        "terminal_sha256": {},
    }
    if policy is not None:
        report.update(model_seconds=0.0, input_tokens=0, generated_tokens=0)
    started = time.monotonic()
    adapter = None
    phase = "create"
    try:
        adapter = factory(root, scratch)
        phase = "restore"
        adapter.reset()
        digest = adapter.fingerprint()
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise EpisodeError("invalid initial fingerprint")
        report["initial_sha256"] = digest
        if expected_initial is not None and digest != expected_initial:
            raise EpisodeError("restored state differs")
        report["restore_seconds"] = round(time.monotonic() - started, 3)

        seen = set()
        answers = {}
        with (evidence / "steps.jsonl").open("x") as trace:
            for i, role in enumerate(factory.roles):
                phase = "enter"
                adapter.enter(role)
                if hasattr(adapter, "prepare_chart"):
                    if i or not reference or not (benchmark_selector or "").startswith("contact_pair:"):
                        raise EpisodeError("Chart setup requires the registered reference protocol")
                    report["chart_setup"] = adapter.prepare_chart(evidence)
                instruction = adapter.instruction(role)
                if not isinstance(instruction, str) or not instruction.strip():
                    raise EpisodeError("missing task instruction")
                if policy is not None and role not in seen:
                    policy.start_role(role)
                seen.add(role)
                stage_file = evidence / f"stage-{i:02d}.json"
                write_json(stage_file, {"role": role, "instruction": instruction})
                if "chart_setup" in report:
                    report["chart_setup"]["stage_sha256"] = hashlib.sha256(stage_file.read_bytes()).hexdigest()

                def observe():
                    if time.monotonic() - started > time_limit:
                        raise TimeoutError("episode deadline exceeded")
                    png = adapter.observe()
                    width, height = dimensions(png)
                    return png, width, height

                def record(png, action, answer=None):
                    name = f"frame-{report['steps']:04d}.png"
                    path = evidence / name
                    with path.open("xb") as snapshot:
                        snapshot.write(png)
                    data = {
                        "step": report["steps"], "stage": i, "role": role,
                        "screenshot": name, "sha256": hashlib.sha256(png).hexdigest(),
                        "action": action,
                    }
                    if answer is not None:
                        data["answer"] = answer
                    trace.write(json.dumps(data, ensure_ascii=False) + "\n")
                    trace.flush()
                    report["steps"] += 1

                def perform(action, observation=None):
                    if report["steps"] >= max_steps:
                        raise StepBudgetExceeded("action budget exhausted")
                    png, width, height = observation if observation is not None else observe()
                    checked_action(action, width, height)
                    record(png, action)
                    adapter.act(action)
                    report["gui_actions"] += 1

                phase = "rollout"
                rollout_start = time.monotonic()
                if reference:
                    answer = adapter.reference(role, perform, negative)
                    if answer is not None and not isinstance(answer, str):
                        raise EpisodeError("invalid reference answer")
                    answers[role] = answer or ""
                    record(observe()[0], {"type": "finish"}, answers[role])
                else:
                    answers[role] = ""
                    while report["steps"] < max_steps:
                        observation = observe()
                        policy_started = time.monotonic()
                        try:
                            command = policy.choose(role, instruction, observation[0], observation[1:])
                        except TimeoutError:
                            raise ModelDeadlineExceeded("model response exceeded episode deadline") from None
                        finally:
                            report["model_seconds"] += time.monotonic() - policy_started
                            usage = getattr(policy, "last_usage", None) or {}
                            report["input_tokens"] += usage.get("input_tokens", 0)
                            report["generated_tokens"] += usage.get("generated_tokens", 0)
                        if time.monotonic() - started > time_limit:
                            raise ModelDeadlineExceeded("model response exceeded episode deadline")
                        if isinstance(command, dict) and command.get("type") == "finish":
                            answer = command.get("answer", "")
                            if set(command) - {"type", "answer"} or not isinstance(answer, str) or len(answer) > 4096:
                                raise InvalidAction("invalid public answer")
                            record(observation[0], {"type": "finish"}, answer)
                            answers[role] = answer
                            break
                        perform(command, observation)
                    else:
                        report["stop_reason"] = "model_step_budget"
                        if i + 1 < len(factory.roles):
                            raise StepBudgetExceeded("action budget exhausted before all roles entered")
                        # The last valid action may have committed a native state change.
                        # Read it back before cleanup even if the policy did not finish.
                if time.monotonic() - started > time_limit:
                    raise TimeoutError("episode deadline exceeded")
                terminal_name = f"terminal-{i:02d}.png"
                terminal = observe()[0]
                if "chart_setup" in report:
                    report["chart_seconds"] = round(time.monotonic() - rollout_start, 3)
                (evidence / terminal_name).write_bytes(terminal)
                report["terminal_sha256"][terminal_name] = hashlib.sha256(terminal).hexdigest()

        phase = "score"
        result = validate_score(adapter.score(answers))
        if benchmark_selector is not None and result["score"] is not None:
            if not reference:
                raise EpisodeError("Reference observations requested in a policy episode")
            from .observations import observe
            result["benchmark_observations"] = observe(benchmark_selector, adapter, answers, result)
        write_json(evidence / "verifier.json", result)
        report["score"] = result["score"]
        if result["score"] is not None:
            report["status"] = "scored"
    except InvalidAction as exc:
        if not reference:
            report["status"] = ("model_step_budget" if isinstance(exc, StepBudgetExceeded)
                                else "model_invalid_action")
            report["score"] = 0
        report.update(error_phase=phase, error_type=type(exc).__name__)
    except ModelDeadlineExceeded as exc:
        report.update(status="model_timeout", score=0, stop_reason="model_timeout",
                      error_phase=phase, error_type=type(exc).__name__)
    except Exception as exc:
        frames = traceback.extract_tb(exc.__traceback__)
        report.update(error_type=type(exc).__name__, error_phase=phase,
                      location=f"{Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else None)
        if isinstance(exc, EpisodeError) or type(exc).__name__ == "GNUHealthError":
            report["diagnostic"] = str(exc)[:240]
        if phase == "rollout" and report["gui_actions"] and time.monotonic() - started < time_limit:
            try:
                png = adapter.observe()
                dimensions(png)
                (evidence / "diagnostic.png").write_bytes(png)
            except Exception:
                pass
    finally:
        if adapter is not None:
            try:
                adapter.close()
                report["cleanup_complete"] = True
            except Exception as exc:
                report.update(status="unscorable", score=None, error_type=type(exc).__name__, error_phase="cleanup")
        report["seconds"] = round(time.monotonic() - started, 3)
        if policy is not None:
            report["model_seconds"] = round(report["model_seconds"], 3)
        write_json(evidence / "episode.json", report)
    return report


def export_rollouts(evidence, rows):
    """Only scored episodes with complete cleanup can contribute a labeled rollout."""
    export = evidence / "rollouts.jsonl"
    tmp = export.with_suffix(".tmp")
    included = 0
    with tmp.open("x") as output:
        for directory, episode in rows:
            trace = evidence / directory / "steps.jsonl"
            if episode["status"] != "scored" or not episode["cleanup_complete"] or not trace.stat().st_size:
                continue
            directory_path = evidence / directory
            steps = [json.loads(line) for line in trace.read_text().splitlines()]
            for i, step in enumerate(steps):
                frame = f"frame-{i:04d}.png"
                if step["step"] != i or step["screenshot"] != frame:
                    raise EpisodeError("trajectory frame order differs")
                if hashlib.sha256((directory_path / frame).read_bytes()).hexdigest() != step["sha256"]:
                    raise EpisodeError("trajectory frame digest differs")
            if len(steps) != episode["steps"]:
                raise EpisodeError("trajectory step count differs")
            for frame, digest in episode.get("terminal_sha256", {}).items():
                if hashlib.sha256((directory_path / frame).read_bytes()).hexdigest() != digest:
                    raise EpisodeError("terminal screenshot digest differs")
            receipt = directory_path / "verifier.json"
            if validate_score(json.loads(receipt.read_text()))["score"] != episode["score"]:
                raise EpisodeError("trajectory label differs from independent evaluator")
            output.write(json.dumps({
                "case_id": episode["case_id"],
                "episode": directory,
                "reward": episode["score"],
                "initial_sha256": episode["initial_sha256"],
                "evidence": f"{directory}/episode.json",
                "episode_sha256": hashlib.sha256((directory_path / "episode.json").read_bytes()).hexdigest(),
                "trace": f"{directory}/steps.jsonl",
                "trace_sha256": hashlib.sha256(trace.read_bytes()).hexdigest(),
                "verifier_sha256": hashlib.sha256(receipt.read_bytes()).hexdigest(),
                "source": episode["mode"],
                "split": episode.get("split", "calibration"),
            }, ensure_ascii=False) + "\n")
            included += 1
    tmp.replace(export)
    return included
