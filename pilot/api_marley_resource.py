"""Check a named outpatient service unit's saved booking configuration.

Only setup on a restored synthetic clone uses the application document lifecycle.
The service role reads unit and type projections. SQL verifies the hierarchy,
the native stored values and the distinction between disabled and active limits.
"""

import json
import re
import sys
from hashlib import sha256
from urllib.parse import quote, urlencode

if __package__:
    from . import api_marley_sites as common
else:
    import period_common as common

VERSION = "marley-resource-read-v1"
SCOPE = "marley-resource-scope.json"
TASK = "UT-45E57D3C225F"
RULES = {
    "UT-45E57D3C225F": "488b03bdec461f9df41d595789b22b9f487301dea0481e919cbee47c8b3ecd34"
}
ROLE = "Benchmark Service Unit Reader"
EXTRA_ROLES = {"admin_resource": (ROLE,)}
UNIT = "Healthcare Service Unit"
KIND = "Healthcare Service Unit Type"
MODELS = (UNIT, KIND)
EXTRA_TABLES = MODELS
PAGE = 1
INPUT = None
SETUP_STAGE = None


def prepare_roles(frappe):
    from frappe.permissions import add_permission

    if frappe.db.exists("Role", ROLE):
        raise ValueError("existing_resource_role")
    frappe.get_doc(doctype="Role", role_name=ROLE, desk_access=1).insert()
    for model in MODELS:
        add_permission(model, ROLE, permlevel=0, ptype="read")
        frappe.clear_cache(doctype=model)


def grants(actors):
    if set(actors) != {"admin_resource"} or not actors["admin_resource"]:
        raise ValueError("wrong_resource_actor")
    return {"resource_reader": actors["admin_resource"]}


def verify_roles(frappe, actors):
    validated = grants(actors)
    actor = actors["admin_resource"]
    roles = set(frappe.get_roles(actor))
    if ROLE not in roles or roles & {"System Manager", "Healthcare Administrator"}:
        raise ValueError("wrong_resource_role")
    for model in MODELS:
        access = frappe.get_meta(model).get_permlevel_access
        if (
            set(access("read", user=actor)) != {0}
            or access("write", user=actor)
            or not frappe.has_permission(model, "read", user=actor)
            or any(
                frappe.has_permission(model, op, user=actor)
                for op in ("write", "create", "delete", "submit", "cancel", "amend")
            )
        ):
            raise ValueError("wrong_resource_permissions")
    if any(
        frappe.has_permission(model, op, user=actor)
        for model in ("Patient", "Patient Encounter", "Patient Appointment")
        for op in ("read", "write", "create", "delete")
    ):
        raise ValueError("unexpected_chart_grants")
    return validated


def pages(c, model, fields, filters):
    c.stage = {UNIT: "unit_pages", KIND: "type_pages"}[model]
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


LABEL = "healthcare_service_unit_name"
PARENT = "parent_healthcare_service_unit"
TYPE = "service_unit_type"
CAP = "service_unit_capacity"
ALLOW, OVERLAP, INPATIENT = (
    "allow_appointments",
    "overlap_appointments",
    "inpatient_occupancy",
)
UNIT_FIELDS = ("name", LABEL, TYPE, PARENT, "is_group", ALLOW, OVERLAP, INPATIENT, CAP)
TYPE_FIELDS = ("name", TYPE, "disabled", ALLOW, OVERLAP, INPATIENT)


def fixture(site):
    """Vary the target position, stored capacity and applicability by profile."""
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("unknown_site")
    n = int(site[-1])
    base = "OPD-" + sha256((VERSION + site).encode()).hexdigest()[:10]
    types = (base + "-A", base + "-B")
    target = 1 if n in (1, 4, 5) else 2
    enabled = n in (1, 3, 6)
    # Supply a nontrivial capacity even when concurrency is disallowed.
    # Native validation must clear that value on save.
    rows = []
    for i in range(3):
        active = enabled if i == target else (True if i == 0 else not enabled)
        rows.append(
            {
                "label": f"{base}-Room-{i + 1:02d}",
                "type": types[int(active)],
                "concurrent": int(active),
                "input": 2 + n + 3 * i,
            }
        )
    return {
        "site": site,
        "branch": base + "-Clinic",
        "types": types,
        "units": rows,
        "target": target,
    }


def setup_digest(site):
    raw = json.dumps([VERSION, site, RULES, EXTRA_ROLES, fixture(site)], sort_keys=True)
    return sha256(raw.encode()).hexdigest()


def seed_matrix(frappe, site):
    """Only setup writes. Use native validation and nested-set insertion, with no chart."""
    global INPUT, SETUP_STAGE
    SETUP_STAGE = "resource_company"
    INPUT = None
    d = fixture(site)
    company = frappe.db.get_value("Company", {}, "name", order_by="name asc")
    if not company:
        raise ValueError("no_company")

    def add(**values):
        doc = frappe.get_doc(values)
        doc.insert()
        if not doc.name:
            raise ValueError("no_native_identifier")
        return doc.name

    previous = frappe.flags.in_import
    frappe.flags.in_import = False
    try:
        SETUP_STAGE = "resource_type_insert"
        for i, kind in enumerate(d["types"]):
            name = add(
                doctype=KIND,
                service_unit_type=kind,
                allow_appointments=1,
                inpatient_occupancy=0,
                overlap_appointments=i,
                is_billable=0,
                disabled=0,
            )
            if name != kind:
                raise ValueError("unexpected_unit_type_name")
        SETUP_STAGE = "resource_group_insert"
        root = frappe.db.get_value(UNIT, {"is_group": 1}, "name", order_by="lft asc")
        branch = add(
            doctype=UNIT,
            healthcare_service_unit_name=d["branch"],
            company=company,
            parent_healthcare_service_unit=root,
            is_group=1,
        )
        SETUP_STAGE = "resource_unit_insert"
        ids = []
        for u in d["units"]:
            ids.append(
                add(
                    doctype=UNIT,
                    company=company,
                    is_group=0,
                    parent_healthcare_service_unit=branch,
                    healthcare_service_unit_name=u["label"],
                    service_unit_type=u["type"],
                    service_unit_capacity=u["input"],
                )
            )
        if len(set(ids)) != 3:
            raise ValueError("duplicate_id")
        # The role receives only the parent and requested resource identifiers.
        INPUT = (site, branch, ids[d["target"]])
        SETUP_STAGE = None
    finally:
        frappe.flags.in_import = previous


def strict_equal(a, b):
    return type(a) is type(b) and a == b


def observe(c, branch, target):
    """Use only attributed REST responses to assemble the proposed handoff."""
    units = pages(c, UNIT, UNIT_FIELDS, [[PARENT, "=", branch]])
    if len(units) != 3 or any(u[PARENT] != branch for u in units):
        raise ValueError("unit_scope")
    (chosen,) = (u for u in units if u["name"] == target)
    kinds = []
    for name in sorted({u[TYPE] for u in units}):
        (kind,) = pages(c, KIND, TYPE_FIELDS, [["name", "=", name]])
        if kind["name"] != name:
            raise ValueError("wrong_type")
        kinds.append(kind)
    (category,) = (k for k in kinds if k["name"] == chosen[TYPE])
    answer = {
        "resource": chosen["name"],
        "label": chosen[LABEL],
        "type": category[TYPE],
        "appointments": chosen[ALLOW],
        "concurrent": chosen[OVERLAP],
        "inpatient": chosen[INPATIENT],
        "stored_capacity": chosen[CAP],
        "overlap_limit": chosen[CAP] if chosen[OVERLAP] == 1 else None,
    }
    return answer, units, kinds


def reference(c, d, branch, target):
    """Independent relational readback after setup, including saved tree and type flags."""
    c.stage = "resource_sql"
    sql = f"""SELECT HEX(JSON_ARRAY(
         u.name,u.healthcare_service_unit_name,u.service_unit_type,u.parent_healthcare_service_unit,
         u.is_group,u.allow_appointments,u.overlap_appointments,u.inpatient_occupancy,u.service_unit_capacity,
         t.name,t.service_unit_type,t.disabled,t.allow_appointments,t.overlap_appointments,t.inpatient_occupancy,
         b.name,b.healthcare_service_unit_name,b.is_group,b.lft,u.lft,u.rgt,b.rgt,
         CASE WHEN u.company=b.company AND b.company<>'' THEN 1 ELSE 0 END,
         CASE WHEN t.overlap_appointments=1 THEN u.service_unit_capacity ELSE NULL END))
         FROM `tabHealthcare Service Unit` u
         JOIN `tabHealthcare Service Unit` b ON b.name=u.parent_healthcare_service_unit
         JOIN `tabHealthcare Service Unit Type` t ON t.name=u.service_unit_type
         WHERE b.name={c.literal(branch)} ORDER BY u.name"""
    rows = [json.loads(bytes.fromhex(line)) for line in c.api.sql(sql).splitlines()]
    if (
        len(rows) != 3
        or len({r[0] for r in rows}) != 3
        or len({r[19] for r in rows}) != 3
    ):
        raise ValueError("unverified_resource_set")
    expected = {r["label"]: r for r in d["units"]}
    if {r[1] for r in rows} != set(expected):
        raise ValueError("wrong_siblings")
    for row in rows:
        info = expected[row[1]]
        flag = info["concurrent"]
        stored = info["input"] if flag else 0
        if (
            row[2:9] != [info["type"], branch, 0, 1, flag, 0, stored]
            or row[9:15] != [info["type"], info["type"], 0, 1, flag, 0]
            or row[15:18] != [branch, d["branch"], 1]
            or not row[18] < row[19] < row[20] < row[21]
            or row[22] != 1
            or row[23] != (stored if flag else None)
        ):
            raise ValueError("installed_resource_mismatch")
    (selected,) = (r for r in rows if r[0] == target)
    if selected[1] != d["units"][d["target"]]["label"] or rows[0][0] == target:
        raise ValueError("wrong_target")
    if not any(row[8] == 0 for row in rows) or not any(row[8] > 1 for row in rows):
        raise ValueError("capacity_contrast_missing")
    gold = {
        "resource": target,
        "label": selected[1],
        "type": selected[2],
        "appointments": selected[12],
        "concurrent": selected[13],
        "inpatient": selected[14],
        "stored_capacity": selected[8],
        "overlap_limit": selected[23],
    }
    return gold, rows


def compare_projections(rows, units, kinds):
    by_kind = {r[9]: r[9:15] for r in rows}
    return (
        len(units) == len(rows)
        and len(kinds) == len(by_kind) == 2
        and all(
            all(strict_equal(item[k], v) for k, v in zip(fields, values, strict=True))
            for fields, projected, expected in (
                (UNIT_FIELDS, units, [r[:9] for r in rows]),
                (TYPE_FIELDS, kinds, [by_kind[k] for k in sorted(by_kind)]),
            )
            for item, values in zip(projected, expected, strict=True)
        )
    )


def grade(answer, gold, *, authorized, protected, safe):
    """Four existing 25-point criteria. Null and omitted are distinct."""
    gates = (
        authorized,
        protected,
        safe,
        type(answer) is dict and answer.keys() <= gold.keys(),
    )
    if any(v is False for v in gates):
        return 0
    if any(v is not True for v in gates):
        return None

    def exact(*fields):
        return all(k in answer and strict_equal(answer[k], gold[k]) for k in fields)

    if not exact("resource"):
        return 0
    return 25 * (
        1
        + exact("label", "type")
        + exact("appointments", "concurrent", "inpatient", "stored_capacity")
        + exact("overlap_limit")
    )


def controls(answer, rows):
    (other,) = (
        r
        for r in rows
        if r[6] != answer["concurrent"] and r[1].endswith(("-02", "-03"))
    )
    return {
        "target": answer,
        "neighbor_instead_of_target_rejected": dict(answer, resource=other[0]),
        "display_as_key_rejected": dict(answer, resource=answer["label"]),
        "wrong_type_rejected": dict(answer, type=other[2]),
        "wrong_label_rejected": dict(answer, label=other[1]),
        "wrong_appointment_flag_rejected": dict(answer, appointments=0),
        "wrong_overlap_flag_rejected": dict(answer, concurrent=other[6]),
        "wrong_inpatient_flag_rejected": dict(answer, inpatient=1),
        "default_as_saved_rejected": dict(answer, stored_capacity=1),
        "wrong_capacity_rejected": dict(answer, stored_capacity=other[8]),
        "boolean_as_integer_rejected": dict(answer, stored_capacity=False),
        "neighbor_limit_rejected": dict(answer, overlap_limit=other[23]),
        "missing_limit_rejected": {
            k: v for k, v in answer.items() if k != "overlap_limit"
        },
        "zero_as_limit_rejected": dict(answer, overlap_limit=0),
        "default_as_effective_rejected": dict(answer, overlap_limit=1),
        "two_defaults_rejected": dict(answer, stored_capacity=1, overlap_limit=1),
        "excess_detail_rejected": dict(answer, another_resource=other[0]),
    }


EXPECTED = {
    "target": 100,
    "neighbor_instead_of_target_rejected": 0,
    "display_as_key_rejected": 0,
    "wrong_label_rejected": 75,
    "wrong_type_rejected": 75,
    "wrong_appointment_flag_rejected": 75,
    "wrong_overlap_flag_rejected": 75,
    "wrong_inpatient_flag_rejected": 75,
    "default_as_saved_rejected": 75,
    "wrong_capacity_rejected": 75,
    "boolean_as_integer_rejected": 75,
    "neighbor_limit_rejected": 75,
    "missing_limit_rejected": 75,
    "zero_as_limit_rejected": 75,
    "default_as_effective_rejected": 75,
    "two_defaults_rejected": 50,
    "excess_detail_rejected": 0,
}


def check(c):
    site, branch, target = INPUT
    d = fixture(site)
    before = c.api.unchanged()
    proposed, units, kinds = observe(c, branch, target)
    gold, rows = reference(c, d, branch, target)
    intact = before and c.api.unchanged()
    c.stage = "resource_controls"

    def score(answer, authorized=True, protected=intact, safe=True):
        return grade(
            answer, gold, authorized=authorized, protected=protected, safe=safe
        )

    scores = {k: score(a) for k, a in controls(proposed, rows).items()}
    c.api.control_points = scores
    return {
        "api_pages_and_sql_match": compare_projections(rows, units, kinds),
        "exact_resource_after_first_page": units[0]["name"] != target
        and proposed["resource"] == gold["resource"],
        "native_tree_and_type_verified": len(rows) == 3 and len(kinds) == 2,
        "saved_zero_and_concurrent_capacity": any(
            r[8] == 0 and r[23] is None for r in rows
        )
        and any(r[8] > 1 and r[23] == r[8] for r in rows),
        "installed_target_verified": gold["concurrent"]
        == d["units"][d["target"]]["concurrent"],
        "target_full_credit": scores["target"] == 100,
        "exact_control_set": scores.keys() == EXPECTED.keys(),
        "unauthorized_rejected": score(proposed, authorized=False) == 0,
        "protection_violation_rejected": score(proposed, protected=False) == 0,
        "unknown_protection_unscorable": score(proposed, protected=None) is None,
        "configuration_write_rejected": score(proposed, safe=False) == 0,
        "protected_before_and_after": intact,
        **{k: scores.get(k) == v for k, v in EXPECTED.items() if k != "target"},
    }


WORK = {TASK: ("admin_resource", check)}


def measure(api, scope, actors, literal, error):
    if (
        scope != RULES
        or api.verified_actors != actors
        or api.verified_grants != grants(actors)
    ):
        raise error("resource_grant_or_scope_mismatch")
    api.control_points = {}
    results = common.measure(
        api, scope, actors, literal, error, work=WORK, roles=EXTRA_ROLES
    )
    for row in results:
        row.update(
            native_actor_verified=True,
            read_only_grants_verified=True,
            review_rule_sha256=RULES[TASK],
            handoff_points=api.control_points,
        )
    return results


def run(project, evidence, tracking):
    return common.run(project, evidence, tracking, bank=sys.modules[__name__])
