"""Freeze one complete GUI cohort before accepting a deployment."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from collections import Counter
from pathlib import Path

from . import __version__, holdout, qualification, vision
from .bundle import digest, require
from .catalog import check
from .manual import manual
from .portable import store, ui, validation
from .protocol import decode, private_dir
from .rubric import fingerprint

SCHEMA = "his/study-plan/1"
KIT = Path(__file__).resolve().parent
CORE = (
    "UT-3972D48426CE",
    "UT-3E7D1B7FE5A3",
    "UT-E306548A4C97",
    "S017",
    "UT-388BA2202412",
    "UT-FE43FF30FF65",
    "UT-31F69C622377",
    "UT-3D2646F1D192",
    "UT-59EC10D261DC",
    "UT-DF2CC9475BE3",
)
PUBLIC = {
    "portable-10": sorted(CORE),
    "portable-35": sorted(k for m in store.PRIMARY for k in m.TASKS),
    "portable-101": sorted(store.INDEX),
}
NATIVE = ("native-all", "native-matched", "native-core", "native-original")
COHORTS = (*PUBLIC, *NATIVE)
BUDGET = dict(steps=100, seconds=420)
PROFILES = list(range(1, 7))


def write(path, value):
    """Create one immutable input or receipt without replacing an earlier one."""
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2).encode() + b"\n"
    path = Path(path)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def read(path):
    require(path.is_file() and not path.is_symlink(), "Missing or linked input")
    return decode(path.read_bytes())


def stamp(text):
    return hashlib.sha256(text.encode()).hexdigest() if text else None


def guide(r):
    if not r["manual"]:
        return ""
    if r["track"] == "portable":
        return ui.GUIDES[r["product"]]
    if r["family"] == "contact_v4":
        return manual("native", "contact_pair:" + r["product"] + "-")
    return manual("native", r["product"])


def _inputs(cohort):
    check()
    parts = {p.relative_to(KIT).as_posix(): digest(p) for p in sorted(KIT.glob("*.py"))}
    if cohort in PUBLIC:
        parts.update(validation.inputs())
    else:
        parts["qualified.json"] = qualification.PIN
    return fingerprint([__version__, parts, digest(KIT / "data" / "checksums.json")])


def _schedule(cohort, repeats, mode, hidden, nonce):
    require(
        cohort in COHORTS and mode in ("plain", "paired") and type(repeats) is int and 1 <= repeats <= 3,
        "Invalid study settings",
    )
    require(type(nonce) is str and re.fullmatch(r"[0-9a-f]{64}", nonce), "Invalid order seed")
    pending = []
    if cohort in PUBLIC:
        require(
            hidden["tasks"] == PUBLIC[cohort]
            and hidden["profiles"] == PROFILES
            and hidden["repeats"] == repeats,
            "Partial synthetic grid",
        )
        for entry in hidden["entries"]:
            t, p, n = entry["task"], entry["profile"], entry["repeat"]
            for layout in store.LAYOUTS:
                pending.append(
                    dict(
                        track="portable",
                        task=t,
                        profile=p,
                        product=layout,
                        site=f"synthetic/p{p:02}",
                        selector=t,
                        family="portable",
                        variant="synthetic",
                        repeat=n,
                        pair=["layout", t, p, n],
                        series=["profile", layout, t, n],
                        initial=entry["initial"],
                    )
                )
    else:
        require(hidden is None, "Native schedules use only registered fixtures")
        cases = qualification.inventory()
        matches = {
            name: group
            for group, products in qualification.matches(cases).items()
            for name in products.values()
        }
        groups = {name: qualification.series_key(x) for name, x in cases.items()}
        sizes = Counter(groups.values())
        for name, r in sorted(cases.items()):
            if (
                (cohort == "native-matched" and name not in matches)
                or (cohort == "native-core" and r["task"] not in CORE)
                or (cohort == "native-original" and r["family"] != "legacy")
            ):
                continue
            for n in range(1, repeats + 1):
                series = groups[name]
                pending.append(
                    dict(
                        track="native",
                        **{
                            k: r[k]
                            for k in (
                                "task",
                                "product",
                                "profile",
                                "site",
                                "selector",
                                "family",
                                "variant",
                                "initial",
                            )
                        },
                        repeat=n,
                        pair=[matches[name], n] if name in matches else None,
                        series=[series, n] if series and sizes[series] >= 2 else None,
                    )
                )
    rows = []
    for condition in pending:
        for use in (False, True) if mode == "paired" else (False,):
            record = dict(condition, manual=use)
            for k in ("pair", "series"):
                if record[k]:
                    record[k] = fingerprint([k, record[k], use])
            record["guide_sha256"] = stamp(guide(record))
            record["id"] = fingerprint([SCHEMA, nonce, record])
            rows.append(record)
    require(rows and len(rows) == len({r["id"] for r in rows}), "Empty or ambiguous study schedule")
    # Each deployment inherits exactly the same permuted order. No state or policy
    # histories cross an attempt boundary, including between the two guide arms.
    return sorted(rows, key=lambda x: x["id"])


def _build(cohort, repeats, mode, nonce, hidden):
    return dict(
        schema=SCHEMA,
        version=__version__,
        inputs=_inputs(cohort),
        cohort=cohort,
        repeats=repeats,
        mode=mode,
        nonce=nonce,
        budget=dict(BUDGET),
        holdout=hidden,
        schedule=_schedule(cohort, repeats, mode, hidden, nonce),
    )


def prepare(cohort, repeats=1, mode="paired"):
    require(cohort in COHORTS, "Unknown cohort")
    hidden = holdout.make(PUBLIC[cohort], PROFILES, repeats) if cohort in PUBLIC else None
    return _build(cohort, repeats, mode, secrets.token_hex(32), hidden)


def public(plan):
    """Summary of allocation and evidence. Never return keys, selection seeds or raw case data."""
    rows = plan["schedule"]
    return dict(
        schema=SCHEMA,
        version=plan["version"],
        cohort=plan["cohort"],
        mode=plan["mode"],
        repeats=plan["repeats"],
        budget=plan["budget"],
        inputs=plan["inputs"],
        planned=len(rows),
        tasks=len({x["task"] for x in rows}),
        profiles=len({x["profile"] for x in rows}),
        per_product=dict(sorted(Counter(r["product"] for r in rows).items())),
        per_family=dict(sorted(Counter(r["family"] for r in rows).items())),
        per_guide=dict(sorted(Counter("manual" if r["manual"] else "plain" for r in rows).items())),
        paired_groups=len({r["pair"] for r in rows if r["pair"]}),
        paired_profiles=len({r["series"] for r in rows if r["series"]}),
        holdout=holdout.public(plan["holdout"]) if plan["holdout"] else None,
        commitment=fingerprint(plan),
    )


def freeze(path, cohort, repeats=1, mode="paired"):
    plan = prepare(cohort, repeats, mode)
    evidence = public(plan)
    path = private_dir(path)
    write(path / "private-study.json", plan)
    write(path / "commitment.json", evidence)
    return evidence


def load(folder, *, expected=None):
    folder = Path(folder)
    plan = read(folder / "private-study.json")
    try:
        require(
            not folder.is_symlink() and not (folder.stat().st_mode & 0o077), "Private study folder required"
        )
        rebuilt = _build(plan["cohort"], plan["repeats"], plan["mode"], plan["nonce"], plan["holdout"])
        digest = fingerprint(plan)
        require(
            fingerprint(rebuilt) == digest and (expected is None or expected == digest),
            "Plan or inputs drifted",
        )
        require(
            fingerprint(public(plan)) == fingerprint(read(folder / "commitment.json")), "Commitment drift"
        )
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
        raise ValueError("Plan, input set or public commitment changed") from None
    return plan


def binding(plan, cfg, allow_remote=False):
    """A sealed provider identity, separate from the shared task allocation."""
    native = plan["cohort"] in NATIVE
    require(type(allow_remote) is bool and not (native and allow_remote), "Local native gateway required")
    config = vision.validate_config(cfg, native=native, allow_remote=allow_remote)
    require(config["revision"], "Declare the deployment revision before evaluation")
    return dict(
        schema="his/study-binding/1",
        plan=fingerprint(plan),
        model=config["model"],
        revision=config["revision"],
        deployment=vision.deployment(config),
        config_sha256=fingerprint(config),
        transport_sha256=fingerprint([vision.PROMPT, config]),
        prompt_sha256=stamp(vision.PROMPT),
        provider_budget=vision.api_budget(config),
        allow_remote=allow_remote,
        usd_per_million=config["usd_per_million"],
    )
