"""Read-only roster and hospital admission census from a frozen HIS snapshot.

The ward at admission is the parent of the first bed. Occupancy is [in, out).
All times are local HIS wall times. Only administrative setup inserts rows.
The business reader receives no private SQL results or preselected stay IDs.
"""

import itertools
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
from urllib.parse import quote, urlencode

if __package__:
    from . import api_marley_sites as common
else:
    import period_common as common

VERSION = "marley-census-v1"
SCOPE = "marley-census-scope.json"
CENSUS = "UT-31F69C622377"
ADMISSIONS = "UT-59EC10D261DC"
RULES = {
    CENSUS: "558e63dfab1abf674b3e22fe59e99c3ecea8e4e48eabf75d754cd34c23c4c3e8",
    ADMISSIONS: "e2cc3e20753d24c14b8149a096fb3a8c826d8cbed49bf7bede381da852c95f45",
}
ROLE = "Benchmark Inpatient Statistics Reader"
EXTRA_ROLES = {"census": (ROLE,)}
STAY, BED, MOVEMENT = (
    "Inpatient Record",
    "Healthcare Service Unit",
    "Inpatient Occupancy",
)
EXTRA_TABLES = (BED, MOVEMENT)
CHILD = "inpatient_occupancies"
PAGE = 3


def prepare_roles(frappe, role=ROLE):
    from frappe.permissions import add_permission

    if frappe.db.exists("Role", role):
        raise ValueError("existing_census_role")
    frappe.get_doc(doctype="Role", role_name=role, desk_access=1).insert()
    # Marley groups admitted_datetime and inpatient_occupancies at level 2.
    for model, level in ((STAY, 0), (STAY, 2), (BED, 0)):
        add_permission(model, role, permlevel=level, ptype="read")
        frappe.clear_cache(doctype=model)


def verify_reader(frappe, actor, role):
    roles = set(frappe.get_roles(actor))
    if (
        role not in roles
        or roles & {"System Manager", "Healthcare Administrator"}
        or set(frappe.get_meta(STAY).get_permlevel_access("read", user=actor)) != {0, 2}
        or set(frappe.get_meta(BED).get_permlevel_access("read", user=actor)) != {0}
        or any(
            frappe.get_meta(model).get_permlevel_access("write", user=actor)
            for model in (STAY, BED)
        )
        or not all(
            frappe.has_permission(model, "read", user=actor) for model in (STAY, BED)
        )
        or any(
            frappe.has_permission(model, op, user=actor)
            for model in (STAY, BED, "Patient")
            for op in ("write", "create", "delete")
        )
    ):
        raise ValueError("wrong_census_permissions")


def verify_roles(frappe, actors):
    if set(actors) != {"census"}:
        raise ValueError("wrong_census_actor")
    verify_reader(frappe, actors["census"], ROLE)
    return {"census_reader": actors["census"]}


def fixture(site):
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("bad_profile")
    n = int(site[-1])
    base = datetime(2025, n, 10)

    def at(seconds):
        if seconds is None:
            return None
        return (base + timedelta(seconds=seconds)).isoformat(sep=" ")

    def key(tag):
        return "C" + sha256((site + "/" + tag).encode()).hexdigest()[:15]

    day = 86400
    end = 2 * day
    point = 3 * day + n * 60
    ward = [key("unit0"), key("unit1")]
    # Stay, patient, first ward, start, bed release, optional transfer.
    specs = [
        ("prior", 0, 0, -1, None, None),
        ("out", 1, 0, 0, None, point),
        ("in", 2, 1, day, None, point),
        ("moved", 10, 1, 300, None, point - 1),
        ("first", 3, 0, 120, day - 1, None),
        ("again", 3, 1, day + 60, None, None),
        ("exit", 4, 0, end - 1, point, None),
        ("late", 5, 1, end, None, None),
        ("early", 6, 1, -day, 0, None),
    ]
    # Vary the true roster and admission totals, not just the site identifier.
    specs += [
        (f"extra{i}", 7 + i, 0, 600 + 3600 * i, None, None) for i in range(1 + n % 3)
    ]
    stays = []
    for label, patient, area, start, stop, transfer in specs:
        moves = [(area, start, transfer if transfer else stop)]
        if transfer is not None:
            moves.append((1 - area, transfer, stop))
        stays.append(
            {
                "name": key(label),
                "patient": key(f"person{patient}"),
                "patient_name": "Demo " + key(f"title{0 if patient == 2 else patient}"),
                "admitted_datetime": at(start),
                "discharge_datetime": at(stop),
                "status": "Discharged" if stop is not None else "Admitted",
                "scheduled_date": at(start - 3600)[:10],
                "moves": [
                    {
                        "name": key(label + str(i)),
                        "service_unit": key("bed" + label + str(i)),
                        "ward": ward[a],
                        "check_in": at(t),
                        "check_out": at(u),
                        "left": int(u is not None),
                    }
                    for i, (a, t, u) in enumerate(moves)
                ],
            }
        )
    # This order has a schedule in the window and no actual admission.
    stays.append(
        {
            "name": key("planned"),
            "patient": key("planned-person"),
            "patient_name": "Demo " + key("planned-title"),
            "scheduled_date": at(day)[:10],
            "admitted_datetime": None,
            "discharge_datetime": None,
            "status": "Admission Scheduled",
            "moves": [],
        }
    )
    return {
        "wards": ward,
        "start": at(0),
        "end": at(end),
        "asof": at(point),
        "records": stays,
    }


def setup_digest(site):
    payload = [VERSION, site, RULES, fixture(site)]
    return sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def seed_matrix(frappe, site, *, demo=None):
    common.PREFIX = site
    demo = fixture(site) if demo is None else demo
    company = frappe.db.get_value("Company", {}, "name")
    if not company:
        raise ValueError("company_required")

    def put(model, name, **values):
        if frappe.db.exists(model, name):
            raise ValueError("existing_input")
        frappe.get_doc(dict(doctype=model, name=name, **values)).db_insert()

    patients = {}
    for r in demo["records"]:
        if r["patient"] not in patients or r["status"] == "Admitted":
            patients[r["patient"]] = r
    for patient, row in patients.items():
        name = row["patient_name"]
        put(
            "Customer",
            "Cust-" + patient,
            customer_name=name,
            customer_type="Individual",
        )
        put(
            "Patient",
            patient,
            patient_name=name,
            first_name=name,
            sex="Female",
            status="Active",
            customer="Cust-" + patient,
            inpatient_status=row["status"] if row["status"] != "Discharged" else None,
            inpatient_record=row["name"] if row["status"] != "Discharged" else None,
        )
    for ward in demo["wards"]:
        put(
            BED,
            ward,
            healthcare_service_unit_name=ward,
            is_group=1,
            company=company,
            parent_healthcare_service_unit=None,
            inpatient_occupancy=0,
            occupancy_status="Vacant",
        )
    for stay in demo["records"]:
        row = stay.copy()
        moves = row.pop("moves")
        put(STAY, company=company, gender="Female", **row)
        for idx, m in enumerate(moves, 1):
            slot = m.copy()
            unit = slot["service_unit"]
            put(
                BED,
                unit,
                healthcare_service_unit_name=unit,
                is_group=0,
                company=company,
                parent_healthcare_service_unit=slot.pop("ward"),
                inpatient_occupancy=1,
                occupancy_status="Vacant" if m["left"] else "Occupied",
            )
            put(
                MOVEMENT,
                parent=row["name"],
                parenttype=STAY,
                parentfield=CHILD,
                idx=idx,
                **slot,
            )


def stamp(value):
    # MariaDB JSON can include six fractional digits. Reject accidental truncation.
    if value is None:
        return None
    dt = datetime.fromisoformat(value)
    if dt.microsecond or dt.tzinfo:
        raise ValueError("unexpected_time_precision")
    return dt.isoformat(sep=" ")


def detail(c, model, key):
    c.stage = "inpatient_detail" if model == STAY else "service_unit_detail"
    result = c.api.request(
        c.role, "/api/resource/" + quote(model, safe="") + "/" + quote(key, safe="")
    )["data"]
    if result["name"] != key:
        raise c.error("detail_key")
    return result


def list_stays(c, filters):
    fields = ["name", "patient", "status", "admitted_datetime"]
    rows = []
    for start in range(0, 60, PAGE):
        c.stage = "inpatient_list"
        query = urlencode(
            {
                "fields": json.dumps(fields),
                "filters": json.dumps(filters),
                "order_by": "name asc",
                "limit_start": start,
                "limit_page_length": PAGE,
            }
        )
        page = c.api.request(c.role, "/api/resource/Inpatient%20Record?" + query)[
            "data"
        ]
        if not isinstance(page, list) or len(page) > PAGE:
            raise c.error("invalid_page")
        if not page:
            names = [r["name"] for r in rows]
            if names != sorted(set(names)) or len(names) <= PAGE:
                raise c.error("missing_or_repeated_page")
            return rows
        rows.extend(page)
    raise c.error("no_terminal_page")


def observe(c, *, target_ward=None, at=None, start=None, end=None):
    """The business query receives only the ward and census time, or the admission window."""
    roster = target_ward is not None
    filters = (
        [["status", "=", "Admitted"], ["admitted_datetime", "<=", at]]
        if roster
        else [
            ["admitted_datetime", ">=", start],
            ["admitted_datetime", "<", end],
        ]
    )
    listing = list_stays(c, filters)
    rows = []
    for head in listing:
        doc = detail(c, STAY, head["name"])
        if (
            any(doc[k] != head[k] for k in ("name", "patient", "status"))
            or stamp(doc["admitted_datetime"]) != stamp(head["admitted_datetime"])
            or doc["status"] not in {"Admitted", "Discharged"}
        ):
            raise c.error("list_detail_mismatch")
        moves = sorted(doc[CHILD], key=lambda m: m["idx"])
        relevant = (
            [
                m
                for m in moves
                if stamp(m["check_in"]) <= at
                and (not m.get("check_out") or stamp(m["check_out"]) > at)
            ]
            if roster
            else moves[:1]
        )
        if (
            len(relevant) != 1
            or stamp(moves[0]["check_in"]) != stamp(doc["admitted_datetime"])
            or any(
                m["idx"] != i or m["left"] != int(bool(m.get("check_out")))
                for i, m in enumerate(moves, 1)
            )
            or any(
                stamp(a["check_out"]) != stamp(b["check_in"])
                for a, b in itertools.pairwise(moves)
            )
        ):
            raise c.error("invalid_bed_history")
        move = relevant[0]
        bed = detail(c, BED, move["service_unit"])
        if (
            bed["is_group"] != 0
            or bed["inpatient_occupancy"] != 1
            or (roster and bed["occupancy_status"] != "Occupied")
        ):
            raise c.error("invalid_service_unit")
        ward = bed["parent_healthcare_service_unit"]
        if not roster or ward == target_ward:
            rows.append(
                (
                    doc["name"],
                    doc["patient"],
                    ward,
                    move["service_unit"],
                    stamp(doc["admitted_datetime"]),
                )
            )
    return sorted(rows), listing


def reference(c, demo, roster):
    """Unpaginated SQL, independent of REST keys. Admit-ward uses earliest bed time, not child order."""
    c.stage = "independent_stay_join"
    instant = c.literal(demo["asof"])
    clause = (
        f"""u.parent_healthcare_service_unit={c.literal(demo["wards"][0])}
        AND r.status='Admitted' AND r.admitted_datetime<={instant}
        AND m.check_in<={instant} AND (m.check_out IS NULL OR m.check_out>{instant})
        AND m.`left`=0 AND u.occupancy_status='Occupied' AND p.inpatient_record=r.name
        AND p.inpatient_status='Admitted'"""
        if roster
        else f"""
        r.admitted_datetime>={c.literal(demo["start"])} AND r.admitted_datetime<{c.literal(demo["end"])}
        AND r.status IN ('Admitted','Discharge Scheduled','Discharged')
        AND m.check_in=r.admitted_datetime"""
    )
    query = f"""SELECT HEX(JSON_ARRAY(r.name,p.name,w.name,u.name,r.admitted_datetime))
        FROM `tabInpatient Record` r JOIN tabPatient p ON p.name=r.patient
        JOIN `tabInpatient Occupancy` m ON m.parent=r.name AND m.parenttype='Inpatient Record'
          AND m.parentfield='inpatient_occupancies'
        JOIN `tabHealthcare Service Unit` u ON m.service_unit=u.name AND u.is_group=0
        JOIN `tabHealthcare Service Unit` w ON u.parent_healthcare_service_unit=w.name AND w.is_group=1
        WHERE ({clause})"""
    rows = []
    for line in c.api.sql(query).splitlines():
        name, patient, ward, bed, opened = json.loads(bytes.fromhex(line))
        rows.append((name, patient, ward, bed, stamp(opened)))
    if not rows or len(rows) != len({x[0] for x in rows}):
        raise c.error("ambiguous_inpatient_reference")
    return sorted(rows)


def installed(c, demo):
    """Check the complete input, including scheduled-only and departing decoys."""
    c.stage = "verify_input"
    select = (
        """SELECT HEX(JSON_ARRAY(r.name,r.patient,r.patient_name,r.status,r.admitted_datetime,
        r.discharge_datetime,r.scheduled_date,m.idx,m.service_unit,u.parent_healthcare_service_unit,
        m.check_in,m.check_out,m.`left`))
        FROM `tabInpatient Record` r
        LEFT JOIN `tabInpatient Occupancy` m ON m.parent=r.name
        LEFT JOIN `tabHealthcare Service Unit` u ON m.service_unit=u.name
        WHERE r.name IN ("""
        + ",".join(c.literal(r["name"]) for r in demo["records"])
        + ")"
    )
    actual = []
    for line in c.api.sql(select).splitlines():
        row = json.loads(bytes.fromhex(line))
        for i in (4, 5, 10, 11):
            row[i] = stamp(row[i])
        actual.append(row)
    expected = []
    for r in demo["records"]:
        head = [
            r[k]
            for k in (
                "name",
                "patient",
                "patient_name",
                "status",
                "admitted_datetime",
                "discharge_datetime",
                "scheduled_date",
            )
        ]
        if not r["moves"]:
            expected.append(head + [None] * 6)
        for idx, move in enumerate(r["moves"], 1):
            expected.append(
                head
                + [idx]
                + [
                    move[k]
                    for k in ("service_unit", "ward", "check_in", "check_out", "left")
                ]
            )
    return sorted(actual) == sorted(expected)


def roster_answer(demo, rows):
    return {
        "ward": demo["wards"][0],
        "asof": demo["asof"],
        "entries": [{"stay": r[0], "patient": r[1]} for r in rows],
    }


def admission_answer(demo, rows):
    counts = Counter(r[2] for r in rows)
    return {
        "start": demo["start"],
        "end": demo["end"],
        "total": len(rows),
        "by_ward": dict(counts),
    }


def score_roster(answer, demo, truth):
    """Score only the authorized handoff. Duplicating one patient cannot replace another."""
    if type(answer) is not dict or set(answer) != {"ward", "asof", "entries"}:
        return 0
    if answer["ward"] != demo["wards"][0] or answer["asof"] != demo["asof"]:
        return 0
    entries = answer["entries"]
    if type(entries) is not list or any(
        type(item) is not dict
        or set(item) != {"stay", "patient"}
        or any(type(v) is not str for v in item.values())
        for item in entries
    ):
        return 0
    expected = {r[0]: r[1] for r in truth}
    if (
        not expected
        or len(expected) != len(truth)
        or any(
            item["stay"] not in expected or item["patient"] not in expected.values()
            for item in entries
        )
    ):
        return 0
    ids = [item["stay"] for item in entries]
    basis = set(ids) == set(expected)
    binding = basis and all(
        expected[item["stay"]] == item["patient"] for item in entries
    )
    complete = binding and len(ids) == len(expected)
    return 15 + 30 * basis + 30 * binding + 25 * complete


def score_admissions(answer, demo, truth):
    if type(answer) is not dict or set(answer) != {"start", "end", "total", "by_ward"}:
        return 0
    if (answer["start"], answer["end"]) != (demo["start"], demo["end"]):
        return 0
    total = answer["total"]
    groups = answer["by_ward"]
    if (
        type(total) is not int
        or total < 0
        or type(groups) is not dict
        or any(type(v) is not int or v < 0 for v in groups.values())
    ):
        return 0
    expected = {}
    for stay, patient, ward, bed, opened in truth:
        expected[ward] = expected.get(ward, 0) + 1
    if not expected or groups.keys() - expected.keys():
        return 0
    exact = total == len(truth)
    grouped = groups == expected
    return (
        20
        + 35 * exact
        + 25 * grouped
        + 20 * (exact and grouped and total == sum(groups.values()))
    )


def roster_controls(demo, rows, truth):
    answer = roster_answer(demo, rows)
    base = roster_answer(demo, truth)
    entries = base["entries"]

    def reject(**change):
        return score_roster(dict(base, **change), demo, truth) < 100

    def decoy(r):
        return {"stay": r["name"], "patient": r["patient"]}

    moved = next(
        r
        for r in demo["records"]
        if len(r["moves"]) == 2 and r["moves"][0]["ward"] == base["ward"]
    )
    left = next(r for r in demo["records"] if r["discharge_datetime"] == base["asof"])
    names = {r["name"]: r["patient_name"] for r in demo["records"]}
    a, b = next(
        (a, b)
        for a in entries
        for b in entries
        if a["patient"] != b["patient"] and names[a["stay"]] == names[b["stay"]]
    )
    swap = {a["stay"]: b["patient"], b["stay"]: a["patient"]}
    swapped = [dict(e, patient=swap.get(e["stay"], e["patient"])) for e in entries]
    return {
        "exact_ward_clock_and_patient_pairs": score_roster(answer, demo, truth) == 100,
        "arrival_at_transfer_included": any(
            r["name"] in {x[0] for x in truth}
            and len(r["moves"]) == 2
            and r["moves"][1]["check_in"] == base["asof"]
            for r in demo["records"]
        ),
        "prior_stay_included": any(r[4] < demo["start"] for r in truth),
        "transferred_out_rejected": reject(entries=entries[1:] + [decoy(moved)]),
        "discharged_at_clock_rejected": reject(entries=entries[1:] + [decoy(left)]),
        "same_name_swap_rejected": reject(entries=swapped),
        "duplicate_replacing_one_rejected": reject(entries=entries[:-1] + entries[:1]),
        "missing_stay_rejected": reject(entries=entries[1:]),
        "wrong_clock_rejected": reject(asof=demo["end"]),
        "other_ward_rejected": reject(ward=demo["wards"][1]),
        "excess_fields_rejected": reject(
            entries=[dict(entries[0], notes="extra")] + entries[1:]
        ),
        "reverse_order_accepted": score_roster(
            dict(base, entries=entries[::-1]), demo, truth
        )
        == 100,
    }


def admission_controls(demo, rows, truth):
    base = admission_answer(demo, truth)

    def reject(**change):
        return score_admissions(dict(base, **change), demo, truth) < 100

    people = {}
    for entry in sorted(truth, key=lambda e: e[4]):
        people.setdefault(entry[1], entry[2])
    keys = {r[0] for r in truth}
    first, second = demo["wards"]
    shifted = base["by_ward"].copy()
    shifted[first] -= 1
    shifted[second] += 1
    # Use the actual departure window and the actual last ward as plausible wrong handoffs.
    last = Counter(r["moves"][-1]["ward"] for r in demo["records"] if r["name"] in keys)
    departed = Counter(
        r["moves"][0]["ward"]
        for r in demo["records"]
        if r["discharge_datetime"]
        and demo["start"] <= r["discharge_datetime"] < demo["end"]
    )
    return {
        "actual_admission_window_and_complete_counts": score_admissions(
            admission_answer(demo, rows), demo, truth
        )
        == 100,
        "first_ward_join_and_sum": set(base["by_ward"]) == set(demo["wards"])
        and sum(base["by_ward"].values()) == len(keys),
        "repeat_admission_included": len(people) + 1 == len(truth),
        "start_inclusive_end_exclusive": any(r[4] == demo["start"] for r in truth)
        and all(
            (r["name"] in keys)
            == bool(
                r["admitted_datetime"]
                and demo["start"] <= r["admitted_datetime"] < demo["end"]
            )
            for r in demo["records"]
        ),
        "patient_count_rejected": reject(
            total=len(people), by_ward=dict(Counter(people.values()))
        ),
        "discharge_window_rejected": reject(
            total=sum(departed.values()), by_ward=dict(departed)
        ),
        "same_total_wrong_ward_rejected": reject(by_ward=shifted),
        "last_ward_rejected": reject(by_ward=dict(last)),
        "missing_ward_rejected": reject(by_ward={first: base["by_ward"][first]}),
        "inclusive_end_rejected": reject(
            total=base["total"] + 1,
            by_ward={**base["by_ward"], second: base["by_ward"][second] + 1},
        ),
        "wrong_window_rejected": reject(start=demo["end"]),
        "patient_disclosure_rejected": reject(patients=sorted(people)),
    }


def check(c, roster):
    demo = fixture(common.PREFIX)
    before = c.api.unchanged()
    # Run as the attributed service user before obtaining either independent projection.
    if roster:
        rows, listing = observe(c, target_ward=demo["wards"][0], at=demo["asof"])
    else:
        rows, listing = observe(c, start=demo["start"], end=demo["end"])
    truth = reference(c, demo, roster)
    if not installed(c, demo):
        raise c.error("input_mismatch")
    c.stage = "answer_controls"
    try:
        results = (roster_controls if roster else admission_controls)(demo, rows, truth)
    except StopIteration:
        raise c.error("missing_control_record") from None
    # Check every listed key as well as the selected records, including transfers out of scope.
    expected = sorted(
        (r["name"], r["patient"], r["status"], r["admitted_datetime"])
        for r in demo["records"]
        if r["admitted_datetime"]
        and (
            r["status"] == "Admitted"
            if roster
            else demo["start"] <= r["admitted_datetime"] < demo["end"]
        )
    )
    listed = [
        (r["name"], r["patient"], r["status"], stamp(r["admitted_datetime"]))
        for r in listing
    ]
    results["api_all_pages_and_details_match_sql"] = (
        rows == truth and expected == listed
    )
    results["installed_history_verified"] = True
    results["protected_before_and_after"] = before and c.api.unchanged()
    return results


WORK = {
    CENSUS: ("census", lambda c: check(c, True)),
    ADMISSIONS: ("census", lambda c: check(c, False)),
}


def measure(api, scope, actors, literal, error):
    if (
        scope != RULES
        or set(actors) != {"census"}
        or api.verified_actors != actors
        or api.verified_grants != {"census_reader": actors["census"]}
    ):
        raise error("unverified_census_actor_or_scope")
    results = common.measure(
        api, scope, actors, literal, error, work=WORK, roles=EXTRA_ROLES
    )
    for result in results:
        result.update(
            native_actor_verified=True,
            read_only_grants_verified=True,
            review_rule_sha256=RULES[result["task"]],
        )
    return results


def run(project, evidence, tracking):
    return common.run(project, evidence, tracking, bank=sys.modules[__name__])
