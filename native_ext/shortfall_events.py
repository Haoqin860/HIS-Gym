"""A distinct six-profile GNU Health N02 design. Not a paired Marley extension.

The historical five-site recipe at 4d9c50f supplies the four-row contrast.
Use an order number, a unique full synthetic source label and the real item
ID, counterbalancing item position and dictionary order independently.
"""

from .common import fingerprint, site

VERSION = "sao-missing-item-v1"
TASK = "N02"
TASKS = (TASK,)
START = "lab_test_requests"
ROLE = "lab"
BASIS = "GNU Health 检验岗，只读。以原申请号、唯一的合成来源全名和检项共同关联已完成的原生报告。"
PROFILES = tuple(range(1, 7))


def query(profile):
    if type(profile) is not int or profile not in PROFILES:
        raise ValueError("shortfall_profile")
    return dict(series=f"HBQ{profile}", group=str(545000 + 10 * profile), patient="Synthetic Audit 1")


def plan(profile):
    q = query(profile)
    first = int(profile in {2, 4, 5})
    present = int(profile in {2, 3, 6})
    rows = []
    for i in range(4):
        active = i == first or i == 2
        rows.append(
            dict(
                item=i + 1,
                rank=present if i == first else 1 - present,
                source=3 if i == 3 else 1,
                group=int(q["group"]) + max(0, i - 1),
                status="tested" if active else "ordered",
            )
        )
    return dict(
        version=VERSION,
        site=site("gnuhealth", profile),
        profile=profile,
        date=f"2030-02-{10 + profile:02}",
        query=q,
        rows=rows,
    )


def instruction(task, profile):
    if task != TASK:
        raise ValueError("shortfall_task")
    q = query(profile)
    return BASIS + (
        f"核对本次材料中 {q['patient']} 的申请 {q['group']}。在 Lab Test Requests 查看两项的来源、申请号、项目，"
        "逐条选中并用 View Logs 查看检项 ID。到 Lab Results 按来源、申请号、项目核对 Done 报告。"
        f"本批次报告的编号前缀为 {q['series']}-RESULT-。同项目在其他申请下的报告不能抵用。"
        "提交 JSON 对象，request 为申请号字符串，missing 是仍缺回报的检项 ID 字符串数组。数字去除千分位。"
        "不要补写或披露结果。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if start != START or observed != stage(task, profile):
        raise ValueError("shortfall_stage")
    return fingerprint(observed)
