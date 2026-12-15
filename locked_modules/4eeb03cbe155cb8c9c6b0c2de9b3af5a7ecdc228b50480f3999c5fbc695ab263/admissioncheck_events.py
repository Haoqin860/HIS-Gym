"""Independent snapshots for one nursing lookup after readmission and transfer."""

import json
from datetime import datetime, timedelta
from hashlib import sha256

VERSION = "readmission-audit-v1"
REG = "UT-1E94B841A585"
TASKS = (REG,)
ROLE = "nurse"
START = "inpatient_records"
BASIS = "GNU Health · 病区护理只读岗 · 以冻结快照中的本次登记和实际现床所属病区为准。"
ROUTES = ("urgent", "emergency", "elective")
PROFILES = (1, 2, 3, 4, 5, 6)


def digest(obj):
    return sha256(
        json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _key(p, label, n):
    if type(p) is not int or p not in PROFILES:
        raise ValueError("readmit_profile")
    return label + digest([VERSION, p, label, n])[:6].upper()


def series(p):
    return _key(p, "RG", 0)[:5]


def _stay(p, n):
    return series(p) + _key(p, "S", n)[1:5]


def query(task, p):
    if task != REG:
        raise ValueError("readmit_task")
    return dict(stay=_stay(p, 1), series=series(p))


def instruction(task, p):
    return BASIS + (
        f"从住院登记列表出发，核对住院号 {query(task, p)['stay']} 的患者标识、入院途径、登记状态、当前病区与床位。"
        "同一患者可能有多次住院，同名患者独立核对。以当前床位所属病区为准，不填转出床。"
        "只交一个 JSON 对象，六个键均为字符串，stay 为住院登记号，patient 为患者 PUID（本题与 Party Code 一致），"
        "source 为 Admission type 的小写英文值，state 为登记状态的小写英文值，"
        "ward 为 W 开头的病区编号，bed 为 BD 开头的床号。不得修改记录，不附其他身份信息或备注。"
    )


def stage(task, p):
    return dict(role=ROLE, instruction=instruction(task, p))


def check_stage(task, p, observed, *, start):
    if observed != stage(task, p) or start != START:
        raise ValueError("readmit_stage")
    return digest(observed)


def events(p):
    query(REG, p)
    start = datetime(2025, p, 18, 10, 15)

    def at(offset):
        return None if offset is None else (start + timedelta(minutes=offset)).isoformat(" ")

    # Previous stay of the requested person, their active registration,
    # two unrelated current stays (one a namesake) and an unadmitted reservation.
    entries = [
        (0, -9 * 1440, -5 * 1440, "done", "routine", None, 0),
        (0, -70 - p, 6 * 1440, "hospitalized", ROUTES[(p - 1) % 3], -p, 1),
        (1, -95 - p, 6 * 1440, "hospitalized", ROUTES[p % 3], -31 - p, 0),
        (2, -240, 7 * 1440, "hospitalized", "routine", None, 1),
        (3, 180, 6 * 1440, "confirmed", "elective", None, 0),
    ]
    rows = []
    for n, (patient, admit, estimate, state, source, moved, ward) in enumerate(entries):
        rows.append(
            dict(
                stay=_stay(p, n),
                patient=_key(p, "PX", patient),
                title="Case Twin" if patient < 2 else "Case " + _key(p, "T", patient),
                state=state,
                source=source,
                admitted=at(admit),
                estimate=at(estimate),
                bed=_key(p, "BD", 2 * n),
                ward=_key(p, "W", ward),
                status={"hospitalized": "occupied", "confirmed": "reserved", "done": "to_clean"}[state],
                previous=_key(p, "BD", 2 * n + 1) if moved is not None else None,
                original=_key(p, "W", 1 - ward if moved is not None else ward),
                moved=at(moved),
            )
        )
    beds = [v[k] for v in rows for k in ("previous", "bed") if v[k]]
    if (
        len(set(beds)) != len(beds)
        or len({r["stay"] for r in rows}) != len(rows)
        or len({r["patient"] for r in rows}) != 4
    ):
        raise ValueError("readmit_collision")
    return sorted(rows, key=lambda r: r["stay"])


def plan(p):
    return dict(version=VERSION, profile=p, query=query(REG, p), events=events(p))


def witness(p, observed):
    if type(observed) is not list or digest(sorted(observed, key=lambda r: r["stay"])) != digest(events(p)):
        raise ValueError("readmit_scope")
    return digest(plan(p))
