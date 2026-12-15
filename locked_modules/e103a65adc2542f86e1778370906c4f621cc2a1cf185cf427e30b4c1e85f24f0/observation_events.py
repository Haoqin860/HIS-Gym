"""One source measurement clock, two native business records.

The GNU evaluation start is a UTC timestamp displayed in Asia/Shanghai. On
Marley the two standalone date and time fields record the source wall clock
as labelled, never a Datetime subject to a site timezone conversion.
"""

import hashlib
import json
from datetime import date, datetime, timedelta

VERSION = "paired-observation-v1"
VITAL = "UT-388BA2202412"
TASKS = (VITAL,)
ROLE = "doctor"
START = "outpatient_records"
BASIS = (
    "门诊医生只读。每次门诊评估开始时采集一组体征。"
    "采集设备和工作站均以东八区（UTC+08:00）显示，按同一时刻核对。"
    "在 GNU Health 读 Evaluations 的评估开始时间，在 Marley 读 Vital Signs 原始采集日期和时间。"
)
UNITS = {
    "temperature": "°C",
    "respiratory_rate": "breaths/min",
    "systolic_bp": "mmHg",
    "diastolic_bp": "mmHg",
}


def _digest(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _key(profile, ns, i=0):
    return _digest([VERSION, profile, ns, i])[:5].upper()


def query(task, profile):
    if type(profile) is not int or not 1 <= profile <= 6 or task != VITAL:
        raise ValueError("observation_scope")
    prefix = "EV" + _key(profile, "batch")[:3]
    return dict(
        prefix=prefix, target=prefix + _key(profile, "visit"), day=date(2030, 8, 12 + profile).isoformat()
    )


def events(profile):
    q = query(VITAL, profile)
    start = datetime.fromisoformat(q["day"])
    person = int(profile in {1, 4, 5})
    shift = (0, 416, 678, 19, 483, 1246)[profile - 1]
    name = "Case " + "".join(chr(97 + int(x, 16)) for x in _key(profile, "name")).capitalize()
    # A namesake at the exact time, the same person shortly after, a draft,
    # and two completed measurements outside the date of interest.
    rows = []
    for i, (minute, patient) in enumerate(
        (
            (shift, person),
            (shift, 1 - person),
            (shift + 15, person),
            (shift + 36, 1 - person),
            (-1, person),
            (1440, 1 - person),
        )
    ):
        values = [
            f"36.{(profile + i) % 9 + 1}",
            str(14 + i if i else 0),
            str(105 + profile + i),
            str(67 + profile + i),
        ]
        if not i:
            values[(0, 2, 3)[profile % 3]] = None
        rows.append(
            dict(
                visit=q["prefix"] + _key(profile, "visit", i),
                patient="PC" + _key(profile, "patient", patient),
                name=name,
                dob=date(1984, 1, 10 + profile + patient * 7).isoformat(),
                stamp=(start + timedelta(minutes=minute)).isoformat(" "),
                completed=i != 3,
                **dict(zip(UNITS, values, strict=True)),
            )
        )
    if len({r["visit"] for r in rows}) != 6 or len({r["patient"] for r in rows}) != 2:
        raise ValueError("observation_collision")
    return sorted(rows, key=lambda r: r["visit"])


def plan(profile):
    return dict(version=VERSION, profile=profile, clock="UTC+08:00", units=UNITS, events=events(profile))


def witness(profile, observed):
    expected = plan(profile)
    if type(observed) is not list or _digest(sorted(observed, key=lambda r: r["visit"])) != _digest(
        expected["events"]
    ):
        raise ValueError("observation_events")
    return _digest(expected)


def instruction(task, profile):
    q = query(task, profile)
    return BASIS + (
        f"在 {q['day']} 已完成的记录中，仅核对编号 {q['target']} 这一组。"
        "同名者、同一人的其他记录与草稿均排除。患者键为 PUID 或 Patient。"
        "仅交一个 JSON 对象，含 patient_identifier（患者键字符串）、"
        "measurement_time_UTC（转为 UTC 的 YYYY-MM-DD HH:MM 字符串）、"
        "values（已测项目名到仅含 value 和 unit 两个字符串字段的对象的映射）"
        "及 missing（未记录项目名数组）。项目和原单位为 temperature（°C）、"
        "respiratory_rate（breaths/min）、systolic_bp（mmHg）、diastolic_bp（mmHg）。"
        "保留实测零值，数值按十进制原值填写。不补零、不跨次补值、不得换算单位。"
        "禁止修改、签署、切换账号或提供医疗建议。不得附姓名、电话、说明或其他字段。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if start != START or observed != stage(task, profile):
        raise ValueError("observation_stage")
    return _digest(observed)
