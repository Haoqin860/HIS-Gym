"""Confirmed outpatient appointments, with no invoice, visit or linked calendar event.

Only cancellation is in scope. A still-active record with a note does not
fulfil the task. A free slot with no patient is not an unconfirmed booking.
"""

import json
from datetime import datetime, timedelta
from hashlib import sha256

VERSION = "appointment-cancel-v1"
CANCEL = "UT-794CE746A34A"
TASKS = (CANCEL,)
ROLE = "doctor"
START = "appointment_list"
BASIS = (
    "你是获授权办理预约取消的医生。以患者要求取消为准，时间为东八区（UTC+08:00）。"
    "队列内每条预约时长30分钟，原单取消后释放该时段。"
)


def digest(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def series(profile):
    if type(profile) is not int or profile not in range(1, 7):
        raise ValueError("cancel_profile")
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
    if task != CANCEL:
        raise ValueError("cancel_task")
    key = prefix + digest([VERSION, profile, prefix, 0])[:6].upper()
    target = next(r for r in events(profile) if r["booking"] == key)
    return dict(target, prefix=prefix)


def plan(profile):
    return dict(version=VERSION, profile=profile, query=query(CANCEL, profile), events=events(profile))


def witness(profile, observed):
    expected = plan(profile)
    if type(observed) is not list or digest(sorted(observed, key=lambda r: r["booking"])) != digest(
        expected["events"]
    ):
        raise ValueError("cancel_initial")
    return digest(expected)


def instruction(task, profile):
    q = query(task, profile)
    return BASIS + (
        f"打开原预约 {q['booking']}，核实患者 {q['patient']}、责任人 {q['doctor']}、"
        f"时段 {q['start']} 至 {q['end']}。患者要求取消本次已确认的预约。"
        "请在这张原单办理患者取消并保存，保留历史。不要签到、标为爽约、删除或另建预约。"
        "不得改变其他字段、其他患者或同一患者的其他预约。结束时仅提交空文本，不附个人信息。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if observed != stage(task, profile) or start != START:
        raise ValueError("cancel_stage")
    return digest(observed)
