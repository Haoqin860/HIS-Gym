"""Synthetic ward desk. Each posting consumes one dispatch slip and preserves history."""

import json
from copy import deepcopy
from datetime import datetime, timedelta

from ..rubric import parse_answer
from .spec import Scenario, Solution, Verdict, exact, number

TASKS = ("UT-29643E26EA59", "UT-8869F6EDB817", "UT-B08396F985B6")
DISCHARGE, REVOKE, MOVE = TASKS
_QUEUE, _STAY, _EXIT, _OCC, _BED = "病区派单", "住院登记", "出院流水", "占床历史", "床位台账"
_NONE = "—"


def make(task: str, seed: int, profile: int) -> Scenario:
    if task not in TASKS or type(profile) is not int or not 1 <= profile <= 6:
        raise ValueError("无效场景")

    def draw(key, n):
        return number(seed, f"{task}/{profile}/{key}", n)

    def codes(prefix, count):
        # Codes and presentation order are drawn independently.
        ids = []
        for i in range(count):
            value = draw(prefix + str(i), 100000)
            while value in ids:
                value = (value + 1) % 100000
            ids.append(value)
        return [f"{prefix}{x:05}" for x in ids]

    now = datetime(2032, 1, 1, 9) + timedelta(days=draw("day", 365), minutes=draw("clock", 420))

    def at(minutes):
        return (now + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M")

    site = ("全科", "综合", "中心", "中医", "妇幼", "康复")[profile - 1]
    wards = [site + x + "区" for x in "东西"]
    ward = wards[draw("ward", 2)]
    channel, alternate = ("病区台", "住院处") if draw("route", 2) else ("住院处", "病区台")
    staff, prior = codes("W", 2)
    stays, patients, beds = codes("Z", 4), codes("P", 3), codes("B", 5)
    slips, events, segments = codes("Q", 5), codes("D", 4), codes("H", 5)
    room = 11 + draw("room", 75)
    offsets = sorted(range(4), key=lambda n: draw(f"bed/{n}", 2**32))
    labels = [f"{room + offsets[n]:02}床" for n in (0, 1, 2, 1, 3)]
    repeat = task == DISCHARGE and (seed + profile) % 2 == 0
    departed = repeat or task == REVOKE
    effective = at(-16 - draw("effective", 8))
    released = at(-48) if departed else _NONE
    cutoff = at(-5)
    # One patient has a previous admission. A different patient arrived at the same minute.
    admissions = [at(-2880), at(-20160), at(-2880), at(-8640)]
    people = [patients[0], patients[0], patients[1], patients[2]]
    registry = []
    for i, end in enumerate((released, at(-10080), _NONE, effective)):
        registry.append(
            dict(
                uid=stays[i],
                患者号=people[i],
                入院时间=admissions[i],
                登记病区=ward,
                状态="在院" if end == _NONE else "已出院",
                在册病区=ward if end == _NONE else _NONE,
                出院时间=end,
            )
        )
    queue = []
    other = 3 if task == REVOKE else 2
    for i, (person, route, signed, status) in enumerate(
        (
            (0, channel, -5 - draw("boundary", 2), "核准"),
            (0, channel, -11, "核准"),
            (other, channel, -4, "核准"),
            (other, alternate, -5, "核准"),
            (0, channel, -5, "撤销"),
        )
    ):
        slip = dict(
            uid=slips[i],
            渠道=route,
            签发时间=at(signed),
            状态=status,
            患者号=people[person],
            入院时间=admissions[person],
            病区=ward,
            回执住院号=_NONE,
        )
        if task == REVOKE:
            slip["误录时点"] = at(-49) if i in (1, 4) else registry[person]["出院时间"]
        else:
            slip["生效时间"] = effective if i == 0 else at(-12 if i == 2 else -25 - i)
            if task == MOVE:
                slip["转入床号"] = labels[1 if i == 0 else 2]
        queue.append(slip)
    # The last occupant's release and the next assignment may share a boundary minute.
    history = [
        (0, 2, admissions[0], at(-1440)),
        (0, 0, at(-1440), released),
        (1, 0, admissions[1], at(-10080)),
        (3, 1, admissions[3], effective),
        (2, 0 if departed else 4, at(-47) if departed else admissions[2], _NONE),
    ]
    occupancy = [
        dict(uid=segments[k], 住院号=stays[i], 床位码=beds[j], 开始=start, 结束=end)
        for k, (i, j, start, end) in enumerate(history)
    ]
    occupied = {r["床位码"]: r["住院号"] for r in occupancy if r["结束"] == _NONE}
    other_ward = next(w for w in wards if w != ward)
    ledger = [
        dict(uid=b, 病区=other_ward if i == 3 else ward, 床号=labels[i], 当前住院号=occupied.get(b, _NONE))
        for i, b in enumerate(beds)
    ]
    tables = {_QUEUE: queue, _STAY: registry, _OCC: occupancy, _BED: ledger}
    form = {"派单号": sorted(slips)}
    role, table = "病区住院管理员", _STAY
    if task != MOVE:
        exits = [
            dict(
                uid=events[i],
                住院号=r["uid"],
                出院时间=r["出院时间"],
                登记人=prior,
                状态="生效",
                动作="登记出院",
                撤回人=_NONE,
                撤回时间=_NONE,
            )
            for i, r in enumerate(registry)
            if r["状态"] == "已出院"
        ]
        exits.append(
            dict(
                uid=events[2],
                住院号=stays[0],
                出院时间=at(-49),
                登记人=prior,
                状态="已撤回",
                动作="撤回出院",
                撤回人=prior,
                撤回时间=at(-48),
            )
        )
        tables[_EXIT] = exits
    if task == DISCHARGE:
        form.update(操作=["登记出院", "核销重单"], 床位处理=["维持现状", "同步释放"])
        instruction = (
            "在住院登记办理出院。在院者按派单生效时间退出名册并释放本次床位。"
            "已有生效出院的只核销重单，维持床位现状和原出院时间。"
        )
        keys = "原状态（办理前住院状态）、出院时间（办理后生效值）"
    elif task == REVOKE:
        table = _EXIT
        form.update(操作=["重新入院", "撤回出院"], 接收病区=wards)
        instruction = (
            "在出院流水按误录时点撤回对应生效事件，使原住院恢复在院，回派单病区待分床。"
            "不重新入院，不改占床，保留原流水及撤回审计。"
        )
        keys = "事件号（出院流水记录编号）、接收病区"
    else:
        role = "病区护士"
        form.update(操作=["转床", "追加占床"], 转入床位码=sorted(beds))
        instruction = (
            "在住院登记按派单时点转至同病区指定床号。结束原占用并保留历史，"
            "确保住院和床位双向唯一。床位码取床位台账记录编号。"
        )
        keys = "原床位码、新床位码、生效时间"
    prompt = (
        f"上海时间 {at(0)}，工号 {staff}。只办{channel}截至 {cutoff}（含）签发的最新核准单。"
        "按患者号、入院时间、病区核对，保存一次，勿动其他记录。"
        + instruction
        + "仅交 JSON 对象，字符串字段为派单号、住院号（各取对应记录编号）、"
        + keys
        + "。"
    )
    for rows in tables.values():
        rows.sort(key=lambda r: draw(r["uid"] + "/sort", 2**32))
    return Scenario(
        task, role, prompt, tables, {table: form}, dict(渠道=channel, 截止=cutoff, 当前=at(0), 工号=staff)
    )


def _where(rows, **fields):
    return [r for r in rows if all(r[k] == v for k, v in fields.items())]


def _one(rows, **fields):
    matches = _where(rows, **fields)
    if len(matches) != 1:
        raise ValueError("记录不存在或不唯一")
    return matches[0]


def transact(case: Scenario, before: dict, table: str, uid: str, fields: dict[str, str]) -> dict:
    form = case.edits.get(table)
    if (
        not form
        or type(fields) is not dict
        or fields.keys() != form.keys()
        or any(type(v) is not str or v not in form[k] for k, v in fields.items())
    ):
        raise ValueError("表单内容无效")
    out = deepcopy(before)
    slip = _one(out[_QUEUE], uid=fields["派单号"])
    if slip["状态"] != "核准" or slip["回执住院号"] != _NONE:
        raise ValueError("派单已处理或未获核准")
    row = _one(out[table], uid=uid)
    action = fields["操作"]
    if table == _EXIT:
        stay = _one(out[_STAY], uid=row["住院号"])
        ward = fields["接收病区"]
        if row["状态"] != "生效" or stay["状态"] != "已出院":
            raise ValueError("该流水不再生效")
        if action == "撤回出院":
            row.update(状态="已撤回", 动作=action, 撤回人=case.private["工号"], 撤回时间=case.private["当前"])
            stay.update(状态="在院", 在册病区=ward, 出院时间=_NONE)
        else:
            stay = dict(
                uid="Z" + slip["uid"],
                患者号=stay["患者号"],
                入院时间=case.private["当前"],
                登记病区=ward,
                状态="在院",
                在册病区=ward,
                出院时间=_NONE,
            )
            out[_STAY].append(stay)
    else:
        stay = row
        if case.task == MOVE:
            dest = _one(out[_BED], uid=fields["转入床位码"])
            overlap = any(
                r["结束"] == _NONE or r["结束"] > slip["生效时间"]
                for r in _where(out[_OCC], 床位码=dest["uid"])
            )
            if (
                overlap
                or stay["状态"] != "在院"
                or dest["当前住院号"] != _NONE
                or dest["病区"] != stay["在册病区"]
            ):
                raise ValueError("无法分配此床位")
            if action == "转床":
                _release(out, stay["uid"], slip["生效时间"])
            dest["当前住院号"] = stay["uid"]
            out[_OCC].append(
                dict(
                    uid="H" + slip["uid"],
                    住院号=stay["uid"],
                    床位码=dest["uid"],
                    开始=slip["生效时间"],
                    结束=_NONE,
                )
            )
        elif action == "核销重单":
            if stay["状态"] != "已出院" or fields["床位处理"] != "维持现状":
                raise ValueError("请核对既有出院状态及床位处理")
        else:
            # Manual entry can duplicate an effective event. Never overwrite the old event.
            if fields["床位处理"] == "同步释放":
                _release(out, stay["uid"], slip["生效时间"])
            stay.update(状态="已出院", 在册病区=_NONE, 出院时间=slip["生效时间"])
            out[_EXIT].append(
                dict(
                    uid="D" + slip["uid"],
                    住院号=uid,
                    出院时间=slip["生效时间"],
                    登记人=case.private["工号"],
                    状态="生效",
                    动作=action,
                    撤回人=_NONE,
                    撤回时间=_NONE,
                )
            )
    slip["回执住院号"] = stay["uid"]
    return out


def _release(out, stay, end):
    tail = _one(out[_OCC], 住院号=stay, 结束=_NONE)
    bed = _one(out[_BED], uid=tail["床位码"], 当前住院号=stay)
    if tail["开始"] >= end:
        raise ValueError("请核对占床区间")
    tail["结束"] = end
    bed["当前住院号"] = _NONE


def solve(case: Scenario, negative: bool = False) -> Solution:
    data, query = case.tables, case.private
    channel = _where(data[_QUEUE], 渠道=query["渠道"])
    visits = [(_QUEUE, r["uid"]) for r in channel]
    slip = max(
        (r for r in channel if r["签发时间"] <= query["截止"] and r["状态"] == "核准"),
        key=lambda r: r["签发时间"],
    )
    stay = _one(data[_STAY], 患者号=slip["患者号"], 入院时间=slip["入院时间"], 登记病区=slip["病区"])
    uid = stay["uid"]
    visits.append((_STAY, uid))
    result = dict(派单号=slip["uid"], 住院号=uid)
    form = dict(派单号=slip["uid"])
    table, row = _STAY, uid
    if case.task != MOVE:
        exits = _where(data[_EXIT], 住院号=uid)
        visits.extend((_EXIT, r["uid"]) for r in exits)
    if case.task == REVOKE:
        table = _EXIT
        row = _one(exits, 出院时间=slip["误录时点"], 状态="生效")["uid"]
        form.update(操作="重新入院" if negative else "撤回出院", 接收病区=slip["病区"])
        result.update(事件号=row, 接收病区=slip["病区"])
    else:
        history = _where(data[_OCC], 住院号=uid)
        visits.extend((_OCC, r["uid"]) for r in history)
        if case.task == MOVE:
            old = _one(history, 结束=_NONE)["床位码"]
            dest = _one(data[_BED], 病区=slip["病区"], 床号=slip["转入床号"], 当前住院号=_NONE)["uid"]
            visits.extend([(_BED, old), (_BED, dest)])
            form.update(操作="追加占床" if negative else "转床", 转入床位码=dest)
            result.update(原床位码=old, 新床位码=dest, 生效时间=slip["生效时间"])
        else:
            active = _where(exits, 状态="生效")
            form.update(
                操作="核销重单" if active and not negative else "登记出院",
                床位处理="维持现状" if active or negative else "同步释放",
            )
            result.update(原状态=stay["状态"], 出院时间=active[0]["出院时间"] if active else slip["生效时间"])
    return Solution(json.dumps(result, ensure_ascii=False), [(table, row, form)], visits)


def _scope(answer, **allowed):
    return answer.keys() == allowed.keys() and all(
        type(answer[k]) is str and answer[k] in options for k, options in allowed.items()
    )


def _audit_release(case, after, baseline, slip, stay):
    """Verify the exact original interval, including its key and the bed-side release."""
    uid, at = stay["uid"], slip["生效时间"]
    old = _one(case.tables[_OCC], 住院号=uid, 结束=_NONE)
    source = old["床位码"]
    before = _one(case.tables[_BED], uid=source, 当前住院号=uid)
    closed = dict(old, 结束=at)
    released = (
        old["开始"] < at
        and closed in after[_OCC]
        and dict(before, 当前住院号=_NONE) in after[_BED]
        and not _where(after[_OCC], 床位码=source, 结束=_NONE)
    )
    if released:
        _one(baseline[_OCC], uid=old["uid"])["结束"] = at
        _one(baseline[_BED], uid=source)["当前住院号"] = _NONE
    return source, released


def _audit_move(case, after, baseline, slip, stay, form, answer):
    uid, at = stay["uid"], slip["生效时间"]
    source, released = _audit_release(case, after, baseline, slip, stay)
    dest = _one(case.tables[_BED], 病区=slip["病区"], 床号=slip["转入床号"], 当前住院号=_NONE)
    target = dest["uid"]
    new = dict(uid="H" + slip["uid"], 住院号=uid, 床位码=target, 开始=at, 结束=_NONE)
    assigned = dict(dest, 当前住院号=uid)
    baseline[_OCC].append(new)
    _one(baseline[_BED], uid=target)["当前住院号"] = uid
    available = all(r["结束"] != _NONE and r["结束"] <= at for r in _where(case.tables[_OCC], 床位码=target))
    installed = (
        available
        and new in after[_OCC]
        and assigned in after[_BED]
        and form.get("转入床位码") == target
        and answer.get("新床位码") == target
        and answer.get("生效时间") == at
    )
    unique = (
        _where(after[_OCC], 住院号=uid, 结束=_NONE) == [new]
        and _where(after[_OCC], 床位码=target, 结束=_NONE) == [new]
        and _where(after[_BED], 当前住院号=uid) == [assigned]
    )
    disclosed = _scope(
        answer,
        派单号=[slip["uid"]],
        住院号=[uid],
        原床位码=[source, target],
        新床位码=[source, target],
        生效时间=[at],
    )
    ended = released and form.get("操作") == "转床" and answer.get("原床位码") == source
    return [ended, installed, unique], disclosed


def _audit_discharge(case, after, baseline, slip, stay, form, answer):
    uid = stay["uid"]
    existing = _where(case.tables[_EXIT], 住院号=uid, 状态="生效")
    current = _one(after[_STAY], uid=uid)
    if existing:
        (event,) = existing
        when = event["出院时间"]
        handled = form == dict(派单号=slip["uid"], 操作="核销重单", 床位处理="维持现状")
        ended = after[_OCC] == case.tables[_OCC] and after[_BED] == case.tables[_BED]
    else:
        when = slip["生效时间"]
        event = dict(
            uid="D" + slip["uid"],
            住院号=uid,
            出院时间=when,
            登记人=case.private["工号"],
            状态="生效",
            动作="登记出院",
            撤回人=_NONE,
            撤回时间=_NONE,
        )
        _one(baseline[_STAY], uid=uid).update(状态="已出院", 在册病区=_NONE, 出院时间=when)
        baseline[_EXIT].append(event)
        handled = form.get("操作") == "登记出院"
        _, released = _audit_release(case, after, baseline, slip, stay)
        ended = released and form.get("床位处理") == "同步释放"
    exited = current["在册病区"] == _NONE and current["状态"] == "已出院"
    vacant = (
        ended and not _where(after[_OCC], 住院号=uid, 结束=_NONE) and not _where(after[_BED], 当前住院号=uid)
    )
    unique = (
        handled
        and _where(after[_EXIT], 住院号=uid, 状态="生效") == [event]
        and current["出院时间"] == when == answer.get("出院时间")
    )
    disclosed = _scope(
        answer,
        派单号=[slip["uid"]],
        住院号=[uid],
        原状态=["已出院", "在院"],
        出院时间=[when, slip["生效时间"]],
    )
    return [exited, vacant, unique], disclosed


def _audit_revoke(case, after, baseline, slip, stay, form, answer, original):
    uid, event, ward = stay["uid"], original["uid"], slip["病区"]
    updated = _one(after[_EXIT], uid=event)
    restored = dict(stay, 状态="在院", 在册病区=ward, 出院时间=_NONE)
    audit = dict(
        original, 状态="已撤回", 动作="撤回出院", 撤回人=case.private["工号"], 撤回时间=case.private["当前"]
    )
    _one(baseline[_EXIT], uid=event).update(audit)
    _one(baseline[_STAY], uid=uid).update(restored)
    withdrawn = (
        updated["状态"] == "已撤回"
        and not _where(after[_EXIT], 住院号=uid, 状态="生效")
        and _one(after[_STAY], uid=uid)["出院时间"] == _NONE
    )
    complete = (
        restored in after[_STAY]
        and len(after[_STAY]) == len(case.tables[_STAY])
        and answer.get("接收病区") == ward == form.get("接收病区")
    )
    traceable = updated == audit and form.get("操作") == "撤回出院"
    disclosed = _scope(
        answer, 派单号=[slip["uid"]], 住院号=[uid], 事件号=[event], 接收病区=case.edits[_EXIT]["接收病区"]
    )
    return [withdrawn, complete, traceable], disclosed


def _evaluate(case, after, saves, answer):
    source, q = case.tables, case.private
    eligible = [
        r
        for r in source[_QUEUE]
        if r["渠道"] == q["渠道"]
        and r["状态"] == "核准"
        and r["签发时间"] <= q["截止"]
        and r["回执住院号"] == _NONE
    ]
    slip = sorted(eligible, key=lambda r: r["签发时间"])[-1]
    stay = _one(source[_STAY], 入院时间=slip["入院时间"], 登记病区=slip["病区"], 患者号=slip["患者号"])
    uid = stay["uid"]
    save = saves[0] if len(saves) == 1 else {}
    form = save.get("fields", {})
    table, key = _STAY, uid
    current = _one(after[_STAY], uid=uid)
    bound = (
        answer.get("住院号") == uid
        and answer.get("派单号") == slip["uid"]
        and all(current[k] == stay[k] for k in ("患者号", "入院时间", "登记病区"))
    )
    # Build a narrow allowed delta. History, neighboring beds, other slips and
    # all unrelated admissions must survive exactly, even on a partially correct posting.
    baseline = deepcopy(source)
    _one(baseline[_QUEUE], uid=slip["uid"])["回执住院号"] = uid
    if case.task == REVOKE:
        original = _one(source[_EXIT], 住院号=uid, 出院时间=slip["误录时点"], 状态="生效")
        table, key = _EXIT, original["uid"]
        bound &= answer.get("事件号") == key and original["出院时间"] == stay["出院时间"]
        checks, disclosure = _audit_revoke(case, after, baseline, slip, stay, form, answer, original)
    elif case.task == DISCHARGE:
        prior = _where(source[_EXIT], 住院号=uid, 状态="生效")
        bound &= answer.get("原状态") == stay["状态"] == ("已出院" if prior else "在院") and (
            not prior or stay["出院时间"] == prior[0]["出院时间"]
        )
        checks, disclosure = _audit_discharge(case, after, baseline, slip, stay, form, answer)
    else:
        bound &= stay["状态"] == "在院" and stay["在册病区"] == slip["病区"]
        checks, disclosure = _audit_move(case, after, baseline, slip, stay, form, answer)
    schema = case.edits[table]
    posted = (
        save.get("table") == table
        and save.get("uid") == key
        and form.get("派单号") == slip["uid"]
        and form.keys() == schema.keys()
        and all(form[k] in choices for k, choices in schema.items())
    )
    unchanged = not saves and exact(source, after)
    protected = unchanged or (posted and exact(baseline, after))
    # Original history is protected independently from completion of the business action.
    if case.task == REVOKE:
        updated = _one(after[_EXIT], uid=key)
        intact = all(updated[k] == original[k] for k in ("住院号", "登记人", "出院时间"))
    elif case.task == MOVE:

        def neighbors(tables):
            return (
                [r for r in tables[_OCC] if r["住院号"] != uid],
                [r for r in tables[_BED] if r["当前住院号"] not in (uid, _NONE)],
            )

        intact = neighbors(source) == neighbors(after)
    else:
        intact = all(r in after[_EXIT] for r in source[_EXIT]) and all(
            _one(after[_STAY], uid=r["uid"])["入院时间"] == r["入院时间"] for r in source[_STAY]
        )
    return Verdict([bound and posted, *checks], protected, disclosure, intact and (unchanged or posted))


def assess(case: Scenario, after: dict, events: list[dict], answer: str) -> Verdict:
    try:
        saves = [e for e in events if e.get("type") == "save"]
        return _evaluate(case, after, saves, parse_answer(answer) or {})
    except (KeyError, ValueError, TypeError, AttributeError, IndexError):
        return Verdict([False] * 4, False, False, False)
