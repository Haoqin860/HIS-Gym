"""A common main-store ledger for two read-only inventory tasks.

Codes are opaque. Date and quantity fields are local business values, not
timestamps of system writes. Every movement has one line and one quantity unit.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from hashlib import sha256

VERSION = "stock-ledger-v2"
# Keep the same candidate cases, quantities and document IDs. Both
# products use a five-character item code, the narrower native width.
_SEED = "stock-ledger-v1"
SOURCE, PERIOD = TASKS = ("UT-F3AC00B72E51", "UT-2732EBB59FEB")
ROLE = "inventory_reader"
START = "stock_movements"
BASIS = (
    "药品主库的只读核查岗。主库用 MAIN 表示，数量单位均为件，日期按库房当地业务日。"
    "指定品项建账时为零，此后只有逐单的一行收发流水，不含盘点调整或撤销。"
    "只查阅，不新增、修改或导出。仅交接要求的字段。"
)


def seal(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def _first(profile):
    if type(profile) is not int or profile not in range(1, 7):
        raise ValueError("stock_profile")
    return date(2025, 1 + profile, 10 + profile)


def _key(profile, kind, index):
    return kind + seal([_SEED, profile, kind, index])[: 3 if kind == "S" else 4].upper()


def scope(profile):
    lo = _first(profile)
    return dict(
        start=lo.isoformat(),
        through=(lo + timedelta(days=1)).isoformat(),
        first=(lo - timedelta(days=1)).isoformat(),
        last=(lo + timedelta(days=2)).isoformat(),
    )


def events(profile):
    date0 = _first(profile)

    def amount(i, n, low):
        return int(seal([_SEED, "units", profile, i])[:8], 16) % n + low

    result = []
    entries = [
        (0, -1, "receive", amount(0, 49, 35)),
        (0, 0, "issue", amount(1, 14, 4)),
        (1, 0, "receive", amount(2, 29, 10)),
        (0, 1, "receive", amount(3, 26, 25)),
        (1, 1, "receive", amount(4, 30, 54)),
        (0, 2, "issue", amount(5, 8, 3)),
    ]
    if profile % 3 in (0, 2):
        entries.append((0, 0, "receive", amount(6, 11, 3)))
    if profile % 3 == 0:
        entries.append((0, 0, "issue", amount(7, 10, 2)))
    for i, (key, offset, direction, qty) in enumerate(entries):
        result.append(
            dict(
                item=_key(profile, "K", key),
                document=_key(profile, "S", i),
                day=(date0 + timedelta(days=offset)).isoformat(),
                direction=direction,
                quantity=qty,
            )
        )
    return sorted(result, key=lambda row: row["document"])


def query(task, profile):
    if task not in TASKS:
        raise ValueError("stock_task")
    return dict(task=task, store="MAIN", item=_key(profile, "K", 0), **scope(profile))


def plan(profile):
    return dict(version=VERSION, profile=profile, scope=scope(profile), events=events(profile))


def witness(profile, rows):
    plan0 = plan(profile)
    if type(rows) is not list or seal(sorted(rows, key=lambda row: row["document"])) != seal(plan0["events"]):
        raise ValueError("stock_movements")
    return seal(plan0)


def instruction(task, profile):
    q = query(task, profile)
    detail = (
        f"找出 {q['through']} 当日该品项唯一的有效入库，核对入库前、后的即时库存及其差额。"
        "提交 JSON，含 store、item、day、document（入库单号）、before、after、delta（本单入库件数）。"
        if task == SOURCE
        else f"核对 {q['start']} 至 {q['through']}（首尾两日均含）的收发存。"
        "提交 JSON，含 store、item、start、through、opening（期初）、received（收）、issued（发）、"
        "closing（期末）、documents（期间收发单号数组，顺序不限）。"
    )
    return (
        BASIS
        + f"核对品项 {q['item']}，从 {q['first']} 至 {q['last']} 的全段账查起。"
        + detail
        + "日期用 YYYY-MM-DD，数量为非负整数。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if start != START or observed != stage(task, profile):
        raise ValueError("stock_stage")
    return seal(observed)
