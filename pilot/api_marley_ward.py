"""Two read-only ward handoffs from six Marley clones, matched to GNU profiles.

The nurse receives the current admission key. The statistics reader receives
only ward and local census time. Never pass SQL rows to the REST observers.
A transfer is evidenced by the incoming occupancy row at an exact bed boundary.
"""

import json
import sys
from collections import defaultdict
from functools import partial
from hashlib import sha256
from urllib.parse import quote, urlencode

if __package__:
    from . import api_marley_census as base
    from . import ward_readback as scoring
else:
    import census_common as base
    import ward_readback as scoring

VERSION = "marley-ward-read-v1"
SCOPE = "marley-ward-scope.json"
common = base.common
CENSUS = base.CENSUS
STAY, BED, CHILD = base.STAY, base.BED, base.CHILD
HISTORY, BEDS = scoring.HISTORY, scoring.BEDS
RULES = {key: scoring.RULES[key] for key in (HISTORY, BEDS)}
EXTRA_TABLES = base.EXTRA_TABLES
EXTRA_ROLES = {"nurse": ("Benchmark Inpatient Nursing Reader",), **base.EXTRA_ROLES}
# Inverse of the paired GNU Health site order (com, mch, reh, sec, tcm, ter).
PAIR = (1, 4, 6, 5, 2, 3)
STATE = {"Occupied": "occupied", "Vacant": "free"}


def prepare_roles(frappe):
    for (role,) in EXTRA_ROLES.values():
        base.prepare_roles(frappe, role)


def grants(actors):
    if (
        set(actors) != set(EXTRA_ROLES)
        or len(set(actors.values())) != 2
        or not all(actors.values())
    ):
        raise ValueError("unexpected_actors")
    return {key + "_reader": actor for key, actor in actors.items()}


def verify_roles(frappe, actors):
    checked = grants(actors)
    for key, actor in actors.items():
        (role,) = EXTRA_ROLES[key]
        base.verify_reader(frappe, actor, role)
        if any(
            EXTRA_ROLES[other][0] in frappe.get_roles(actor)
            for other in actors
            if other != key
        ):
            raise ValueError("overlapping_roles")
    return checked


def fixture(site):
    demo = base.fixture(site)
    s = scoring.ward_scenario(demo, PAIR[int(site[-1]) - 1])
    s.pop("type")  # Marley has no confirmed mapping to the admission route.
    current = next(r for r in demo["records"] if r["name"] == s["stay"])
    (last,) = current["moves"]
    first, second = s["events"]
    last["check_in"] = second
    # Deliberately sort the short transfer's key after the final transfer's.
    if not last["name"].startswith("C"):
        raise ValueError("unexpected_event_order")
    earlier = [
        {
            "name": prefix + bed[1:],
            "service_unit": bed,
            "ward": ward,
            "check_in": start,
            "check_out": end,
            "left": 1,
        }
        for (bed, ward, _), prefix, start, end in zip(
            s["beds"][:2],
            ("M", "Z"),
            (current["admitted_datetime"], first),
            (first, second),
            strict=True,
        )
    ]
    current["moves"] = [*earlier, last]
    demo["scenario"] = s
    return demo


def setup_digest(site):
    data = [VERSION, site, RULES, EXTRA_ROLES, fixture(site)]
    return sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def seed_matrix(frappe, site):
    demo = fixture(site)
    base.seed_matrix(frappe, site, demo=demo)
    bed, ward, _ = demo["scenario"]["beds"][-1]
    if frappe.db.exists(BED, bed):
        raise ValueError("existing_exception_bed")
    frappe.get_doc(
        {
            "doctype": BED,
            "name": bed,
            "healthcare_service_unit_name": bed,
            "company": frappe.db.get_value("Company", {}, "name"),
            "parent_healthcare_service_unit": ward,
            "inpatient_occupancy": 1,
            "is_group": 0,
            "occupancy_status": "Occupied",
        }
    ).db_insert()


def observe_history(c, stay):
    doc = base.detail(c, STAY, stay)
    c.stage = "occupancy_history"
    moves = sorted(doc[CHILD], key=lambda m: base.stamp(m["check_in"]))
    if (
        doc["status"] != "Admitted"
        or not moves
        or base.stamp(doc["admitted_datetime"]) != base.stamp(moves[0]["check_in"])
    ):
        raise c.error("wrong_history_context")
    intervals, events = [], []
    for i, m in enumerate(moves):
        start, end = base.stamp(m["check_in"]), base.stamp(m.get("check_out"))
        if (
            m["idx"] != i + 1
            or m["left"] != int(end is not None)
            or (end is None) != (i == len(moves) - 1)
            or (end and end <= start)
        ):
            raise c.error("bad_occupancy_interval")
        if i:
            if intervals[-1]["end"] != start:
                raise c.error("noncontiguous_occupancy")
            events.append(
                {
                    "event": m["name"],
                    "from_bed": intervals[-1]["bed"],
                    "to_bed": m["service_unit"],
                    "at": start,
                }
            )
        intervals.append({"bed": m["service_unit"], "start": start, "end": end})
    return {
        "stay": doc["name"],
        "intervals": intervals,
        "current_bed": intervals[-1]["bed"],
        "events": events,
    }, doc["patient"]


def sql_rows(c, query):
    return [json.loads(bytes.fromhex(line)) for line in c.api.sql(query).splitlines()]


def history_reference(c, demo):
    c.stage = "independent_history"
    s = demo["scenario"]
    stay = s["stay"]
    current = next(r for r in demo["records"] if r["name"] == stay)
    rows = sql_rows(
        c,
        f"""SELECT HEX(JSON_ARRAY(m.name,m.service_unit,m.check_in,m.check_out,
        m.`left`,r.patient)) FROM `tabInpatient Record` r
        JOIN tabPatient p ON p.name=r.patient AND p.inpatient_record=r.name AND p.inpatient_status='Admitted'
        JOIN `tabInpatient Occupancy` m ON m.parent=r.name
            AND m.parenttype='Inpatient Record' AND m.parentfield='inpatient_occupancies'
        JOIN `tabHealthcare Service Unit` u ON u.name=m.service_unit
            AND u.is_group=0 AND u.inpatient_occupancy=1
        WHERE r.name={c.literal(stay)} AND r.status='Admitted'
        ORDER BY m.check_in""",
    )
    if len(rows) != 3 or len({r[1] for r in rows}) != 3 or rows[1][0] <= rows[2][0]:
        raise c.error("missing_transfer_controls")
    for row, move in zip(rows, current["moves"], strict=True):
        row[2:4] = [base.stamp(v) for v in row[2:4]]
        if row != [
            move["name"],
            move["service_unit"],
            move["check_in"],
            move["check_out"],
            move["left"],
            current["patient"],
        ]:
            raise c.error("installed_occupancy_differs")
    a, b, d = rows
    if (
        a[3] != b[2]
        or b[3] != d[2]
        or d[3] is not None
        or b[2][:10] == b[3][:10]
        or [b[2], b[3]] != s["events"]
    ):
        raise c.error("midnight_transfer")
    return {
        "stay": stay,
        "intervals": [{"bed": row[1], "start": row[2], "end": row[3]} for row in rows],
        "current_bed": d[1],
        "events": [
            {"event": b[0], "from_bed": a[1], "to_bed": b[1], "at": a[3]},
            {"event": d[0], "from_bed": b[1], "to_bed": d[1], "at": b[3]},
        ],
    }, current["patient"]


def bed_list(c, ward):
    filters = [
        ["parent_healthcare_service_unit", "=", ward],
        ["is_group", "=", 0],
        ["inpatient_occupancy", "=", 1],
    ]
    keys = []
    for offset in range(0, 60, base.PAGE):
        c.stage = "ward_inventory"
        query = urlencode(
            {
                "fields": json.dumps(["name"]),
                "filters": json.dumps(filters),
                "order_by": "name asc",
                "limit_start": offset,
                "limit_page_length": base.PAGE,
            }
        )
        rows = c.api.request(
            c.role, "/api/resource/" + quote(BED, safe="") + "?" + query
        )["data"]
        if type(rows) is not list or len(rows) > base.PAGE:
            raise c.error("inventory_page")
        if not rows:
            if len(keys) <= base.PAGE or sorted(set(keys)) != keys:
                raise c.error("inventory_keys")
            return keys
        keys.extend(r["name"] for r in rows)
    raise c.error("inventory_limit")


def observe_beds(c, ward, instant):
    roster, headers = base.observe(c, target_ward=ward, at=instant)
    occupants = defaultdict(list)
    for stay, patient, _, bed, _ in roster:
        occupants[bed].append({"stay": stay, "patient": patient})
    beds, issues = [], []
    for key in bed_list(c, ward):
        doc = base.detail(c, BED, key)
        if (
            doc["is_group"] != 0
            or doc["inpatient_occupancy"] != 1
            or doc["parent_healthcare_service_unit"] != ward
        ):
            raise c.error("unrelated_service_unit")
        state = STATE[doc["occupancy_status"]]
        people = occupants.pop(key, [])
        beds.append({"bed": key, "state": state, "occupants": people})
        if len(people) > 1:
            reason = "multiple_active_stays"
        elif state == "occupied" and not people:
            reason = "occupied_without_active_stay"
        elif state == "free" and people:
            reason = "active_stay_on_unoccupied_bed"
        else:
            continue
        issues.append({"bed": key, "reason": reason})
    if occupants:
        raise c.error("unlisted_bed")
    return (
        {"ward": ward, "as_of": instant, "beds": beds, "issues": issues},
        roster,
        headers,
    )


def beds_reference(c, demo):
    roster = base.reference(c, demo, True)
    c.stage = "independent_ward_inventory"
    ward = demo["wards"][0]
    flags = sql_rows(
        c,
        f"""SELECT HEX(JSON_ARRAY(u.name,u.occupancy_status))
        FROM `tabHealthcare Service Unit` u JOIN `tabHealthcare Service Unit` w
        ON w.name=u.parent_healthcare_service_unit AND w.is_group=1
        WHERE w.name={c.literal(ward)} AND u.is_group=0 AND u.inpatient_occupancy=1
        ORDER BY u.name""",
    )
    orphan = demo["scenario"]["beds"][-1][0]
    expected = {
        m["service_unit"]: ("Vacant" if m["left"] else "Occupied")
        for r in demo["records"]
        for m in r["moves"]
        if m["ward"] == ward
    }
    expected[orphan] = "Occupied"
    if (
        flags != [[k, v] for k, v in sorted(expected.items())]
        or "Vacant" not in expected.values()
    ):
        raise c.error("wrong_bed_inventory")
    active = {r[3]: {"stay": r[0], "patient": r[1]} for r in roster}
    if (
        len(active) != len(roster)
        or len(active) < 2
        or {key for key, flag in flags if flag == "Occupied"} != set(active) | {orphan}
        or orphan in active
    ):
        raise c.error("unexpected_occupancy")
    beds = [
        {
            "bed": key,
            "state": "free" if flag == "Vacant" else "occupied",
            "occupants": [active[key]] if key in active else [],
        }
        for key, flag in flags
    ]
    issues = [{"bed": orphan, "reason": "occupied_without_active_stay"}]
    return {"ward": ward, "as_of": demo["asof"], "beds": beds, "issues": issues}, roster


def evaluate(c, task):
    before = c.api.unchanged()
    demo = fixture(common.PREFIX)
    s = demo["scenario"]
    if task == HISTORY:
        value, patient = observe_history(c, s["stay"])
        ref, expected_patient = history_reference(c, demo)
        complete = patient == expected_patient
    else:
        value, roster, headers = observe_beds(c, s["ward"], s["as_of"])
        ref, sql_roster = beds_reference(c, demo)
        listed = [
            (r["name"], r["patient"], r["status"], base.stamp(r["admitted_datetime"]))
            for r in headers
        ]
        expected = sorted(
            (r["name"], r["patient"], r["status"], r["admitted_datetime"])
            for r in demo["records"]
            if r["status"] == "Admitted" and r["admitted_datetime"] <= s["as_of"]
        )
        complete = listed == expected and roster == sql_roster
    if not base.installed(c, demo):
        raise c.error("history_differs")
    c.stage = "ward_controls"
    prior = next(r for r in demo["records"] if r["name"] == s["prior"])
    prior = {
        "name": prior["name"],
        "bed": prior["moves"][0]["service_unit"],
        "patient": prior["patient"],
    }
    protected = before and c.api.unchanged()
    score = partial(
        scoring.points,
        task,
        reference=ref,
        verified=True,
        protected=protected,
        authorized=True,
    )
    outcomes = {"target": score(value)}
    checks = {
        "api_matches_independent_sql": scoring.exact(value, ref),
        "target_full_credit": outcomes["target"] == 100,
        "read_only_grants_verified": True,
        "installed_history_verified": True,
        "unauthorized_rejected": score(ref, authorized=False) == 0,
        "protection_violation_rejected": score(ref, protected=False) == 0,
        "unknown_protection_unscorable": score(ref, protected=None) is None,
        "protected_before_and_after": protected,
        "api_complete_and_attributed": complete,
    }
    for label, (candidate, expected) in scoring.controls(
        task, ref, s, prior, has_cleaning=False
    ).items():
        outcomes[label] = score(candidate)
        checks[label] = outcomes[label] == expected
    c.api.control_points[task] = outcomes
    return checks


WORK = {
    HISTORY: ("nurse", partial(evaluate, task=HISTORY)),
    BEDS: ("census", partial(evaluate, task=BEDS)),
}


def measure(api, scope, actors, literal, error):
    if (
        scope != RULES
        or api.verified_actors != actors
        or api.verified_grants != grants(actors)
    ):
        raise error("ward_grant_or_scope_mismatch")
    api.control_points = {}
    results = common.measure(
        api, scope, actors, literal, error, work=WORK, roles=EXTRA_ROLES
    )
    for row in results:
        task = row["task"]
        row.update(
            native_actor_verified=True,
            read_only_grants_verified=True,
            review_rule_sha256=RULES[task],
            handoff_points=api.control_points.get(task, {}),
        )
    return results


def run(project, evidence, tracking):
    return common.run(project, evidence, tracking, bank=sys.modules[__name__])
