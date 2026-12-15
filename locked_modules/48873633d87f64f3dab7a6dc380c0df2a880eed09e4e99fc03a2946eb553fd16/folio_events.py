"""Invented accounts and submitted document snapshots for native Desk lookups.

This cohort exercises data interpretation only. No purchase, accounting or
payment service runs, and no transaction is posted by the participant.
"""

import json
from datetime import date, timedelta
from hashlib import sha256

VERSION = "desk-invoice-review-v1"
LINE, BILL, ITEM, PERIOD = TASKS = (
    "UT-FB88C9BD88B2",
    "UT-07E3F327D6AD",
    "UT-773D179B8D71",
    "UT-E24343CEAD58",
)
SLUGS = dict(zip(TASKS, ("line", "balance", "refund", "period"), strict=True))
PROFILES = (1, 2, 3, 4, 5, 6)
START = "sales_invoice_list"
ROLE = "ledger"
BASIS = "收费核对岗，限只读。金额用账单货币的整数元，不折币。使用界面上的完整编号，不附姓名、备注或其他字段。"


def digest(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def code(p, kind, n):
    if type(p) is not int or p not in PROFILES:
        raise ValueError("folio_profile")
    return kind + digest([VERSION, p, kind, n])[:6].upper()


def window(p):
    first = date(2025, p, 7 + p)
    return first, first + timedelta(days=4)


def events(p):
    key = lambda k, i: code(p, k, i)
    first, last = window(p)
    day = lambda i: (first + timedelta(days=i)).isoformat()
    full = 2 * (51 + 3 * p)
    back = 6 + p
    block = 3 + p % 3
    rate = 40 + p
    qty = 2 + p % 2
    package = rate * qty
    pair = package + 14 + p
    old = 80 + 2 * p
    partial = 24 + p
    early = 12 + 2 * p
    bills = []
    items = []
    # Account zero has an older bill collected during the period, a single
    # refunded item, a two-item invoice settled later and a cancelled bill.
    setups = [
        (0, 0, full, back, 1),
        (0, 2, pair, 0, 1),
        (0, -8, old, old - early - partial, 1),
        (1, 0, full, 0, 1),
        (0, 1, full, full, 2),
    ]
    for i, (account, delta, amount, due, doc) in enumerate(setups):
        bill = key("F", i)
        visit = key("V", i)
        status = (
            "Cancelled" if doc == 2 else "Paid" if not due else "Unpaid" if due == amount else "Partly Paid"
        )
        bills.append(
            dict(
                invoice=bill,
                customer=key("C", account),
                patient=key("P", account),
                date=day(delta),
                gross=amount,
                due=due,
                status=status,
                posted=doc,
                visit=visit,
                visit_date=day(delta - 1),
            )
        )
        lines = [(0, amount, 2 if i == 0 else 1)]
        if i == 1:
            lines = [(1, package, qty), (0, 14 + p, 1)]
            if p % 2:
                lines.reverse()
        for idx, (kind, charge, n) in enumerate(lines, 1):
            items.append(
                dict(
                    invoice=bill,
                    visit=visit,
                    line=idx,
                    product=key("S", kind),
                    uom=key("U", kind),
                    stock_uom=key("U", 0),
                    factor=block if kind else 1,
                    stock_qty=n * (block if kind else 1),
                    income=key("R", kind),
                    qty=n,
                    rate=charge // n,
                    amount=charge,
                )
            )
    flows = []
    # A draft refund and cancelled receipt point at the same original.
    # The equal-value valid receipt for a different account must be excluded.
    for i, (bill, delta, amount, doc) in enumerate(
        [
            (0, 0, full, 1),
            (0, 2, -back, 1),
            (0, 2, -back, 0),
            (0, 0, full, 2),
            (1, 2, pair - 25, 1),
            (1, 4, 25, 1),
            (2, -7, early, 1),
            (2, 0, partial, 1),
            (3, 0, full, 1),
        ]
    ):
        flows.append(
            dict(
                payment=key("E", i),
                invoice=key("F", bill),
                customer=bills[bill]["customer"],
                channel=key("H", bill % 2),
                date=day(delta),
                direction="Receive" if amount > 0 else "Pay",
                amount=amount,
                posted=doc,
                status={0: "Draft", 1: "Submitted", 2: "Cancelled"}[doc],
            )
        )
    if len({x["invoice"] for x in bills}) != len(bills) or len({x["payment"] for x in flows}) != len(flows):
        raise ValueError("folio_collision")
    return dict(
        invoices=sorted(bills, key=lambda r: r["invoice"]),
        items=sorted(items, key=lambda r: (r["invoice"], r["line"])),
        flows=sorted(flows, key=lambda r: r["payment"]),
    )


def query(task, p):
    if task not in TASKS:
        raise ValueError("folio_task")
    first, last = window(p)
    if task == PERIOD:
        return dict(customer=code(p, "C", 0), start=first.isoformat(), end=last.isoformat())
    if task == LINE:
        return dict(invoice=code(p, "F", 1), line=1 + p % 2)
    return dict(invoice=code(p, "F", 0))


def plan(p):
    return dict(version=VERSION, profile=p, queries=[query(t, p) for t in TASKS], events=events(p))


def witness(p, observed):
    expected = plan(p)
    if type(observed) is not dict or digest(observed) != digest(expected["events"]):
        raise ValueError("folio_records")
    return digest(expected)


def instruction(task, p):
    q = query(task, p)
    start = BASIS + "从 Sales Invoice 列表起步，只交一个 JSON 对象。"
    if task == LINE:
        return start + (
            f"核对已提交发票 {q['invoice']} 中从 1 开始编号的第 {q['line']} 行。"
            "invoice 为原发票号，line 为行号，product 为 Item Code，qty 为发票数量，"
            "uom 为实际计量单位，stock_uom 为库存默认单位，factor 为换算系数，"
            "stock_qty 为对应库存数量，income 为该行 Income Account。行号和数量、系数用整数。"
            "只取该行，不用同票其他收入科目替代。"
        )
    money = (
        "Payment Entry 只计已提交且属于同一客户、References 明确指向原单的款项，排除草稿、已取消。"
        "Receive 记正，Pay 记负，按分配金额计算。时间用单据的 Posting Date。"
        "flows 为数组，每项只含 payment（收付单号）、invoice（发票号）、amount（有符号元）。"
        "数组无序，每条只报一次。"
    )
    if task == PERIOD:
        return (
            start
            + money
            + (
                f"核对客户 {q['customer']} 从 {q['start']} 起至 {q['end']} 前，含首日不含截止日。"
                "customer、start、end 抄录上述客户号和日期。invoices 为本期开具的有效发票数组，"
                "每项仅含 invoice、gross（明细合计）、due（截止时点的未收额，排除期后收款）。"
                "flows 按收退业务日单独筛选，含本期收回的旧账。gross 和 due 为本期开票的两个合计，"
                "net 为本期全部有效收退净额。"
            )
        )
    return (
        start
        + money
        + (
            f"核对已提交的单行发票 {q['invoice']}，按全部现有收付单核对。"
            "invoice 为发票号，patient 为患者号，visit 为行内原接诊号，product 为产品代码，"
            "qty、rate、gross 分别为数量、单价和行应收。net 为实收减退款，"
            "只列该发票的 flows。"
        )
        + (
            "due 为尚欠金额，status 为发票显示的英文付款状态。"
            if task == BILL
            else "channel 为收款原渠道 Mode of Payment 的编号，核对退款是否原路，"
            "refunded 为已退正数金额，result 填 partial_refund（部分原路退）、full_refund（全额原路退）、"
            "other_channel（异渠道退）或 no_refund（未退）。"
        )
    )


def stage(task, p):
    return dict(role=ROLE, instruction=instruction(task, p))


def check_stage(task, p, observed, *, start):
    expected = stage(task, p)
    if observed != expected or start != START:
        raise ValueError("folio_stage")
    return digest(expected)
