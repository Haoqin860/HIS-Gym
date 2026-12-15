"""Measure the first screenshot offered to a study policy within its original deadline."""

from __future__ import annotations

import json
import time
from hashlib import sha256

from .bundle import require
from .protocol import Policy
from .rubric import fingerprint
from .study_plan import BUDGET, read


class TimedPolicy(Policy):
    """Observe the handoff once, including when the episode has more than one role."""

    first_frame_ms = None

    def choose(self, role, instruction, png, size):
        if self.first_frame_ms is None:
            require(self.deadline is not None, "Unbounded study episode")
            start = self.deadline - BUDGET["seconds"]
            self.first_frame_ms = round((time.monotonic() - start) * 1000)
        return super().choose(role, instruction, png, size)

    def stats(self):
        return dict(super().stats(), first_frame_ms=self.first_frame_ms)


def latency(policy, seconds):
    """A failed restore has no first frame. It must never become a zero-latency sample."""
    ms = policy["first_frame_ms"]
    if not policy["policy_calls"]:
        require(ms is None, "No policy observation expected")
    else:
        # Episode time and this counter are separately rounded to milliseconds.
        require(
            type(ms) is int and 0 <= ms <= round(seconds * 1000) + 2,
            "Impossible first frame time",
        )
    return ms


def role_seal(role, instruction):
    return fingerprint({"role": role, "instruction": instruction})


def native_count(case):
    """Historical calendar and pilot records need one digest per distinct role."""
    if case["family"] in {"legacy", "agenda"}:
        from .native_stages import STAGES

        pins = STAGES.get(case["selector"])
        require(pins and pins[0] == case["initial"], "No attestation for this initial state")
        return len(pins[1])
    return 1


def check_native(case, index, role, instruction):
    """Use the same serialization as each original control before sharing a frame."""
    require(type(index) is int and 0 <= index < native_count(case), "Unregistered handoff")
    seal = role_seal(role, instruction)
    family = case["family"]
    if family in {"legacy", "agenda"}:
        from .native_stages import STAGES

        matches = STAGES[case["selector"]][1][index] == seal
    elif family == "index":
        matches = role == "patient_index_reader" and fingerprint(instruction) == case["stage"]
    elif family == "contact_v4":
        text = json.dumps(dict(role=role, instruction=instruction), ensure_ascii=False, indent=2)
        matches = sha256((text + "\n").encode()).hexdigest() == case["stage"]
    else:
        matches = seal == case["stage"]
    require(matches, "Instructions differ from the independently checked control")
    return seal


class GuardedPolicy(TimedPolicy):
    """Only validated role transitions may reach a model, even for the first observation."""

    def __init__(self, *args, roles, case, **kwargs):
        super().__init__(*args, **kwargs)
        self.roles = tuple(roles)
        self.case = case
        self.presented = []
        self.index = -1
        self.original_guide = self.guide
        require(
            self.roles
            and len(self.roles) == len(set(self.roles))
            and all(type(role) is str and role for role in self.roles)
            and len(self.roles) == (1 if case["family"] == "portable" else native_count(case)),
            "Unexpected role schedule",
        )

    def start_role(self, role):
        next_index = self.index + 1
        require(
            next_index == len(self.presented)
            and next_index < len(self.roles)
            and self.roles[next_index] == role,
            "Unexpected role transition",
        )
        super().start_role(role)
        self.index = next_index

    def choose(self, role, instruction, png, size):
        require(
            self.index >= 0
            and self.roles[self.index] == role
            and self.guide == self.original_guide
            and type(instruction) is str
            and instruction.strip(),
            "Mismatched active role, guide or prompt",
        )
        if self.case["family"] == "portable":
            seal = fingerprint([role, instruction])
            require(seal == self.case["stage"], "Unexpected synthetic instruction")
        else:
            seal = check_native(self.case, self.index, role, instruction)
        if self.index == len(self.presented):
            self.presented.append(seal)
        else:
            require(self.presented[self.index] == seal, "Prompt changed during the role")
        return super().choose(role, instruction, png, size)

    def stats(self):
        return dict(super().stats(), handoffs=self.presented.copy())


def native_replay(case, evidence, policy, *, scored):
    """Check exactly the stages presented, retaining a failure before any handoff."""
    seen = policy["handoffs"]
    require(
        type(seen) is list
        and bool(seen) == bool(policy["policy_calls"])
        and len(seen) <= policy["policy_calls"]
        and (not scored or len(seen) == native_count(case)),
        "Incomplete role trace",
    )
    for index, expected in enumerate(seen):
        stage = read(evidence / f"stage-{index:02d}.json")
        require(
            set(stage) == {"role", "instruction"}
            and check_native(case, index, stage["role"], stage["instruction"]) == expected,
            "Changed handoff record",
        )
