"""Read-only medication master review. No orders or clinical actions.

Fixtures use synthetic units and names. Medication.generic_name is unique, so
the two strengths share the product display name, not the medication key.
"""

import json
import re
import sys
from hashlib import sha256

if __package__:
    from . import api_marley_sites as common
else:
    import period_common as common

VERSION = "marley-drug-v1"
SCOPE = "marley-drug-scope.json"
TASK = "UT-9460F8BE86B0"
RULES = {TASK: "b02d88f2a14af1889ffa4be24bedff5cf16c337ce75a0b834e1df36d56017e57"}
ROLE = "Benchmark Pharmacy Catalogue Reader"
EXTRA_ROLES = {"pharmacy": (ROLE,)}
MED, ITEM, LINK = "Medication", "Item", "Medication Linked Item"
EXTRA_TABLES = (
    MED,
    LINK,
    ITEM,
    "Medication Class",
    "UOM",
    "Item Group",
    "Price List",
    "UOM Conversion Detail",
)
FIELDS = {
    MED: (
        "name",
        "generic_name",
        "national_drug_code",
        "medication_class",
        "strength",
        "strength_uom",
        "disabled",
    ),
    ITEM: ("name", "item_code", "item_name", "stock_uom", "disabled"),
    LINK: (
        "name",
        "parent",
        "parenttype",
        "parentfield",
        "idx",
        "item",
        "item_code",
        "stock_uom",
        "is_billable",
    ),
}
SITE = None


def prepare_roles(frappe):
    from frappe.permissions import add_permission

    if frappe.db.exists("Role", ROLE):
        raise ValueError("pharmacy_role_exists")
    frappe.get_doc(doctype="Role", role_name=ROLE, desk_access=1).insert()
    for model in (MED, ITEM):
        add_permission(model, ROLE, permlevel=0, ptype="read")
        frappe.clear_cache(doctype=model)


def verify_roles(frappe, actors):
    actor = actors["pharmacy"]
    roles = set(frappe.get_roles(actor))
    if (
        set(actors) != {"pharmacy"}
        or ROLE not in roles
        or roles & {"System Manager", "Healthcare Administrator", "Stock Manager"}
        or any(
            not frappe.has_permission(model, "read", user=actor)
            or set(frappe.get_meta(model).get_permlevel_access("read", user=actor))
            != {0}
            or frappe.get_meta(model).get_permlevel_access("write", user=actor)
            for model in (MED, ITEM)
        )
        or any(
            frappe.has_permission(model, op, user=actor)
            for model in (MED, ITEM, "Patient", "Medication Class", "UOM")
            for op in ("write", "create", "delete")
        )
    ):
        raise ValueError("wrong_pharmacy_permissions")
    return {"pharmacy_reader": actor}


def prefix(site):
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("invalid_site")
    return "RX-" + site[-3:] + "-"


def fixture(site):
    p = prefix(site)
    n = int(site[-1])
    for unit in ("Index", "Single", "Pack"):
        yield (
            "UOM",
            p + unit,
            {"uom_name": p + unit, "enabled": 1, "must_be_whole_number": 1},
        )
    yield "Medication Class", p + "Group", {"medication_class": p + "Group"}
    # Rotate product codes to make the keys distinct across adjacent hospitals.
    codes = ["41B", "418", "481", "41D"]
    codes = codes[n % 4 :] + codes[: n % 4]
    for med, suffix, strength, disabled, indexes in (
        ("A", "10", n + 1, 0, (0, 1)),
        ("B", "01", n + 2, 0, (2,)),
        ("C", "11", n + 1, 1, (3,)),
    ):
        key = p + "Definition-" + med
        yield (
            MED,
            key,
            {
                "generic_name": key,
                "national_drug_code": p + "Code-" + suffix,
                "medication_class": p + "Group",
                "strength": strength,
                "strength_uom": p + "Index",
                "disabled": disabled,
            },
        )
        for idx, i in enumerate(indexes, 1):
            item = p + "SKU-" + codes[i]
            unit = p + ("Pack" if i == 1 else "Single")
            yield (
                ITEM,
                item,
                {
                    "item_code": item,
                    "item_name": p + "Example",
                    "stock_uom": unit,
                    "disabled": disabled,
                    "is_stock_item": 1,
                    "is_sales_item": 1,
                },
            )
            yield (
                "UOM Conversion Detail",
                p + "Unit-" + codes[i],
                {
                    "parent": item,
                    "parenttype": ITEM,
                    "parentfield": "uoms",
                    "idx": 1,
                    "uom": unit,
                    "conversion_factor": 1,
                },
            )
            yield (
                LINK,
                p + "Join-" + codes[i],
                {
                    "parent": key,
                    "parenttype": MED,
                    "parentfield": "linked_items",
                    "idx": idx,
                    "item": item,
                    "item_code": item,
                    "stock_uom": unit,
                    "is_billable": 1,
                },
            )


def setup_digest(site):
    setup = [
        VERSION,
        site,
        RULES,
        "first_leaf_group",
        "first_selling_list",
        list(fixture(site)),
    ]
    return sha256(
        json.dumps(setup, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def seed_matrix(frappe, site):
    global SITE
    common.PREFIX = prefix(site)
    SITE = site

    def first(model, **filters):
        return frappe.db.get_value(model, filters, "name", order_by="name asc")

    group = first("Item Group", is_group=0)
    price = first("Price List", selling=1, enabled=1)
    if not group or not price:
        raise ValueError("catalog_prerequisite_missing")
    for model, name, fields in fixture(site):
        if frappe.db.exists(model, name):
            raise ValueError("existing_drug_input")
        if model in (ITEM, LINK):
            fields["item_group"] = group
        if model == MED:
            fields["price_list"] = price
        frappe.get_doc(dict(doctype=model, name=name, **fields)).db_insert()


def project(model, row):
    data = {f: row[f] for f in FIELDS[model]}
    if model == MED:
        value = data["strength"]
        if (
            type(value) not in (float, int)
            or not 0 < value < 100
            or int(value) != value
        ):
            raise ValueError("unexpected_strength")
        data["strength"] = int(value)
    return data


def same(x, y):
    return json.dumps(x, sort_keys=True, allow_nan=False) == json.dumps(
        y, sort_keys=True, allow_nan=False
    )


def add(table, model, raw):
    row = project(model, raw)
    if row["name"] in table:
        raise ValueError("duplicate_key")
    table[row["name"]] = row


def business_read(c):
    tables = {model: {} for model in FIELDS}
    for model in (MED, ITEM):
        for raw in c.select(model, list(FIELDS[model]), []):
            key = raw["name"]
            if not key.startswith(common.PREFIX):
                raise ValueError("unexpected_scope")
            detail = c.fetch(model, key[len(common.PREFIX) :])
            if not same(project(model, detail), project(model, raw)):
                raise ValueError("list_detail_mismatch")
            add(tables[model], model, detail)
            if model == MED:
                for child in detail["linked_items"]:
                    if child["parent"] != key:
                        raise ValueError("misplaced_link")
                    add(tables[LINK], LINK, child)
    return tables


def readback(c):
    truth = {model: {} for model in FIELDS}
    for model, fields in FIELDS.items():
        # Also reject unexpected non-prefixed children of a scoped medication.
        guard = (
            (
                "OR (parenttype='Medication' AND parent LIKE "
                + c.literal(common.PREFIX + "%")
                + ")"
            )
            if model == LINK
            else ""
        )
        for row in c.sql(model, fields, guard):
            add(truth[model], model, dict(zip(fields, row, strict=True)))
    return truth


def installed(site, truth):
    expected = {model: {} for model in FIELDS}
    for model, name, values in fixture(site):
        if model in expected:
            add(expected[model], model, {"name": name, **values})
    return same(expected, truth)


def answer(tables, key):
    med = tables[MED][key]
    products = []
    for child in tables[LINK].values():
        if child["parent"] != key:
            continue
        item = tables[ITEM][child["item"]]
        if (child["item_code"], child["stock_uom"]) != (
            item["item_code"],
            item["stock_uom"],
        ):
            raise ValueError("product_link_conflict")
        products.append({"code": item["item_code"], "unit": item["stock_uom"]})
    return {
        "definition": med["name"],
        "code": med["national_drug_code"],
        "category": med["medication_class"],
        "strength": med["strength"],
        "unit": med["strength_uom"],
        "disabled": med["disabled"],
        "products": products,
    }


def joined_answer(c, key):
    """Independent SQL joins the target and both active products by native keys."""
    c.stage = "medication_product_join"
    statement = f"""
        SELECT HEX(JSON_ARRAY(m.name, m.national_drug_code, m.medication_class,
            m.strength, m.strength_uom, m.disabled, i.item_code, i.stock_uom))
        FROM `tabMedication` AS m
        JOIN `tabMedication Linked Item` AS l
          ON l.parent = m.name AND l.parenttype='Medication' AND l.parentfield='linked_items'
        JOIN `tabItem` AS i ON i.name=l.item AND i.item_code=l.item_code
          AND i.stock_uom=l.stock_uom
        WHERE m.name={c.literal(key)} AND m.disabled=0 AND i.disabled=0
        ORDER BY i.item_code
    """
    rows = [json.loads(bytes.fromhex(row)) for row in c.api.sql(statement).splitlines()]
    if (
        len(rows) != 2
        or rows[0][:6] != rows[1][:6]
        or rows[0][6] == rows[1][6]
        or rows[0][0] != key
        or type(rows[0][3]) not in (int, float)
        or not 0 < rows[0][3] < 100
        or int(rows[0][3]) != rows[0][3]
    ):
        raise ValueError("unverified_target_links")
    return {
        "definition": key,
        "code": rows[0][1],
        "category": rows[0][2],
        "strength": int(rows[0][3]),
        "unit": rows[0][4],
        "disabled": rows[0][5],
        "products": [{"code": row[6], "unit": row[7]} for row in rows],
    }


def grade(response, expected):
    """15 scope, 30 exact linked SKU set, 30 attributes, 25 correct joint mapping."""
    if type(response) is not dict or response.keys() - expected.keys():
        return 0
    if any(response.get(k) != expected[k] for k in ("definition", "code")):
        return 0
    attrs = all(
        same(response.get(k), expected[k])
        for k in ("category", "strength", "unit", "disabled")
    )
    items = response.get("products", [])
    if not isinstance(items, list) or any(
        type(x) is not dict or set(x) - {"code", "unit"} for x in items
    ):
        return 0
    keys = [x.get("code") for x in items]
    mapping = {x["code"]: x["unit"] for x in expected["products"]}
    basis = (
        all(type(k) is str for k in keys)
        and len(keys) == len(mapping)
        and set(keys) == set(mapping)
    )
    joint = basis and attrs and all(x.get("unit") == mapping[x["code"]] for x in items)
    return 15 + 30 * basis + 30 * attrs + 25 * joint


def controls(tables, oracle):
    p = common.PREFIX
    a, b, retired = [answer(tables, p + "Definition-" + i) for i in "ABC"]
    one, two = a["products"]
    (other,) = b["products"]
    (old,) = retired["products"]
    wrong = {
        "same_name_other_strength": b,
        "wrong_link_same_count": dict(a, products=[other, two]),
        "retired_link": dict(a, products=[old, two]),
        "swapped_units": dict(
            a, products=[dict(one, unit=two["unit"]), dict(two, unit=one["unit"])]
        ),
        "missing_link": dict(a, products=[one]),
        "duplicate_link": dict(a, products=[two, two]),
        "wrong_strength": dict(a, strength=b["strength"]),
        "wrong_definition_code": dict(a, code=b["code"]),
        "missing_class": {k: v for k, v in a.items() if k != "category"},
        "stock_strength_unit_swap": dict(a, unit=one["unit"]),
        "extra_fields": dict(a, private_note="omitted"),
    }
    return {
        "native_definition_codes_and_attributes": grade(a, oracle) == 100,
        "same_display_distinct_strength": len(
            {v["item_name"] for v in tables[ITEM].values()}
        )
        == 1
        and a["strength"] != b["strength"],
        "retired_definition_present": retired["disabled"] == 1
        and a["disabled"] == b["disabled"] == 0,
        "reverse_order_accepted": grade(dict(a, products=[two, one]), oracle) == 100,
        **{k + "_rejected": grade(v, oracle) < 100 for k, v in wrong.items()},
    }


def check(c):
    before = c.api.unchanged()
    tables = business_read(c)
    truth = readback(c)
    c.stage = "installed_drug_catalogue"
    if not installed(SITE, truth):
        raise c.error("unexpected_drug_catalogue")
    oracle = joined_answer(c, common.PREFIX + "Definition-A")
    c.stage = "drug_link_controls"
    return {
        **controls(tables, oracle),
        "api_details_links_and_sql_match": same(tables, truth),
        "installed_definitions_and_products_verified": True,
        "protected_before_and_after": before and c.api.unchanged(),
    }


WORK = {TASK: ("pharmacy", check)}


def measure(api, scope, actors, literal, error):
    if (
        scope != RULES
        or set(actors) != {"pharmacy"}
        or api.verified_actors != actors
        or api.verified_grants != {"pharmacy_reader": actors["pharmacy"]}
    ):
        raise error("unverified_pharmacy_actor_or_scope")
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
