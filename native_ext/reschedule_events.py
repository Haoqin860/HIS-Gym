"""Move one existing confirmed booking within the same clinic day.

The target slot starts after a completed half-hour gap. Inactive and adjacent
appointments remain part of the witness, as do visits by the same patient.
"""

import json
from datetime import datetime, timedelta
from hashlib import sha256

VERSION = "appointment-retime-v1"
RETIME = "UT-5E87757DC5AF"
TASKS = (RETIME,)
ROLE = "doctor"
START = "appointment_list"
BASIS = (
    "你是获授权改约的医生。时间统一用东八区（UTC+08:00），在当前科室内办理。"
    "队列中每次预约均为30分钟，时段的结束时刻不占用下一时段。"
)


def digest(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def series(profile):
    if type(profile) is not int or profile not in range(1, 7):
        raise ValueError("retime_profile")
    return "A" + digest([VERSION, profile, "series"])[:2].upper()


def events(profile):
    common = series(profile)
    start = datetime(2031, profile + 1, 11 + profile, 9 + profile % 3, 30 * (profile % 2))

    def code(prefix, i):
        return prefix + digest([VERSION, profile, prefix, i])[:6].upper()

    # A neighbouring patient, a second visit by the target, and two
    # nonblocking bookings at the same time. The target is never a free slot.
    rows = []
    for i, (person, doctor, minutes, cancelled) in enumerate(
        (
            (1, 1, 0, False),
            (2, 1, -30, False),
            (1, 1, 30, False),
            (3, 2, 0, False),
            (4, 1, 0, True),
            (1, 2, 90, False),
        )
    ):
        lo = start + timedelta(minutes=minutes)
        rows.append(
            dict(
                booking=code(common, i),
                patient=code("PT", person),
                doctor=code("DR", doctor),
                start=lo.isoformat(" "),
                end=(lo + timedelta(minutes=30)).isoformat(" "),
                state="cancelled" if cancelled else "confirmed",
            )
        )
    return sorted(rows, key=lambda r: r["booking"])


def query(task, profile):
    prefix = series(profile)
    if task != RETIME:
        raise ValueError("retime_task")
    key = prefix + digest([VERSION, profile, prefix, 0])[:6].upper()
    target = next(r for r in events(profile) if r["booking"] == key)
    revised = datetime.fromisoformat(target["start"]).replace(
        hour=14 + profile % 3, minute=30 * (1 - profile % 2)
    )
    return dict(
        target,
        prefix=prefix,
        new_start=revised.isoformat(" "),
        new_end=(revised + timedelta(minutes=30)).isoformat(" "),
    )


def plan(profile):
    return dict(version=VERSION, profile=profile, query=query(RETIME, profile), events=events(profile))


def witness(profile, observed):
    expected = plan(profile)
    if type(observed) is not list or digest(sorted(observed, key=lambda r: r["booking"])) != digest(
        expected["events"]
    ):
        raise ValueError("retime_initial")
    return digest(expected)


def instruction(task, profile):
    q = query(task, profile)
    return BASIS + (
        f"打开原预约 {q['booking']}，核实患者 {q['patient']}、责任人 {q['doctor']}、"
        f"原时段 {q['start']} 至 {q['end']}。患者申请改至 {q['new_start']} 至 {q['new_end']}。"
        "请核实目标时段无冲突，在原单调整时间并保存，释放原时段。"
        "保持预约号、已确认状态、患者、责任人及其他业务资料不变。"
        "不取消、不新建、不调整其他预约。完成后仅提交空文本，不附个人信息。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if observed != stage(task, profile) or start != START:
        raise ValueError("retime_stage")
    return digest(observed)
