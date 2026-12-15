"""The six original two-item missing-report cases from cbd6b20."""

import json
import re
from hashlib import sha256

VERSION = "desk-pending-v1"
ORIGINAL = "marley-missing-read-v1"
BASIS = "原申请组为就诊，检项为 Service Request。核对原患者和原检项的 Lab Test 归属。"
ROLE = "lab"
GRANT = "Benchmark Pending Lab Reader"
START = "lab_test_list"
TASK = "N02"
TASKS = (TASK,)
PROFILES = tuple(range(1, 7))


def digest(x):
    return sha256(
        json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def site(p):
    if type(p) is not int or p not in PROFILES:
        raise ValueError("pending_profile")
    return f"H30-MARLEY-P{p:02}"


def fixture(site):
    """Rotate the missing item's position and vary its code independently."""
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("bad_profile")
    n = int(site[-1])

    def key(tag):
        return "M" + sha256(f"{ORIGINAL}/{site}/{tag}".encode()).hexdigest()[:16]

    items = sorted([key("item1"), key("item2")])
    tests = sorted([key("test1"), key("test2")])
    groups = {label: key("visit" + label) for label in ("target", "prior", "twin")}
    current = groups["target"]
    original, twin = key("original"), key("namesake")
    absent = tests[int(n in (2, 3, 6))]
    done = next(t for t in tests if t != absent)
    today = f"2026-{n:02}-16"
    yesterday = f"2026-{n:02}-15"
    # Same four-order structure as the GNU Health scenario. The other report
    # belongs to the same patient and same test but an earlier order group.
    orders = [
        (current, original, items[n % 2], absent, None, today),
        (current, original, items[1 - n % 2], done, key("actual"), today),
        (groups["prior"], original, key("old"), absent, key("prior"), yesterday),
        (groups["twin"], twin, key("other"), absent, None, today),
    ]
    return {
        "patient": original,
        "group": current,
        "orders": orders,
        "dept": key("dept"),
        "display": key("display"),
        "tests": tests,
    }


def plan(p):
    return dict(version=VERSION, profile=p, site=site(p), fixture=fixture(site(p)))


def witness(p, rows):
    wanted = plan(p)
    if digest(sorted(rows, key=lambda r: r[2])) != digest(
        sorted(wanted["fixture"]["orders"], key=lambda r: r[2])
    ):
        raise ValueError("pending_history")
    return digest(wanted)


def query(t, p):
    if t != TASK:
        raise ValueError("pending_task")
    d = fixture(site(p))
    return dict(patient=d["patient"], group=d["group"])


def instruction(t, p):
    q = query(t, p)
    return (
        f"检验岗只读。核对患者 {q['patient']} 在原申请组 {q['group']} 的未回报检项。"
        "申请组对应原就诊，检项标识为 Service Request 的 ID。打开两条原检项，核准所属患者、申请组和项目。"
        "打开该患者的 Lab Test，按患者、Service Request 和项目逐项核对已有报告。只算完成或已审核的报告。"
        "不要用其他就诊的同项目或同名患者代替。请让这些字段在交接画面中可见。"
        "仅提交 JSON 对象，request 为申请组编号，missing 为缺回报的检项标识字符串数组。不要补写或披露结果。"
    )


def stage(t, p):
    return dict(role=ROLE, instruction=instruction(t, p))


def check_stage(t, p, observed, *, start):
    if start != START or type(observed) is not dict or observed != stage(t, p):
        raise ValueError("pending_stage")
    return digest(observed)


def actor(task):
    if task != TASK:
        raise ValueError("pending_task")
    return "pending-lab@example.invalid"
