"""A sealed patient register with independent creation and modification times."""

import json
from datetime import datetime, timedelta
from hashlib import sha256

VERSION = "paired-registration-v1"
PATIENT = "UT-702CA3EB4BD6"
TASKS = (PATIENT,)
ROLE = "doctor"
START = "patient_list"
BASIS = (
    "医生只读核对登记报表。时间均按东八区（UTC+08:00）自然日。"
    "以 Patient 患者档案的创建时间为准，不使用人员记录的创建时间、最后修改时间或就诊时间。"
)
FORMAT = "%Y-%m-%d %H:%M:%S"


def _digest(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _start(profile):
    if type(profile) is not int or profile not in range(1, 7):
        raise ValueError("registration_profile")
    return datetime(2025, profile + 2, 8 + profile)


def query(task, profile):
    if task != PATIENT:
        raise ValueError("registration_task")
    start = _start(profile)
    return dict(
        start=start.date().isoformat(),
        through=(start + timedelta(days=1)).date().isoformat(),
        name="Enroll" + _digest([VERSION, profile, "cohort"])[:5].upper(),
    )


def events(profile):
    start = _start(profile)
    label = query(PATIENT, profile)["name"]
    # Both genders occur on each reporting day. Record numbers never
    # encode group, eligibility, sort order or registration date.
    before = -86400 * 7
    after = 86400 * 2
    stamps = [before, 0, 46000, 86670, after - 1, after]
    stamps.extend((52600, 114000, 125300, 7100)[: 1 + (profile - 1) % 4])
    rows = []
    for i, t in enumerate(stamps):
        code = "RG" + _digest([VERSION, profile, "patient", i])[:7].upper()
        birth = datetime(1962 + (i * 3 + profile) % 38, 2 + i, 1 + profile)
        updated = 18000 if t == before else t
        rows.append(
            dict(
                patient=code,
                name=label,
                birthday=birth.date().isoformat(),
                gender="FM"[(i + profile + int(i >= 6 and profile > 4)) % 2],
                created=(start + timedelta(seconds=t)).strftime(FORMAT),
                modified=(start + timedelta(seconds=updated)).strftime(FORMAT),
            )
        )
    return sorted(rows, key=lambda r: r["patient"])


def plan(profile):
    return dict(profile=profile, version=VERSION, query=query(PATIENT, profile), events=events(profile))


def witness(profile, observed):
    expected = plan(profile)
    if type(observed) is not list or _digest(sorted(observed, key=lambda r: r["patient"])) != _digest(
        expected["events"]
    ):
        raise ValueError("registration_events")
    return _digest(expected)


def instruction(task, profile):
    q = query(task, profile)
    return BASIS + (
        f"从患者列表开始，限同名队列 {q['name']}。仅统计 {q['start']} 至 {q['through']}（含首尾）"
        "新建的有效患者档案，按日及登记性别分组。同名不同号分开统计，旧档期间仅更新不计。"
        "核对 GNU Health 列表记录的 View Logs 中 Created at，或在 Marley 通过列表视图选择器切换到 Report，"
        "核对 Created On 列。只交一个 JSON 对象，start 和 through 为题给首尾日，"
        "rows 为非空分组数组，每组只含 day（YYYY-MM-DD）、gender（女 F、男 M）和 count（正整数）。"
        "total 为全部分组合计的整数。不交个人明细或解释，不增改记录或切换身份。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if observed != stage(task, profile) or start != START:
        raise ValueError("registration_stage")
    return _digest(observed)
