"""Replay the six synthetic Service Request fixtures of 1b7da0c with GUI-only observations."""

import json
import re
from hashlib import sha256

ORIGINAL = "marley-records-read-v1"
SCOPE = "marley-records-scope.json"
DRAFT, REQUEST = ["UT-2691B9130A9C", "UT-0FB1C90013E7"]
RULES = {
    "UT-2691B9130A9C": "4865d1819221aa5527846f29ab0731502c639f45b665a641ae9b4a41394d2564",
    "UT-0FB1C90013E7": "65dae8bbd80a58b2012612aab473d90514f3187435c92fb38f24076637701dba",
}

VISIT, ORDER, TEST = "Patient Encounter", "Service Request", "Lab Test Template"
RX, PAT, APPT = "Lab Prescription", "Patient", "Patient Appointment"
CODE = "Code Value"
EXTRA_ROLES = {
    "doctor": ("Benchmark Encounter Draft Reader",),
    "request": ("Benchmark Lab Order Reviewer",),
}
MODELS = {"doctor": (VISIT,), "request": (ORDER, TEST)}
EXTRA_TABLES = (ORDER, TEST, RX, CODE, "Lab Test", "Clinical Note")
PAGE = 1

PRIORITIES = ("Routine-Priority", "Urgent-Priority", "ASAP-Priority")
STATES = ("active-Request Status", "on-hold-Request Status")
PARAS = ("complaint", "history", "assessment", "plan")
HEADINGS = ("主诉", "经过", "评估", "计划")


def fixture(site):
    """A later draft, an earlier submission and a namesake make time and name insufficient."""
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("unexpected_site")
    n = int(site[-1])

    def key(label):
        return "B" + sha256(f"{site}/{ORIGINAL}/{label}".encode()).hexdigest()[:14]

    def keys(kind):
        values = sorted(key(kind + str(i)) for i in range(3))
        values.insert(0, values.pop(1 + n % 2))
        return values + [key(kind + "twin")]

    person, twin = key("chart"), key("other")
    date = f"2026-{n:02}-17"
    visits = {}
    for label, number, hour in zip("ABCD", keys("visit"), [13, 16, 10, 13], strict=True):
        sections = [f"示例{h} {key(label + h)[1:8]}" for h in HEADINGS]
        visits[label] = dict(
            number=number,
            chart=twin if label == "D" else person,
            appointment=key(label + "appointment"),
            day=date,
            clock=f"{hour:02}:{10 + n:02}:00",
            booking=f"{hour:02}:00:00",
            edited=f"2026-{n:02}-18 {hour:02}:20:00",
            submitted=int(label == "C"),
            sections=sections,
        )
    # Separate submitted encounters for the namesake and a prior order.
    for label, source in (("E", "D"), ("F", "C")):
        visits[label] = dict(
            visits[source],
            number=key(label + "visit"),
            appointment=key(label + "appointment"),
            day=f"2026-{n:02}-16" if label == "F" else date,
            submitted=1,
            clock=f"10:{10 + n:02}:00",
            booking="10:00:00",
            sections=[f"示例{h} {key(label + h)[1:8]}" for h in HEADINGS],
        )
    # D is a namesake at the exact encounter time of A. E is a namesake at C's time.
    instruments = [dict(name="Panel-" + key("test")[1:9] + "-" + k, code=key("lab") + k) for k in "12"]
    ids = keys("order")
    target = n % 2
    orders = {}
    for i, (label, parent) in enumerate(zip("ABCD", "CCFE", strict=True)):
        orders[label] = dict(
            number=ids[i],
            parent=parent,
            test=1 - target if i == 1 else target,
            priority=PRIORITIES[1 + int(n in (1, 4, 6))] if i == 0 else PRIORITIES[0],
            # Encounter-generated lab requests have quantity one per item.
            quantity=1,
            state=STATES[(int(n in (2, 3, 6)) + int(i != 0)) % 2],
            position=2 if i == 1 else 1,
        )
    return dict(
        display=key("display"),
        dept=key("dept"),
        visits=visits,
        tests=instruments,
        orders=orders,
    )


def setup_digest(site):
    material = [ORIGINAL, site, RULES, EXTRA_ROLES, fixture(site)]
    return sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()


COLD = {
    1: "c0790dbfe66056e352199a11f68dd7a118c2957822915eb7b27acbe7ed3f30a3",
    2: "553b435fbeb27563c821cb47740290e2cd5169e40ad85637b07b37d0d3c1a989",
    3: "dc123eaddd0a490c9cf9aebef15baab86efb4c173350584a45d6cc95d9467912",
    4: "b7bea9f6b613728deb6473215525a83721557be6e0f0a7310420ea303511fb61",
    5: "e5780a99a4bb15fda991b614ea15d30968ec94a3c2b4bf37794edca5aff11a29",
    6: "bd8337691da455ca4980e9cd9ab60a113c1c0714ff24cfd5ccaeba3007522de1",
}
PINS = {
    1: "9d98cf14c37e7890e1bc7b9bf9e1bb48b63734e0be1a9e4f1933b2fe0e2134b7",
    2: "352a4c50c152786828570a809ffd412c6f5e32a98f8192a1ad68e6d57b16c32a",
    3: "8e2efa23850523d198ca7359107df302902f2f71746cd5c1d896d8eb7e404441",
    4: "1e9d53598e96072bf2c4314ea7fb89472bb345ce739219b2ee2866c1a52d1e22",
    5: "3899da1a7dd36cfec839dd56e7d1ae045a6e04c6cc3d0a9411281251f7c7c276",
    6: "f23ff6c974bf189f734e0fcf83a9e6d474e7ebafa89f5e68919a73fff0a62a51",
}

VERSION = "desk-order-sibling-v2"
TASK = REQUEST
TASKS = (TASK,)
ROLE = "request"
START = "service_request_sibling"
GRANT = EXTRA_ROLES["request"][0]
BASIS = "检验申请资料核对岗。只读 Service Request 和 Lab Test Template。"
PROFILES = tuple(range(1, 7))


def actor(t):
    if t != TASK:
        raise ValueError("requisition_task")
    return "requisition-review@example.invalid"


def site(p):
    if type(p) is not int or p not in PROFILES:
        raise ValueError("requisition_site")
    return f"H30-MARLEY-P{p:02}"


def digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    ).hexdigest()


def plan(p):
    key = site(p)
    original = sha256(json.dumps(["h30/" + key, COLD[p], setup_digest(key)]).encode()).hexdigest()
    if original != PINS[p]:
        raise ValueError("requisition_history")
    return dict(version=VERSION, profile=p, site=key, original=original, fixture=fixture(key))


def witness(p, rows):
    schedule = plan(p)
    d = schedule["fixture"]
    expected = {}
    for label, o in d["orders"].items():
        t = d["tests"][o["test"]]
        v = d["visits"][o["parent"]]
        expected[label] = dict(
            request=o["number"],
            patient=v["chart"],
            encounter=v["number"],
            test=t["name"],
            code=t["code"],
            priority=o["priority"],
            quantity=o["quantity"],
            status=o["state"],
            docstatus=1,
        )
    if digest(rows) != digest(expected):
        raise ValueError("requisition_links")
    return digest(schedule)


def query(t, p):
    actor(t)
    orders = plan(p)["fixture"]["orders"]
    target, other = orders["A"], orders["B"]
    if (
        target["number"] == other["number"]
        or target["parent"] != other["parent"]
        or target["test"] == other["test"]
    ):
        raise ValueError("requisition_handoff")
    return {"request": target["number"], "start": other["number"]}


def instruction(t, p):
    return BASIS + (
        f"当前打开同组的另一项。请核对申请 {query(t, p)['request']} 及原模板。不改动单据，只交一个 JSON 对象。"
        "request、patient、encounter 分别为原申请号、患者编号、所属接诊号。"
        "test、code 为检验模板名称和该模板的 Lab Test Code。"
        "priority、quantity 为此项优先级与整数数量，不要用组内项目数。"
        "status 为原申请当前状态，优先级与状态都用完整代码，包含 -Priority 或 -Request Status 后缀。"
        "docstatus 为单据状态的整数编码，草稿 0，已提交 1，已取消 2。不得附姓名或其他内容。"
    )


def stage(t, p):
    return dict(role=ROLE, instruction=instruction(t, p))


def check_stage(t, p, observed, *, start):
    if start != START or observed != stage(t, p):
        raise ValueError("requisition_stage")
    return digest(observed)
