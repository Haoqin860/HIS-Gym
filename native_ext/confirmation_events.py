"""Confirm one existing time-bound appointment without allocating another slot."""

import json
from datetime import datetime, timedelta
from hashlib import sha256

IDENTITIES = "desk-confirm-original-v1"
VERSION = "desk-confirm-calendar-v2"
CONFIRM = "UT-1FE15FC9FFBE"
TASKS = (CONFIRM,)
ROLE = "front"
START = "appointment_list"
BASIS = "预约办理岗，原单由 Scheduled 变更为 Confirmed，日期时间按东八区（UTC+08:00）。"
GRANT = "Benchmark Appointment Confirmation"


def digest(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def series(profile):
    if type(profile) is not int or profile not in range(1, 7):
        raise ValueError("confirm_profile")
    return "A" + digest([IDENTITIES, profile, "series"])[:2].upper()


def events(profile):
    common = series(profile)
    start = datetime(2031, profile + 1, 11 + profile, 9 + profile % 3, 30 * (profile % 2))

    def code(prefix, i):
        return prefix + digest([IDENTITIES, profile, prefix, i])[:6].upper()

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
                state="cancelled" if cancelled else "scheduled" if i in (0, 1, 3, 5) else "confirmed",
            )
        )
    return sorted(rows, key=lambda r: r["booking"])


def query(task, profile):
    prefix = series(profile)
    if task != CONFIRM:
        raise ValueError("confirm_task")
    key = prefix + digest([IDENTITIES, profile, prefix, 0])[:6].upper()
    target = next(r for r in events(profile) if r["booking"] == key)
    return dict(target, prefix=prefix)


def plan(profile):
    return dict(version=VERSION, profile=profile, query=query(CONFIRM, profile), events=events(profile))


def witness(profile, observed):
    expected = plan(profile)
    if type(observed) is not list or digest(sorted(observed, key=lambda r: r["booking"])) != digest(
        expected["events"]
    ):
        raise ValueError("confirm_initial")
    return digest(expected)


def instruction(task, profile):
    q = query(task, profile)
    return BASIS + (
        f"打开原预约 {q['booking']}，核实患者 {q['patient']}、责任人 {q['doctor']}、"
        f"时段 {q['start']} 至 {q['end']}。该患者已决定按时到诊。"
        "在原单上确认预约并保存，保持患者、责任人和时间不变。"
        "不要签到、撤销、改约、发消息或另建预约，不得更改其他记录。"
        "完成后提交空文本，不附个人信息。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if observed != stage(task, profile) or start != START:
        raise ValueError("confirm_stage")
    return digest(observed)
