"""Supplementary replay on a subset defined exclusively by solved public controls."""

from __future__ import annotations

from . import comparisons
from .bundle import require
from .portable import store

ROWS_SHA256 = "8eda70a24086f4371d521357e99434b1072a53463541895b9fe170bae65bc38e"
# At least one strict pass under literal or key-only transfer from seed 1.
# Do not use any future provider outcomes or hidden instance data to select tasks.
FLAGGED = frozenset(
    {
        "UT-1FE15FC9FFBE",
        "UT-45E57D3C225F",
        "UT-4FB7D7614CA0",
        "UT-593A49862951",
        "UT-5E87757DC5AF",
        "UT-794CE746A34A",
        "UT-7BF73C0AB9DC",
        "UT-D7D914C8484E",
    }
)


def design():
    require(
        len(store.INDEX) == 101 and len(FLAGGED) == 8 and FLAGGED < store.INDEX.keys(),
        "Practice control set drift",
    )
    return dict(
        rule="exclude_any_public_key_replay_pass",
        rows_sha256=ROWS_SHA256,
        excluded_tasks=sorted(FLAGGED),
        kept_tasks=len(store.INDEX) - len(FLAGGED),
    )


def replay(study, *outcomes, draws):
    """Use after authenticating the complete schedule and all outcome lists."""
    if study["cohort"] != "portable-101":
        return None
    schedule = study["schedule"]
    subset = design()
    require(
        len(outcomes) in (1, 2)
        and {s["task"] for s in schedule} == set(store.INDEX)
        and all(s["track"] == "portable" for s in schedule),
        "Expected full workstation cohort",
    )
    complete = {s["id"] for s in schedule}
    require(
        len(complete) == len(schedule)
        and all(len(rows) == len(schedule) and {r["id"] for r in rows} == complete for rows in outcomes),
        "Incomplete original schedule",
    )
    retained = [s for s in schedule if s["task"] not in FLAGGED]
    ids = {s["id"] for s in retained}
    results = [[r for r in rows if r["id"] in ids] for rows in outcomes]
    evaluate = comparisons.summarise if len(results) == 1 else comparisons.compare_models
    return dict(
        **subset,
        original_planned=len(schedule),
        excluded_attempts=len(schedule) - len(retained),
        analysis=evaluate(retained, *results, draws=draws),
    )
