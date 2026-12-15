"""Commit to withheld instances of public synthetic tasks.

Keep the entire result of make() private. Record public(plan) separately before
evaluation and compare it again when using the plan. Revalidation detects edits
and input drift, but a party with the key could generate a different valid plan.
The commitment covers generated instances, not unseen tasks or generalization.
"""

import hmac
from itertools import product
import re
import secrets

from . import __version__
from .portable import store
from .rubric import fingerprint, parse_answer

SCHEMA = "hisgym/portable-holdout/1"
# Reserve across all profiles, including the two public admission replays (31).
PUBLIC_SEEDS = (1, 11, 31, 34, 42, 999, 2147483647)
_MAX_TRIES = 128
_FIELDS = {"schema", "key", "tasks", "profiles", "repeats", "entries"}
_ROW = {"task", "profile", "repeat", "seed", "initial"}


def _check_selection(tasks, profiles, repeats):
    if not (
        type(tasks) is list and 0 < len(tasks) <= len(store.INDEX)
        and all(type(t) is str and t in store.INDEX for t in tasks)
        and len(set(tasks)) == len(tasks)
        and type(profiles) is list and 0 < len(profiles) <= len(store.SITES)
        and all(type(p) is int and 1 <= p <= len(store.SITES) for p in profiles)
        and len(set(profiles)) == len(profiles)
        and type(repeats) is int and 1 <= repeats <= 3
    ):
        raise ValueError("Expected distinct installed tasks, profiles and one to three repeats")


def _instance(task, profile, seed):
    case = store.scenario(task, seed, profile)
    initial = store.signature(case)
    # Reordering the same rows or changing the prompt alone does not make
    # fresh evidence. Keep identifiers. The initial signature also pins order.
    source = fingerprint({
        label: sorted(rows, key=lambda row: row["uid"]) for label, rows in case.tables.items()
    })
    solution = store.INDEX[task].solve(case)
    answer = parse_answer(solution.answer)
    if answer is None:
        raise ValueError("Invalid synthetic control")
    # Ignore JSON formatting, but keep list and write order and typed values.
    return initial, source, fingerprint([answer, solution.writes])


def _seed(key, profile, repeat, attempt):
    message = f"{profile}/{repeat}/{attempt}".encode("ascii")
    return int.from_bytes(hmac.digest(key, message, "sha256")[:8], "big")


def _build(tasks, profiles, repeats, key):
    # Bind every seed to the complete selection, including its order. Use the
    # installed in-memory contracts and public generator outputs, never paths.
    context = fingerprint([
        SCHEMA, __version__, PUBLIC_SEEDS, store.SITES, store.LAYOUTS, sorted(store.INDEX),
        tasks, profiles, repeats, [store.RULES[t] for t in tasks],
    ])
    entries = []
    used = set(PUBLIC_SEEDS)
    for task in tasks:
        # Even a one-profile study must exclude public examples at other sites.
        known = [_instance(task, p, s)
                 for p, s in product(range(1, len(store.SITES) + 1), PUBLIC_SEEDS)]
        sources = {source for _, source, _ in known}
        outputs = {output for _, _, output in known}
        domain = fingerprint([context, task, known]).encode("ascii")
        task_key = hmac.digest(bytes.fromhex(key), domain, "sha256")
        for profile, repeat in product(profiles, range(1, repeats + 1)):
            for attempt in range(_MAX_TRIES):
                seed = _seed(task_key, profile, repeat, attempt)
                if seed in used:
                    continue
                initial, source, output = _instance(task, profile, seed)
                if source in sources or output in outputs:
                    continue
                used.add(seed)
                sources.add(source)
                outputs.add(output)
                entries.append(dict(task=task, profile=profile, repeat=repeat, seed=seed, initial=initial))
                break
            else:
                raise ValueError("Insufficient distinct synthetic instances")
    return dict(schema=SCHEMA, key=key, tasks=tasks, profiles=profiles, repeats=repeats, entries=entries)


def make(tasks, profiles, repeats=1):
    """Build a private task-major, then profile-major schedule in argument order."""
    if isinstance(tasks, (str, bytes, set, frozenset)) or isinstance(profiles, (str, bytes, set, frozenset)):
        raise ValueError("Expected ordered collections")
    try:
        tasks, profiles = list(tasks), list(profiles)
        _check_selection(tasks, profiles, repeats)
        return _build(tasks, profiles, repeats, secrets.token_hex(32))
    except Exception:
        # A generator exception may contain a seed or other synthetic case data.
        raise ValueError("Cannot construct a complete private synthetic schedule") from None


def validate(plan):
    """Regenerate every candidate, including rejected draws. Raise on any drift."""
    try:
        if (type(plan) is not dict or plan.keys() != _FIELDS or plan["schema"] != SCHEMA
                or type(plan["key"]) is not str or not re.fullmatch("[a-f0-9]{64}", plan["key"])):
            raise ValueError
        tasks, profiles, repeats = plan["tasks"], plan["profiles"], plan["repeats"]
        _check_selection(tasks, profiles, repeats)
        rows = plan["entries"]
        if type(rows) is not list or len(rows) != len(tasks) * len(profiles) * repeats:
            raise ValueError
        for row in rows:
            if (type(row) is not dict or row.keys() != _ROW or type(row["task"]) is not str
                    or type(row["initial"]) is not str or not re.fullmatch("[a-f0-9]{64}", row["initial"])
                    or not all(type(row[field]) is int for field in ("profile", "repeat", "seed"))):
                raise ValueError
        if plan != _build(tasks, profiles, repeats, plan["key"]):
            raise ValueError
    except Exception:
        raise ValueError("Invalid or stale private synthetic schedule") from None
    return True


def public(plan):
    """Return only the schema, cell count and canonical full-plan SHA-256."""
    validate(plan)
    return dict(schema=SCHEMA, count=len(plan["entries"]), commitment=fingerprint(plan))
