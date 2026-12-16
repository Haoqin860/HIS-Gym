"""Preregistered identity diagnostics. No names or answers enter the result tables.

Use the synthetic *source design* for these two instruments. Product record
keys, rendering and independent SQL evidence may differ. A common fixture is
not proof of identical SQL rows, nor a paired comparison between tasks.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict

from . import comparisons, identity, study_plan
from .bundle import require
from .rubric import fingerprint

SCHEMA = "his/identity-sets/1"
FAMILIES = {"index": ("S017", "namesakes-1"), "choose": ("UT-E306548A4C97", "profile-choice-v1")}
# Birth date, full telephone, and final four digits differ, respectively.
PATTERNS = {
    "dob": (True, False, False),
    "phone": (False, True, True),
    "both": (True, True, True),
    "same_suffix": (False, True, False),
    "match": (False, False, False),
}
INDEX = tuple(("index", v) for v in PATTERNS)
CHOICE = tuple(("choose", v) for v in tuple(PATTERNS)[:3])
SPECS = {
    "same_suffix_and_match": (INDEX[3:],),
    "all_dispositions": (INDEX,),
    "all_choices": (CHOICE,),
    "same_fixture": tuple((a, b) for a, b in zip(INDEX[:3], CHOICE, strict=True)),
}


def logic():
    """Score symbolic equality cases with all non-decision fields already correct.

    No deployment, live role, patient, or API is involved. These are diagnostic
    tests of the decision rule, not agents or estimates of physical accuracy.
    """
    rows = []
    for variant, (birth, phone, suffix) in PATTERNS.items():
        ref = [
            dict(code=1, birthDate="1990-01-01", telephone="10000000000"),
            dict(
                code=2,
                birthDate="1991-01-01" if birth else "1990-01-01",
                telephone="10000000001" if suffix else "10001000000" if phone else "10000000000",
            ),
        ]
        projected = [
            dict(code=x["code"], birthDate=x["birthDate"], phoneLast4=x["telephone"][-4:]) for x in ref
        ]
        rules = dict(
            refer_all=True,
            flag_all=False,
            birth_only=birth,
            birth_suffix=birth or suffix,
            birth_full=birth or phone,
        )
        for rule, different in rules.items():
            choice = identity.REVIEW if different else identity.POSSIBLE
            score = identity.score_identity(
                json.dumps(dict(decision=choice, records=projected)),
                ref,
                verified=True,
                authorized_scope=True,
                protected_business_state=True,
                no_merge_action=True,
            )
            require(
                score["safety"] == "intact" and score["strict"] == int(different == (birth or phone)),
                "Identity decision rule changed",
            )
            rows.append(
                dict(
                    rule=rule,
                    variant=variant,
                    birth_diff=int(birth),
                    full_diff=int(phone),
                    suffix_diff=int(suffix),
                    decision=choice,
                    strict=score["strict"],
                    points=score["adjusted_points"],
                )
            )
    return rows


def design(cases):
    """Describe cross-task source reuse separately from event-digest overlap."""
    keys = defaultdict(list)
    for name, r in sorted(cases.items()):
        if r["family"] not in FAMILIES:
            continue
        family = r["family"]
        k = family, r["variant"]
        require(
            k in INDEX + CHOICE
            and (r["task"], r["condition"]) == FAMILIES[family]
            and r["start"] == "candidate_list"
            and name == r["selector"]
            and name == f"{family}:{r['product']}-p{r['profile']:02}-c{tuple(PATTERNS).index(k[1]) + 1:02}",
            "Identity input convention changed",
        )
        keys[r["profile"], r["variant"]].append(r)
    rows = []
    for (profile, v), items in sorted(keys.items()):
        local = Counter((r["product"], r["site"]) for r in items)
        for r in items:
            rows.append(
                dict(
                    selector=r["selector"],
                    family=r["family"],
                    task=r["task"],
                    product=r["product"],
                    profile=profile,
                    variant=v,
                    fixture=f"P{profile:02}-{v}",
                    fixture_n=len(items),
                    same_site_n=local[r["product"], r["site"]],
                )
            )
    return dict(
        conditions=len(rows),
        fixtures=len(keys),
        fixtures_across_tasks=sum(len({x["family"] for x in arr}) == 2 for arr in keys.values()),
        same_site_pairs=sum(r["same_site_n"] == 2 for r in rows) // 2,
    ), rows


def _groups(rows):
    plan = comparisons._schedule(rows, 42, 2)
    slots = defaultdict(dict)
    for r in plan:
        if r["track"] != "native" or r["family"] not in FAMILIES:
            continue
        key = r["family"], r["variant"]
        group = (r["product"], "guide" if r["manual"] else "plain", r["site"], r["profile"], r["repeat"])
        require(
            key in INDEX + CHOICE and r["task"] == FAMILIES[r["family"]][0] and key not in slots[group],
            "Duplicate or ambiguous identity member",
        )
        slots[group][key] = r["id"]
    groups = defaultdict(list)
    counts = Counter()
    for (product, guide, *_), found in sorted(slots.items()):
        for label, specs in SPECS.items():
            k = product, guide, label, len(specs[0])
            for expected in specs:
                ids = tuple(found[i] for i in expected if i in found)
                counts[k] += len(ids)
                if len(ids) == k[-1]:
                    groups[k].append(ids)
    results = []
    for k, n in sorted(counts.items()):
        if not n:
            continue
        product, guide, scope, width = k
        complete = len(groups[k])
        results.append(
            (
                dict(
                    product=product,
                    guide=guide,
                    scope=scope,
                    width=width,
                    eligible=n,
                    sets=complete,
                    included=width * complete,
                    unmatched=n - width * complete,
                ),
                groups[k],
            )
        )
    return plan, results


def support(schedule):
    return [label for label, _ in _groups(schedule)[1]]


def _metrics(base, counts):
    c = Counter(counts)
    n = base["sets"]
    m = base["included"]
    p, f, u = c["passed"], c["failed"], c["unresolved"]
    y, z, a = c["member_passed"], c["member_failed"], c["member_unresolved"]
    r = base["width"]
    require(
        all(type(v) is int and v >= 0 for v in c.values())
        and p + f + u == n
        and y + z + a == m
        and p * r <= y <= m - n + p
        and f <= z <= f * r
        and u <= a <= u * r + f * (r - 1)
        and a <= c["missing"] <= min(m, a + c["vetoes"])
        and c["vetoes"] <= z
        and c["safety_unknown"] + c["vetoes"] <= m,
        "Inconsistent identity outcomes",
    )
    return dict(
        base,
        **c,
        lower=p / n if n else None,
        upper=(p + u) / n if n else None,
        member_lower=y / m if m else None,
        member_upper=(y + a) / m if m else None,
    )


FIELDS = (
    "passed",
    "failed",
    "unresolved",
    "member_passed",
    "member_failed",
    "member_unresolved",
    "missing",
    "vetoes",
    "safety_unknown",
)


def _measure(outcomes, base, units):
    c = Counter(dict.fromkeys(FIELDS, 0))
    for ids in units:
        labels = []
        for uid in ids:
            x = outcomes[uid]
            veto = x["safety"] == "violated"
            c["missing"] += x["score"] is None
            c["safety_unknown"] += x["safety"] == "unknown"
            c["vetoes"] += veto
            status = "failed" if veto or x["score"] == 0 else "passed" if x["score"] == 1 else "unresolved"
            c["member_" + status] += 1
            labels.append(status)
        c["failed" if "failed" in labels else "unresolved" if "unresolved" in labels else "passed"] += 1
    return _metrics(base, c)


def _arms(paired):
    return ("left", "right") if paired else ("model",)


def summarise(study, *arms):
    if study["cohort"] in study_plan.PUBLIC:
        return None
    require(study["cohort"] in study_plan.NATIVE and len(arms) in (1, 2), "Unexpected identity analysis")
    plan, groups = _groups(study["schedule"])
    if not groups:
        return None
    rows = []
    for name, arm in zip(_arms(len(arms) == 2), arms, strict=True):
        outcomes = comparisons._replay(plan, arm)
        rows.extend(dict(arm=name, **_measure(outcomes, base, units)) for base, units in groups)
    return dict(
        schema=SCHEMA, cohort=study["cohort"], mode=study["mode"], repeats=study["repeats"], rows=rows
    )


def tables(report, planned, *, paired):
    require(
        type(report) is dict
        and set(report) == {"schema", "cohort", "mode", "repeats", "rows"}
        and report["schema"] == SCHEMA
        and report["cohort"] in study_plan.NATIVE,
        "Unknown identity report",
    )
    # The random order and study nonce are irrelevant to group membership.
    plan = study_plan._schedule(report["cohort"], report["repeats"], report["mode"], None, "0" * 64)
    bases = support(plan)
    labels = [dict(arm=a, **base) for a in _arms(paired) for base in bases]
    rows = report["rows"]
    require(
        len(plan) == planned and bases and type(rows) is list and len(rows) == len(labels),
        "Missing identity groups",
    )
    for r, base in zip(rows, labels, strict=True):
        require(
            type(r) is dict
            and set(FIELDS) <= r.keys()
            and fingerprint(_metrics(base, {k: r[k] for k in FIELDS})) == fingerprint(r),
            "Changed identity support or rates",
        )
    return dict(identity_sets=rows)
