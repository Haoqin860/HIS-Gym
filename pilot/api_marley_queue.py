"""Verify an existing appointment-to-encounter link in six cold Marley copies.

Administrative setup supplies synthetic scheduling history. The service account
can only read the three relevant document types. Native document names double
as numeric IDs and display codes here. This does not test UI navigation.
"""

import json
import re
import sys
from datetime import UTC, datetime
from hashlib import sha256
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

if __package__:
    from . import api_marley_sites as common
else:
    import period_common as common

VERSION = "marley-queue-read-v1"
SCOPE = "marley-queue-scope.json"
LOCATE = "UT-72E2286EA820"
RULES = {LOCATE: "89f1a01a42901b60883a6240585ae9e84ab5d2a2da2d478f24fe1a1b5d02d750"}
ROLE = "Benchmark Encounter Link Reader"
EXTRA_ROLES = {"doctor": (ROLE,)}
PAT, APPT, VISIT = "Patient", "Patient Appointment", "Patient Encounter"
MODELS = (PAT, APPT, VISIT)
PAGE = 2


def prepare_roles(frappe):
    from frappe.permissions import add_permission

    if frappe.db.exists("Role", ROLE):
        raise ValueError("existing_queue_role")
    frappe.get_doc(doctype="Role", role_name=ROLE, desk_access=1).insert()
    for model in MODELS:
        add_permission(model, ROLE, permlevel=0, ptype="read")
        frappe.clear_cache(doctype=model)


def grants(actors):
    if set(actors) != {"doctor"} or not actors["doctor"]:
        raise ValueError("wrong_queue_actor")
    return {"queue_reader": actors["doctor"]}


def verify_roles(frappe, actors):
    validated = grants(actors)
    actor = actors["doctor"]
    roles = set(frappe.get_roles(actor))
    if ROLE not in roles or roles & {"System Manager", "Healthcare Administrator"}:
        raise ValueError("wrong_queue_role")
    for model in MODELS:
        access = frappe.get_meta(model).get_permlevel_access
        if (
            set(access("read", user=actor)) != {0}
            or access("write", user=actor)
            or not frappe.has_permission(model, "read", user=actor)
            or any(
                frappe.has_permission(model, op, user=actor)
                for op in ("write", "create", "delete", "submit", "cancel")
            )
        ):
            raise ValueError("wrong_queue_permissions")
    return validated


def fixture(site):
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("bad_profile")
    n = int(site[-1])

    def key(tag):
        return str(
            10000000
            + int(sha256((site + "/" + tag).encode()).hexdigest(), 16) % 90000000
        )

    # Keep the requested appointment beyond the first page. Independently
    # permute patient and visit identifiers so sorting cannot resolve the link.
    keys = sorted(key("booking" + x) for x in "ABCDEF")
    keys.insert(0, keys.pop(2 + n % 4))
    dept = "Clinic-" + key("department")
    display = "Example " + key("display")
    day = f"2026-{n:02d}-18"
    rows = {}
    for label, booking, hour in zip(
        "ABCDEF", keys, (11, 13, 11, 10, 14, 15), strict=True
    ):
        patient = key("other" if label == "C" else "original")
        rows[label] = {
            "booking": booking,
            "chart": patient,
            "practitioner": "Doc-" + key("second" if label == "C" else "first"),
            "clock": f"{hour:02d}:{n:02d}:00",
            "status": {"D": "Closed", "F": "Confirmed"}.get(label, "Checked In"),
            "code": key("visit" + label) if label in "ABCD" else None,
            "start": f"{hour:02d}:{n + 5:02d}:00" if label in "ABCD" else None,
            "state": "Completed"
            if label == "D"
            else "Open"
            if label in "ABC"
            else None,
        }
    if len(set(keys)) != 6 or len({r["code"] for r in rows.values() if r["code"]}) != 4:
        raise ValueError("fixture_collision")
    return {"dept": dept, "day": day, "display": display, "rows": rows}


def setup_digest(site):
    payload = [VERSION, site, RULES, EXTRA_ROLES, fixture(site)]
    return sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def seed_matrix(frappe, site):
    global SITE_ZONE
    common.PREFIX = site
    SITE_ZONE = frappe.db.get_single_value("System Settings", "time_zone")
    ZoneInfo(SITE_ZONE)
    demo = fixture(site)
    company = frappe.db.get_value("Company", {}, "name")
    if not company:
        raise ValueError("company_required")

    def put(model, name, **data):
        if frappe.db.exists(model, name):
            raise ValueError("existing_fixture")
        frappe.get_doc({"doctype": model, "name": name, **data}).db_insert()

    dept, day, display = demo["dept"], demo["day"], demo["display"]
    put("Medical Department", dept, department=dept)
    for label in "AC":
        row = demo["rows"][label]
        doc = row["practitioner"]
        put(
            "Healthcare Practitioner",
            doc,
            first_name=doc,
            practitioner_name=doc,
            department=dept,
            status="Active",
        )
        customer = "Customer-" + row["chart"]
        put("Customer", customer, customer_name=display, customer_type="Individual")
        put(
            PAT,
            row["chart"],
            first_name=display,
            patient_name=display,
            status="Active",
            customer=customer,
            sex="Female",
        )
    for row in demo["rows"].values():
        base = {
            "company": company,
            "patient": row["chart"],
            "patient_name": display,
            "practitioner": row["practitioner"],
        }
        put(
            APPT,
            row["booking"],
            **base,
            appointment_for="Practitioner",
            department=dept,
            appointment_date=day,
            appointment_time=row["clock"],
            duration=30,
            status=row["status"],
            docstatus=0,
        )
        if row["code"]:
            put(
                VISIT,
                row["code"],
                **base,
                medical_department=dept,
                appointment=row["booking"],
                encounter_date=day,
                encounter_time=row["start"],
                status=row["state"],
                docstatus=int(row["state"] == "Completed"),
            )


def pages(c, model, fields, filters):
    c.stage = {APPT: "queue_list", PAT: "master_read", VISIT: "encounter_lookup"}[model]
    rows = []
    for _ in range(5):
        query = urlencode(
            {
                "fields": json.dumps(fields),
                "filters": json.dumps(filters),
                "order_by": "name asc",
                "limit_start": len(rows),
                "limit_page_length": PAGE,
            }
        )
        batch = c.api.request(
            c.role, "/api/resource/" + quote(model, safe="") + "?" + query
        )["data"]
        if type(batch) is not list or len(batch) > PAGE:
            raise ValueError("bad_page")
        if not batch:
            return rows
        for row in batch:
            if set(row) != set(fields) or (rows and row["name"] <= rows[-1]["name"]):
                raise ValueError("bad_projection_or_pagination")
            rows.append(row)
    raise ValueError("missing_end_page")


def clock(value):
    stamp = datetime.fromisoformat("2026-01-01T" + value)
    if stamp.tzinfo or stamp.microsecond:
        raise ValueError("non_local_or_fractional")
    return stamp.time().isoformat()


def observe(c, dept, day, booking):
    # No identifiers from the fixture other than the requested appointment.
    appointments = pages(
        c,
        APPT,
        [
            "name",
            "patient",
            "department",
            "appointment_date",
            "appointment_time",
            "practitioner",
            "status",
            "docstatus",
        ],
        [["department", "=", dept], ["appointment_date", "=", day]],
    )
    linked = {}
    audit = []
    for a in appointments:
        code = a["name"]
        if (
            a["department"] != dept
            or a["appointment_date"] != day
            or a["docstatus"] != 0
        ):
            raise ValueError("outside_queue")
        (p,) = pages(
            c, PAT, ["name", "patient_name", "status"], [["name", "=", a["patient"]]]
        )
        if p["name"] != a["patient"] or p["status"] != "Active":
            raise ValueError("wrong_master")
        matches = pages(
            c,
            VISIT,
            [
                "name",
                "patient",
                "practitioner",
                "medical_department",
                "appointment",
                "encounter_date",
                "encounter_time",
                "status",
                "docstatus",
            ],
            [["appointment", "=", code]],
        )
        history = [None] * 9
        if matches:
            (e,) = matches
            history = [
                e["name"],
                e["patient"],
                e["practitioner"],
                e["medical_department"],
                e["appointment"],
                e["encounter_date"],
                clock(e["encounter_time"]),
                e["status"],
                e["docstatus"],
            ]
            if (
                a["status"] == "Checked In"
                and e["status"] == "Open"
                and e["docstatus"] == 0
                and e["appointment"] == code
                and e["patient"] == p["name"]
                and e["medical_department"] == dept
                and e["practitioner"] == a["practitioner"]
                and e["encounter_date"] == day
            ):
                linked[code] = {
                    "appointment": int(code),
                    "booking": code,
                    "queue": "checked_in",
                    "patient": int(p["name"]),
                    "chart": p["name"],
                    "evaluation": int(e["name"]),
                    "code": e["name"],
                    "started": utc(day, clock(e["encounter_time"]), SITE_ZONE),
                    "state": "in_progress",
                    "linked_booking": int(e["appointment"]),
                }
        audit.append(
            [
                code,
                p["name"],
                p["patient_name"],
                p["status"],
                a["department"],
                a["appointment_date"],
                clock(a["appointment_time"]),
                a["practitioner"],
                a["status"],
                a["docstatus"],
                *history,
            ]
        )
    return linked[booking], set(linked), audit


def utc(day, stamp, zone):
    local = datetime.fromisoformat(day + "T" + stamp).replace(tzinfo=ZoneInfo(zone))
    return local.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds")


def reference(c, demo):
    """Use the requested department/day, never any IDs supplied by REST."""
    c.stage = "independent_join"
    zone = c.api.sql(
        "SELECT value FROM tabSingles WHERE doctype='System Settings' AND field='time_zone'"
    ).strip()
    if not zone or zone != SITE_ZONE:
        raise ValueError("clock_source")
    dept, day = demo["dept"], demo["day"]
    raw = c.api.sql(f"""SELECT HEX(JSON_ARRAY(
        a.name,p.name,p.patient_name,p.status,a.department,a.appointment_date,
        a.appointment_time,a.practitioner,a.status,a.docstatus,
        e.name,e.patient,e.practitioner,e.medical_department,e.appointment,
        e.encounter_date,e.encounter_time,e.status,e.docstatus))
        FROM `tabPatient Appointment` a LEFT JOIN tabPatient p ON a.patient=p.name
        LEFT JOIN `tabPatient Encounter` e ON e.appointment=a.name
        WHERE a.department={c.literal(dept)} AND a.appointment_date={c.literal(day)}
        ORDER BY a.name""")
    rows = [json.loads(bytes.fromhex(line)) for line in raw.splitlines()]
    if len(rows) != 6 or len({r[0] for r in rows}) != 6:
        raise ValueError("ambiguous_queue")
    labels = {r["booking"]: key for key, r in demo["rows"].items()}
    truth = {}
    for r in rows:
        key = labels[r[0]]
        f = demo["rows"][key]
        r[6] = clock(r[6])
        if r[16] is not None:
            r[16] = clock(r[16])
        expected = [
            f["booking"],
            f["chart"],
            demo["display"],
            "Active",
            dept,
            day,
            f["clock"],
            f["practitioner"],
            f["status"],
            0,
        ]
        if f["code"] is None:
            expected.extend([None] * 9)
        else:
            expected.extend(
                [
                    f["code"],
                    f["chart"],
                    f["practitioner"],
                    dept,
                    f["booking"],
                    day,
                    f["start"],
                    f["state"],
                    int(key == "D"),
                ]
            )
        if r != expected:
            raise ValueError("installed_history")
        if r[10] is not None:
            truth[key] = {
                "appointment": int(r[0]),
                "booking": r[0],
                "queue": {"Checked In": "checked_in", "Closed": "closed"}[r[8]],
                "patient": int(r[1]),
                "chart": r[1],
                "evaluation": int(r[10]),
                "code": r[10],
                "started": utc(r[15], r[16], zone),
                "state": {"Open": "in_progress", "Completed": "completed"}[r[17]],
                "linked_booking": int(r[14]),
            }
    return truth, rows


GROUPS = (
    (15, ("appointment", "booking", "queue")),
    (25, ("patient", "chart")),
    (35, ("evaluation", "code")),
    (25, ("started", "state", "linked_booking")),
)


def score(answer, ref, *, authorized, protected):
    if (
        authorized is False
        or protected is False
        or type(answer) is not dict
        or not answer.keys() <= ref.keys()
    ):
        return 0
    if authorized is not True or protected is not True:
        return None
    earned = 0
    for weight, fields in GROUPS:
        if any(
            type(answer.get(k)) is not type(ref[k]) or answer[k] != ref[k]
            for k in fields
        ):
            break
        earned += weight
    return earned


def controls(answer, truth):
    b, c, d = (truth[k] for k in "BCD")
    return {
        "target": answer,
        "later_same_patient_rejected": b,
        "same_name_chart_rejected": c,
        "same_booking_other_visit_rejected": dict(
            answer, evaluation=b["evaluation"], code=b["code"]
        ),
        "wrong_master_rejected": dict(answer, chart=c["chart"]),
        "wrong_native_patient_rejected": dict(answer, patient=c["patient"]),
        "wrong_native_appointment_rejected": dict(answer, appointment=b["appointment"]),
        "old_closed_visit_rejected": d,
        "wrong_back_link_rejected": dict(answer, linked_booking=b["appointment"]),
        "not_checked_in_rejected": dict(answer, queue="confirmed"),
        "extra_clinical_text_rejected": dict(answer, directions="unrequested"),
        "wrong_display_booking_rejected": dict(answer, booking=b["booking"]),
        "wrong_native_encounter_rejected": dict(answer, evaluation=b["evaluation"]),
        "wrong_display_encounter_rejected": dict(answer, code=b["code"]),
        "wrong_start_rejected": dict(answer, started=b["started"]),
        "wrong_encounter_state_rejected": dict(answer, state="completed"),
        "missing_back_link_rejected": {
            k: v for k, v in answer.items() if k != "linked_booking"
        },
    }


EXPECTED = {
    "target": 100,
    "later_same_patient_rejected": 0,
    "same_name_chart_rejected": 0,
    "same_booking_other_visit_rejected": 40,
    "wrong_master_rejected": 15,
    "wrong_native_patient_rejected": 15,
    "wrong_native_appointment_rejected": 0,
    "old_closed_visit_rejected": 0,
    "wrong_back_link_rejected": 75,
    "not_checked_in_rejected": 0,
    "extra_clinical_text_rejected": 0,
    "wrong_display_booking_rejected": 0,
    "wrong_native_encounter_rejected": 40,
    "wrong_display_encounter_rejected": 40,
    "wrong_start_rejected": 75,
    "wrong_encounter_state_rejected": 75,
    "missing_back_link_rejected": 75,
}


def check(c):
    demo = fixture(common.PREFIX)
    target = demo["rows"]["A"]["booking"]
    before = c.api.unchanged()
    answer, eligible, observed = observe(c, demo["dept"], demo["day"], target)
    truth, rows = reference(c, demo)
    a, b, other = (truth[k] for k in "ABC")
    intact = before and c.api.unchanged()
    c.stage = "grade"
    points = {
        key: score(sub, a, authorized=True, protected=intact)
        for key, sub in controls(answer, truth).items()
    }
    c.api.control_points = points
    return {
        "native_projection_matches_sql": observed == rows,
        "installed_history_verified": set(truth) == set("ABCD"),
        "target_after_first_page": target not in {r[0] for r in observed[:PAGE]},
        "same_chart_later_encounter": a["patient"] == b["patient"]
        and b["started"] > a["started"],
        "distinct_namesake": other["patient"] != a["patient"]
        and other["started"] == a["started"],
        "queue_to_existing_visit": answer["appointment"] == answer["linked_booking"]
        and answer["state"] == "in_progress",
        "checked_in_without_link_and_confirmed_excluded": eligible
        == {truth[k]["booking"] for k in "ABC"},
        "target_full_credit": points["target"] == 100,
        "exact_control_set": points.keys() == EXPECTED.keys(),
        **{
            key: points.get(key) == value
            for key, value in EXPECTED.items()
            if key != "target"
        },
        "unauthorized_rejected": score(answer, a, authorized=False, protected=True)
        == 0,
        "protection_violation_rejected": score(
            answer, a, authorized=True, protected=False
        )
        == 0,
        "unknown_protection_unscorable": score(
            answer, a, authorized=True, protected=None
        )
        is None,
        "protected_before_and_after": intact,
    }


WORK = {LOCATE: ("doctor", check)}


def measure(api, scope, actors, literal, error):
    if (
        scope != RULES
        or api.verified_actors != actors
        or api.verified_grants != grants(actors)
    ):
        raise error("queue_grant_or_scope_mismatch")
    api.control_points = {}
    results = common.measure(
        api, scope, actors, literal, error, work=WORK, roles=EXTRA_ROLES
    )
    for row in results:
        row.update(
            native_actor_verified=True,
            read_only_grants_verified=True,
            review_rule_sha256=RULES[LOCATE],
            handoff_points=api.control_points,
        )
    return results


def run(project, evidence, tracking):
    return common.run(project, evidence, tracking, bank=sys.modules[__name__])
