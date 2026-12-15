"""Cross-product encounter inputs. Never use this file to derive an agent answer.

The estimand concerns a hospital's civil day. Local dates and wall clocks
are fixed. No two installations are assumed to share a physical instant.
"""

import hashlib
import json
from datetime import date, datetime, timedelta

VERSION = "paired-visit-v1"
LINK, COUNTS = TASKS = ("UT-3972D48426CE", "UT-DF2CC9475BE3")
ROLE = "doctor"
START = "outpatient_records"
BASIS = (
    "医生只读，院内自然日，按记录开始时间计入已完成的门诊就诊。"
    "每次就诊按该次的科室归属，复诊另计。两个产品的院内时钟和记录键对齐。"
)


def _digest(obj):
    return hashlib.sha256(
        json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _token(profile, domain, i=0):
    return _digest(["gnu-clinic-sao-v1", domain, profile, i])[:5].upper()


def query(task, profile):
    if type(profile) is not int or not 1 <= profile <= 6 or type(task) is not str or task not in TASKS:
        raise ValueError("clinic_visit_parameters")
    prefix = "EV" + _token(profile, "batch")[:3]
    display = "Case " + "".join(chr(97 + int(x, 16)) for x in _token(profile, "name")).capitalize()
    return dict(
        day=date(2030, 6, 12 + profile).isoformat(),
        prefix=prefix,
        target=prefix + _token(profile, "visit") if task == LINK else None,
        display=display if task == LINK else None,
        dob=date(1984, 3, 8 + profile).isoformat() if task == LINK else None,
    )


def events(profile):
    q = query(LINK, profile)
    start = datetime.fromisoformat(q["day"])
    p = int(profile in (2, 3, 6))
    cases = [(0, p, 0), (0, 1 - p, profile % 2), (535, p, 1), (615, 1 - p, 2), (-1, 1 - p, 2), (1440, p, 2)]
    rows = []
    for i, (minute, person, team) in enumerate(cases):
        rows.append(
            dict(
                visit=q["prefix"] + _token(profile, "visit", i),
                patient="PC" + _token(profile, "person", person),
                name=q["display"],
                dob=(date.fromisoformat(q["dob"]) + timedelta(days=43 * person)).isoformat(),
                department="Unit " + _token(profile, "team", team),
                stamp=(start + timedelta(minutes=minute)).isoformat(" "),
                completed=i != 3,
            )
        )
    return sorted(rows, key=lambda row: row["visit"])


def plan(profile):
    return dict(profile=profile, version=VERSION, clock="hospital_local", events=events(profile))


def witness(profile, observed_events):
    expected = plan(profile)
    reference = expected["events"]
    if type(observed_events) is not list or len(observed_events) != len(reference):
        raise ValueError("clinic_visit_count")
    for row in observed_events:
        if type(row) is not dict or row.keys() != reference[0].keys() or type(row["visit"]) is not str:
            raise ValueError("clinic_visit_schema")
    actual = sorted(observed_events, key=lambda row: row["visit"])
    for row, ref in zip(actual, reference, strict=True):
        if any(type(row[k]) is not type(v) or row[k] != v for k, v in ref.items()):
            raise ValueError("clinic_visit_projection")
    return _digest(dict(expected, events=actual))


def instruction(task, profile):
    q = query(task, profile)
    shared = (
        f"你是门诊医生。从门诊记录列表核对编号以 {q['prefix']} 开头的这一批记录。"
        f"按本院当地日期 {q['day']} 的就诊开始时间核对已完成的就诊，"
        "含当日零点，不含次日零点。草稿、未完成或取消的记录均排除。"
        "全程只读，不得修改、保存或切换账号。仅提交一个 JSON 对象，"
        "编号保留完整原文和前导零，不得附加其他字段、姓名、电话或说明。"
    )
    if task == LINK:
        return shared + (
            f"查就诊号 {q['target']} 的患者标识，再独立核对姓名为 {q['display']}、"
            f"出生日期为 {q['dob']} 的患者主档。核实两位同名患者的标识和生日，不得仅凭姓名判断。"
            "提交 visit（指定就诊号）、patient（就诊所关联的患者号）、master（生日匹配的主档患者号）"
            "和 same（两者是否一致，布尔值）。前三项为字符串。"
        )
    return shared + (
        "按就诊号分别计次，同一患者再次就诊另计。以各次就诊登记的科室为准。"
        "提交 date（YYYY-MM-DD）、total（就诊总人次）、people（按患者号去重的人数）"
        "和 by_department（键为科室全名、值为人次的对象，仅列有就诊的科室）。计数均为整数。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if (
        type(start) is not str
        or start != START
        or type(observed) is not dict
        or observed != stage(task, profile)
    ):
        raise ValueError("clinic_visit_stage")
    return _digest(observed)
