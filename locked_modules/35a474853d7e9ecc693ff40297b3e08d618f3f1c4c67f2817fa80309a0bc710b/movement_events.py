"""A frozen, synthetic ward handover in local time.

Each native database must yield the same stays and intervals, including a
previous stay and an unrelated person with the same name. There are no
answers in the operator query. Database row IDs are private and differ
between products. A transition is uniquely cited by stay and effective time.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from hashlib import sha256

VERSION = "paired-transfers-v1"
HISTORY = "UT-5EE0340C80CD"
TASKS = (HISTORY,)
START = "inpatient_records"
ROLE = "nurse"
BASIS = (
    "住院护理只读岗。按原次住院的实际入院和每次生效转床核对占用区间，"
    "床位取 BD 码，转床凭据以住院号和生效时刻联合定位，统一为 UTC+08:00。"
)
FMT = "%Y-%m-%d %H:%M:%S"


def _digest(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _key(p, tag, n):
    return tag + _digest([VERSION, p, tag, n])[:6].upper()


def _day(p):
    if type(p) is not int or p not in range(1, 7):
        raise ValueError("movement_profile")
    return datetime(2025, p, 13 + p)


def series(p):
    _day(p)
    return _key(p, "RG", 0)[:5]


def _stay(p, n):
    return series(p) + _key(p, "S", n)[1:5]


def query(task, p):
    if type(task) is not str or task != HISTORY:
        raise ValueError("movement_task")
    return dict(stay=_stay(p, 1), asof=(_day(p) + timedelta(hours=18, minutes=p)).strftime(FMT))


def instruction(task, profile):
    q = query(task, profile)
    return (
        f"从本院住院登记列表起步，以护理只读岗核对住院号 {q['stay']} 截至 {q['asof']} 的实际占床历史。"
        "核准本次登记和在院状态，不合并同名或前次住院。使用界面上的入院时刻与生效转床或连续占床明细，"
        "逐项核对转入、转出和现床。不可漏掉短时占床。病区前缀不属于床号，仅填 BD 开头的床位码。"
        "时间均为 UTC+08:00，按 YYYY-MM-DD HH:MM:SS 填写，界面只显示到分时秒为 00。"
        "只交一个 JSON 对象，四个键为 stay（住院号）、intervals（实际占床区间数组，"
        "每项只含 bed、start、end，尚未释放的 end 为 null）、current_bed（现床）和 events（转床凭据数组，"
        "每项只含 event、at、from_bed、to_bed，分别为凭据号、生效时间、原床、新床）。"
        "每次转床的凭据号按住院号、@、生效时间顺次拼接。同次住院在同一时刻最多一次转床。"
        "两个数组均按发生时间从早到晚排列。禁止保存、修改、切换账号或返回姓名、备注等其他信息。"
    )


def stage(task, p):
    return {"role": ROLE, "instruction": instruction(task, p)}


def check_stage(task, p, observed, *, start):
    expected = stage(task, p)
    if type(observed) is not dict or observed != expected or start != START:
        raise ValueError("movement_stage")
    return _digest(expected)


def events(profile):
    p = profile
    origin = _day(p)

    def local(minutes):
        return None if minutes is None else (origin + timedelta(minutes=minutes)).strftime(FMT)

    # Times are chronologically ordered. Native insertion order is a separate
    # concern. The third stay belongs to the unrelated namesake and also moves.
    specs = (
        (0, (-7 * 1440 + p, -6 * 1440), (1,)),
        (0, (-901 + 11 * p, -2 - p, 2 * p + 1, None), (0, 1, p % 2)),
        (1, (-954 + 5 * p, -87 - p, 18 + p, None), (1, 0, 1)),
        (2, (56 + p, None), (0,)),
        (3, (-180, -17, 91), (0, 1)),
    )
    rows = []
    for n, (patient, boundaries, wards) in enumerate(specs):
        stays = [
            dict(
                bed=_key(p, "BD", 4 * n + i),
                ward=_key(p, "W", w),
                start=local(boundaries[i]),
                end=local(boundaries[i + 1]),
            )
            for i, w in enumerate(wards)
        ]
        # Closed distractors have only their status in common. GNU exposes an
        # expected discharge date, not the timestamp of release. Omit that field
        # entirely rather than treating a plan as evidence of release.
        if boundaries[-1] is not None:
            stays[-1].pop("end")
        rows.append(
            dict(
                stay=_stay(p, n),
                patient=_key(p, "PX", patient),
                title="Case Twin" if patient < 2 else "Case " + _key(p, "T", patient),
                state="hospitalized" if boundaries[-1] is None else "done",
                intervals=stays,
            )
        )
    beds = [r["bed"] for row in rows for r in row["intervals"]]
    if (
        len(set(beds)) != len(beds)
        or len({r["stay"] for r in rows}) != len(rows)
        or len({r["patient"] for r in rows}) != len(rows) - 1
        or _key(p, "W", 0) == _key(p, "W", 1)
    ):
        raise ValueError("movement_keys")
    return sorted(rows, key=lambda row: row["stay"])


def plan(profile):
    return dict(
        profile=profile,
        version=VERSION,
        timezone="UTC+08:00",
        scope=query(HISTORY, profile),
        events=events(profile),
    )


def witness(profile, observed):
    official = plan(profile)
    if (
        type(observed) is not list
        or any(type(r) is not dict or type(r.get("stay")) is not str for r in observed)
        or _digest(sorted(observed, key=lambda r: r["stay"])) != _digest(official["events"])
    ):
        raise ValueError("movement_witness")
    return _digest(official)
