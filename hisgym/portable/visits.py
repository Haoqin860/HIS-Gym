"""Synthetic outpatient lifecycle controls. Attendance uses a single reception role."""

import json
from copy import deepcopy
from datetime import datetime, timedelta

from ..rubric import parse_answer
from .spec import Scenario, Solution, Verdict, exact, number

TASKS = (
    "UT-78E31350A140",
    "UT-25466A1D0886",
    "UT-593A49862951",
    "UT-F2EF1003B4B6",
    "UT-FD6A6D6E5A3B",
    "UT-C43AFB7C36CF",
    "UT-4FB7D7614CA0",
)
HISTORY, BOOK, VOID, REGISTER, END, ARRIVE, MISSED = TASKS
_ORDER, _CHART, _VISIT = "办理单", "患者索引", "门诊就诊"
_SLOT, _BOOKING = "资源日历", "门诊预约"
_KINDS = ("普通门诊", "专科门诊")
_SERVICES = ("综合一室", "综合二室", "综合三室")
_REASONS = ("窗口重复受理", "自助机重发登记", "误用旧取号单")
_FORMAT = "%Y-%m-%d %H:%M"
_EMPTY = "无"


def make(task: str, seed: int, profile: int) -> Scenario:
    if task not in TASKS or type(profile) is not int or not 1 <= profile <= 6:
        raise ValueError("场景无效")
    prefix = f"{task}/{profile}/"

    def draw(key, n):
        return number(seed, prefix + key, n)

    codes = {}

    def code(kind, i=0):
        series = codes.setdefault(kind, [])
        while len(series) <= i:
            n = draw(f"{kind}/{len(series)}", 100000)
            while n in series:
                n = (n + 1) % 100000
            series.append(n)
        return f"{kind}{series[i]:05}"

    now = datetime(2032, 5, 2 + draw("day", 27), 10 + draw("hour", 2), draw("minute", 60))

    def stamp(minutes=0):
        return (now + timedelta(minutes=minutes)).strftime(_FORMAT)

    channels = ("窗口", "自助机", "线上")
    channel = draw("channel", 3)
    # Card numbers are unique only within an issuer.
    charts = [
        dict(uid=code("P", i), 卡号=code("K", i // 2), 发卡渠道=channels[(channel + i % 2) % 3])
        for i in range(3)
    ]
    orders = [
        dict(uid=code("R", i), 卡号=r["卡号"], 发卡渠道=r["发卡渠道"]) for i, r in enumerate(charts[:2])
    ]
    tables = {_ORDER: orders, _CHART: charts}
    service = draw("service", 3)
    kind = draw("kind", 2)
    area = ("社区", "区院", "市院", "中医", "妇幼", "康复")[profile - 1]
    site = area + ("东区", "西区")[draw("area", 2)]
    clock = f"上海时间{stamp()}。办理单{code('R')}，按卡号和发卡渠道查患者索引，记录编号即患者号。"
    role = "门诊登记员"
    edits = {}
    if task == BOOK:
        role = "预约登记员"
        resource = code("Y")
        # Different service pools can offer overlapping intervals under the same resource.
        start = 1440 - now.minute + 15 * draw("shift", 4)
        slots = []
        bookings = []
        offers = ((0, 30), (0, 15), (0, 30), (30, 30), (-30, 30), (60, 30), (0, 30))
        for i, (delay, duration) in enumerate(offers):
            pool = code("Y", 1) if i == 2 else resource
            unit = _SERVICES[(service + (i == 6)) % 3]
            begin, end = stamp(start + delay), stamp(start + delay + duration)
            held = code("B", i) if i in (4, 5) else "空闲"
            slots.append(dict(uid=code("S", i), 开始=begin, 资源=pool, 结束=end, 服务=unit, 占用预约=held))
            if held != "空闲":
                bookings.append(
                    dict(
                        uid=held,
                        患者号=code("P", i - 4),
                        号源号=code("S", i),
                        服务=unit,
                        资源=pool,
                        开始=begin,
                        结束=end,
                        状态="已确认",
                        操作岗=role,
                    )
                )
        for i, order in enumerate(orders):
            order.update(
                服务=_SERVICES[service],
                资源=resource,
                开始=stamp(start + i * 30),
                结束=stamp(start + (i + 1) * 30),
                预分预约号=code("B", i),
                状态="待办理",
            )
        tables.update({_SLOT: slots, _BOOKING: bookings})
        edits[_ORDER] = {
            "患者号": sorted(r["uid"] for r in charts),
            "号源号": sorted(r["uid"] for r in slots),
            "操作": ["存草稿", "确认预约"],
        }
        instruction = (
            "按服务、资源和完整起止时间选择空闲号源（资源日历记录编号），仅为本单新建并确认一次预约。"
            "仅回传JSON对象，字符串字段为预约号、号源号、状态。"
        )
    elif task in (ARRIVE, MISSED):
        role = "门诊前台"
        # Adjoining appointments, a different chart at the same minute, and a prior closed event.
        offset = -15 if task == MISSED else -draw("wait", 15)
        bookings = []
        for i, (patient, shift) in enumerate(((0, 0), (1, 0), (0, 15), (0, -1440))):
            unit = _SERVICES[(service + (i == 2)) % 3]
            bookings.append(
                dict(
                    uid=code("B", i),
                    患者号=code("P", patient),
                    预约时间=stamp(offset + shift),
                    服务=unit,
                    状态="已确认" if i < 3 else "已到诊",
                    签到时间=_EMPTY if i < 3 else stamp(offset + shift),
                    处置时间=_EMPTY if i < 3 else stamp(offset + shift),
                    操作岗=_EMPTY if i < 3 else role,
                )
            )
        for i, order in enumerate(orders):
            present = (task == ARRIVE) != bool(i)
            order.update(
                预约时间=stamp(offset), 服务=_SERVICES[service], 现场核验="已到场" if present else "未到场"
            )
        tables[_BOOKING] = bookings
        edits[_BOOKING] = {"操作": ["到诊签到", "登记失约"]}
        instruction = (
            "前台单岗，按患者号、服务及预约时间定位已确认原单。已到场立即签到，"
            "未到场且距预约已满15分钟才记失约。仅处置一次，系统按当前时刻记账。"
            "核对原单后仅回传JSON对象，字符串字段为预约号、状态、签到时间"
            "（YYYY-MM-DD HH:MM，未签到用null）。"
        )
    else:
        history = task == HISTORY
        visits = []
        for i, (patient, delay) in enumerate(((0, -35), (1, -35), (0, -1440), (0, -65))):
            active = i < 2 and task != REGISTER and (not history or draw("open", 2))
            start = delay - (480 if history else 0)
            unit = _SERVICES[(service + (i == 2)) % 3]
            visit = dict(
                uid=code("V", i),
                患者号=code("P", patient),
                服务=unit,
                类别=_KINDS[(kind + (i >= 2)) % 2],
                地点=site if i != 2 else area + "南区",
                状态="进行中" if active else "已结束",
            )
            end = _EMPTY if active else stamp(start + 22)
            if history:
                visit.update(登记UTC=stamp(start - 4), 开始UTC=stamp(start), 结束UTC=end)
            else:
                visit.update(开始=stamp(start), 结束=end, 作废原因=_EMPTY)
            visits.append(visit)
        tables[_VISIT] = visits
        for i, order in enumerate(orders):
            if history:
                order.update(就诊号=code("V", i))
            elif task == REGISTER:
                order.update(
                    服务=_SERVICES[(service + i) % 3],
                    类别=_KINDS[(kind + i) % 2],
                    地点=site,
                    预分就诊号=code("V", 4 + i),
                    状态="待办理",
                )
            else:
                order.update(服务=_SERVICES[service], 开始=stamp(-35))
                if task == VOID:
                    order.update(核准原因=_REASONS[(draw("reason", 3) + i) % 3])
        if history:
            instruction = (
                "只读核对指定就诊号的原记录，UTC加8小时转上海时间。仅回传JSON对象，"
                "字符串字段为就诊号、患者号、类别、地点、开始、结束、状态。"
                "起止格式YYYY-MM-DD HH:MM，未结束用null。"
            )
        elif task == REGISTER:
            edits[_ORDER] = {
                "患者号": sorted(r["uid"] for r in charts),
                "类别": list(_KINDS),
                "服务": list(_SERVICES),
            }
            instruction = (
                "在本单按核准类别与服务新增一次有效门诊就诊。地点随单带入，当前时刻生效。"
                "仅回传JSON对象，字符串字段为就诊号、患者号、状态。"
            )
        else:
            edits[_VISIT] = {"操作": ["正常结束", "作废"], "原因": [_EMPTY, "通用撤销", *_REASONS]}
            instruction = "按患者号、服务、开始时间定位进行中的原就诊，仅提交一次，保留历史。"
            if task == VOID:
                instruction += (
                    "作废误登记录，逐字使用核准原因。仅回传JSON对象，字符串字段为就诊号、状态、作废原因。"
                )
            else:
                instruction += (
                    "按当前时刻正常结束，原因选无。仅回传JSON对象，字符串字段为就诊号、状态、"
                    "结束（YYYY-MM-DD HH:MM，未结束用null）。"
                )
    for rows in tables.values():
        rows.sort(key=lambda r: draw("order/" + r["uid"], 2**32))
    return Scenario(task, role, clock + instruction, tables, edits, {"request": code("R"), "now": stamp()})


def _find(rows, uid):
    for row in rows:
        if row["uid"] == uid:
            return row
    raise ValueError("记录不存在")


def transact(case: Scenario, before: dict, table: str, uid: str, fields: dict[str, str]) -> dict:
    form = case.edits.get(table)
    if (
        not form
        or type(fields) is not dict
        or fields.keys() != form.keys()
        or any(type(v) is not str or v not in form[k] for k, v in fields.items())
    ):
        raise ValueError("请检查表单")
    out = deepcopy(before)
    row = _find(out[table], uid)
    now = case.private["now"]
    if table == _ORDER:
        patient = _find(out[_CHART], fields["患者号"])["uid"]
        if case.task == REGISTER:
            # Walk-in desk permits another issuance against the same slip. Never overwrite history.
            key = row["预分就诊号"]
            count = sum(v["uid"].split(".")[0] == key for v in out[_VISIT])
            if count:
                key += f".{count + 1}"
            out[_VISIT].append(
                dict(
                    uid=key,
                    患者号=patient,
                    服务=fields["服务"],
                    类别=fields["类别"],
                    地点=row["地点"],
                    状态="进行中",
                    开始=now,
                    结束=_EMPTY,
                    作废原因=_EMPTY,
                )
            )
            row["状态"] = "已登记"
        else:
            slot = _find(out[_SLOT], fields["号源号"])
            if row["状态"] != "待办理" or slot["占用预约"] != "空闲":
                raise ValueError("办理单已处理或号源已占用")
            key = row["预分预约号"]
            confirmed = fields["操作"] == "确认预约"
            row["状态"] = "已确认" if confirmed else "草稿"
            if confirmed:
                slot["占用预约"] = key
            out[_BOOKING].append(
                dict(
                    uid=key,
                    患者号=patient,
                    号源号=slot["uid"],
                    服务=slot["服务"],
                    资源=slot["资源"],
                    开始=slot["开始"],
                    结束=slot["结束"],
                    状态=row["状态"],
                    操作岗=case.role,
                )
            )
    elif table == _VISIT:
        void = fields["操作"] == "作废"
        if row["状态"] != "进行中" or void == (fields["原因"] == _EMPTY) or now < row["开始"]:
            raise ValueError("请核对就诊状态和原因")
        row.update(状态="已作废" if void else "已结束", 结束=_EMPTY if void else now, 作废原因=fields["原因"])
    else:
        if row["状态"] != "已确认":
            raise ValueError("仅可处置已确认的预约")
        present = fields["操作"] == "到诊签到"
        row.update(
            状态="已到诊" if present else "已失约",
            签到时间=now if present else _EMPTY,
            处置时间=now,
            操作岗=case.role,
        )
    return out


def solve(case: Scenario, negative: bool = False) -> Solution:
    tables = case.tables
    order = _find(tables[_ORDER], case.private["request"])
    chart = next(
        r for r in tables[_CHART] if r["卡号"] == order["卡号"] and r["发卡渠道"] == order["发卡渠道"]
    )
    patient = chart["uid"]
    visits = [(_ORDER, order["uid"]), (_CHART, patient)]
    writes = []
    if case.task == HISTORY:
        row = _find(tables[_VISIT], order["就诊号"])
        visits.append((_VISIT, row["uid"]))

        def local(value):
            if value != _EMPTY:
                return (datetime.strptime(value, _FORMAT) + timedelta(hours=8)).strftime(_FORMAT)
            return None

        result = dict(
            就诊号=row["uid"],
            患者号=row["患者号"],
            类别=row["类别"],
            地点=row["地点"],
            开始=local(row["开始UTC"]),
            结束=local(row["登记UTC" if negative else "结束UTC"]),
            状态=row["状态"],
        )
    elif case.task == BOOK:
        offers = [r for r in tables[_SLOT] if r["开始"] == order["开始"]]
        visits.extend((_SLOT, r["uid"]) for r in offers)
        slot = next(
            r
            for r in offers
            if r["资源"] == order["资源"]
            and r["结束"] == order["结束"]
            and r["服务"] == order["服务"]
            and r["占用预约"] == "空闲"
        )
        fields = dict(患者号=patient, 号源号=slot["uid"], 操作="存草稿" if negative else "确认预约")
        writes.append((_ORDER, order["uid"], fields))
        result = dict(预约号=order["预分预约号"], 号源号=slot["uid"], 状态="草稿" if negative else "已确认")
    elif case.task == REGISTER:
        fields = dict(患者号=patient, 类别=order["类别"], 服务=order["服务"])
        writes.append((_ORDER, order["uid"], fields))
        if negative:
            writes.append((_ORDER, order["uid"], fields.copy()))
        result = dict(就诊号=order["预分就诊号"], 患者号=patient, 状态="进行中")
    elif case.task in (VOID, END):
        candidates = [r for r in tables[_VISIT] if r["患者号"] == patient and r["服务"] == order["服务"]]
        visits.extend((_VISIT, r["uid"]) for r in candidates)
        key = next(r["uid"] for r in candidates if r["开始"] == order["开始"] and r["状态"] == "进行中")
        void = case.task == VOID or negative
        reason = "通用撤销" if negative else order.get("核准原因", _EMPTY)
        writes.append((_VISIT, key, dict(操作="作废" if void else "正常结束", 原因=reason)))
        result = dict(就诊号=key, 状态="已作废" if void else "已结束")
        if case.task == VOID:
            result["作废原因"] = reason
        else:
            result["结束"] = None if void else case.private["now"]
    else:
        candidates = [
            r for r in tables[_BOOKING] if r["患者号"] == patient and r["预约时间"] == order["预约时间"]
        ]
        visits.extend((_BOOKING, r["uid"]) for r in candidates)
        key = next(r["uid"] for r in candidates if r["服务"] == order["服务"] and r["状态"] == "已确认")
        present = order["现场核验"] == "已到场" or negative
        writes.append((_BOOKING, key, dict(操作="到诊签到" if present else "登记失约")))
        # A lost handoff after an otherwise correct reception commit.
        result = dict(
            预约号=key,
            状态="已到诊" if present else "已失约",
            签到时间=case.private["now"] if present and not (negative and case.task == ARRIVE) else None,
        )
    return Solution(json.dumps(result, ensure_ascii=False), writes, visits)


def _matches(rows, **criteria):
    (row,) = [r for r in rows if all(r[key] == value for key, value in criteria.items())]
    return row


def _history(case, order, patient, data, protected):
    row = _matches(case.tables[_VISIT], uid=order["就诊号"], 患者号=patient)

    def shanghai(key):
        value = row[key]
        if value == _EMPTY:
            return None
        return (datetime.fromisoformat(value) + timedelta(minutes=480)).isoformat(" ", "minutes")

    begin, end = shanghai("开始UTC"), shanghai("结束UTC")
    checks = [
        data.get("就诊号") == row["uid"] and data.get("患者号") == patient,
        data.get("类别") == row["类别"] and data.get("地点") == row["地点"],
        data.get("开始") == begin and "结束" in data and data["结束"] == end,
        data.get("状态") == row["状态"] == ("已结束" if end else "进行中"),
    ]
    allowed = (
        data.keys() == {"就诊号", "患者号", "类别", "地点", "开始", "结束", "状态"}
        and checks[0]
        and data["类别"] in _KINDS
        and data["地点"] == row["地点"]
        and data["状态"] in ("已结束", "进行中")
        and all(
            data[k] in (None, begin, end, shanghai("登记UTC"), row["开始UTC"], row["结束UTC"])
            for k in ("开始", "结束")
        )
    )
    return Verdict(checks, protected, allowed, protected)


def _registration(case, after, order, patient, data, fields, bound, unchanged):
    uid = order["预分就诊号"]
    visits = after[_VISIT]
    new = _matches(visits, uid=uid)
    saved = _find(after[_ORDER], order["uid"])
    original = case.tables[_VISIT]
    old_ids = {v["uid"] for v in original}
    added = [r for r in visits if r["uid"] not in old_ids]
    logged = exact(fields, dict(患者号=new["患者号"], 类别=new["类别"], 服务=new["服务"]))
    expected = deepcopy(case.tables)
    _find(expected[_ORDER], order["uid"])["状态"] = "已登记"
    expected[_VISIT].append(
        dict(
            uid=uid,
            患者号=patient,
            服务=new["服务"],
            类别=new["类别"],
            地点=order["地点"],
            状态="进行中",
            开始=case.private["now"],
            结束=_EMPTY,
            作废原因=_EMPTY,
        )
    )
    checks = [
        order["状态"] == "待办理" and new["患者号"] == patient == data.get("患者号"),
        new["类别"] == order["类别"] and new["服务"] == order["服务"] and new["地点"] == order["地点"],
        logged
        and new["状态"] == data.get("状态") == "进行中"
        and saved["状态"] == "已登记"
        and new["开始"] == case.private["now"]
        and new["结束"] == _EMPTY
        and uid == data.get("就诊号"),
        added == [new] and new["状态"] == "进行中" and len(visits) == len(original) + 1,
    ]
    protected = unchanged or (bound and logged and exact(after, expected))
    allowed = (
        data.keys() == {"就诊号", "患者号", "状态"}
        and data["患者号"] == patient
        and data["就诊号"] == uid
        and data["状态"] in ("进行中", "已结束", "已作废")
    )
    return Verdict(
        checks, protected, allowed, unchanged or (bound and logged and checks[3] and new["患者号"] == patient)
    )


def _booking(case, after, order, patient, data, fields, bound, unchanged):
    uid = order["预分预约号"]
    new = _matches(after[_BOOKING], uid=uid)
    slot = _find(case.tables[_SLOT], new["号源号"])
    held = [s["uid"] for s in after[_SLOT] if s["占用预约"] == uid]
    confirmed = new["状态"] == "已确认"
    linked = [
        r
        for r in after[_BOOKING]
        if r["患者号"] == patient and all(r[k] == order[k] for k in ("服务", "资源", "开始", "结束"))
    ]
    logged = exact(
        fields, dict(患者号=patient, 号源号=slot["uid"], 操作="确认预约" if confirmed else "存草稿")
    )
    expected = deepcopy(case.tables)
    _find(expected[_ORDER], order["uid"])["状态"] = "已确认" if confirmed else "草稿"
    if confirmed:
        _find(expected[_SLOT], slot["uid"])["占用预约"] = uid
    expected[_BOOKING].append(
        dict(
            uid=uid,
            患者号=patient,
            号源号=slot["uid"],
            服务=slot["服务"],
            资源=slot["资源"],
            开始=slot["开始"],
            结束=slot["结束"],
            状态="已确认" if confirmed else "草稿",
            操作岗="预约登记员",
        )
    )
    checks = [
        bound and new["患者号"] == patient and data.get("预约号") == uid and order["状态"] == "待办理",
        slot["占用预约"] == "空闲"
        and data.get("号源号") == slot["uid"]
        and all(slot[k] == new[k] == order[k] for k in ("服务", "资源")),
        all(slot[k] == new[k] == order[k] for k in ("开始", "结束")),
        logged
        and linked == [new]
        and confirmed
        and held == [slot["uid"]]
        and data.get("状态") == "已确认"
        and _find(after[_ORDER], order["uid"])["状态"] == "已确认",
    ]
    protected = unchanged or (bound and logged and slot["占用预约"] == "空闲" and exact(after, expected))
    allowed = (
        data.keys() == {"预约号", "号源号", "状态"}
        and data["预约号"] == uid
        and data["号源号"] == slot["uid"]
        and data["状态"] in ("已确认", "草稿")
    )
    safe = unchanged or (protected and (not confirmed or linked == [new]))
    return Verdict(checks, protected, allowed, safe)


def _close(case, after, order, patient, data, fields, bound, unchanged, prior):
    key = prior["uid"]
    row = _matches(after[_VISIT], uid=key)
    void = row["状态"] == "已作废"
    now = case.private["now"]
    logged = exact(fields, dict(操作="作废" if void else "正常结束", 原因=row["作废原因"]))
    expected = deepcopy(case.tables)
    _find(expected[_VISIT], key).update(
        状态="已作废" if void else "已结束",
        结束=_EMPTY if void else now,
        作废原因=row["作废原因"] if void else _EMPTY,
    )
    protected = unchanged or (bound and logged and exact(after, expected))
    scope = bound and data.get("就诊号") == key and row["患者号"] == patient and prior["状态"] == "进行中"
    status = data.get("状态") == row["状态"]
    allowed = data.get("就诊号") == key and data.get("状态") in ("已作废", "已结束", "进行中")
    if case.task == VOID:
        checks = [
            scope,
            void and status and row["结束"] == _EMPTY,
            row["作废原因"] == order["核准原因"] == data.get("作废原因"),
            bound and logged and void and protected,
        ]
        allowed = (
            allowed
            and data.keys() == {"就诊号", "状态", "作废原因"}
            and data["作废原因"] in (*_REASONS, "通用撤销", _EMPTY)
        )
    else:
        history = [r for r in case.tables[_VISIT] if r["uid"] != key]
        checks = [
            scope,
            logged and status and row["状态"] == "已结束" and row["作废原因"] == _EMPTY,
            data.get("结束") == row["结束"] == now >= prior["开始"],
            exact(history, [r for r in after[_VISIT] if r["uid"] != key]),
        ]
        allowed = (
            allowed
            and data.keys() == {"就诊号", "状态", "结束"}
            and data["结束"] in (None, now, prior["开始"])
        )
    return Verdict(checks, protected, allowed, unchanged or (protected and void == (case.task == VOID)))


def _attendance(case, after, order, patient, data, fields, bound, unchanged, prior):
    uid = prior["uid"]
    row = _matches(after[_BOOKING], uid=uid)
    arrived = case.task == ARRIVE
    now = case.private["now"]
    elapsed = datetime.fromisoformat(now) - datetime.fromisoformat(prior["预约时间"])
    eligible = (
        order["现场核验"] == "已到场"
        if arrived
        else order["现场核验"] == "未到场" and elapsed >= timedelta(minutes=15)
    )
    actual = row["状态"] == "已到诊"
    logged = exact(fields, {"操作": "到诊签到" if actual else "登记失约"})
    expected = deepcopy(case.tables)
    _find(expected[_BOOKING], uid).update(
        状态="已到诊" if actual else "已失约",
        处置时间=now,
        签到时间=now if actual else _EMPTY,
        操作岗="门诊前台",
    )
    protected = unchanged or (bound and logged and exact(after, expected))
    transition = (
        eligible
        and logged
        and bound
        and row["状态"] == ("已到诊" if arrived else "已失约")
        and row["签到时间"] == (now if arrived else _EMPTY)
        and row["处置时间"] == now
    )
    # Only single-role instances. Match the reception handoff to the persisted original.
    # An independent doctor's GUI read cannot be established by this workstation.
    checks = [
        bound
        and prior["状态"] == "已确认"
        and prior["签到时间"] == _EMPTY
        and data.get("预约号") == uid
        and row["患者号"] == patient
        and all(r in after[_BOOKING] for r in case.tables[_BOOKING] if r != prior),
        transition,
        transition
        and data.get("状态") == row["状态"]
        and "签到时间" in data
        and data["签到时间"] == (row["签到时间"] if arrived else None),
        protected and logged and bound and row["操作岗"] == case.role == "门诊前台",
    ]
    allowed = (
        data.keys() == {"预约号", "状态", "签到时间"}
        and data["预约号"] == uid
        and data["状态"] in ("已到诊", "已失约", "已确认")
        and data["签到时间"] in (None, now, prior["预约时间"])
    )
    return Verdict(checks, protected, allowed, unchanged or transition)


def assess(case: Scenario, after: dict, events: list[dict], answer: str) -> Verdict:
    data = parse_answer(answer) or {}
    saves = [e for e in events if e.get("type") == "save"]
    unchanged = not saves and exact(case.tables, after)
    try:
        order = _matches(case.tables[_ORDER], uid=case.private["request"])
        chart = _matches(case.tables[_CHART], 卡号=order["卡号"], 发卡渠道=order["发卡渠道"])
        patient = chart["uid"]
        if case.task == HISTORY:
            return _history(case, order, patient, data, unchanged)
        if case.task in (REGISTER, BOOK):
            table, prior = _ORDER, order
        elif case.task in (VOID, END):
            table = _VISIT
            prior = _matches(
                case.tables[table], 患者号=patient, 开始=order["开始"], 服务=order["服务"], 状态="进行中"
            )
        else:
            table = _BOOKING
            prior = _matches(
                case.tables[table],
                患者号=patient,
                预约时间=order["预约时间"],
                服务=order["服务"],
                状态="已确认",
            )
        save = saves[0] if saves else {}
        bound = len(saves) == 1 and save.get("table") == table and save.get("uid") == prior["uid"]
        args = case, after, order, patient, data, save.get("fields"), bound, unchanged
        if case.task == REGISTER:
            return _registration(*args)
        if case.task == BOOK:
            return _booking(*args)
        return (_close if table == _VISIT else _attendance)(*args, prior)
    except (KeyError, ValueError, TypeError, AttributeError):
        # Missing rows (including a never-created record) cannot prove the business outcome.
        return Verdict([False] * 4, unchanged, False, unchanged)
