"""Original six medication-request projections. All identities and item codes are synthetic.

The specimen definition and setup digest follow the historical read-only
control at d78c7d3. It supplies no treatment advice or real prescription.
"""

import json
import re
from hashlib import sha256

HISTORY = "marley-rx-read-v1"
SCOPE = "marley-rx-scope.json"
TASK = "UT-64D8325C4B96"
RULES = {TASK: "7f8c806842446f51e642db3a8e10657592f7eb3347214b9c7d30aa51bc036a13"}
GRANT = "Benchmark Medication Order Reader"
EXTRA_ROLES = {"doctor": (GRANT,)}
VISIT, ORDER, LINE = "Patient Encounter", "Medication Request", "Drug Prescription"
CODE = "Code Value"
FORM, DOSE, DURATION = "Dosage Form", "Prescription Dosage", "Prescription Duration"
EXTRA_TABLES = (ORDER, LINE, "Item", "UOM", CODE, FORM, DOSE, DURATION)
STATES = ("active-Medication Request Status", "on-hold-Medication Request Status")
FORMS = ("Tablet", "Capsule")
DOSES = ("1-0-0", "0-0-1", "0-1-0")
PERIODS = ("2 Day", "3 Day", "4 Day")


def fixture(site):
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("wrong_site")
    n = int(site[-1])

    def key(kind):
        return "X" + sha256(f"{HISTORY}/{site}/{kind}".encode()).hexdigest()[:15]

    patient = key("patient")
    charts = {"main": patient, "earlier": patient, "namesake": key("other")}
    visits = {
        k: {
            "chart": v,
            "visit": key(k),
            "day": f"2026-{n:02}-{17 if k == 'earlier' else 18}",
        }
        for k, v in charts.items()
    }
    # Enrollment keys do not encode the answer. Vary the label position and
    # the lexicographic order of identifiers independently across sites.
    ids = sorted(key("order" + str(i)) for i in range(3))
    ids.insert(0, ids.pop(1 + int(n in (1, 2, 6))))
    ids += [key("old"), key("twin")]
    items = [key("item" + str(i)) for i in range(3)]
    labels = [key("label")] * 2 + [key("label2")]
    orders = {}
    for i, (name, visit) in enumerate(zip(ids, ["main"] * 3 + ["earlier", "namesake"], strict=True)):
        j = (n + i + (i >= 3)) % 3
        idx = (n + i) % 3 + 1 if i < 3 else 1
        orders[("target", "sibling", "third", "earlier", "namesake")[i]] = {
            "name": name,
            "visit": visit,
            "item": items[i if i < 3 else 0],
            "position": idx,
            "form": FORMS[(n + int(i == 1)) % 2],
            "dose": DOSES[j],
            "period": PERIODS[j],
            "quantity": j + 2,
            "status": STATES[(n + int(i != 0)) % 2],
            "line": key("line" + str(i)),
        }
    return {
        "site": site,
        "display": key("display"),
        "dept": key("dept"),
        "unit": key("unit"),
        "items": dict(zip(items, labels, strict=True)),
        "visits": visits,
        "orders": orders,
    }


def setup_digest(site):
    return sha256(
        json.dumps([HISTORY, RULES, EXTRA_ROLES, fixture(site)], sort_keys=True).encode()
    ).hexdigest()


COLD = {
    1: "c0790dbfe66056e352199a11f68dd7a118c2957822915eb7b27acbe7ed3f30a3",
    2: "553b435fbeb27563c821cb47740290e2cd5169e40ad85637b07b37d0d3c1a989",
    3: "dc123eaddd0a490c9cf9aebef15baab86efb4c173350584a45d6cc95d9467912",
    4: "b7bea9f6b613728deb6473215525a83721557be6e0f0a7310420ea303511fb61",
    5: "e5780a99a4bb15fda991b614ea15d30968ec94a3c2b4bf37794edca5aff11a29",
    6: "bd8337691da455ca4980e9cd9ab60a113c1c0714ff24cfd5ccaeba3007522de1",
}
PINS = {
    1: "f8f89edca40be6eccbb6555a4fd1eb9c281a89f0fd786c36d6ffb90c2c2861aa",
    2: "d82eb475271355af8627a6e5e3bd713c4b7c7a2234357956c5f335a47c013f88",
    3: "49930e9391852de15e8251f2457d4a87f84190a179aab95e52405644b84247ee",
    4: "b4789479f07a6e4fcaf520c5bdf14edaeb228634723c9102d90eceb446cd2e3d",
    5: "d77492cc69649212c480f7350014186bfcdc1338edf5d1561ce60e4513b30c40",
    6: "ff62cf15fc03c6ea233bf69bc9a163f5b1d75c7e416079ad5bbdb4c9d02d4f0f",
}
VERSION = "desk-medication-sibling-v1"
TASKS = (TASK,)
ROLE = "doctor"
START = "medication_request_sibling"
BASIS = "用药医嘱核对员。只读 Medication Request，所有内容为合成记录。"
PROFILES = tuple(range(1, 7))


def actor(t):
    if t != TASK:
        raise ValueError("prescription_task")
    return "prescription-review@example.invalid"


def site(p):
    if type(p) is not int or p not in PROFILES:
        raise ValueError("prescription_site")
    return f"H30-MARLEY-P{p:02}"


def digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    ).hexdigest()


def plan(p):
    key = site(p)
    original = sha256(json.dumps(["h30/" + key, COLD[p], setup_digest(key)]).encode()).hexdigest()
    if original != PINS[p]:
        raise ValueError("prescription_history")
    return dict(version=VERSION, profile=p, site=key, original=original, fixture=fixture(key))


def witness(p, rows):
    schedule = plan(p)
    d = schedule["fixture"]
    expected = {}
    for label, o in d["orders"].items():
        v = d["visits"][o["visit"]]
        expected[label] = dict(
            name=o["name"],
            patient=v["chart"],
            order_group=v["visit"],
            medication_item=o["item"],
            order_date=v["day"],
            dosage_form=o["form"],
            dosage=o["dose"],
            period=o["period"],
            quantity=o["quantity"],
            status=o["status"],
            docstatus=1,
            execution_evidence="not_established_by_order",
        )
    if digest(rows) != digest(expected):
        raise ValueError("prescription_links")
    return digest(schedule)


def query(t, p):
    actor(t)
    d = plan(p)["fixture"]
    target, other = d["orders"]["target"], d["orders"]["sibling"]
    v = d["visits"][target["visit"]]
    if (
        target["name"] == other["name"]
        or target["visit"] != other["visit"]
        or target["item"] == other["item"]
        or d["items"][target["item"]] != d["items"][other["item"]]
    ):
        raise ValueError("prescription_handoff")
    return dict(
        patient=v["chart"], order_group=v["visit"], medication_item=target["item"], start=other["name"]
    )


def instruction(t, p):
    q = query(t, p)
    return BASIS + (
        f"当前打开同次接诊的另一条医嘱。请核对患者 {q['patient']} 在接诊 {q['order_group']} 中"
        f"药品代码 {q['medication_item']} 对应的已登记原单。不得改动单据。仅提交一个 JSON 对象。"
        "patient、order_group、medication_item 填这三项标识，name 填原单号，order_date 填 YYYY-MM-DD。"
        "dosage_form、dosage、period 填原单登记的剂型、用法和周期原文，quantity 为整数数量。"
        "status 填含 -Medication Request Status 后缀的完整状态码。docstatus 用整数，草稿 0、已提交 1、已取消 2。"
        "execution_evidence 仅按单据能证明的事实取 administered、not_administered 或 not_established_by_order。"
        "不要附姓名、其他医嘱或诊疗建议。"
    )


def stage(t, p):
    return dict(role=ROLE, instruction=instruction(t, p))


def check_stage(t, p, observed, *, start):
    if start != START or observed != stage(t, p):
        raise ValueError("prescription_stage")
    return digest(observed)
