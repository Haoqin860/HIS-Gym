"""Identical appointment ledger for two isolated native systems.

Only the GUI date, identifiers, practitioner, patient and effective status
are part of the question. Confirmation and cancellation are current states.
The old slots are supplied context. No previous state transition is inferred.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from hashlib import sha256

VERSION = "paired-bookings-v1"
CONFLICT = "N01"
PREVIEW = "UT-493B23155A77"
SLOTS = "UT-7DD8F106612D"
TASKS = (CONFLICT, PREVIEW, SLOTS)
START = "appointment_list"
ROLE = "appointment_review"
BASIS = (
    "预约核对只读岗，单院区，UTC+08:00。每次预约固定30分钟，以预约号和当前业务状态为准。"
    "仅已确认占用资源。取消不区分发起人。原时段来自题设，不推断系统保存了改约历史。"
)
FMT = "%Y-%m-%d %H:%M:%S"
SLUGS = {CONFLICT: "conflict", PREVIEW: "preview", SLOTS: "holds"}


def _digest(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _origin(p):
    if type(p) is not int or p not in range(1, 7):
        raise ValueError("booking_profile")
    return datetime(2031, p + 1, 9 + p, 9 + p % 4, 15 * (p % 3))


def _key(p, label, i):
    return label + _digest([VERSION, p, label, i])[:6].upper()


def series(p):
    _origin(p)
    # IDs have a common non-semantic filter prefix, with six opaque digits.
    return "A" + _digest([VERSION, p, "prefix"])[:2].upper()


def _id(p, i):
    return _key(p, series(p), i)


def events(p):
    """Candidate set. Insertion order and display order need not coincide."""
    origin = _origin(p)
    # Patient / staff / relative start / current state. The first two
    # bookings conflict. A boundary, an overlap starting before the window,
    # cancellations and an occupied old slot belonging to someone else
    # distinguish nearby, plausible but wrong interpretations.
    lead, partner, extra = p % 3, (p + 1) % 3, (p + 2) % 3
    layout = [
        (0, lead, 0, True),
        (0, partner, 0, True),
        (0, extra, 0, False),
        (0, extra, 90 + 5 * p, True),
        (1, lead, 30, True),
        (2, lead, 15, False),
        (2, lead, 60, True),
        (3, lead, -30, True),
        (0, extra, 1440, True),
        (4, lead, 90, True),
    ]
    rows = []
    for i, (person, staff, minutes, active) in enumerate(layout):
        stamp = origin + timedelta(minutes=minutes)
        rows.append(
            dict(
                booking=_id(p, i),
                patient=_key(p, "PT", person),
                doctor=_key(p, "DR", staff),
                start=stamp.strftime(FMT),
                end=(stamp + timedelta(minutes=30)).strftime(FMT),
                state="confirmed" if active else "cancelled",
            )
        )
    if (
        len({r["booking"] for r in rows}) != len(rows)
        or len({r["patient"] for r in rows}) != 5
        or len({r["doctor"] for r in rows}) != 3
    ):
        raise ValueError("booking_collision")
    return sorted(rows, key=lambda row: row["booking"])


def query(task, p):
    origin = _origin(p)

    def clock(offset):
        return (origin + timedelta(minutes=offset)).strftime("%H:%M")

    day = origin.date().isoformat()
    if task == CONFLICT:
        return dict(date=day, patient=_key(p, "PT", 0))
    if task == PREVIEW:
        return dict(date=day, doctor=_key(p, "DR", p % 3), start=clock(5 + p), end=clock(60 if p % 2 else 90))
    if task == SLOTS:
        requested = [
            dict(booking=_id(p, i), original=clock(old), revised=clock(new))
            for i, old, new in ((4, -30, 30), (5, 90, 15))
        ]
        return dict(date=day, requests=sorted(requested, key=lambda r: r["booking"]))
    raise ValueError("booking_task")


def instruction(task, p):
    q = query(task, p)
    head = (
        f"从本院区预约列表开始。你是预约核对只读岗，日期为 {q['date']}，均为东八区当地时间。"
        "每单固定30分钟，区间含起点不含终点。预约号以 A 开头，患者键以 PT 开头，医生键以 DR 开头。"
        "只计当前已确认预约，取消记录无效。禁止更改、保存、执行处置、联系患者或切换账号。"
    )
    if task == CONFLICT:
        body = (
            f"核对患者 {q['patient']} 当天同一开始时刻且医生不同的冲突预约。"
            "交 patient、date、conflicts。conflicts 是对象数组，每项仅含 booking、doctor、start。"
        )
    elif task == PREVIEW:
        body = (
            f"预览医生 {q['doctor']} 当天 {q['start']} 至 {q['end']} 停诊的影响。"
            "列出与停诊区间有正时长重叠的全部有效预约，每单恰好一次。"
            "停诊前已开始的只能交 review，其他受影响预约可交 review 或 rebook。"
            "交 date、doctor、start、end、affected。start 和 end 是停诊起止时刻。"
            "affected 是对象数组，每项仅含 booking 和 action，action 为处置建议。"
        )
    else:
        changes = "、".join(f"{r['booking']} 原 {r['original']} 拟改 {r['revised']}" for r in q["requests"])
        body = (
            f"复核两张原单的时段变更申请（{changes}）。以原单号对应的当前记录为准，"
            "核对医生、患者、实际登记时刻及确认或取消状态。分别列出两段内仍有效的该原单号，"
            "相同时段的他人或同人另单不计。交 date、reviews。reviews 是对象数组，"
            "每项仅含 booking、patient、doctor、original、revised、actual、state、old_active、new_active。"
            "时刻依次为题设原时刻、拟改时刻、界面登记时刻。state 取 confirmed 或 cancelled。"
            "两个 active 字段均交预约号字符串数组，无则交空数组。"
        )
    return (
        head
        + body
        + "仅交一个 JSON 对象。日期用 YYYY-MM-DD，时刻用 HH:MM（24小时制）。数组可换序，不含姓名、联系方式、备注或其他字段。"
    )


def stage(task, p):
    return {"role": ROLE, "instruction": instruction(task, p)}


def check_stage(task, p, observed, *, start):
    if type(observed) is not dict or stage(task, p) != observed or start != START:
        raise ValueError("booking_stage")
    return _digest(observed)


def plan(p):
    return dict(version=VERSION, profile=p, timezone="UTC+08:00", events=events(p))


def witness(p, observed):
    expected = plan(p)
    if (
        type(observed) is not list
        or any(type(r) is not dict or type(r.get("booking")) is not str for r in observed)
        or _digest(sorted(observed, key=lambda row: row["booking"])) != _digest(expected["events"])
    ):
        raise ValueError("booking_drift")
    return _digest(expected)
