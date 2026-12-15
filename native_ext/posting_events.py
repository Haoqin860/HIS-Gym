"""Synthetic gift stock. Each operation begins with an intact, single-line draft.

The zero value is part of this version. A nonzero financial posting, even if
it nets to zero, is out of scope. The earlier received lot is not a draft.
No live pharmaceutical names, treatment instructions or patient data.
"""

import json
from datetime import date
from hashlib import sha256

VERSION = "draft-stock-v4"
# Same synthetic vouchers and task conditions as v1. The master data and first-login metadata differ.
_KEY_SPACE = "draft-stock-v1"
TRANSFER, RECEIVE = TASKS = ("UT-D7D914C8484E", "UT-B6B51027B686")
ROLE = "inventory_operator"
START = "stock_entry_list"
BASIS = (
    "库存办理岗。只处理已核准的单行库存草稿。演练物资均为免费捐赠的零价库存，每件为 1 Nos。"
    "库存按批次记录，调拨即刻到账，不经过在途库。不得生成财务流水。"
)


def digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def events(profile):
    if type(profile) is not int or not 1 <= profile <= 6:
        raise ValueError("posting_profile")

    def code(k, i):
        return k + digest([_KEY_SPACE, profile, k, i])[:5].upper()

    item = code("K", 0)
    main, station, other = [code("W", i) for i in range(3)]
    earlier = date(2026, 1, 3 + profile).isoformat()
    now = date(2026, 2, 3 + profile).isoformat()

    def make(i, old, lot, qty, source, to):
        return dict(
            order=code("S", i),
            item=item,
            batch=code("B", lot),
            unit="Nos",
            qty=qty,
            source=source,
            destination=to,
            day=earlier if old else now,
            clock=f"{i + 8:02}:00:00",
            submitted=old,
        )

    return [
        make(0, True, 0, 31 + profile, None, main),
        make(1, True, 1, 33 + profile, None, main),
        make(2, False, 0, 5 + profile, main, station),
        make(3, False, 1, 5 + profile, main, station),
        make(4, False, 0, 5 + profile, main, other),
        make(5, False, 2, 12 + profile, None, main),
        make(6, False, 3, 12 + profile, None, main),
    ]


def plan(profile):
    return dict(version=VERSION, profile=profile, events=events(profile))


def query(task, profile):
    if task not in TASKS:
        raise ValueError("posting_task")
    # Vary serial and display order; each variant starts from its own restore.
    return events(profile)[(2 if task == TRANSFER else 5) + int(profile in (1, 3, 6))]


def witness(profile, actual):
    expected = plan(profile)
    if type(actual) is not list or sorted(map(digest, actual)) != sorted(map(digest, expected["events"])):
        raise ValueError("posting_event_mismatch")
    return digest(expected)


def instruction(task, profile):
    t = query(task, profile)
    action = "直接入库" if task == RECEIVE else f"从库位 {t['source']} 院内调拨"
    return (
        BASIS + f"查找原单 {t['order']}，核对 {t['day']} 的{action}，"
        f"目的库 {t['destination']}，品项 {t['item']}，批次 {t['batch']}，数量 {t['qty']} 件。"
        "各项吻合时仅提交该张草稿一次，核实已提交再结束。不得改动单据内容、另建单据、"
        "撤销或变更其他批次、主数据及业务。不要导出或切换账号。结束时答案留空。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if start != START or observed != stage(task, profile):
        raise ValueError("posting_stage")
    return digest(observed)
