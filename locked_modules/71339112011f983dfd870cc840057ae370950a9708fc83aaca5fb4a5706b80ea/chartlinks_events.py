"""New synthetic transfer-time linkage GUI cases. Independent of API-only row identifiers."""

import hashlib
import json
from datetime import datetime, timedelta

VERSION = "desk-admission-trace-v1"
TASK = "UT-182EED40F2FC"
TASKS = (TASK,)
PROFILES = tuple(range(1, 7))
ROLE = "clinical"
GRANT = "Benchmark Admission Link Reader"
START = "patient_chart"
BASIS = "住院资料核对岗。只读合成记录。时钟为东八区，区间含起点、不含终点。"


def check(ok, tag):
    if not ok:
        raise ValueError("chartlinks_" + tag)


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    ).hexdigest()


def site(p):
    check(type(p) is int and p in PROFILES, "profile")
    return f"H30-MARLEY-P{p:02}"


def actor(t):
    check(t == TASK, "task")
    return "admission-links@example.invalid"


def fixture(name):
    p = int(name[-1])
    check(site(p) == name, "site")
    keys = set()

    def key(prefix, *parts):
        token = prefix + digest([VERSION, name, prefix, *parts])[:7].upper()
        check(token not in keys, "duplicate")
        keys.add(token)
        return token

    transfer = datetime(2025, p + 3, 10 + p, 13 + p, 3 + 5 * p)

    def wall(minutes):
        return (transfer + timedelta(minutes=minutes)).isoformat(" ", timespec="seconds")

    twin = key("Z")
    people = [key("P", j) for j in range(2)]
    docs = [key("H", j) for j in range(2)]
    stays = [key("S", i) for i in range(3)]
    visits = [key("V", i) for i in range(3)]
    charts = [dict(patient=people[i], current=stays[i + 1], title=twin) for i in range(2)]
    admissions = []
    beds = []
    moves = []
    # Prior completed visit, current admission, and a namesake admitted the same day.
    for i, person in enumerate((0, 0, 1)):
        count = 1 if i == 0 else (2 + (p % 2) if i == 1 else 1 + (p % 3))
        first = -31003 if i == 0 else -342 - i
        until = -28009 if i == 0 else None
        admissions.append(
            dict(
                stay=stays[i],
                patient=people[person],
                visit=visits[i],
                admission=wall(first),
                discharge=wall(until) if until is not None else None,
                day=wall(first)[:10],
                doctor=docs[(i + p) % 2],
                status="Discharged" if i == 0 else "Admitted",
            )
        )
        times = [first] + ([-177] if count == 3 else []) + ([0] if count > 1 else []) + [until]
        for j in range(count):
            bed = key("B", i, j)
            closed = times[j + 1] is not None
            beds.append(dict(bed=bed, state="Vacant" if closed else "Occupied"))
            moves.append(
                dict(
                    stay=stays[i],
                    idx=j + 1,
                    row=key("O", i, j),
                    bed=bed,
                    since=wall(times[j]),
                    until=wall(times[j + 1]) if closed else None,
                    left=int(closed),
                )
            )
    return dict(
        site=name,
        at=wall(0 if p in (1, 2, 5) else p + 2),
        department=key("D"),
        ward=key("W"),
        charts=sorted(charts, key=lambda r: r["patient"]),
        admissions=sorted(admissions, key=lambda r: r["stay"]),
        beds=sorted(beds, key=lambda r: r["bed"]),
        moves=sorted(moves, key=lambda r: r["row"]),
        patient=people[0],
    )


def plan(p):
    return dict(version=VERSION, profile=p, fixture=fixture(site(p)))


def query(t, p):
    actor(t)
    d = plan(p)["fixture"]
    # Only preparer knows the starting chart. The current stay and source
    # encounter are both unknown at the point of handoff.
    (record,) = [x for x in d["charts"] if x["patient"] == d["patient"]]
    (target,) = [x for x in d["moves"] if x["stay"] == record["current"] and not x["left"]]
    return dict(patient=d["patient"], bed=target["bed"], at=d["at"])


def witness(p, history):
    data = plan(p)
    check(
        digest(history) == digest({k: data["fixture"][k] for k in ("charts", "admissions", "beds", "moves")}),
        "history",
    )
    return digest(data)


def instruction(t, p):
    q = query(t, p)
    return BASIS + (
        f"现已打开患者 {q['patient']} 的主档。请沿当前在院登记核对来源接诊，并复核 {q['at']} 占用床位 {q['bed']} 的记录。"
        "排除同名患者、同一患者以前的住院和转出床位。不得改动、打印或导出。只交一个 JSON 对象，"
        "patient、encounter、stay、bed 依次为患者、来源接诊、当前住院和床位编号。"
        "occupancy 填本次住院下该条占床记录的行序号（从 1 开始的整数），"
        "at 为核对时点，since 为这条记录开始时间，均用 YYYY-MM-DD HH:MM:SS。不得附姓名。"
    )


def stage(t, p):
    return dict(role=ROLE, instruction=instruction(t, p))


def check_stage(t, p, observed, *, start):
    check(start == START and digest(stage(t, p)) == digest(observed), "stage")
    return digest(observed)
