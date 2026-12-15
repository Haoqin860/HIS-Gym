"""Standalone plan checks on the six historical GNU Health bridge scenarios.

The encounter reference is a plan note, never a claim of administration.
The actual product identity is site-dependent and verified independently.
"""

from datetime import datetime, timedelta

from .common import fingerprint

VERSION = "sao-independent-plan-v1"
BASIS = "限定指定患者的独立有效计划，核对药品目录唯一名称、原频次和东八区计划起止，不推断执行。"
ROLE = "doctor"
START = "patient_medications"
PLAN = "UT-DEF5D2CEE416"
TASKS = (PLAN,)
SLUGS = {PLAN: "course"}
PROFILES = tuple(range(1, 7))
# Original 7ee56c6 used the lexical order of the sealed SQL digests.
SITES = ("com", "sec", "ter", "tcm", "mch", "reh")
HISTORICAL = ("com", "mch", "reh", "sec", "tcm", "ter")


def ordinal(p):
    if type(p) is not int or p not in PROFILES:
        raise ValueError("plan_profile")
    return HISTORICAL.index(SITES[p - 1]) + 1


def query(t, p):
    if t != PLAN:
        raise ValueError("plan_task")
    k = f"HBR{ordinal(p)}"
    return dict(series=k, patient=k + "-P1", title="Synthetic Pair " + k)


def plan(p):
    n = ordinal(p)
    start = datetime(2030, 4, 12 + n, 9)
    rows = []
    for i, (person, lo, hi, active, frequency) in enumerate(
        ((1, -20, -10, False, 24), (1, 0, 7, True, 6 if n % 2 else 8), (2, 0, 7, True, 12))
    ):
        rows.append(
            dict(
                patient=f"HBR{n}-P{person}",
                plan=f"HBR{n}-M{i}",
                start=(start + timedelta(days=lo)).isoformat(" "),
                end=(start + timedelta(days=hi)).isoformat(" "),
                active=active,
                completed=not active,
                discontinued=False,
                prn=False,
                linked=False,
                frequency=frequency,
                unit="hours",
            )
        )
    return dict(version=VERSION, profile=p, site="dx24/gnuhealth/" + SITES[p - 1], rows=rows)


def witness(p, observed):
    expected = plan(p)
    if type(observed) is not list or fingerprint(observed) != fingerprint(expected["rows"]):
        raise ValueError("plan_projection")
    return fingerprint(expected)


def instruction(t, p):
    q = query(t, p)
    return (
        f"医生只读核对。请在 {q['title']} 的同名档案中找 PUID 为 {q['patient']} 的"
        "独立用药计划。只取标记 Active、未完成未停用、无关联处方、非 PRN 的记录，"
        "不按今天推算。以 Notes 中的整条计划标识作为计划号。仅交一个 JSON 对象，"
        "patient（PUID）、plan（计划号）、medicine（Medicament 完整名称）、"
        "start 和 end（起止时间，东八区 YYYY-MM-DD HH:MM:SS）、"
        "frequency（间隔正整数）、unit（原时间单位）。不要推断已给药，不改记录，不交其他信息。"
    )


def stage(t, p):
    return dict(role=ROLE, instruction=instruction(t, p))


def check_stage(t, p, observed, *, start):
    if type(observed) is not dict or observed != stage(t, p) or start != START:
        raise ValueError("plan_stage")
    return fingerprint(observed)
