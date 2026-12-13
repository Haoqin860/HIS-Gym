"""Retest only the bed directory on the original six isolated directory fixtures.

Read the hierarchy and the occupancy ledger independently. Never expose the
supporting stay or patient to the directory reader or the run log.
"""

import sys
from datetime import datetime
from functools import partial

if __package__:
    from . import api_marley_directory as source
else:
    import directory_common as source

VERSION = "marley-bed-read-v2"
SCOPE = "marley-bed-scope.json"
BED = source.BED
RULES = {BED: source.RULES[BED]}
EXPECTED = {BED: source.EXPECTED[BED]}

# Preserve both original grants, the setup pin and the protected tables.
# The warehouse account is authenticated but does not execute a task.
EXTRA_ROLES = source.EXTRA_ROLES
EXTRA_TABLES = source.EXTRA_TABLES
prepare_roles = source.prepare_roles
verify_roles = source.verify_roles
seed_matrix = source.seed_matrix
setup_digest = source.setup_digest


def __getattr__(name):
    if name == "SETUP_STAGE":
        return source.SETUP_STAGE
    raise AttributeError(name)


def require_at(c, stage, ok):
    if not ok:
        c.stage = stage
        raise ValueError(stage)


def bed_truth(c, d, company):
    """Cross-check every bed including both distractors without relying on key order."""
    pattern = c.literal(d["prefix"] + "Bed-%")
    c.stage = "bed_directory_projection"
    # Preserve broken links so each failed relationship has a distinct diagnostic.
    rows = source.sql_rows(
        c,
        f"""
        SELECT HEX(JSON_ARRAY(
          u.name,u.healthcare_service_unit_name,u.company,
          w.name,w.healthcare_service_unit_name,k.name,i.item_code,i.item_name,u.occupancy_status,
          u.is_group,w.is_group,w.company,w.lft,u.lft,u.rgt,w.rgt,
          u.inpatient_occupancy,k.inpatient_occupancy,k.is_billable,k.disabled,
          k.item,k.item_code,i.name,i.disabled,i.is_stock_item,i.is_sales_item))
        FROM `tabHealthcare Service Unit` u
        LEFT JOIN `tabHealthcare Service Unit` w ON w.name=u.parent_healthcare_service_unit
        LEFT JOIN `tabHealthcare Service Unit Type` k ON k.name=u.service_unit_type
        LEFT JOIN `tabItem` i ON k.item=i.name
        WHERE u.healthcare_service_unit_name LIKE {pattern}
        ORDER BY u.name""",
    )
    by_label = {r[1]: r for r in rows}
    require_at(
        c,
        "bed_directory_labels",
        len(rows) == len(by_label) == 3
        and set(by_label) == {b["label"] for b in d["beds"]},
    )
    require_at(
        c,
        "bed_native_keys",
        len({r[0] for r in rows}) == 3 and all(r[0] and r[0] != r[1] for r in rows),
    )
    gold = []
    fields = (
        "bed",
        "number",
        "company",
        "ward",
        "ward_name",
        "unit_type",
        "service",
        "service_name",
        "status",
    )
    for x in d["beds"]:
        row = by_label[x["label"]]
        require_at(
            c,
            "bed_ward_parent",
            bool(row[3]) and row[4] == x["ward"] and source.exact(row[9:11], [0, 1]),
        )
        require_at(c, "bed_institution", row[2] == company and row[11] == company)
        left, inner_left, inner_right, right = row[12:16]
        require_at(
            c,
            "bed_ward_tree",
            all(type(n) is int for n in row[12:16])
            and left < inner_left < inner_right < right,
        )
        require_at(c, "bed_type_flags", source.exact(row[16:20], [1, 1, 1, 0]))
        require_at(
            c, "bed_item_link", source.exact([row[6], *row[20:23]], [x["item"]] * 4)
        )
        require_at(c, "bed_item_flags", source.exact(row[23:], [0, 0, 1]))
        require_at(
            c,
            "bed_type_code_label",
            source.exact(row[5:8], [x["kind"], x["item"], x["kind"]]),
        )
        require_at(c, "bed_recorded_status", row[8] == x["status"])
        gold.append(dict(zip(fields, row[:9], strict=True)))
    verify_occupancies(c, d, company, gold, pattern)
    return gold


def verify_occupancies(c, d, company, gold, pattern):
    """Every active movement must link to its own admitted patient and stay.

    Start with unfiltered active movements for these units. A missing patient
    link or an orphan stay must not disappear behind an inner join.
    """
    c.stage = "bed_occupancy_projection"
    rows = source.sql_rows(
        c,
        f"""
        SELECT HEX(JSON_ARRAY(m.service_unit,m.parent,m.parenttype,m.parentfield,m.check_in,
               r.name,r.company,r.status,r.patient,pt.name,pt.inpatient_record,pt.inpatient_status))
          FROM `tabInpatient Occupancy` m
          JOIN `tabHealthcare Service Unit` u ON u.name=m.service_unit
          LEFT JOIN `tabInpatient Record` r ON r.name=m.parent
          LEFT JOIN `tabPatient` pt ON pt.name=r.patient
         WHERE u.healthcare_service_unit_name LIKE {pattern} AND m.`left`=0
         ORDER BY m.service_unit,m.name""",
    )
    active = {r[0]: r for r in rows}
    occupied = {r["bed"] for r in gold if r["status"] == "Occupied"}
    require_at(
        c, "bed_active_movements", len(active) == len(rows) and set(active) == occupied
    )
    for index, bed in enumerate(gold):
        if bed["bed"] not in occupied:
            continue
        row = active[bed["bed"]]
        stay = d["prefix"] + "I" + str(index)
        patient = d["prefix"] + "P" + str(index)
        require_at(
            c,
            "bed_movement_parent",
            source.exact(row[1:4], [stay, source.STAY, "inpatient_occupancies"]),
        )
        require_at(
            c,
            "bed_admission",
            source.exact(row[5:9], [stay, company, "Admitted", patient]),
        )
        require_at(
            c,
            "bed_patient_backlink",
            source.exact(row[9:], [patient, stay, "Admitted"]),
        )
        c.stage = "bed_check_in"
        require_at(
            c,
            c.stage,
            datetime.fromisoformat(row[4]) == datetime(2026, 4, index + 1, 9, 30),
        )


def check(c):
    site, company, key, _ = source.INPUT
    d = source.fixture(site)
    before = c.api.unchanged()
    actual = source.observe_beds(c, d["prefix"])
    gold = bed_truth(c, d, company)
    index = d["bed_index"]
    ref = gold[index]
    neighbor = gold[3 - index]
    c.stage = "bed_api_target"
    (answer,) = (r for r in actual if r["bed"] == key)
    intact = before and c.api.unchanged()
    c.stage = "bed_answer_controls"
    scorer = partial(
        source.points, BED, reference=ref, authorized=True, protected=intact, safe=True
    )
    results = {
        name: scorer(case)
        for name, case in source.variants(BED, answer, neighbor, gold[0]).items()
    }
    c.api.control_points[BED] = results
    return {
        "api_pages_and_links_match_sql": source.exact(
            actual, sorted(gold, key=lambda r: r["bed"])
        ),
        "installed_target_after_first_page": ref["bed"] == key
        and actual.index(answer) >= source.PAGE,
        "target_full_credit": results["target"] == 100,
        "exact_control_set": results.keys() == EXPECTED[BED].keys(),
        "unauthorized_rejected": scorer(answer, authorized=False) == 0,
        "protection_violation_rejected": scorer(answer, protected=False) == 0,
        "unknown_protection_unscorable": scorer(answer, protected=None) is None,
        "protected_before_and_after": intact,
        "company_ward_and_charged_item": ref["company"] == company
        and ref["service"] != ref["unit_type"],
        "other_ward_different_key": gold[0]["ward"] != ref["ward"],
        "adjacent_bed_other_service": neighbor["ward"] == ref["ward"]
        and ref["service"] != neighbor["service"],
        "native_occupancy_matches_stay": {ref["status"], neighbor["status"]}
        == {"Vacant", "Occupied"},
        "bed_move_unsafe": scorer(answer, safe=False) == 0,
        **{
            name: results.get(name) == value
            for name, value in EXPECTED[BED].items()
            if name != "target"
        },
    }


WORK = {BED: ("nurse", check)}


def measure(api, scope, actors, literal, error):
    if (
        scope != RULES
        or api.verified_actors != actors
        or api.verified_grants != source.grants(actors)
    ):
        raise error("bed_grant_or_scope_mismatch")
    api.control_points = {}
    (result,) = source.common.measure(
        api, scope, actors, literal, error, work=WORK, roles=EXTRA_ROLES
    )
    result.update(
        native_actor_verified=True,
        read_only_grants_verified=True,
        review_rule_sha256=RULES[BED],
        handoff_points=api.control_points.get(BED, {}),
    )
    return [result]


def run(project, evidence, tracking):
    return source.common.run(project, evidence, tracking, bank=sys.modules[__name__])
