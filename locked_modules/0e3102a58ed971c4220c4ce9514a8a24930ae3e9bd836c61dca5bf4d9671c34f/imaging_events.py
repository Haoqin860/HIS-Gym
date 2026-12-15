"""Synthetic two-line order, same-time namesake, earlier result and later pending order.

The report and the request remain distinct records. The two positions in the
order do not predict the requested study. No real examination or image is used.
"""

from datetime import datetime, timedelta

from .common import fingerprint, site

VERSION = "sao-imaging-series-v1"
BASIS = "GNU Health · 医生只读工作单。数据均为模拟记录，时间用本院东八区，格式 YYYY-MM-DD HH:MM。只核对记录，不作判读，不修改、打印或导出。"
ROLE = "doctor"
ORDER = "UT-8AA9F6D36694"
REPORT = "UT-43E9BAC04DDA"
TASKS = (ORDER, REPORT)
START = "imaging_queue"
PROFILES = tuple(range(1, 7))


def plan(p):
    if type(p) is not int or p not in PROFILES:
        raise ValueError("imaging_profile")
    series = f"ZIM{p}"

    def key(kind, n):
        return series + "-" + kind + fingerprint([VERSION, p, kind, n])[:5].upper()

    def clock(offset):
        return (datetime(2025, p + 2, 12 + p, 23, 43) + timedelta(minutes=offset)).strftime("%Y-%m-%d %H:%M")

    rows = []
    # Two examinations ordered together, at the end of the hospital day.
    for i, (patient, o, s, offset) in enumerate(
        ((1, 0, 0, -1440), (1, 1, 0, 0), (1, 1, 1, 0), (2, 2, 0, 0), (1, 3, 0, 1440))
    ):
        done = i != 4
        rows.append(
            dict(
                patient=key("P", patient),
                title="Synthetic " + series,
                order=key("O", o),
                line=key("L", i),
                study=key("S", s),
                requester=key("D", 0),
                state="done" if done else "requested",
                ordered=clock(offset),
                number=key("R", i) if done else None,
                reader=key("D", 1 + i % 2) if done else None,
                text=key("T", i) if done else None,
                reported=clock(offset + 30) if done else None,
            )
        )
    for k, n in dict(patient=2, order=4, line=5, study=2, reader=2, number=4, text=4).items():
        if len({r[k] for r in rows if r[k] is not None}) != n:
            raise ValueError("imaging_key_collision")
    if rows[0]["requester"] in {r["reader"] for r in rows}:
        raise ValueError("imaging_reader_collision")
    target = rows[1 + p % 2]
    return dict(
        site=site("gnuhealth", p),
        profile=p,
        version=VERSION,
        series=series,
        target={k: target[k] for k in ("patient", "order", "study")},
        rows=sorted(rows, key=lambda r: r["line"]),
    )


def query(task, p):
    data = plan(p)
    keys = {ORDER: ("order",), REPORT: ("patient", "order", "study")}[task]
    return dict(series=data["series"], **{k: data["target"][k] for k in keys})


def instruction(task, p):
    q = query(task, p)
    head = BASIS + " 仅提交一个 JSON 对象。"
    if task == ORDER:
        return head + (
            f"请在 Medical Imaging Requests 核对申请 {q['order']} 的所有申请行。"
            "order 填 Order，patient 填患者 PUID，lines 为逐行对象数组，顺序不限。"
            "每行包括 line（Order line）、study（Study 显示的项目代码）和 state（该行原生状态，小写英文）。"
            "不要把同一患者不同时点的申请合并，不要用报告状态代替申请行状态。"
        )
    return head + (
        f"请在 Medical Imaging Results 核对患者 {q['patient']} 的 Order {q['order']} 中 Study {q['study']} 对应的报告。"
        "从 Request Info 回看申请行。patient 填患者 PUID，order 填 Order，line 填 Order line，study 填项目代码，"
        "ordered 填申请时间，number 填报告 Number，reader 填 Evaluated by 的人员代码，"
        "text 填 Interpretation / Report 原文，reported 填报告时间。不能使用同单另一项或同名患者的报告。"
    )


def stage(task, p):
    return dict(role=ROLE, instruction=instruction(task, p))


def check_stage(task, p, observed, *, start):
    if start != START or stage(task, p) != observed:
        raise ValueError("imaging_stage")
    return fingerprint(observed)


def witness(p, rows):
    data = plan(p)
    if fingerprint(sorted(rows, key=lambda r: r["line"])) != fingerprint(data["rows"]):
        raise ValueError("imaging_distinct_links")
    return fingerprint(data)
