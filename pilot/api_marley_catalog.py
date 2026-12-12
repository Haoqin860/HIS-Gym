"""Three original read tasks on isolated Marley lab directories.

Revision labels are part of the supplied directory keys. No version-history
API, diagnosis, test ordering or patient result is exercised. The lab actor
reads templates, linked samples and units via GET only. SQL runs separately.
"""

import json
import re
import sys
from hashlib import sha256

if __package__:
    from . import api_marley_sites as common
else:
    import period_common as common

VERSION = "marley-catalog-v1"
SCOPE = "marley-catalog-scope.json"
CATALOG = "UT-0B855A436A93"
UNIT = "UT-A233AA29EB81"
REFERENCE = "UT-B2F4019B7E4C"
EXTRA_ROLES = {"lab": ("Laboratory User",)}
TEST, UOM, SAMPLE = "Lab Test Template", "Lab Test UOM", "Lab Test Sample"
EXTRA_TABLES = (TEST, UOM, SAMPLE, "Item Group")
CODE, KIND, GROUP = "lab_test_code", "lab_test_template_type", "lab_test_group"
RESULT, VOLUME, RANGE = "lab_test_uom", "sample_uom", "lab_test_normal_range"
BASE = ["name", "lab_test_name", CODE, "disabled", "docstatus"]
UNITS = ["name", RESULT, "uom_description"]
MATERIAL = ["name", "sample", VOLUME]
CURRENT, PRIOR, SECOND, BLANK = "Index-R2", "Index-R1", "Index-Alt", "Index-Blank"
KEYS = (CURRENT, PRIOR, SECOND, BLANK)
RULES = {
    "UT-0B855A436A93": "0464b4f8b2f82357704c34e1b9f1d6a49c1466104db1d6ca2900fe6d40a3306f",
    "UT-A233AA29EB81": "e316dc09ab9042a3d50ead221cd283a9074cc507c94d041d296f527f53066bd0",
    "UT-B2F4019B7E4C": "744024a670344234c77a3d98f8d7d60c8d9383a66bc0a3613e3dc17b38d9d039",
}


def prefix(site):
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("invalid_catalog_site")
    return "Catalog-" + site[-3:] + "-"


def fixture(site):
    p = prefix(site)
    n = int(site[-1])
    # The code is the native Lab Test UOM key. Its description is distinct
    # from both the code and the specimen-quantity unit.
    for code, desc in (
        ("AU", "Arbitrary units per mL"),
        ("AU-L", "Arbitrary units per L"),
        ("VOL", "Millilitres of sample"),
    ):
        yield UOM, p + code, {RESULT: p + code, "uom_description": desc}
    yield SAMPLE, p + "Serum", {"sample": p + "Serum", VOLUME: p + "VOL"}
    yield "Medical Department", p + "Lab", {"department": p + "Lab"}
    for key, disabled, unit, reference in (
        (CURRENT, 0, "AU", f"QC-{n}: {n}.00 to {n + 2}.50"),
        (PRIOR, 1, "AU-L", f"QC-{n}: {n + 1}.50 to {n + 4}.00"),
        (SECOND, 0, "AU-L", f"QC-{n}: {n + 5}.00 to {n + 7}.50"),
        (BLANK, 0, "AU", None),
    ):
        yield (
            TEST,
            p + key,
            {
                "lab_test_name": p + key,
                CODE: f"QC{n}-" + key.split("-")[-1],
                "department": p + "Lab",
                "disabled": disabled,
                KIND: "Single",
                "docstatus": 0,
                RESULT: p + unit,
                "sample": p + "Serum",
                VOLUME: p + "VOL",
                RANGE: reference,
                "link_existing_item": 0,
                "is_billable": 0,
            },
        )


def setup_digest(site):
    # The pre-existing group comes from the cold archive, not a synthetic row.
    payload = [VERSION, site, "first_item_group_by_name", list(fixture(site)), RULES]
    return sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def seed_matrix(frappe, site):
    common.PREFIX = prefix(site)
    groups = frappe.get_all(
        "Item Group", fields=["name"], order_by="name asc", limit_page_length=1
    )
    if not groups or not groups[0]["name"]:
        raise ValueError("missing_group")
    for model, name, fields in fixture(site):
        if frappe.db.exists(model, name):
            raise ValueError("catalog_collision")
        if model == TEST:
            fields[GROUP] = groups[0]["name"]
        frappe.get_doc({"doctype": model, "name": name, **fields}).db_insert()


def by_name(rows, fields):
    if not rows or any(not set(fields) <= r.keys() for r in rows):
        raise ValueError("missing_requested_column")
    index = {r["name"]: {k: r[k] for k in fields} for r in rows}
    if len(index) != len(rows):
        raise ValueError("duplicate_directory_key")
    return index


def read(c, model, fields, keys):
    # List queries must explicitly return even a null reference attribute.
    rows = by_name(c.select(model, fields, []), fields)
    if set(rows) != {common.PREFIX + k for k in keys}:
        raise ValueError("unexpected_directory_scope")
    for key in keys:
        record = c.fetch(model, key)
        first = rows[common.PREFIX + key]
        if not same(first, {k: record.get(k) for k in fields}):
            raise ValueError("list_detail_mismatch")
    return rows


def observe(c, model, fields):
    rows = c.sql(model, fields)
    return by_name([dict(zip(fields, row, strict=True)) for row in rows], fields)


def same(a, b):
    """Never treat a JSON boolean as a numeric field or omit a missing answer."""
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def keyed(data, key):
    return data[common.PREFIX + key]


def fixture_matches(model, data):
    """Independently compare the projected native rows with the intended setup."""
    site = "H30-MARLEY-" + common.PREFIX.split("-")[1]
    planned = {
        name: {"name": name, **values}
        for kind, name, values in fixture(site)
        if model == kind
    }
    if data.keys() != planned.keys():
        return False
    for key, row in data.items():
        for field, value in row.items():
            if field == GROUP:
                # Existing environment key, selected independently of synthetic templates.
                if not value:
                    return False
            elif field == RANGE and planned[key][field] is None:
                if value not in ("", None):
                    return False
            elif not same(planned[key][field], value):
                return False
    return True


def valid_templates(data):
    return (
        fixture_matches(TEST, data)
        and set(data) == {common.PREFIX + x for x in KEYS}
        and all(
            (
                r["name"] == r["lab_test_name"]
                and r[CODE]
                and type(r["disabled"]) is int
                and r["disabled"] == int(k == PRIOR)
                and r["docstatus"] == 0
            )
            for k in KEYS
            for r in (keyed(data, k),)
        )
        and len({r[CODE] for r in data.values()}) == len(KEYS)
    )


def entry(row):
    return {
        "key": row["name"],
        "code": row[CODE],
        "group": row[GROUP],
        "format": row[KIND],
        "enabled": row["disabled"] == 0,
    }


def catalogue(c):
    fields = BASE + [GROUP, KIND]
    items = read(c, TEST, fields, KEYS)
    answers = [entry(keyed(items, k)) for k in (CURRENT, PRIOR)]
    refs = observe(c, TEST, fields)
    target, prior = (keyed(refs, k) for k in (CURRENT, PRIOR))
    gold = [
        {
            "key": r["name"],
            "code": r[CODE],
            "group": r[GROUP],
            "format": r[KIND],
            "enabled": not bool(r["disabled"]),
        }
        for r in (target, prior)
    ]
    current, old = answers

    def accepts(a, b):
        return same([a, b], gold)

    return {
        "directory_and_sql_exact": same(items, refs) and valid_templates(refs),
        "both_revision_keys_and_item_codes": accepts(current, old)
        and target[CODE] != prior[CODE],
        "category_and_format": bool(target[GROUP])
        and target[KIND] == prior[KIND] == "Single",
        "enabled_and_disabled_revisions": current["enabled"] and not old["enabled"],
        "stale_status_rejected": not accepts(
            dict(current, enabled=old["enabled"]), old
        ),
        "near_code_rejected": not accepts(dict(current, code=old["code"]), old),
        "wrong_group_rejected": not accepts(
            dict(current, group=current["format"]), old
        ),
        "duplicate_current_rejected": not accepts(current, current),
    }


def units(c):
    fields = BASE + [RESULT, "sample", VOLUME, KIND]
    templates = read(c, TEST, fields, KEYS)
    directory = read(c, UOM, UNITS, ("AU", "AU-L", "VOL"))
    samples = read(c, SAMPLE, MATERIAL, ("Serum",))

    def answer(t):
        row = directory[t[RESULT]]
        return {
            "key": t["name"],
            "field": RESULT,
            "code": row["name"],
            "description": row["uom_description"],
        }

    answers = [answer(keyed(templates, k)) for k in (CURRENT, SECOND)]
    refs = observe(c, TEST, fields)
    u = observe(c, UOM, UNITS)
    s = observe(c, SAMPLE, MATERIAL)
    # The observer follows the template's result link, independently of the
    # business response. The sample link is a foil, never a fallback.
    gold = []
    linked = True
    for k in (CURRENT, SECOND):
        t = keyed(refs, k)
        unit = u[t[RESULT]]
        sample = s[t["sample"]]
        linked &= (
            t[KIND] == "Single"
            and t[VOLUME] == sample[VOLUME] != t[RESULT]
            and sample[VOLUME] in u
            and unit[RESULT] == t[RESULT]
            and bool(unit["uom_description"])
        )
        gold.append(
            {
                "key": t["name"],
                "field": RESULT,
                "code": unit[RESULT],
                "description": unit["uom_description"],
            }
        )
    one, two = answers
    sample = directory[keyed(templates, CURRENT)[VOLUME]]
    return {
        "directory_and_sql_exact": valid_templates(refs)
        and same([templates, directory, samples], [refs, u, s]),
        "units_and_specimen_match_setup": fixture_matches(UOM, u)
        and fixture_matches(SAMPLE, s),
        "two_result_unit_links": linked and one["code"] != two["code"],
        "unit_code_and_description": same(answers, gold)
        and one["description"] != two["description"],
        "sample_unit_rejected": not same(
            [
                dict(one, code=sample[RESULT], description=sample["uom_description"]),
                two,
            ],
            gold,
        ),
        "description_swap_rejected": not same(
            [dict(one, description=two["description"]), two], gold
        ),
        "wrong_result_field_rejected": not same([dict(one, field=VOLUME), two], gold),
        "other_result_unit_rejected": not same(
            [dict(one, code=two["code"]), two], gold
        ),
    }


def rule_answer(t):
    return {
        "key": t["name"],
        "code": t[CODE],
        "format": t[KIND],
        "result_unit": t[RESULT],
        "reference": t[RANGE] if t[RANGE] not in ("", None) else None,
    }


def reference(c):
    fields = BASE + [RESULT, KIND, RANGE]
    templates = read(c, TEST, fields, KEYS)
    answers = [rule_answer(keyed(templates, k)) for k in (CURRENT, SECOND, BLANK)]
    refs = observe(c, TEST, fields)
    gold = []
    for key in (CURRENT, SECOND, BLANK):
        t = keyed(refs, key)
        gold.append(
            {
                "key": t["name"],
                "code": t[CODE],
                "format": "Single",
                "result_unit": t[RESULT],
                "reference": None if key == BLANK else t[RANGE],
            }
        )
    main, alternate, missing = answers

    def accepts(a, b, m):
        return same([a, b, m], gold)

    incomplete = dict(missing)
    del incomplete["reference"]
    return {
        "directory_and_sql_exact": valid_templates(refs) and same(templates, refs),
        "result_field_format_and_unit": accepts(main, alternate, missing)
        and all(g["result_unit"] for g in gold),
        "distinct_reference_text": bool(main["reference"] and alternate["reference"])
        and main["reference"] != alternate["reference"],
        "explicit_unconfigured": keyed(refs, BLANK)[RANGE] in ("", None)
        and missing["reference"] is None,
        "foreign_range_rejected": not accepts(
            dict(main, reference=alternate["reference"]), alternate, missing
        ),
        "inferred_range_rejected": not accepts(
            main, alternate, dict(missing, reference=main["reference"])
        ),
        "omitted_reference_rejected": not accepts(main, alternate, incomplete),
        "disabled_version_rejected": not accepts(
            rule_answer(keyed(templates, PRIOR)), alternate, missing
        ),
    }


def protected(task):
    def check(c):
        before = c.api.unchanged()
        result = task(c)
        result["protected_before_and_after"] = before and c.api.unchanged()
        return result

    return check


WORK = {
    CATALOG: ("lab", protected(catalogue)),
    UNIT: ("lab", protected(units)),
    REFERENCE: ("lab", protected(reference)),
}


def measure(api, scope, actors, literal, error):
    if (
        not same(scope, RULES)
        or set(actors) != {"lab"}
        or api.verified_actors != actors
    ):
        raise error("catalog_scope_or_actor")
    results = common.measure(
        api, scope, actors, literal, error, work=WORK, roles=EXTRA_ROLES
    )
    for r in results:
        r["native_actor_verified"] = True
        r["review_rule_sha256"] = RULES[r["task"]]
    return results


def run(project, evidence, tracking):
    return common.run(project, evidence, tracking, bank=sys.modules[__name__])
