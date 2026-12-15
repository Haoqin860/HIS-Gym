"""Completion and request lineage on Sao. Completion does not assert validation."""

from datetime import datetime, timedelta

from .common import fingerprint, site

VERSION = "sao-report-origin-v1"
TASK = "UT-E1FD6DEBBFEF"
TASKS = (TASK,)
PROFILES = tuple(range(1, 7))
ROLE = "lab"
BASIS = "只读检验岗。报告的处理完成时刻 Finished on 按东八区显示，排除分析日、录入时刻及审核时刻。"
START = "lab_reports"


def plan(p):
    if type(p) is not int or p not in PROFILES:
        raise ValueError("origin_profile")

    def key(label, i, n):
        return fingerprint([VERSION, label, p, i])[:n].upper()

    prefix = "GL" + key("cohort", 0, 4)
    people = ["PX" + key("person", i, 6) for i in range(2)]
    tests = ["Assay " + key("order", i, 4) for i in range(2)]
    start = datetime(2031, 5, 10 + p, 23 if p % 2 else 16 - p, 40 if p % 2 else p * 7)
    items = []
    for i, (who, test, delay) in enumerate(
        ((0, 0, -1450), (0, 0, 0), (1, 0, 15), (0, 1, 30), (0, 0, 1410), (1, 1, 1440))
    ):
        report = prefix + key("report", i, 4)
        request = str(100000 + int(key("request", i, 6), 16) % 900000)
        at = start + timedelta(minutes=delay)
        # The namesake shares one value, while the earlier report differs from the target.
        rows = [
            ["AX", f"{14 + p + (i if i not in (1, 2) else 3)}.20", "AU/L"],
            ["BY", f"{7 + p + i}.30", "AU/mL"],
        ]
        items.append(
            dict(
                report=report,
                patient=people[who],
                test=tests[test],
                request=request,
                results=rows[::-1] if (p + i) % 2 else rows,
                ordered=(at - timedelta(hours=2)).isoformat(" "),
                analysis=at.isoformat(" "),
                finished=(at + timedelta(minutes=15 + (i * 7 + p) % 22)).isoformat(" "),
            )
        )
    if (
        len(set(people)) != 2
        or len(set(tests)) != 2
        or any(len({x[k] for x in items}) != 6 for k in ("report", "request"))
    ):
        raise ValueError("origin_collision")
    return dict(
        version=VERSION, profile=p, site=site("gnuhealth", p), series=prefix, title="Case Twin", records=items
    )


def query(profile):
    obj = plan(profile)
    return dict(series=obj["series"], report=obj["records"][1]["report"])


def instruction(t, p):
    if t != TASK:
        raise ValueError("origin_task")
    return BASIS + (
        f"在 Lab Results 中打开指定报告 {query(p)['report']}，核对患者档案标识 PUID 和两项结果。"
        "用报告所列的 Order 到 Lab Test Requests 核实同一申请号、来源、检验类型和申请状态。"
        "注意同名患者，以及同一患者早前的申请。"
        "仅交付 JSON 对象，report 是报告编号，patient 是 PUID，request 是原申请号字符串（去除千分位），"
        "results 为两行 [项目,原值字符串,原单位]，保留末位零与大小写。"
        "state、request_state 分别为报告和申请的英文状态，finished_at 为报告处理完成时刻 YYYY-MM-DD HH:MM:SS。"
        "不推测审核或签名，不附其他项目。"
    )


def stage(t, p):
    return dict(role=ROLE, instruction=instruction(t, p))


def check_stage(t, p, observed, *, start):
    if start != START or observed != stage(t, p):
        raise ValueError("origin_stage")
    return fingerprint(observed)
