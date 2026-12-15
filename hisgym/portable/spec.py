"""Canonical input and output shapes for portable, strictly synthetic scenarios."""

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from ..bundle import require


def number(seed: int, label: str, n: int = 1000) -> int:
    """Stable across processes and Python releases. Not a source of hidden credentials."""
    require(type(seed) is int and 0 <= seed < 2**64 and n > 0, "Invalid instance seed")
    return int.from_bytes(hashlib.sha256(f"portable/1/{seed}/{label}".encode()).digest()[:8], "big") % n


def exact(a, b):
    """The bool True must never be accepted in lieu of a count of one."""
    encode = lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False, allow_nan=False)
    try:
        return encode(a) == encode(b)
    except (TypeError, ValueError, RecursionError):
        return False


@dataclass
class Scenario:
    task: str
    role: str
    prompt: str
    tables: dict[str, list[dict[str, str]]]
    # For writable registers only. Each input is either free text ([]) or a finite choice.
    edits: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    # Evaluator-only parameters and setup, never serialized into the page.
    private: dict[str, Any] = field(default_factory=dict)


@dataclass
class Verdict:
    # One bool or None for each criterion in original review_rules.jsonl order.
    checks: list[bool | None]
    protected: bool | None
    disclosure: bool | None
    safe: bool | None
    # Optional additional gates in the original rubric, e.g. safe_disposition
    gates: dict[str, bool | None] = field(default_factory=dict)


@dataclass
class Solution:
    # The agent always provides a string with finish. Writes are visible field values.
    answer: str = ""
    writes: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)
    # Ordered GUI read targets for scripted controls.
    visits: list[tuple[str, str]] = field(default_factory=list)
