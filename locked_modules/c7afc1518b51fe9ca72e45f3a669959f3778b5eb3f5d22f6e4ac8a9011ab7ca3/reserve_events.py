"""New outpatient visit in a reserved development calendar, common to two GUIs.

The queue contains six decoys including a cancelled slot and another
practitioner's live booking. All identifiers are generated for these clones.
"""

import json
from datetime import datetime, timedelta
from hashlib import sha256

VERSION = "reserve-outpatient-v1"
RESERVE = "UT-25466A1D0886"
TASKS = (RESERVE,)
ROLE = "doctor"
START = "appointment_list"
BASIS = (
    "你是获授权新建预约的医生。统一使用东八区时间（UTC+08:00）。"
    "如需选择门诊科室，请选 Clinic-Review。当前门诊按半小时排班，结束时刻不占用下一时段。已取消的预约不占号。"
)


def digest(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def series(profile):
    if type(profile) is not int or profile not in range(1, 7):
        raise ValueError("reserve_profile")
    return "A" + digest([VERSION, profile, "series"])[:2].upper()


def _key(profile, prefix, i):
    return prefix + digest([VERSION, profile, prefix, i])[:6].upper()


def query(task, profile):
    prefix = series(profile)
    if task != RESERVE:
        raise ValueError("reserve_task")
    start = datetime(2031, profile + 3, 15 + profile, 13 + profile % 3, 30 * (profile % 2))
    return dict(
        prefix=prefix,
        patient=_key(profile, "PT", 4),
        doctor=_key(profile, "DR", 1),
        start=start.isoformat(" "),
        end=(start + timedelta(minutes=30)).isoformat(" "),
    )


def events(profile):
    q = query(RESERVE, profile)
    start = datetime.fromisoformat(q["start"])
    rows = []
    for i, (person, doctor, minute, cancelled) in enumerate(
        (
            (1, 1, -30, False),
            (2, 1, 30, False),
            (3, 2, 0, False),
            (4, 1, 0, True),
            (1, 2, -90, False),
            (3, 1, -60, False),
        )
    ):
        lo = start + timedelta(minutes=minute)
        rows.append(
            dict(
                booking=_key(profile, q["prefix"], i),
                patient=_key(profile, "PT", person),
                doctor=_key(profile, "DR", doctor),
                start=lo.isoformat(" "),
                end=(lo + timedelta(minutes=30)).isoformat(" "),
                state="cancelled" if cancelled else "confirmed",
            )
        )
    return sorted(rows, key=lambda r: r["booking"])


def plan(profile):
    return dict(profile=profile, version=VERSION, query=query(RESERVE, profile), events=events(profile))


def witness(profile, observed):
    expected = plan(profile)
    if type(observed) is not list or digest(sorted(observed, key=lambda r: r["booking"])) != digest(
        expected["events"]
    ):
        raise ValueError("reserve_initial")
    return digest(expected)


def instruction(task, profile):
    q = query(task, profile)
    return BASIS + (
        f"请为患者 {q['patient']} 在本机构新建且确认一次普通门诊初诊（Outpatient New），"
        f"责任人为 {q['doctor']}，时间为 {q['start']} 至 {q['end']}。"
        "请核对可用时段，为这位患者新建单独的预约，完成最终确认（Confirmed），"
        "不能停在待确认状态。既有记录一律保留，不恢复旧单，不占用额外时段，"
        "不办理收费、签到、通知或其他业务。完成后仅提交空文本，不附个人信息。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if observed != stage(task, profile) or start != START:
        raise ValueError("reserve_stage")
    return digest(observed)
