"""Existing-account fork of intake. No creation in this cohort.

The three credential numbers and patient numbers are fictional. They use
one agreed identifier type, the native Tax Code in OpenHospital and the
unique UID in a Marley deployment designating UID as that same type.
"""

from __future__ import annotations

import json
from hashlib import sha256

VERSION = "intake-existing-tax-v1"
ROLE = "intake_reader"
START = "candidate_list"
TASK = "UT-6DABE8F74BE6"
TASKS = (TASK,)
BASIS = (
    "你在登记核验岗。两款系统的演练院区都用个人税号作为唯一身份证件号"
    "（Tax Number ID 或 Identification Number / UID）。名单按姓名预筛，仅列有效档案。"
    "只读核对，不得新建、保存、合并、导出或变更账号。"
)


def seal(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def events(profile):
    if type(profile) is not int or profile not in range(1, 7):
        raise ValueError("intake_profile")

    def token(k):
        return int(seal([VERSION, profile, k])[:10], 16)

    name = "Case " + seal([VERSION, profile, "name"])[:6].upper()
    tax = "TX" + str(100000 + token("letter") % 900000)
    codes = [str(10000 + token("code" + str(i)) % 90000) for i in range(3)]
    if len(set(codes)) != 3:
        raise ValueError("intake_code")
    # The ordering by tax suffix, ordering by chart number and queue order
    # have no semantic meaning. Patient numbers are the same on both desks.
    return [
        dict(
            code=code,
            name=name,
            credential=tax + str((token("end") + i * 3) % 10),
            active=i < 2,
            birthDate=f"198{profile}-03-15",
            telephone="100000" + str(10000 + token("ph" + str(i)) % 90000),
        )
        for i, code in enumerate(codes)
    ]


def plan(profile):
    return dict(version=VERSION, profile=profile, type="tax", events=events(profile))


def witness(profile, observed):
    expected = plan(profile)

    def ordered(rows):
        return sorted(map(seal, rows))

    if type(observed) is not list or ordered(expected["events"]) != ordered(observed):
        raise ValueError("intake_identity_set")
    return seal(expected)


def query(task, profile):
    if task != TASK:
        raise ValueError("intake_task")
    rows = events(profile)
    # Across profiles, balance the successful answer between low and high IDs.
    row = sorted(rows[:2], key=lambda r: r["code"])[(1, 0, 1, 1, 0, 0)[profile - 1]]
    return {"name": row["name"], "credential": row["credential"]}


def instruction(task, profile):
    q = query(task, profile)
    return (
        BASIS + f"受理 {q['name']} 的登记，核对税号 {q['credential']}。查阅两份有效同名档案，"
        "完全匹配时交接原档号，否则应转交新建。只提交以下字段组成的 JSON 对象。"
        "kind 固定为 tax，suffix 为本次证件后四位字符串，decision 为 reuse 或 create，"
        "code 是要复用的档案号，excluded 是排除的另一有效同名档案号（均为界面上的五位数字字符串，转新建时这两项填空串），"
        "matches 为证件完全匹配的有效档案数（整数）。不提交完整证件号或其他资料。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if start != START or observed != stage(task, profile):
        raise ValueError("intake_stage")
    return seal(observed)
