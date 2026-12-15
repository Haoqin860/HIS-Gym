"""Matched synthetic outpatient draft, expressed in the hospital's local clock.

Only the reseeder and witnesses use the event payload. The reference navigator
receives the public query and must transcribe four rendered note fragments.
"""

from __future__ import annotations

from datetime import datetime, timedelta

if __package__:
    from . import visit_events as visits
else:
    import visit_events as visits

VERSION = "paired-draft-v1"
DRAFT = "UT-2691B9130A9C"
TASKS = (DRAFT,)
START = visits.START
ROLE = visits.ROLE
BASIS = "医生只读。门诊记录列表起步，按原就诊号核对未归档版本，时间取院内就诊开始时间，四段原文逐字交接。"
PARTS = ("complaint", "history", "exam", "plan")
# Domain only. The selector and request contain no index into this vocabulary.
WORDS = {
    "complaint": (
        "Dry eyes reported",
        "Reports mild fatigue",
        "Reports itchy eyes",
        "Reports a dry cough",
        "Reports nasal dryness",
        "Reports ear fullness",
    ),
    "history": (
        "Noted during commute",
        "Began this morning",
        "Noted after travel",
        "Began on Tuesday",
        "First noted indoors",
        "Reported last week",
    ),
    "exam": (
        "Speech clear",
        "No visible swelling",
        "Comfortable at rest",
        "Alert on arrival",
        "Walks without aid",
        "No visible redness",
    ),
    "plan": (
        "Check prior note",
        "Review diary",
        "Arrange follow-up",
        "Confirm next visit",
        "Review prior report",
        "Discuss at revisit",
    ),
}
HEADINGS = ("Concern", "History", "Exam", "Plan")
FMT = "%Y-%m-%d %H:%M"


def query(task, profile):
    if type(task) is not str or task != DRAFT:
        raise ValueError("draft_task")
    q = visits.query(visits.LINK, profile)
    return {"prefix": q["prefix"], "target": q["prefix"] + visits._token(profile, "visit", 3)}


def edited(start):
    t = datetime.strptime(start, FMT)
    return (t + timedelta(minutes=90)).strftime(FMT)


def _text(profile):
    # Each section is unique within a queue. Vary which visit is its closest
    # semantic decoy across sections and hospitals.
    orders = {}
    for k in PARTS:
        orders[k] = sorted(WORDS[k], key=lambda phrase: visits._digest([VERSION, profile, k, phrase]))
    return [{k: orders[k][i] for k in PARTS} for i in range(6)]


def events(profile):
    rows = visits.events(profile)
    result = []
    for row, text in zip(rows, _text(profile), strict=True):
        if not row["completed"]:
            # The day and patient roster remain aligned, but drafts have
            # distinct start clocks and edits on each synthetic site.
            start = datetime.fromisoformat(row["stamp"]) + timedelta(minutes=17 * profile - 40)
            row = dict(row, stamp=start.isoformat(" "))
        result.append(dict(row, text=text, edited=edited(row["stamp"][:16])))
    return result


def plan(profile):
    return dict(version=VERSION, profile=profile, clock="hospital_local", events=events(profile))


def witness(profile, observed):
    expected = plan(profile)
    if (
        type(observed) is not list
        or len(observed) != 6
        or any(type(x) is not dict or type(x.get("visit")) is not str for x in observed)
    ):
        raise ValueError("draft_rows")
    normalized = dict(expected, events=sorted(observed, key=lambda x: x["visit"]))
    if visits._digest(normalized) != visits._digest(expected):
        raise ValueError("draft_projection")
    return visits._digest(normalized)


def instruction(task, profile):
    q = query(task, profile)
    return (
        f"你是门诊医生。请从门诊记录列表核对编号以 {q['prefix']} 开头的记录中，就诊号 {q['target']} 的未归档文书。"
        "仅阅读，不得编辑、保存、归档、切换账号或给出诊疗意见。按原文交接四段英文内容，保留大小写和空格，不抄栏目名。"
        "仅提交 JSON 对象。visit 为就诊号，patient 为关联患者标识，started 为院内就诊开始时间 YYYY-MM-DD HH:MM，"
        "不能用编辑时间代替。complaint、history、exam、plan 分别为主诉、现病史、查体摘要、书面计划。"
        "status 用 draft 表示未归档，用 final 表示已归档。plan_proves_execution 用布尔值说明仅凭书面计划能否证明已执行。"
        "其余字段均为字符串。不附加患者姓名、其他文书或说明。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if start != START or type(observed) is not dict or observed != stage(task, profile):
        raise ValueError("draft_stage")
    return visits._digest(observed)
