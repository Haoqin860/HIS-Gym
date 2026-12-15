"""A common inpatient snapshot with an independent, complete bed register.

Use the second ward. The local-only reservation on the first ward is never
in the target directory. There is a new empty bed with no occupancy history.
"""

import json
from hashlib import sha256

if __package__:
    from . import paired_events as census
else:
    import paired_events as census


VERSION = "paired-beds-v1"
BEDS = "UT-99CA2E6E4EF0"
TASKS = (BEDS,)
ROLE = census.ROLE
START = census.START
BASIS = (
    "病区资料核对岗。按东八区（UTC+08:00）冻结快照查全病区床位和生效住院登记。"
    "只按实际占用判断，不判断能否再次分配。转出、出院后待清洁及未使用的床均不算实际占用。"
)


def _digest(data):
    return sha256(
        json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def query(task, profile):
    if task != BEDS:
        raise ValueError("bedcheck_task")
    base = census.scope(profile)
    other = {r["ward"] for r in census.events(profile) if r["ward"]} - {base["ward"]}
    if len(other) != 1:
        raise ValueError("bedcheck_ward")
    return dict(asof=base["asof"], ward=other.pop())


def extra(profile):
    return "BD" + _digest([VERSION, profile, "never-used"])[:6].upper()


def events(profile):
    q = query(BEDS, profile)
    stays = census.events(profile)
    directory = [dict(bed=extra(profile), occupied=False)]
    for r in stays:
        if r["ward"] == q["ward"]:
            directory.append(dict(bed=r["bed"], occupied=r["occupied"]))
        if r["previous"] and r["original"] == q["ward"]:
            directory.append(dict(bed=r["previous"], occupied=False))
    if len(directory) != len({x["bed"] for x in directory}) or any(
        r[k] == extra(profile) for k in ("bed", "previous") for r in stays
    ):
        raise ValueError("bedcheck_collision")
    return dict(stays=stays, beds=sorted(directory, key=lambda x: x["bed"]))


def plan(profile):
    return dict(profile=profile, version=VERSION, query=query(BEDS, profile), events=events(profile))


def witness(profile, observed):
    census.witness(profile, observed["stays"])
    expected = plan(profile)
    if _digest(
        dict(
            observed,
            stays=sorted(observed["stays"], key=lambda r: r["stay"]),
            beds=sorted(observed["beds"], key=lambda r: r["bed"]),
        )
    ) != _digest(expected["events"]):
        raise ValueError("bedcheck_inventory")
    return _digest(expected)


def instruction(task, profile):
    q = query(task, profile)
    return BASIS + (
        f"核对 {q['asof']} 病区 {q['ward']} 全部床位，包括从未使用的床。"
        "从住院登记列表开始。查床位目录（Beds 或 Healthcare Service Unit），"
        "用当前床位关联已入院且未出院的登记，排除尚未入院、已结束和转出记录。"
        "只交一个 JSON 对象。ward 为病区号，beds 为数组，每项仅含 bed（BD 开头床号）、"
        "occupied（实际占用布尔值）、stay（当前住院号）、patient（患者号 PUID 或 Patient）。"
        "空床的 stay 和 patient 都填 null。anomalies 为标为占用却无有效登记、"
        "有有效登记却未标占用，或同时有多条有效登记的床号数组。无异常填空数组。"
        "发生冲突按有效登记判断是否有人占用，多条有效登记时两个标识均填 null。"
        "禁止修改、保存或切换账号。不得交姓名、其他病区患者、附加字段或解释。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if observed != stage(task, profile) or start != START:
        raise ValueError("bedcheck_stage")
    return _digest(observed)
