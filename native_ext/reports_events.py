"""Report P01. Preserve the complete historical fixture and task-specific role."""

import json
from datetime import datetime
from hashlib import sha256

ORIGINAL = "marley-links-v1"
SCOPE = "marley-links-scope.json"
REPORT, BEDS = "UT-E1FD6DEBBFEF", "UT-182EED40F2FC"
RULES = {
    REPORT: "9d97ac2d93d6923025e41366521aa43452f0749abaa7351af8c306e206aef6b9",
    BEDS: "68f2e539bac281f4af7adaef4091985639d8740e64c9420c0a8d039970d9bc23",
}
SITE = "H30-MARLEY-P01"
PREFIX = "Links-P01-"
AT = "2030-04-12 14:00:00"
DONE = "completed-Request Status"
LAB, ORDER, RESULT, UNIT = (
    "Lab Test",
    "Service Request",
    "Normal Test Result",
    "Lab Test UOM",
)
TEST, COMPONENT = "Lab Test Template", "Normal Test Template"
PERSON, VISIT, STAY = "Patient", "Patient Encounter", "Inpatient Record"
BED, MOVE = "Healthcare Service Unit", "Inpatient Occupancy"
CHILD = {LAB: (RESULT, "normal_test_items"), STAY: (MOVE, "inpatient_occupancies")}
EXTRA_TABLES = (
    LAB,
    ORDER,
    RESULT,
    UNIT,
    TEST,
    COMPONENT,
    "Code Value",
    BED,
    MOVE,
    "Item Group",
)
EXTRA_ROLES = {
    "lab": ("Benchmark Report Link Reader",),
    "clinical": ("Benchmark Admission Link Reader",),
}
READ = {"lab": (LAB, ORDER, UNIT), "clinical": (PERSON, VISIT, STAY, BED)}
REL = ("parent", "parenttype", "parentfield", "idx")
FIELDS = {
    LAB: (
        "name",
        "patient",
        "service_request",
        "template",
        "status",
        "docstatus",
        "result_date",
        "submitted_date",
        "approved_date",
    ),
    ORDER: (
        "name",
        "patient",
        "template_dt",
        "template_dn",
        "status",
        "docstatus",
        "order_date",
        "practitioner",
    ),
    RESULT: (
        "name",
        *REL,
        "template",
        "lab_test_name",
        "lab_test_uom",
        "result_value",
        "docstatus",
    ),
    UNIT: ("name", "lab_test_uom"),
    PERSON: ("name", "patient_name", "inpatient_record", "inpatient_status", "status"),
    VISIT: ("name", "patient", "encounter_date", "status", "docstatus", "practitioner"),
    STAY: (
        "name",
        "patient",
        "admission_encounter",
        "status",
        "admitted_datetime",
        "discharge_datetime",
    ),
    MOVE: ("name", *REL, "service_unit", "check_in", "check_out", "left"),
    BED: ("name", "occupancy_status", "inpatient_occupancy", "is_group"),
}
DATES = {
    "submitted_date",
    "approved_date",
    "admitted_datetime",
    "discharge_datetime",
    "check_in",
    "check_out",
}


def key(tag):
    return PREFIX + sha256((ORIGINAL + "/" + tag).encode()).hexdigest()[:16]


def _fixture():
    """Current and historical admission, an immediate transfer and a namesake.

    The laboratory branch includes an older test ordered for the same chart.
    Both components have native units. The namesake shares one result value.
    """
    twin = key("title")
    yield "Medical Department", key("dept"), {"department": key("dept")}
    for person, stay in (("a", "now"), ("b", "twin")):
        yield (
            "Customer",
            key("c" + person),
            {"customer_name": twin, "customer_type": "Individual"},
        )
        yield (
            PERSON,
            key(person),
            {
                "first_name": twin,
                "patient_name": twin,
                "sex": "Female",
                "status": "Active",
                "customer": key("c" + person),
                "inpatient_record": key("s" + stay),
                "inpatient_status": "Admitted",
            },
        )
        yield (
            "Healthcare Practitioner",
            key("dr" + person),
            {
                "first_name": key("dr" + person),
                "practitioner_name": key("dr" + person),
                "department": key("dept"),
                "status": "Active",
            },
        )
    yield (
        BED,
        key("ward"),
        {
            "healthcare_service_unit_name": key("ward"),
            "is_group": 1,
            "inpatient_occupancy": 0,
            "occupancy_status": "Vacant",
        },
    )
    for label, person, day, stop, doctor in (
        ("old", "a", "2030-03-01", "2030-03-03 10:00:00", "b"),
        ("now", "a", "2030-04-12", None, "a"),
        ("twin", "b", "2030-04-12", None, "b"),
    ):
        yield (
            VISIT,
            key("v" + label),
            {
                "patient": key(person),
                "patient_name": twin,
                "patient_sex": "Female",
                "encounter_date": day,
                "encounter_time": "08:00:00",
                "practitioner": key("dr" + doctor),
                "medical_department": key("dept"),
                "status": "Completed",
                "docstatus": 1,
            },
        )
        start = day + " 09:00:00"
        yield (
            STAY,
            key("s" + label),
            {
                "patient": key(person),
                "patient_name": twin,
                "gender": "Female",
                "admission_encounter": key("v" + label),
                "admission_practitioner": key("dr" + doctor),
                "admitted_datetime": start,
                "discharge_datetime": stop,
                "scheduled_date": day,
                "status": "Admitted" if not stop else "Discharged",
            },
        )
        slots = [(start, stop)] if label != "now" else [(start, AT), (AT, None)]
        for idx, (since, until) in enumerate(slots, 1):
            unit = key("bed" + label + str(idx))
            yield (
                BED,
                unit,
                {
                    "healthcare_service_unit_name": unit,
                    "is_group": 0,
                    "parent_healthcare_service_unit": key("ward"),
                    "inpatient_occupancy": 1,
                    "occupancy_status": "Vacant" if until else "Occupied",
                },
            )
            yield (
                MOVE,
                key("m" + label + str(idx)),
                {
                    "parent": key("s" + label),
                    "parenttype": STAY,
                    "parentfield": CHILD[STAY][1],
                    "idx": idx,
                    "service_unit": unit,
                    "check_in": since,
                    "check_out": until,
                    "left": int(bool(until)),
                },
            )
    yield (
        TEST,
        key("panel"),
        {
            "lab_test_name": key("panel"),
            "lab_test_template_type": "Compound",
            "department": key("dept"),
            "disabled": 0,
            "is_billable": 0,
        },
    )
    parts = [("Marker A", "AU/mL"), ("Marker B", "U/L")]
    for i, (item, unit) in enumerate(parts, 1):
        yield UNIT, key("u" + str(i)), {"lab_test_uom": unit}
        yield (
            COMPONENT,
            key("t" + str(i)),
            {
                "parent": key("panel"),
                "parenttype": TEST,
                "parentfield": "normal_test_templates",
                "idx": i,
                "lab_test_event": item,
                "lab_test_uom": key("u" + str(i)),
                "allow_blank": 0,
            },
        )
    for label, patient, day, doctor, values, approved in (
        ("old", "a", "2030-03-02", "b", ("15.20", "6.80"), False),
        ("now", "a", "2030-04-12", "a", ("15.20", "7.80"), True),
        ("twin", "b", "2030-04-12", "b", ("14.20", "7.80"), True),
    ):
        yield (
            ORDER,
            key("o" + label),
            {
                "naming_series": "HSR-",
                "patient": key(patient),
                "patient_name": twin,
                "practitioner": key("dr" + doctor),
                "template_dt": TEST,
                "template_dn": key("panel"),
                "order_date": day,
                "order_time": "09:20:00",
                "status": DONE,
                "docstatus": 1,
                "quantity": 1,
            },
        )
        yield (
            LAB,
            key("r" + label),
            {
                "naming_series": "HLC-LAB-.YYYY.-",
                "patient": key(patient),
                "patient_name": twin,
                "patient_sex": "Female",
                "practitioner": key("dr" + doctor),
                "template": key("panel"),
                "lab_test_name": key("panel"),
                "department": key("dept"),
                "date": day,
                "time": "10:30:00",
                "result_date": day,
                "submitted_date": day + " 11:00:00",
                "approved_date": day + " 12:30:00" if approved else None,
                "service_request": key("o" + label),
                "status": "Approved" if approved else "Completed",
                "docstatus": 1,
                "normal_toggle": 1,
            },
        )
        for i, (item, _) in enumerate(parts, 1):
            yield (
                RESULT,
                key("n" + label + str(i)),
                {
                    "parent": key("r" + label),
                    "parenttype": LAB,
                    "parentfield": CHILD[LAB][1],
                    "idx": i,
                    "docstatus": 1,
                    "template": key("panel"),
                    "lab_test_name": item,
                    "lab_test_uom": key("u" + str(i)),
                    "result_value": values[i - 1],
                    "require_result_value": 1,
                    "allow_blank": 0,
                },
            )


def setup_digest(site):
    if site != SITE:
        raise ValueError("not_p01")
    return sha256(
        json.dumps(
            [ORIGINAL, site, RULES, AT, "first_company_item_leaf", list(_fixture())],
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def stamp(value):
    if value is None:
        return None
    dt = datetime.fromisoformat(value)
    if dt.microsecond or dt.tzinfo is not None:
        raise ValueError("unhandled_precision")
    return dt.isoformat(sep=" ")


def project(model, row):
    data = {}
    for field in FIELDS[model]:
        value = (
            row.get(field) if field in {"check_out", "discharge_datetime", "approved_date"} else row[field]
        )
        data[field] = stamp(value) if field in DATES else value
    return data


VERSION = "desk-report-links-v1"
TASK, TASKS, PROFILES = REPORT, (REPORT,), (1,)
START = "lab_test_list"
ROLE = "lab"
GRANT = EXTRA_ROLES[ROLE][0]
BASIS = "批准版报告、原患者和申请、原值与原单位。显示时区 UTC+08，批准时间不能替代签署人。"
PIN = "72ee30544f324643097e61b45c9232ad624b60be260f3c66bb6491dd083473c4"


def actor(task):
    if task != TASK:
        raise ValueError("report_task")
    return "report-link@example.invalid"


def site(p):
    if type(p) is not int or p != 1:
        raise ValueError("report_profile")
    return SITE


COLD = "c0790dbfe66056e352199a11f68dd7a118c2957822915eb7b27acbe7ed3f30a3"


def fixture(name):
    inputs = json.dumps(["h30/" + name, COLD, setup_digest(name)]).encode()
    if sha256(inputs).hexdigest() != PIN:
        raise ValueError("report_history")
    return list(_fixture())


def digest(x):
    return sha256(
        json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()


def expected(p):
    models = set(READ["lab"]) | {RESULT}
    rows = {k: {} for k in models}
    for model, name, record in fixture(site(p)):
        if model in models:
            rows[model][name] = project(model, dict(record, name=name))
    return rows


def plan(p):
    return dict(version=VERSION, profile=p, original=PIN, site=site(p), rows=expected(p))


def witness(p, rows):
    original = plan(p)
    if digest(original["rows"]) != digest(rows):
        raise ValueError("report_modified")
    return digest(original)


def query(task, p):
    site(p)
    if task != TASK:
        raise ValueError("report_task")
    return dict(report=key("rnow"))


def instruction(task, p):
    q = query(task, p)
    return (
        f"检验岗只读。打开指定报告 {q['report']}，核对对应原申请、患者及两项原始结果。"
        "按页面显示保留数值字符串的精度，查询单位全称。区分同一患者较早的报告和同名患者。"
        "仅交付 JSON 对象，report、patient、request 分别为报告、患者和原 Service Request 编号，"
        "results 为两行 [项目,原值字符串,原单位]，state 为报告状态，request_state 为原申请状态代码，"
        "approved_at 为批准时间（UTC+08，YYYY-MM-DD HH:MM:SS）。"
        "提交时间与批准时间分开。不要推定签署人，不披露其他检验。"
    )


def stage(t, p):
    return dict(role=ROLE, instruction=instruction(t, p))


def check_stage(t, p, observed, *, start):
    if start != START or observed != stage(t, p):
        raise ValueError("report_stage")
    return digest(observed)
