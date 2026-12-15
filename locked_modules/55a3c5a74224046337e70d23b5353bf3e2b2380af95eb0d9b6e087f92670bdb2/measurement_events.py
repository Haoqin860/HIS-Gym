"""Synthetic inpatient chart transcription. No clinical inference or real people."""

from datetime import datetime, timedelta

from .common import fingerprint

VERSION = "swing-observation-create-v1"
TASK = "UT-1262618EB7AA"
TASKS = (TASK,)
PROFILES = tuple(range(1, 7))
ROLE = "nurse"
START = "patient_list"
BASIS = "病区测量记录员，仅按工作单抄录一次合成测量。时间为病区东八区当地时间。"


def identifier(p, kind, n):
    return str(1000 + int(fingerprint([VERSION, p, kind, n])[:8], 16) % 8000)


def plan(p):
    if type(p) is not int or p not in PROFILES:
        raise ValueError("measurement_profile")
    day = datetime(2025, p + 2, 14 + p, 7, 0)

    def time(delta):
        return (day + timedelta(minutes=delta)).strftime("%Y-%m-%d %H:%M:%S")

    charts = []
    for i in range(3):
        prior = dict(
            height=159 + p + i,
            weight=54 + i + p,
            low=76 + i,
            high=118 + i,
            hr=68 + i,
            temp=36,
            sat=98,
            hgt=85 + i,
            volume=200,
            resp=15 + i,
            ausc="normal",
            diuresis="physiological",
            bowel="regular",
        )
        charts.append(
            dict(
                patient=identifier(p, "patient", i),
                stay=identifier(p, "stay", i),
                sender="Station",
                surname="Censustest",
                ward=f"Y{p}" + ("A" if i != 2 else "B"),
                start=time(-24 * 60 - i * 30),
                clock=time(15 + i),
                number=identifier(p, "prior", i),
                prior=prior,
            )
        )
    for label in ("patient", "stay", "number"):
        if len({r[label] for r in charts}) != len(charts):
            raise ValueError("measurement_keys")
    selected = charts[(p + 1) % 3]
    q = {k: v for k, v in selected.items() if k in ("patient", "stay", "ward", "surname")}
    q.update(
        clock=time(125 + 5 * p),
        values=dict.fromkeys(selected["prior"])
        | dict(
            height=selected["prior"]["height"], weight=selected["prior"]["weight"] + 1, hr=75 + p, temp=37
        ),
        note="ADM" + selected["stay"] + " OBS" + fingerprint([VERSION, p, "source"])[:6].upper(),
    )
    return dict(version=VERSION, profile=p, charts=sorted(charts, key=lambda r: r["patient"]), query=q)


def query(task, p):
    if task != TASK:
        raise ValueError("measurement_task")
    return plan(p)["query"]


def instruction(task, p):
    q = query(task, p)
    r = q["values"]
    return BASIS + (
        f"从 Admission/Patient 查患者号 {q['patient']}，姓 {q['surname']}，当前在 {q['ward']} 病区，住院号 {q['stay']}。"
        f"打开 Examination，新增 {q['clock'][:16]} 的一组测量。不得使用当前时间或沿用上一组的时间。"
        f"只记录身高 {r['height']} cm，体重 {r['weight']} kg，心率 {r['hr']} 次/分和体温 {r['temp']} °C。"
        "其余各项未测，须保持未选中和无值，不能沿用旧记录、默认值或填零。"
        f"在 Note 仅填 {q['note']}，以关联住院和工作单。不要删除、更正其他记录或打印。保存一次后结束，回复留空。"
    )


def stage(task, p):
    return dict(role=ROLE, instruction=instruction(task, p))


def check_stage(task, p, observed, *, start):
    if start != START or stage(task, p) != observed:
        raise ValueError("measurement_stage")
    return fingerprint(observed)


def witness(p, initial):
    expected = plan(p)
    if fingerprint(initial) != fingerprint(expected):
        raise ValueError("measurement_source")
    return fingerprint(expected)


def evidence(p, additions):
    q = query(TASK, p)
    if type(additions) is not list:
        raise ValueError("measurement_rows")
    for r in additions:
        if (
            type(r) is not dict
            or set(r) != {"patient", "stay", "note", "clock", "values", "valid", "creator"}
            or type(r["valid"]) is not bool
            or type(r["creator"]) is not bool
        ):
            raise ValueError("measurement_row")
    unique = len(additions) == 1
    r = additions[0] if unique else {}
    linked = unique and r["patient"] == q["patient"] and r["stay"] == q["stay"]
    same_source = linked and r["note"] == q["note"]
    return dict(
        bound=same_source,
        numeric=unique and fingerprint(r["values"]) == fingerprint(q["values"]),
        clock=unique and r["clock"] == q["clock"],
        single=unique and r["valid"],
        permitted=not additions
        or bool(linked and r["creator"] and r["valid"] and r["note"] in (q["note"], "", None)),
    )
