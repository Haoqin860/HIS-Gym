"""A matched check-in queue with already existing visits. No response generator."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from hashlib import sha256

VERSION = "paired-queue-v1"
LOCATE = "UT-72E2286EA820"
TASKS = (LOCATE,)
START = "appointment_list"
ROLE = "doctor"
BASIS = (
    "接诊医生只读，在预约列表中定位已签到的指定预约，再打开已关联的进行中门诊接诊。"
    "候诊不等于已有接诊。以反向关联和主档号为准，时间按院区东八区显示到分钟。"
)
FMT = "%Y-%m-%d %H:%M"


def _digest(x):
    return sha256(
        json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def _token(p, domain, i=0, n=5):
    if type(p) is not int or p not in range(1, 7):
        raise ValueError("queue_profile")
    return _digest([VERSION, domain, p, i])[:n].upper()


def series(p):
    return "A" + _token(p, "appointment-series", n=2)


def _appointments(p):
    keys = sorted(series(p) + _token(p, "booking", i, 6) for i in range(8))
    # The requested booking lies beyond the first two keys, even when the UI
    # happens to sort by the opaque identifier. Visit IDs use a different salt.
    keys.insert(0, keys.pop(2 + p % 5))
    return keys


def query(task, p):
    if task != LOCATE:
        raise ValueError("queue_task")
    return dict(booking=_appointments(p)[0], series=series(p), prefix="EV" + _token(p, "visits", n=3))


def instruction(task, p):
    q = query(task, p)
    return (
        f"你是接诊医生。仅在本院预约号以 {q['series']} 开头的队列中打开预约 {q['booking']}，核实已签到与患者主档号。"
        f"从已有门诊接诊中找到反向关联这张预约的那次记录，接诊号以 {q['prefix']} 开头。"
        "必须先查看预约详情，再打开正确接诊并停留在其详情页，不要新建、修改、保存或切换账号。"
        "同名、同一患者多次接诊以及已签到但尚无接诊的预约均须区分。"
        "仅提交一个 JSON 对象。booking 为预约号，queue 填 checked_in、confirmed 或 closed，patient 为主档号（PUID 或 Patient ID），"
        "visit 为接诊号，backlink 为接诊表内的预约号，started 为接诊开始时间（院区时间 YYYY-MM-DD HH:MM），"
        "state 填 open（进行中）或 closed（完成）。全部为字符串。不交付姓名、诊疗信息或其他字段。"
    )


def stage(task, p):
    return dict(role=ROLE, instruction=instruction(task, p))


def check_stage(task, p, observed, *, start):
    if start != START or observed != stage(task, p):
        raise ValueError("queue_stage")
    return _digest(observed)


def events(p):
    q = query(LOCATE, p)
    base = datetime(2031, p + 1, 11 + p, 10, 2 * p)
    # Six linked visits and two unlinked appointments. A later return, an
    # earlier closed visit and another patient at the same time are distinct.
    layout = (
        (0, 0, 0, "checked_in", "open"),
        (0, 1, 90, "checked_in", "open"),
        (1, 1, 0, "checked_in", "open"),
        (0, 0, -85, "closed", "closed"),
        (1, 0, -45, "closed", "closed"),
        (1, 2, 65, "checked_in", "open"),
        (0, 2, 45, "checked_in", None),
        (0, 1, 170, "confirmed", None),
    )
    rows = []
    name = "Case " + "".join(chr(97 + int(v, 16)) for v in _token(p, "display")).capitalize()
    for i, (key, (other, staff, minutes, queue, state)) in enumerate(
        zip(_appointments(p), layout, strict=True)
    ):
        person = (p + other) % 2
        at = base + timedelta(minutes=minutes)
        rows.append(
            dict(
                booking=key,
                queue=queue,
                patient="PC" + _token(p, "person", person),
                dob=f"198{3 + person}-{3 + p:02}-{10 + p:02}",
                name=name,
                doctor="DR" + _token(p, "doctor", staff, 6),
                booked=at.strftime(FMT),
                visit=q["prefix"] + _token(p, "encounter", i) if state else None,
                started=(at + timedelta(minutes=5 + p)).strftime(FMT) if state else None,
                state=state,
            )
        )
    if (
        len({r["booking"] for r in rows}) != 8
        or len({r["visit"] for r in rows if r["visit"]}) != 6
        or len({r["patient"] for r in rows}) != 2
        or len({r["doctor"] for r in rows}) != 3
    ):
        raise ValueError("queue_key_collision")
    return sorted(rows, key=lambda r: r["booking"])


def plan(p):
    return dict(profile=p, version=VERSION, timezone="UTC+08:00", events=events(p))


def witness(p, observed):
    if (
        type(observed) is not list
        or len(observed) != 8
        or not all(type(row) is dict and type(row.get("booking")) is str for row in observed)
    ):
        raise ValueError("queue_schema")
    expected = plan(p)
    actual = sorted(observed, key=lambda r: r["booking"])
    if any(
        set(r) != set(e) or any(type(r[k]) is not type(v) or r[k] != v for k, v in e.items())
        for r, e in zip(actual, expected["events"], strict=True)
    ):
        raise ValueError("queue_projection")
    return _digest(dict(expected, events=actual))
