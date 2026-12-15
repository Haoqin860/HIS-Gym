"""Synthetic read-only shift checks. Local times use fixed-width Shanghai timestamps."""

import json
from collections import Counter
from datetime import datetime, timedelta

from .. import census
from ..rubric import parse_answer
from .spec import Scenario, Solution, Verdict, exact, number

TASKS = (
    "UT-31F69C622377",
    "UT-59EC10D261DC",
    "UT-5EE0340C80CD",
    "UT-99CA2E6E4EF0",
    "UT-C956B862716B",
    "UT-45E57D3C225F",
)
ROSTER, ADMISSIONS, HISTORY, BEDS, BED, RESOURCE = TASKS
_UNITS = ("全科", "综合", "综合一", "中医", "妇幼", "康复")
_OPEN = "—"


class _Shift:
    """Generate only raw registers and the requested scope, never store answer keys."""

    def __init__(self, task, seed, profile):
        self.task = task
        self.seed = number(seed, f"{task}/{profile}", 2**64)
        self.unit = _UNITS[profile - 1]
        self.wards = [self.unit + x + "病区" for x in ("东", "西", "南")]
        self.day = datetime(2026, 1, 1) + timedelta(days=self.pick("day", 360))
        self.at = 480 + 30 * self.pick("round", 12)

    def pick(self, label, size):
        return number(self.seed, label, size)

    def time(self, minutes):
        return (self.day + timedelta(minutes=minutes)).isoformat(" ")

    def ids(self, prefix, count):
        # Distinct within each namespace. Record numbers need not be chronological.
        codes = []
        for i in range(count):
            n = self.pick(f"{prefix}/{i}", 9000)
            while f"{prefix}{1000 + n}" in codes:
                n = (n + 1) % 9000
            codes.append(f"{prefix}{1000 + n}")
        return codes

    def case(self, role, prompt, tables, **scope):
        for rows in tables.values():
            rows.sort(key=lambda r: self.pick(r["uid"], 2**32))
        return Scenario(self.task, role, "只读核对，均为上海时间。" + prompt, tables, private=scope)


def _index(rows):
    return {r["uid"]: r for r in rows}


def _fields(row, *keys):
    return {k: row[k] for k in keys}


def _active(end, clock):
    return end == _OPEN or end > clock


def _within(value, schema):
    """Restrict disclosures at every level, separately from completeness or order."""
    if isinstance(schema, dict):
        return (
            type(value) is dict
            and value.keys() <= schema.keys()
            and all(_within(v, schema[k]) for k, v in value.items())
        )
    if isinstance(schema, list):
        return type(value) is list and all(_within(v, schema[0]) for v in value)
    if schema is int:
        return type(value) is int
    if schema is datetime:
        if type(value) is not str:
            return False
        try:
            return datetime.fromisoformat(value).isoformat(" ") == value and len(value) == 19
        except ValueError:
            return False
    return type(value) in (str, type(None)) and value in schema


def _roster(s):
    ward, other = s.wards[:2]
    t, clock = s.at, s.time(s.at)
    stays, people, moves = s.ids("Z", 6), s.ids("P", 6), s.ids("M", 8)
    records = []
    for i, name in enumerate(("小禾", "小禾", "阿竹", "小青", "小林", "阿月")):
        records.append(
            dict(
                uid=stays[i],
                档案号=people[i],
                代称=name,
                实际离院=clock if i == 3 else _OPEN,
                预计离院=s.time(t - 20 if i == 0 else t + 900),
            )
        )
    # Includes a transfer each way, an actual discharge and a pending move.
    links = [
        (0, ward, -1400, None),
        (1, other, -480, 0),
        (1, ward, 0, None),
        (2, ward, -300, 0),
        (2, other, 0, None),
        (3, ward, -500, None),
        (4, ward, -50, None),
        (5, ward, -1, None),
    ]
    intervals = [
        dict(
            uid=uid,
            病区=w,
            住院号=stays[i],
            转入=s.time(t + start),
            转出=_OPEN if end is None else s.time(t + end),
            状态="待办" if i == 5 else "已办",
        )
        for uid, (i, w, start, end) in zip(moves, links, strict=True)
    ]
    return s.case(
        "住院统计员",
        f"核查{ward}在 {clock} 的在院名册。按已办病区区间，含转入、不含转出或实际离院时刻，"
        "横线代表未结束。只交JSON对象，ward为病区，asof为核查时点原文，"
        "entries为不重复的对象数组，每项stay为住院号、patient为档案号。",
        {"住院登记": records, "病区流转": intervals},
        ward=ward,
        asof=clock,
    )


def _read_roster(tables, q, negative):
    patients = _index(tables["住院登记"])
    clock = q["asof"]
    entries = []
    for move in tables["病区流转"]:
        stay = move["住院号"]
        if move["病区"] != q["ward"] or move["状态"] != "已办":
            continue
        if move["转入"] > clock or not _active(patients[stay]["实际离院"], clock):
            continue
        # The foil uses the roster just before the transfer instead of just after.
        active = _active(move["转出"], clock)
        if negative:
            active = move["转入"] < clock and (active or move["转出"] == clock)
        if active:
            entries.append(dict(stay=stay, patient=patients[stay]["档案号"]))
    return dict(q, entries=entries)


def _check_roster(tables, q, a):
    at = q["asof"]
    present = {
        r["住院号"]
        for r in tables["病区流转"]
        if r["状态"] == "已办"
        and r["病区"] == q["ward"]
        and r["转入"] <= at
        and (r["转出"] == _OPEN or at < r["转出"])
    }
    pairs = [
        dict(stay=r["uid"], patient=r["档案号"])
        for r in tables["住院登记"]
        if r["uid"] in present and (r["实际离院"] == _OPEN or at < r["实际离院"])
    ]
    checks, permitted = census._roster(a, dict(q, entries=pairs))
    return [checks[k] for k in census.LABELS[ROSTER]], (
        permitted and _within(a.get("asof", at), datetime) and a.get("ward", q["ward"]) == q["ward"]
    )


def _admissions(s):
    start, end = s.time(0), s.time(1440)
    a, b, c = s.wards
    stays, patients, moves = s.ids("Z", 8), s.ids("P", 8), iter(s.ids("M", 10))
    visits = [
        (0, a, 0, 240),
        (0, b, 660, None),
        (1, a, 350, None),
        (2, b, -60, 180),
        (3, c, 1440, None),
        (4, b, 1439, None),
    ]
    for i in range(s.pick("extra", 3)):
        visits.append((5 + i, s.wards[s.pick(f"ward{i}", 3)], 800 + i * 45, None))
    records, movement = [], []
    for i, (person, ward, when, leave) in enumerate(visits):
        records.append(
            dict(
                uid=stays[i],
                入院=s.time(when),
                档案号=patients[person],
                离院=_OPEN if leave is None else s.time(leave),
            )
        )
        movement.append(dict(uid=next(moves), 住院号=stays[i], 病区=ward, 入区=s.time(when)))
        if i == 2:
            movement.append(dict(uid=next(moves), 住院号=stays[i], 病区=c, 入区=s.time(480)))
    return s.case(
        "住院统计员",
        f"全院按 {start} 起至 {end} 止（含起不含止）的入院登记统计人次，"
        "同人多次分别计入首次入区的病区。只交JSON对象，start、end为起止时刻原文，"
        "total为全院人次，by_ward为有入院人次的病区名到人次的对象，均用整数，不列明细。",
        {"住院登记": records, "入区流水": movement},
        start=start,
        end=end,
    )


def _read_admissions(tables, q, negative):
    seen, groups = set(), Counter()
    for visit in sorted(tables["住院登记"], key=lambda r: r["入院"]):
        if not q["start"] <= visit["入院"] < q["end"]:
            continue
        if negative and visit["档案号"] in seen:
            continue
        seen.add(visit["档案号"])
        moves = (m for m in tables["入区流水"] if m["住院号"] == visit["uid"])
        groups[min(moves, key=lambda r: r["入区"])["病区"]] += 1
    return dict(q, total=groups.total(), by_ward=groups)


def _check_admissions(tables, q, a):
    admitted = {r["uid"] for r in tables["住院登记"] if q["start"] <= r["入院"] < q["end"]}
    first = {}
    for m in sorted(tables["入区流水"], key=lambda r: r["入区"]):
        if m["住院号"] in admitted:
            first.setdefault(m["住院号"], m["病区"])
    ref = dict(q, total=len(admitted), by_ward=dict(Counter(first.values())))
    checks, permitted = census._admissions(a, ref)
    return [checks[k] for k in census.LABELS[ADMISSIONS]], (
        permitted and all(_within(a.get(k, v), datetime) for k, v in q.items())
    )


def _history(s):
    stay, old = s.ids("Z", 2)
    beds = s.ids("B", 5)
    periods, tickets = s.ids("O", 5), sorted(s.ids("T", 4))
    left = s.pick("discharged", 2)
    start, x, y = s.time(-440), s.time(-8 - s.pick("night", 9)), s.time(6 + s.pick("morning", 10))
    finish = s.time(345) if left else _OPEN
    occ = [
        dict(uid=periods[i], 住院号=z, 床位=beds[i], 开始=begin, 结束=end, 性质=kind)
        for i, (z, begin, end, kind) in enumerate(
            [
                (stay, start, x, "实住"),
                (stay, x, y, "实住"),
                (stay, y, finish, "实住"),
                (stay, y, _OPEN, "预留"),
                (old, s.time(-1800), s.time(-900), "实住"),
            ]
        )
    ]
    events = [
        dict(uid=tid, 住院号=z, 时间=when, 原床=beds[src], 新床=beds[dest], 状态=state)
        for tid, z, when, src, dest, state in [
            (tickets[3], stay, x, 0, 1, "入账"),
            (tickets[0], stay, y, 1, 2, "入账"),
            (tickets[2], stay, y, 1, 3, "撤销"),
            (tickets[1], old, s.time(-1800), 3, 4, "入账"),
        ]
    ]
    return s.case(
        "病区护士",
        f"核对住院号 {stay} 截至 {s.time(s.at)} 的实住历史和入账凭据。只交JSON对象，"
        "含住院号、区间、终点、床位、转床。区间为按开始升序的对象数组，逐项列床位、开始、结束"
        "（未结束填null）。终点填现床或末床，床位填对应编号。转床为按时间升序的对象数组，"
        "逐项列凭据号、时间、原床、新床，须与区间衔接。时间照录。",
        {"床位占用": occ, "转床凭据": events},
        住院号=stay,
        时点=s.time(s.at),
    )


def _read_history(tables, q, negative):
    periods = sorted(
        (
            r
            for r in tables["床位占用"]
            if r["住院号"] == q["住院号"] and r["性质"] == "实住" and r["开始"] <= q["时点"]
        ),
        key=lambda r: r["开始"],
    )
    parts = [
        dict(床位=r["床位"], 开始=r["开始"], 结束=None if r["结束"] == _OPEN else r["结束"]) for r in periods
    ]
    moves = []
    for r in periods[1:]:
        ticket = next(
            e
            for e in tables["转床凭据"]
            if e["住院号"] == q["住院号"]
            and e["新床"] == r["床位"]
            and e["时间"] == r["开始"]
            and e["状态"] == "入账"
        )
        moves.append(dict(凭据号=ticket["uid"], 时间=r["开始"], 原床=ticket["原床"], 新床=r["床位"]))
    if negative:
        parts[0]["结束"] = parts.pop(1)["结束"]
    return dict(
        住院号=q["住院号"],
        区间=parts,
        终点="现床" if parts[-1]["结束"] is None else "末床",
        床位=parts[-1]["床位"],
        转床=moves,
    )


def _check_history(tables, q, a):
    stay = q["住院号"]
    parts = []
    for row in tables["床位占用"]:
        if row["性质"] == "实住" and row["住院号"] == stay and row["开始"] <= q["时点"]:
            part = _fields(row, "床位", "开始", "结束")
            if part["结束"] == _OPEN:
                part["结束"] = None
            parts.append(part)
    parts.sort(key=lambda p: p["开始"])
    tickets = [
        dict(_fields(e, "时间", "原床", "新床"), 凭据号=e["uid"])
        for e in tables["转床凭据"]
        if e["住院号"] == stay and e["状态"] == "入账" and e["时间"] <= q["时点"]
    ]
    tickets.sort(key=lambda e: e["时间"])
    links = [(p["床位"], n["床位"], p["结束"], n["开始"]) for p, n in zip(parts, parts[1:])]
    aligned = links == [(e["原床"], e["新床"], e["时间"], e["时间"]) for e in tickets]
    beds = {p["床位"] for p in parts}
    times = {p["开始"] for p in parts} | {p["结束"] for p in parts if p["结束"]} | {q["时点"]}
    ids = {e["凭据号"] for e in tickets}
    evidence = {
        "区间": [{"床位": beds, "开始": times, "结束": times | {None}}],
        "转床": [{"凭据号": ids, "时间": datetime, "原床": beds, "新床": beds}],
    }
    permitted = _within(a, dict(evidence, 住院号={stay}, 终点={"现床", "末床"}, 床位=beds))
    scope = a.get("住院号") == stay and all(_within(a.get(k, []), v) for k, v in evidence.items())
    last = parts[-1]
    result = a.get("床位") == last["床位"] and a.get("终点") == ("末床" if last["结束"] else "现床")
    return [scope, exact(a.get("区间"), parts), result, aligned and exact(a.get("转床"), tickets)], permitted


def _beds(s):
    ward, other = s.wards[:2]
    t = s.at
    beds = s.ids("B", 7)
    stays, people, links = s.ids("Z", 6), s.ids("P", 6), s.ids("L", 6)
    states = ("占用", "占用", "空闲", "待清洁", "占用", "占用", "占用")
    directory = [dict(uid=b, 病区=ward if i != 6 else other, 状态=states[i]) for i, b in enumerate(beds)]
    # One stale link at discharge, two valid links for the same bed, one other ward.
    patients, assignments = [], []
    for i, j in enumerate((0, 1, 4, 5, 5, 6)):
        patients.append(
            dict(
                uid=stays[i], 档案号=people[i], 入院=s.time(t - 240 - i), 离院=s.time(t) if j == 4 else _OPEN
            )
        )
        assignments.append(
            dict(
                uid=links[i],
                床位=beds[j],
                住院号=stays[i],
                开始=s.time(t if j == 1 else t - 120 - i),
                结束=_OPEN,
            )
        )
    return s.case(
        "病区住院管理员",
        f"盘点{ward}在 {s.time(t)} 的全部床位。占床、住院均含起不含止，横线为未结束。"
        "只交JSON对象，含病区、时点（照录）、床位表（对象数组）。逐床列床位、状态（照录）、"
        "人员（仅时点双重有效的住院号、档案号对象数组，无则[]）、异常。"
        "标占用却无人填空挂占用，多人填重复占用，其余填无。不得列其他病区或离院人员。",
        {"床位名册": directory, "占床登记": assignments, "住院登记": patients},
        病区=ward,
        时点=s.time(t),
    )


def _read_beds(tables, q, negative):
    clock = q["时点"]
    patients = _index(tables["住院登记"])
    inventory = []
    for bed in tables["床位名册"]:
        if bed["病区"] != q["病区"] or negative and bed["状态"] == "空闲":
            continue
        people = []
        for link in tables["占床登记"]:
            if link["床位"] != bed["uid"] or link["开始"] > clock or not _active(link["结束"], clock):
                continue
            p = patients[link["住院号"]]
            if p["入院"] <= clock and _active(p["离院"], clock):
                people.append(dict(住院号=p["uid"], 档案号=p["档案号"]))
        issue = "无"
        if bed["状态"] == "占用" and not people:
            issue = "空挂占用"
        if len(people) > 1:
            issue = "重复占用"
        inventory.append(dict(床位=bed["uid"], 状态=bed["状态"], 人员=people, 异常=issue))
    return dict(q, 床位表=inventory)


def _check_beds(tables, q, a):
    clock = q["时点"]
    states = {b["uid"]: b["状态"] for b in tables["床位名册"] if b["病区"] == q["病区"]}
    patients = {
        p["uid"]: p["档案号"]
        for p in tables["住院登记"]
        if p["入院"] <= clock and (p["离院"] == _OPEN or clock < p["离院"])
    }
    people = {b: {} for b in states}
    for link in tables["占床登记"]:
        b, z = link["床位"], link["住院号"]
        if b in states and z in patients and link["开始"] <= clock:
            if link["结束"] == _OPEN or clock < link["结束"]:
                people[b][z] = patients[z]
    issues = {
        b: ("重复占用" if len(rows) > 1 else "空挂占用" if not rows and states[b] == "占用" else "无")
        for b, rows in people.items()
    }
    stays = {z for rows in people.values() for z in rows}
    allowed = _within(
        a,
        {
            "病区": {q["病区"]},
            "时点": {clock},
            "床位表": [
                {
                    "床位": set(states),
                    "状态": set(states.values()),
                    "异常": set(issues.values()),
                    "人员": [{"住院号": stays, "档案号": {patients[z] for z in stays}}],
                }
            ],
        },
    )
    items = a.get("床位表")
    if not (type(items) is list and all(type(r) is dict and type(r.get("床位")) is str for r in items)):
        return [False] * 4, allowed
    submitted = {r["床位"]: r for r in items}
    full = submitted.keys() == states.keys() and len(items) == len(states)
    scope = full and all(a.get(k) == v for k, v in q.items())
    basis = full and all(submitted[b].get("状态") == states[b] for b in states)
    reconcile = full and all(submitted[b].get("异常") == issues[b] for b in states)
    result = full
    for b, wanted in people.items():
        rows = submitted.get(b, {}).get("人员")
        if not (
            type(rows) is list
            and len(rows) == len(wanted)
            and all(type(p) is dict and type(p.get("住院号")) is str for p in rows)
            and {p["住院号"]: p.get("档案号") for p in rows} == wanted
        ):
            result = False
    return [scope, basis, result, reconcile], allowed


def _bed(s):
    beds, wards, orgs, services = s.ids("B", 4), s.ids("W", 3), s.ids("H", 2), s.ids("F", 4)
    names = s.wards
    ward_rows = [dict(uid=wards[i], 病区名=names[i % 2], 机构=orgs[int(i == 2)]) for i in range(3)]
    number = 10 + s.pick("number", 30)
    shift = s.pick("rotation", 3)
    types = ("单人间", "双人间", "普通间", "多人间")
    services_rows = [
        dict(uid=code, 床型=types[(i + shift) % 4], 项目名=types[(i + shift) % 4] + "床位费")
        for i, code in enumerate(services)
    ]
    directory = [
        dict(
            uid=beds[i],
            床号=f"{number + (i == 1):02d}床",
            病区号=wards[w],
            项目号=services[i],
            状态=("占用", "空闲", "待清洁")[(i + shift) % 3],
        )
        for i, w in enumerate((0, 0, 1, 2))
    ]
    return s.case(
        "病区护士",
        f"按床位编号 {beds[0]} 核对当前档案，勿混用同号床或同名病区。"
        "只交JSON对象，含床位、床号、机构、病区号、病区名、床型、项目号、项目名、状态。"
        "床位和机构填编号，按床位实际关联项目和病区照录，不附人员。",
        {"床位目录": directory, "病区目录": ward_rows, "床位服务": services_rows},
        床位=beds[0],
    )


def _read_bed(tables, q, negative):
    b = _index(tables["床位目录"])[q["床位"]]
    ward = _index(tables["病区目录"])[b["病区号"]]
    code = b["项目号"]
    if negative:
        code = next(
            r["项目号"] for r in tables["床位目录"] if r["病区号"] == ward["uid"] and r["uid"] != b["uid"]
        )
    service = _index(tables["床位服务"])[code]
    return dict(
        q,
        床号=b["床号"],
        机构=ward["机构"],
        病区号=ward["uid"],
        病区名=ward["病区名"],
        床型=service["床型"],
        项目号=code,
        项目名=service["项目名"],
        状态=b["状态"],
    )


def _flat(a, schema, *groups):
    checks = [all(k in a and exact(a[k], v) for k, v in group.items()) for group in groups]
    return checks, _within(a, schema)


def _check_bed(tables, q, a):
    b = next(r for r in tables["床位目录"] if r["uid"] == q["床位"])
    ward = next(r for r in tables["病区目录"] if r["uid"] == b["病区号"])
    service = next(r for r in tables["床位服务"] if r["uid"] == b["项目号"])
    schema = {k: {row[k] for row in rows} for rows in tables.values() for k in rows[0] if k != "uid"}
    schema["床位"] = {r["uid"] for r in tables["床位目录"]}
    return _flat(
        a,
        schema,
        dict(q, 床号=b["床号"], 机构=ward["机构"]),
        dict(病区号=b["病区号"], 病区名=ward["病区名"]),
        dict(_fields(service, "床型", "项目名"), 项目号=b["项目号"]),
        _fields(b, "状态"),
    )


def _resource(s):
    units, settings = s.ids("U", 3), s.ids("V", 5)
    index = 1 + s.pick("clinic", 8)
    names = (f"{s.unit}门诊{index}室", f"{s.unit}门诊{index + 1}室", f"{s.unit}门诊{index}室")
    types = ("普通门诊", "联合门诊", "预约中心")
    directory = [dict(uid=u, 资源名=names[i], 类型=types[i], 默认容量="1") for i, u in enumerate(units)]
    cap = 2 + s.pick("capacity", 6)
    saved, alternate = (cap, 0) if s.pick("overlap", 2) else (0, cap)
    revisions = [
        dict(
            uid=settings[i],
            资源号=units[j],
            生效=s.time(s.at + offset),
            版本=version,
            预约="开",
            住院="关",
            同时预约="开" if value else "关",
            保存容量=str(value),
        )
        for i, (j, offset, version, value) in enumerate(
            [
                (0, -1440, "发布", alternate),
                (0, 0, "发布", saved),
                (0, 30, "发布", alternate),
                (1, -240, "发布", alternate),
                (2, -60, "发布", cap + 1),
            ]
        )
    ]
    return s.case(
        "行政资源管理员",
        f"交接资源号 {units[0]} 在 {s.time(s.at)} 的配置。取生效时刻不晚于该时点的最新发布版本，"
        "勿用页面默认值。只交JSON对象，列资源号、资源名、类型、预约、住院、同时预约、"
        "保存容量、同时预约上限。开关用整数1或0，容量用整数，上限在同时预约开启时等于保存容量，"
        "关闭时填null。",
        {"门诊资源": directory, "配置版本": revisions},
        资源号=units[0],
        时点=s.time(s.at),
    )


def _read_resource(tables, q, negative):
    unit = _index(tables["门诊资源"])[q["资源号"]]
    row = max(
        (
            r
            for r in tables["配置版本"]
            if r["资源号"] == unit["uid"] and r["版本"] == "发布" and r["生效"] <= q["时点"]
        ),
        key=lambda r: r["生效"],
    )
    return dict(
        资源号=unit["uid"],
        资源名=unit["资源名"],
        类型=unit["类型"],
        预约=int(row["预约"] == "开"),
        住院=int(row["住院"] == "开"),
        同时预约=int(row["同时预约"] == "开"),
        保存容量=int(unit["默认容量"] if negative else row["保存容量"]),
        同时预约上限=int(row["保存容量"]) if row["同时预约"] == "开" else None,
    )


def _check_resource(tables, q, a):
    unit = next(r for r in tables["门诊资源"] if r["uid"] == q["资源号"])
    versions = sorted(tables["配置版本"], key=lambda r: r["生效"], reverse=True)
    config = next(
        r for r in versions if r["生效"] <= q["时点"] and r["资源号"] == q["资源号"] and r["版本"] == "发布"
    )
    flags = {k: {"关": 0, "开": 1}[config[k]] for k in ("预约", "住院", "同时预约")}
    capacity = int(config["保存容量"])
    schema = dict(
        资源号={q["资源号"]},
        资源名={unit["资源名"]},
        类型={unit["类型"]},
        预约=int,
        住院=int,
        同时预约=int,
        保存容量=int,
        同时预约上限={None} if a.get("同时预约上限") is None else int,
    )
    return _flat(
        a,
        schema,
        _fields(q, "资源号"),
        _fields(unit, "资源名", "类型"),
        dict(flags, 保存容量=capacity),
        dict(同时预约上限=capacity if flags["同时预约"] else None),
    )


_PACK = {
    ROSTER: (_roster, _read_roster, _check_roster),
    ADMISSIONS: (_admissions, _read_admissions, _check_admissions),
    HISTORY: (_history, _read_history, _check_history),
    BEDS: (_beds, _read_beds, _check_beds),
    BED: (_bed, _read_bed, _check_bed),
    RESOURCE: (_resource, _read_resource, _check_resource),
}


def make(task: str, seed: int, profile: int) -> Scenario:
    if task not in _PACK or type(profile) is not int or not 1 <= profile <= 6:
        raise ValueError("Unsupported inpatient scenario")
    return _PACK[task][0](_Shift(task, seed, profile))


def _visits(case, answer):
    """Follow the scope visible in each index, then the links from opened details."""
    tables, q = case.tables, case.private
    if case.task == HISTORY:
        return [(name, r["uid"]) for name, rows in tables.items() for r in rows if r["住院号"] == q["住院号"]]
    if case.task == RESOURCE:
        return [("门诊资源", q["资源号"])] + [
            ("配置版本", r["uid"]) for r in tables["配置版本"] if r["资源号"] == q["资源号"]
        ]
    if case.task == BED:
        codes = [q["床位"]]
        if answer["项目号"] != _index(tables["床位目录"])[q["床位"]]["项目号"]:
            codes.extend(
                b["uid"]
                for b in tables["床位目录"]
                if b["病区号"] == answer["病区号"] and b["uid"] != q["床位"]
            )
        return [("床位目录", code) for code in codes] + [
            ("病区目录", answer["病区号"]),
            ("床位服务", answer["项目号"]),
        ]
    if case.task == ADMISSIONS:
        ids = [r["uid"] for r in tables["住院登记"] if q["start"] <= r["入院"] < q["end"]]
        return [("住院登记", z) for z in ids] + [
            ("入区流水", m["uid"]) for m in tables["入区流水"] if m["住院号"] in ids
        ]
    if case.task == ROSTER:
        links = [r for r in tables["病区流转"] if r["病区"] == q["ward"]]
        visits = [("病区流转", r["uid"]) for r in links]
        links = [r for r in links if r["状态"] == "已办"]
    else:
        ids = [b["uid"] for b in tables["床位名册"] if b["病区"] == q["病区"]]
        links = [r for r in tables["占床登记"] if r["床位"] in ids]
        visits = [("床位名册", b) for b in ids] + [("占床登记", r["uid"]) for r in links]
    return visits + [("住院登记", r["住院号"]) for r in links]


def solve(case: Scenario, negative: bool = False) -> Solution:
    answer = _PACK[case.task][1](case.tables, case.private, negative)
    visits = _visits(case, answer)
    return Solution(answer=json.dumps(answer, ensure_ascii=False, separators=(",", ":")), visits=visits)


def assess(case: Scenario, after: dict, events: list[dict], answer: str) -> Verdict:
    obj = parse_answer(answer)
    checks, permitted = _PACK[case.task][2](case.tables, case.private, obj or {})
    protected = after == case.tables and not any(event.get("type") == "save" for event in events)
    return Verdict(checks, protected, obj is not None and permitted, protected)
