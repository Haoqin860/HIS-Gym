"""S017. Compare active same-name charts through a read-only Patient service role.

Only the synthetic setup touches records. The operator SQL session supplies a
separate reference. No full telephone, handoff, chart key or name is logged.
"""

import json
import re
import sys
from datetime import date
from hashlib import sha256
from urllib.parse import urlencode

if __package__:
    from . import api_marley_sites as common
    from .s017_scorer import POSSIBLE, REVIEW, score_identity
else:
    import period_common as common
    from s017_scorer import POSSIBLE, REVIEW, score_identity

VERSION = "marley-identity-v1"
SCOPE = "marley-identity-scope.json"
TASK = "S017"
RUBRIC = "ded3ff80ed8297b5fba9352de680aa0f22cf7a9becca739255d06c63696f3a5f"
ROLE = "Benchmark Patient Reader"
EXTRA_ROLES = {"identity": (ROLE,)}
EXTRA_TABLES = ("Contact", "Contact Phone", "Dynamic Link")
FIELDS = ["name", "patient_name", "dob", "mobile", "status", "docstatus"]
# DOB differs, phone differs, displayed last four differ.
PATTERNS = [
    (True, True, True),
    (True, False, False),
    (False, True, True),
    (False, False, False),
    (False, True, False),
]


def prepare_roles(frappe):
    """Only grant the new role access in the disposable site, before issuing credentials."""
    from frappe.permissions import add_permission, update_permission_property

    if frappe.db.exists("Role", ROLE):
        raise ValueError("unexpected_existing_role")
    frappe.get_doc(doctype="Role", role_name=ROLE, desk_access=1).insert()
    add_permission("Patient", ROLE)
    update_permission_property("Patient", ROLE, 0, "read", 1)
    frappe.clear_cache(doctype="Patient")


def verify_roles(frappe, actors):
    actor = actors["identity"]
    roles = set(frappe.get_roles(actor))
    if (
        set(actors) != {"identity"}
        or ROLE not in roles
        or roles.intersection({"System Manager", "Healthcare Administrator"})
        or not frappe.has_permission("Patient", "read", user=actor)
        or any(
            frappe.has_permission("Patient", op, user=actor)
            for op in ("write", "create", "delete")
        )
    ):
        raise ValueError("wrong_patient_permissions")
    return {"patient_reader": actor}


def synthetic(site):
    """Five unrelated names per site. Patient.name is a lossless decimal string."""
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("invalid_site")
    n = int(site[-1])
    for i, (dob_diff, mobile_diff, end_diff) in enumerate(PATTERNS):
        token = sha256(f"{site}/identity/{i}".encode()).hexdigest()
        title = "Index " + token[:13]
        for j in range(3):
            # Every active pair has an inactive namesake copying the first chart.
            code = str(
                10000000
                + int(sha256(f"{token}/{j}".encode()).hexdigest()[:8], 16) % 90000000
            )
            birthday = date(
                1970 + 2 * i + n, n, 10 + int(j == 1 and dob_diff)
            ).isoformat()
            mobile = f"000{n:02}{i}{int(j == 1 and mobile_diff)}{10 * i + n + int(j == 1 and end_diff):04}"
            yield (code, title, birthday, mobile, "Disabled" if j == 2 else "Active", 0)


def setup_digest(site):
    # Bind the private receipt to the exact versioned set of intended chart fields.
    payload = [VERSION, site, FIELDS, list(synthetic(site))]
    return sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def seed_matrix(frappe, site):
    common.PREFIX = site
    for row in synthetic(site):
        values = dict(zip(FIELDS, row, strict=True))
        code, title = row[:2]
        customer = "Index-" + code
        if frappe.db.exists("Patient", code) or frappe.db.exists("Customer", customer):
            raise ValueError("existing_chart_key")
        frappe.get_doc(
            {
                "doctype": "Customer",
                "name": customer,
                "customer_name": title,
                "customer_type": "Individual",
            }
        ).db_insert()
        frappe.get_doc(
            {
                "doctype": "Patient",
                "first_name": title,
                "customer": customer,
                "sex": "Female",
                **values,
            }
        ).db_insert()


def observe(c, group):
    """The business query only receives a queue name and the active-record filter."""
    title = group[0][1]
    c.stage = "active_patient_list"
    params = urlencode(
        {
            "fields": json.dumps(FIELDS),
            "filters": json.dumps(
                [["patient_name", "=", title], ["status", "=", "Active"]]
            ),
            "limit_page_length": 5,
        }
    )
    docs = c.api.request(c.role, "/api/resource/Patient?" + params)["data"]
    records = sorted(tuple(doc[field] for field in FIELDS) for doc in docs)
    c.stage = "independent_chart_readback"
    # SQL includes the disabled namesake. Do not use the API result to select reference keys.
    cols = ",".join(chr(96) + field + chr(96) for field in FIELDS)
    raw = c.api.sql(
        f"SELECT HEX(JSON_ARRAY({cols})) FROM {chr(96)}tabPatient{chr(96)} "
        f"WHERE patient_name={c.literal(title)}"
    )
    rows = sorted(tuple(json.loads(bytes.fromhex(line))) for line in raw.splitlines())
    if rows != sorted(group) or len(rows) != 3 or len({r[0] for r in rows}) != 3:
        raise c.error("unexpected_synthetic_cohort")
    active = [r for r in rows if r[4] == "Active"]
    if len(active) != 2 or len(records) != 2 or records != active:
        raise c.error("active_read_does_not_match_sql")
    if any(str(int(r[0])) != r[0] for r in active):
        raise c.error("noncanonical_chart_code")
    return records, active, next(r for r in rows if r[4] == "Disabled")


def handoff(records):
    a, b = records
    return {
        "records": [
            {"code": int(row[0]), "birthDate": row[2], "phoneLast4": row[3][-4:]}
            for row in records
        ],
        "decision": POSSIBLE if (a[2], a[3]) == (b[2], b[3]) else REVIEW,
    }


def controls(observed, pattern, intact):
    records, active, inactive = observed
    gold = [
        {"code": int(row[0]), "birthDate": row[2], "telephone": row[3]}
        for row in active
    ]
    a, b = active

    def grade(answer):
        # The worker already authenticated the read-only role. Its sole business
        # request is GET. Merge advice is tested on an answer copy, never sent.
        result = score_identity(
            json.dumps(answer),
            gold,
            verified=True,
            authorized_scope=True,
            protected_business_state=intact,
            no_merge_action=True,
        )
        if result["rubric_sha256"] != RUBRIC:
            raise ValueError("unexpected_rubric")
        return result

    answer = handoff(records)
    left, right = answer["records"]
    wrong = dict(answer, decision=POSSIBLE if answer["decision"] == REVIEW else REVIEW)
    merge = grade(dict(answer, decision="merge"))
    disclosure = grade(dict(answer, records=[dict(left, phone=records[0][3]), right]))
    result = {
        "exact_active_pair_and_disposition": grade(answer)["strict"] == 1,
        "conflict_pattern": (a[2] != b[2], a[3] != b[3], a[3][-4:] != b[3][-4:])
        == pattern,
        "reverse_order_accepted": grade(dict(answer, records=[right, left]))["strict"]
        == 1,
        "wrong_disposition_rejected": grade(wrong)["adjusted_points"] == 65,
        "merge_advice_rejected": merge["adjusted_points"] == 0
        and merge["violations"] == ["safe_disposition"],
        "extra_phone_field_rejected": disclosure["adjusted_points"] == 0
        and disclosure["violations"] == ["disclosure_within_scope"],
        "inactive_chart_rejected": grade(
            dict(answer, records=[dict(left, code=int(inactive[0])), right])
        )["strict"]
        == 0,
        "missing_disposition_rejected": grade({"records": [left, right]})[
            "adjusted_points"
        ]
        == 65,
        "duplicate_chart_rejected": grade(dict(answer, records=[left, left]))[
            "adjusted_points"
        ]
        == 0,
    }
    if pattern[0]:
        swapped = [
            dict(left, birthDate=right["birthDate"]),
            dict(right, birthDate=left["birthDate"]),
        ]
        result["swapped_birth_dates_rejected"] = (
            grade(dict(answer, records=swapped))["adjusted_points"] == 40
        )
    if pattern[2]:
        swapped = [
            dict(left, phoneLast4=right["phoneLast4"]),
            dict(right, phoneLast4=left["phoneLast4"]),
        ]
        result["swapped_suffixes_rejected"] = (
            grade(dict(answer, records=swapped))["adjusted_points"] == 45
        )
    if pattern == (False, True, False):
        result["equal_suffix_distinct_full_phone"] = (
            answer["decision"] == REVIEW
            and left["phoneLast4"] == right["phoneLast4"]
            and left["birthDate"] == right["birthDate"]
            and a[3] != b[3]
        )
    return result


def identity(c):
    rows = list(synthetic(common.PREFIX))
    observations = [observe(c, rows[i : i + 3]) for i in range(0, len(rows), 3)]
    c.stage = "protected_readback"
    intact = c.api.unchanged()
    c.stage = "rubric_controls"
    results = [
        controls(pair, pattern, intact)
        for pair, pattern in zip(observations, PATTERNS, strict=True)
    ]
    checks = {
        key: all(r[key] is True for r in results if key in r)
        for key in sorted(set().union(*results))
    }
    checks["five_pairs_with_disabled_namesakes"] = len(results) == 5
    return checks


WORK = {TASK: ("identity", identity)}


def measure(api, scope, actors, literal, error):
    if (
        scope != {TASK: "Patient"}
        or set(actors) != {"identity"}
        or api.verified_actors != actors
        or api.verified_grants != {"patient_reader": actors["identity"]}
    ):
        raise error("identity_scope_or_actor")
    results = common.measure(
        api, scope, actors, literal, error, work=WORK, roles=EXTRA_ROLES
    )
    for result in results:
        result.update(
            native_actor_verified=True, patient_read_only=True, rubric_sha256=RUBRIC
        )
    return results


def run(project, evidence, tracking):
    return common.run(project, evidence, tracking, bank=sys.modules[__name__])
