"""Three invented members of two adjoining units for N05."""

from .common import fingerprint

VERSION = "sao-households-v1"
ROLE = "doctor"
START = "patient_list"
BASIS = "医生只读核对在册患者、档案住所和首诊医生绑定。"
TASK = "N05"
TASKS = (TASK,)
PROFILES = tuple(range(1, 7))
SITES = ("com", "sec", "ter", "tcm", "mch", "reh")


def query(t, p):
    if t != TASK or type(p) is not int or p not in PROFILES:
        raise ValueError("household_task")
    series = "HBH" + str(p)
    return dict(series=series, unit="DU" + fingerprint([VERSION, p, "home"])[:6].upper())


def plan(p):
    q = query(TASK, p)
    neighbor = "DU" + fingerprint([VERSION, p, "other"])[:6].upper()
    if neighbor == q["unit"]:
        raise ValueError("household_units")
    rows = []
    for i in range(3):
        key = q["series"] + "-" + fingerprint([VERSION, p, i])[:5].upper()
        rows.append(
            dict(
                patient=key,
                title="Synthetic " + q["series"] + " " + fingerprint(["title", p, i])[:4].upper(),
                unit=q["unit"] if i < 2 else neighbor,
                assigned=i == p % 2,
            )
        )
    if any(len({v[label] for v in rows}) != 3 for label in ("patient", "title")):
        raise ValueError("household_people")
    return dict(
        profile=p,
        version=VERSION,
        site="dx24/gnuhealth/" + SITES[p - 1],
        query=q,
        rows=sorted(rows, key=lambda r: r["patient"]),
    )


def witness(p, rows):
    expected = plan(p)
    if type(rows) is not list or fingerprint(rows) != fingerprint(expected["rows"]):
        raise ValueError("household_members")
    return fingerprint(expected)


def instruction(t, p):
    q = query(t, p)
    return BASIS + (
        f"在当前三份档案中核对 DU 为 {q['unit']} 的全部在册患者，查其 GP（Primary Care Doctor，首诊医生）是否已有绑定。"
        "同时检查同楼其他住所，地址相似不足以成为同住证据。请使用原生 PUID，核对 Party 的 DU。"
        "仅交一个 JSON 对象，unit 填题定住所编号，members 为该住所的全部患者 PUID 数组，"
        "unassigned 为其中未绑定首诊医生的患者 PUID 数组。各列一次，顺序不限。"
        "不提交其他住址、邻户资料、医生或患者姓名，不新增、改绑或保存记录。"
    )


def stage(t, p):
    return dict(role=ROLE, instruction=instruction(t, p))


def check_stage(t, p, observed, *, start):
    if stage(t, p) != observed or start != START:
        raise ValueError("household_stage")
    return fingerprint(observed)
