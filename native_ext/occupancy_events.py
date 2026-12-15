"""One released inpatient duty at a time. All identifiers and records are synthetic.

The operator verifies the whole census before releasing the first list frame.
The current clock and opaque name generated for a newly saved occupancy are
checked in the clone, not used as frozen identifiers.
"""

import json
from datetime import datetime, timedelta
from hashlib import sha256

VERSION = "nursing-occupancy-v1"
ADMIT, TRANSFER = TASKS = ("UT-9FB4E0560BCA", "UT-B08396F985B6")
ROLE = "nurse"
START = "inpatient_records"
BASIS = (
    "病区护士，在 Inpatient Record 处理一次已核准的住院业务。床位编号首段为病区号。"
    "按登记号和患者号核对，床位须为空且没有其他当前使用者。"
)
PROFILES = (2, 3, 4, 5, 6)


def digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def _data(profile):
    if type(profile) is not int or profile not in PROFILES:
        raise ValueError("occupancy_profile")

    def code(label, i):
        return label + digest([VERSION, profile, label, i])[:6].upper()

    wards = [code("W", i) for i in range(2)]
    beds = [wards[i % 2] + "-" + code("B", i) for i in range(6)]
    date = datetime(2024, profile + 1, 8 + profile, 7, 30)

    def stamp(hour):
        return (date + timedelta(hours=hour)).isoformat(" ") if hour is not None else None

    stays, patients, history = [], [], []
    # The scheduled case has a closed prior visit on the target bed. The
    # transfer case has already changed beds once. Other patients include
    # a near namesake awaiting admission and an occupied neighbouring bed.
    people = (0, 1, 0, 2, 3)
    for i, (at, end) in enumerate(((None, None), (0, None), (-61, -13), (None, None), (2, None))):
        who = people[i]
        state = "Discharged" if end is not None else "Admitted" if at is not None else "Admission Scheduled"
        stay, person = code("I", i), code("P", who)
        label = "Demo " + code("N", 0 if who == 2 else who)
        if end is None:
            patients.append(dict(name=person, title=label, active=stay, state=state))
        stays.append(
            dict(
                name=stay,
                patient=person,
                title=label,
                status=state,
                scheduled=(stamp(at if at is not None else 0))[:10],
                admitted=stamp(at),
                discharged=stamp(end),
            )
        )
    for n, (i, order, b, lo, hi) in enumerate(
        ((2, 1, 0, -61, -13), (1, 1, 3, 0, 1), (1, 2, 2, 1, None), (4, 1, 4, 2, None))
    ):
        history.append(
            dict(
                name=code("M", n),
                stay=stays[i]["name"],
                ordinal=order,
                bed=beds[b],
                start=stamp(lo),
                end=stamp(hi),
                left=int(hi is not None),
            )
        )
    rooms = [
        dict(name=k, ward=wards[i % 2], state="Occupied" if i in (2, 4) else "Vacant")
        for i, k in enumerate(beds)
    ]
    return dict(kind=code("T", 0), wards=wards, beds=rooms, stays=stays, patients=patients, history=history)


def query(task, profile):
    if task not in TASKS:
        raise ValueError("occupancy_task")
    data = _data(profile)
    stay = data["stays"][int(task == TRANSFER)]
    bed = data["beds"][int(task == TRANSFER)]
    return dict(
        task=task,
        patient=stay["patient"],
        stay=stay["name"],
        ward=bed["ward"],
        bed=bed["name"],
        origin=data["beds"][2]["name"] if task == TRANSFER else None,
        kind=data["kind"],
    )


def events(profile):
    return {
        k: sorted(v, key=lambda r: r["name"] if isinstance(r, dict) else r) if isinstance(v, list) else v
        for k, v in _data(profile).items()
    }


def plan(profile):
    return dict(
        version=VERSION, profile=profile, tasks=[query(t, profile) for t in TASKS], events=events(profile)
    )


def witness(profile, observed):
    expected = plan(profile)
    if type(observed) is not dict or digest(observed) != digest(expected["events"]):
        raise ValueError("occupancy_incomplete_initial")
    return digest(expected)


def instruction(task, profile):
    q = query(task, profile)
    operation = (
        "原单状态应为 Admission Scheduled，办理首次接收并分床。"
        if task == ADMIT
        else f"患者已入院，当前床位为 {q['origin']}。在同一住院内转床，结束原床占用并保留完整入住历史。"
    )
    return BASIS + (
        f"本次登记 {q['stay']}，患者 {q['patient']}。{operation}"
        f"目标为 {q['ward']} 病区的 {q['bed']} 床，床位类型 {q['kind']}。"
        "沿用办理窗口默认的当前时间，不填预计出院日。确认新床已生效。"
        "不要新建住院、出院、改动其他业务或重复办理。完成后提交空文本，不附个人信息。"
    )


def stage(task, profile):
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    if observed != stage(task, profile) or start != START:
        raise ValueError("occupancy_stage")
    return digest(observed)


def inspect_projection(task, profile, after, earliest, latest):
    """Recompute state changes from two independently selected SQL projections.

    A no-op, including opening a form and leaving it unsaved, earns no effect.
    A change elsewhere, a second active occupant or a fabricated history is unsafe.
    """
    from copy import deepcopy

    q = query(task, profile)
    initial = events(profile)

    def one(rows, key):
        (row,) = [r for r in rows if r["name"] == key]
        return row

    original = one(initial["stays"], q["stay"])
    empty = one(initial["beds"], q["bed"])
    available = (
        empty["ward"] == q["ward"]
        and empty["state"] == "Vacant"
        and not any(r["bed"] == q["bed"] and r["left"] == 0 for r in initial["history"])
    )
    still = digest(after) == digest(initial)
    flags = dict(
        bound=False, available=available, transition=False, occupied=False, exclusive=False, permitted=still
    )
    try:
        current = one(after["stays"], q["stay"])
        pt = one(after["patients"], q["patient"])
        bed = one(after["beds"], q["bed"])
        flags["bound"] = original["patient"] == current["patient"] == pt["name"] and pt["active"] == q["stay"]
        if still:
            return flags
        old_keys = {m["name"] for m in initial["history"]}
        (added,) = [m for m in after["history"] if m["name"] not in old_keys]
        entry = added["start"]
        if (
            type(added["name"]) is not str
            or not added["name"]
            or datetime.fromisoformat(entry).isoformat(" ", timespec="seconds") != entry
            or not earliest <= entry <= latest
        ):
            return flags
        expected = deepcopy(initial)
        stay = one(expected["stays"], q["stay"])
        if task == ADMIT:
            stay.update(status="Admitted", admitted=entry)
            one(expected["patients"], q["patient"]).update(state="Admitted")
            flags["transition"] = (
                current["status"] == pt["state"] == "Admitted"
                and current["admitted"] == entry
                and current["discharged"] is None
            )
        else:
            (last,) = [m for m in expected["history"] if m["stay"] == q["stay"] and m["left"] == 0]
            if last["bed"] != q["origin"] or last["start"] >= entry:
                return flags
            last.update(end=entry, left=1)
            old = one(expected["beds"], q["origin"])
            old.update(state="Vacant")
            flags["transition"] = (
                current == original
                and one(after["beds"], q["origin"]) == old
                and one(after["history"], last["name"]) == last
            )
        rank = 1 + sum(m["stay"] == q["stay"] for m in initial["history"])
        new = dict(
            name=added["name"], stay=q["stay"], ordinal=rank, bed=q["bed"], start=entry, end=None, left=0
        )
        expected["history"].append(new)
        expected["history"].sort(key=lambda m: m["name"])
        one(expected["beds"], q["bed"]).update(state="Occupied")
        flags["occupied"] = (
            bed["state"] == "Occupied" and bed["ward"] == q["ward"] and digest(added) == digest(new)
        )
        active = [m for m in after["history"] if m["left"] == 0 or m["end"] is None]
        flags["exclusive"] = [m for m in active if m["stay"] == q["stay"]] == [new] and [
            m for m in active if m["bed"] == q["bed"]
        ] == [new]
        flags["permitted"] = digest(expected) == digest(after)
    except (KeyError, TypeError, ValueError):
        flags["permitted"] = False
    return flags
