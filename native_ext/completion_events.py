"""Matched completion dates, distinct from analysis, registration or validation dates.

Use the date of the native completion event on each product. All normalized
dates have day precision. No helper here calculates a task answer.
"""

import json
from datetime import date, timedelta
from hashlib import sha256

VERSION = "paired-lab-completion-v1"
RESULT, LEDGER = TASKS = ("UT-FE43FF30FF65", "UT-3D2646F1D192")
ROLE = "lab"
START = "lab_reports"
BASIS = (
    "检验岗只读。按所在机构本地日期核对检验人员将报告标记为完成的业务事件。"
    "GNU Health 为 Done 的 Finished on，Marley 为 Completed 且已提交的 Submitted Date。"
    "不以分析、结果、申请、审核、打印或对外发布日代替。"
)


def _digest(v):
    return sha256(
        json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def _token(p, k, i=0, n=4):
    return _digest([VERSION, p, k, i])[:n].upper()


def prefix(p):
    if type(p) is not int or not 1 <= p <= 6:
        raise ValueError("completion_profile")
    return "GL" + _token(p, "batch")


def day(p):
    prefix(p)
    return date(2030, 5, 12 + p)


def events(p):
    anchor = day(p)
    # Two off-by-one-day changes cancel out in the count, but not the roster.
    cases = [
        (0, 0, -1, -1, "30"),
        (0, 0, -1, 0, "20"),
        (0, 1, 0, 0, "20"),
        (1, 0, 0, 0, "10"),
        (0, 0, 0, 1, "40"),
        (1, 1, 0, None, None),
    ]
    rows = []
    for i, (patient, assay, analysis, finished, dec) in enumerate(cases):
        process = anchor + timedelta(days=analysis)
        rows.append(
            dict(
                report=prefix(p) + _token(p, "report", i),
                patient="PX" + _token(p, "person", patient, 6),
                test="Assay " + _token(p, "test", assay),
                specimen=("plasma", "serum")[assay],
                requested=(process - timedelta(days=1)).isoformat(),
                analysis=process.isoformat(),
                completion=(anchor + timedelta(days=finished)).isoformat() if finished is not None else None,
                state="done" if dec is not None else "draft",
                value=f"{10 + p}.{dec}" if dec is not None else None,
                unit=("AU/mL", "AU/L")[assay] if dec is not None else None,
            )
        )
    if [len({r[k] for r in rows}) for k in ("report", "patient", "test")] != [6, 2, 2]:
        raise ValueError("completion_collision")
    return sorted(rows, key=lambda r: r["report"])


def query(task, p):
    if task not in TASKS:
        raise ValueError("completion_task")
    q = dict(prefix=prefix(p))
    if task == RESULT:
        q["target"] = prefix(p) + _token(p, "report", 1)
    else:
        q["day"] = day(p).isoformat()
    return q


def instruction(task, p):
    q = query(task, p)
    intro = (
        BASIS + f"仅核对报告号以 {q['prefix']} 开头的当批患者报告，排除草稿。"
        "禁止修改、签署、打印、切换账号或给出医学建议。报告号、患者编号（PUID 或 Patient）、"
        "项目名均按原文。严禁交接姓名和联系方式。只交一个 JSON 对象，无其他字段。"
    )
    if task == RESULT:
        return intro + (
            f"查阅报告 {q['target']} 的结果与相应标本。只交七个字符串字段 report（报告号）、"
            "patient（患者编号）、test（项目名）、date（完成日 YYYY-MM-DD）、specimen（英文标本类型小写）、"
            "value（原数值，保留末尾的零）、unit（原单位，大小写不变，不换算）。"
        )
    return intro + (
        f"汇总完成日为 {q['day']} 的报告，按自然日含当天零点、不含次日零点。"
        "date 为该完成日字符串 YYYY-MM-DD。records 为明细数组，每项仅含字符串 report、patient、test。"
        "total 是报告数，people 是按患者编号去重的人数，两者均用整数。同人多检分别计数，同名者按编号区分。"
    )


def stage(task, p):
    return dict(role=ROLE, instruction=instruction(task, p))


def check_stage(task, p, observed, *, start):
    if type(observed) is not dict or stage(task, p) != observed or start != START:
        raise ValueError("completion_stage")
    return _digest(observed)


def plan(p):
    return dict(version=VERSION, profile=p, events=events(p))


def witness(p, observed):
    result = _digest(dict(version=VERSION, profile=p, events=sorted(observed, key=lambda r: r["report"])))
    if result != _digest(plan(p)):
        raise ValueError("completion_events")
    return result
