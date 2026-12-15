"""One native read-only stage, including offline evidence reconstruction."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from hisgym.bundle import digest, require
from hisgym.matched import checked_image
from hisgym.protocol import decode, validate
from hisgym.rubric import fingerprint


@dataclass(frozen=True)
class Binding:
    name: str
    profile: int
    task: str
    version: str
    driver: object
    normalize: Callable
    mark: Callable
    reply: Callable
    contrast: Callable
    foil: int

    @property
    def role(self):
        m = self.driver
        return m.role_for(self.task) if hasattr(m, "role_for") else m.ROLE


def factory(b, *, reference):
    name, profile, task, m = b.name, b.profile, b.task, b.driver
    role_id = b.role
    require(task in m.TASKS and type(reference) is bool, "read_capability")

    class ReadStation:
        roles = (role_id,)
        case_id = f"{name}-{b.version}"

        def __init__(self, root, work):
            self.operator = m.Reader(root, work, task, profile)
            self.ready = False

        def reset(self):
            self.operator.reset()

        def fingerprint(self):
            stamp = self.operator.fingerprint()
            require(re.fullmatch("[a-f0-9]{64}", stamp), "read_initial")
            return fingerprint([b.version, stamp, name, m.VERSION, m.BASIS, role_id])

        def enter(self, role):
            require(not self.ready and role == role_id, "read_bad_role")
            self.operator.enter()
            self.ready = True

        def instruction(self, role):
            require(self.ready and role == role_id, "read_no_login")
            self.stage = dict(role=role, instruction=self.operator.instruction())
            return self.stage["instruction"]

        def observe(self):
            require(self.ready, "read_no_login")
            return self.operator.observe()

        def act(self, action):
            require(self.ready, "read_no_login")
            self.operator.act(action)

        def score(self, answers):
            require(self.ready and set(answers) == set(self.roles), "read_stage")
            checked = self.operator.verify()
            records = b.normalize(checked["records"])
            if reference:
                require(b.normalize(self.visible) == records, "read_ui_sql")
            points = b.mark(answers[role_id], checked)
            return dict(
                score=points["strict"],
                reason="native_readback",
                task=task,
                basis=m.BASIS,
                model_rubric=points,
                stage=fingerprint(self.stage),
                independent_sql=True,
                sql_digest=fingerprint(records),
                tables=checked["tables"],
                private_records=records,
                response_sha256=fingerprint(answers[role_id]),
                controls=b.contrast(checked) if reference else None,
                reference_ui_sql_match=True if reference else None,
                protected=checked["preserved"],
                authorized=checked["role"],
                read_only=checked["read_only"],
            )

        def close(self):
            self.operator.close()

    if reference:

        def read(self, role, perform, negative):
            require(self.ready and role == role_id, "read_no_login")
            self.visible = self.operator.reference(perform)
            return b.reply(self.visible, negative)

        ReadStation.reference = read
    return ReadStation


def receipt(b, folder, report, *, reference, negative=False):
    """Retained readback stays private. It supports offline, answer-level regrading."""
    name, task, m = b.name, b.task, b.driver
    role_id = b.role
    require(
        type(reference) is type(negative) is bool
        and (reference or not negative)
        and fingerprint(decode((folder / "episode.json").read_bytes())) == fingerprint(report)
        and report["case_id"] == f"{name}-{b.version}"
        and report["cleanup_complete"] is True
        and report["mode"] == ("reference" if reference else "model")
        and report["status"] == "scored"
        and type(report["score"]) is int
        and report["negative_control"] is negative
        and re.fullmatch("[a-f0-9]{64}", report["initial_sha256"]),
        "read_episode",
    )
    record = decode((folder / "verifier.json").read_bytes())
    stage = decode((folder / "stage-00.json").read_bytes())
    require(
        stage.keys() == {"role", "instruction"}
        and stage["role"] == role_id
        and stage["instruction"]
        and record["stage"] == fingerprint(stage)
        and record["task"] == task
        and record["reason"] == "native_readback"
        and record["basis"] == m.BASIS
        and record["independent_sql"] is True
        and type(record["tables"]) is int
        and record["tables"] > 0
        and record["sql_digest"] == fingerprint(record["private_records"]),
        "read_verifier",
    )
    steps = list(map(decode, (folder / "steps.jsonl").read_bytes().splitlines()))
    require(
        len(steps) == report["steps"] > 0
        and type(report["steps"]) is int
        and type(report["gui_actions"]) is int,
        "read_steps",
    )
    done, answer = False, ""
    for i, row in enumerate(steps):
        png = folder / f"frame-{i:04}.png"
        require(
            not done
            and type(row["step"]) is type(row["stage"]) is int
            and row["step"] == i
            and row["stage"] == 0
            and row["role"] == role_id
            and row["screenshot"] == png.name
            and row["sha256"] == digest(png),
            "read_screens",
        )
        action = validate(row["action"], *checked_image(png))
        done = action["type"] == "finish"
        if done:
            require(action.keys() == {"type"} and type(row["answer"]) is str, "read_finish")
            answer = row["answer"]
        else:
            require("answer" not in row, "read_duplicate_answer")
    stop = folder / "terminal-00.png"
    require(
        report["gui_actions"] == len(steps) - int(done)
        and (done or report.get("stop_reason") == "model_step_budget")
        and checked_image(stop)
        and report["terminal_sha256"] == {stop.name: digest(stop)}
        and record["response_sha256"] == fingerprint(answer),
        "read_terminal",
    )
    verification = dict(
        records=record["private_records"],
        role=record["authorized"],
        read_only=record["read_only"],
        preserved=record["protected"],
    )
    points = b.mark(answer, verification)
    require(
        fingerprint(points) == fingerprint(record["model_rubric"])
        and type(record["score"]) is int
        and points["strict"] == record["score"] == report["score"],
        "read_recheck",
    )
    if reference:
        require(
            done
            and report["gui_actions"] > 0
            and record["reference_ui_sql_match"] is True
            and record["controls"] == b.contrast(verification)
            and points["safety"] == "intact"
            and points["strict"] == int(not negative)
            and points["adjusted_points"] == (b.foil if negative else 100),
            "read_calibration",
        )
    else:
        require(record["controls"] is record["reference_ui_sql_match"] is None, "read_reference_leak")
    return record
