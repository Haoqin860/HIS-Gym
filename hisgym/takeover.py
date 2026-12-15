"""Measure the first screenshot offered to a study policy within its original deadline."""

from __future__ import annotations

import time

from .bundle import require
from .protocol import Policy
from .study_plan import BUDGET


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
