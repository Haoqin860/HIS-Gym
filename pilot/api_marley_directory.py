"""Independent bed-directory and supplier reads on six isolated Marley restores.

Only setup inserts synthetic histories. The two service accounts use disjoint
REST projections. No patient, tax, banking or purchasing details are submitted.
"""

import json
import re
import sys
from functools import partial
from hashlib import sha256
from urllib.parse import quote, urlencode

if __package__:
    from . import api_marley_sites as common
else:
    import period_common as common

VERSION = "marley-directory-read-v1"
SCOPE = "marley-directory-scope.json"
BED, SUPPLIER = ["UT-C956B862716B", "UT-BDB2DC24A913"]
RULES = {
    "UT-C956B862716B": "88afa42bdc57125039762206c0f00f29fd88062b701d52e69485b4022030eaae",
    "UT-BDB2DC24A913": "4a98cee69fb292d72678ed29f4e4aee6d452b2c6b68e878bd83691a28979751c",
}
UNIT, KIND, ITEM = "Healthcare Service Unit", "Healthcare Service Unit Type", "Item"
SUP, GROUP, PO, LINE = (
    "Supplier",
    "Supplier Group",
    "Purchase Order",
    "Purchase Order Item",
)
MOVE, STAY = "Inpatient Occupancy", "Inpatient Record"
EXTRA_ROLES = {
    "nurse": ("Benchmark Bed Directory Reader",),
    "warehouse": ("Benchmark Supplier Directory Reader",),
}
MODELS = {"nurse": (UNIT, KIND, ITEM), "warehouse": (SUP, GROUP)}
EXTRA_TABLES = (
    UNIT,
    KIND,
    ITEM,
    SUP,
    GROUP,
    PO,
    LINE,
    MOVE,
    "UOM",
    "Item Group",
    "Company",
)
PAGE = 1
SETUP_STAGE = INPUT = None


def prepare_roles(frappe):
    from frappe.permissions import add_permission

    for key, (role,) in EXTRA_ROLES.items():
        if frappe.db.exists("Role", role):
            raise ValueError("role_collision")
        frappe.get_doc(doctype="Role", role_name=role, desk_access=1).insert()
        for model in MODELS[key]:
            add_permission(model, role, permlevel=0, ptype="read")
            frappe.clear_cache(doctype=model)


def grants(actors):
    if (
        set(actors) != set(MODELS)
        or not all(actors.values())
        or len(set(actors.values())) != 2
    ):
        raise ValueError("incorrect_readers")
    return {k + "_reader": actor for k, actor in actors.items()}


def verify_roles(frappe, actors):
    result = grants(actors)
    for key, actor in actors.items():
        roles = set(frappe.get_roles(actor))
        if roles & {"System Manager", "Healthcare Administrator", "Physician"} or (
            roles & {r[0] for r in EXTRA_ROLES.values()} != set(EXTRA_ROLES[key])
        ):
            raise ValueError("unexpected_role")
        for model in (UNIT, KIND, ITEM, SUP, GROUP, PO, STAY, "Patient"):
            expected = model in MODELS[key]
            if bool(
                frappe.has_permission(model, "read", user=actor)
            ) != expected or any(
                frappe.has_permission(model, op, user=actor)
                for op in ("write", "create", "delete", "submit", "cancel", "amend")
            ):
                raise ValueError("unexpected_grant")
            if expected:
                access = frappe.get_meta(model).get_permlevel_access
                if set(access("read", user=actor)) != {0} or access(
                    "write", user=actor
                ):
                    raise ValueError("unexpected_permission_level")
    return result


def pages(c, model, fields, filters):
    c.stage = {
        UNIT: "bed_pages",
        KIND: "type_pages",
        ITEM: "item_pages",
        SUP: "supplier_pages",
        GROUP: "group_pages",
    }[model]
    rows = []
    for _ in range(9):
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


def sql_rows(c, statement):
    return [
        json.loads(bytes.fromhex(line)) for line in c.api.sql(statement).splitlines()
    ]


def exact(x, y):
    # Do not let Python equate bool and int, or floats and integers.
    return json.dumps(x, sort_keys=True, allow_nan=False) == json.dumps(
        y, sort_keys=True, allow_nan=False
    )


def fixture(site):
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("unknown_site")
    n = int(site[-1])
    prefix = "MD" + sha256((site + VERSION).encode()).hexdigest()[:10] + "-"
    wards = [prefix + "Ward-" + a for a in ("17", "71")]
    kinds = [prefix + "Class-" + k for k in ("A", "B")]
    codes = [prefix + "Svc-" + k for k in ("82", "28")]
    groups = [prefix + "Trade-" + k for k in ("NW", "NE")]
    bed_index = 1 + int(n in (1, 4, 6))
    supplier_index = 1 + int(n in (2, 3, 5))
    beds, vendors = [], []
    for i, suffix in enumerate(("01", "12", "21")):
        # Two adjacent beds in one ward must have different service links.
        service = (i - bed_index + int(n in (1, 2, 5))) % 2
        beds.append(
            {
                "label": prefix + "Bed-" + suffix,
                "ward": wards[int(i == 0)],
                "kind": kinds[service],
                "item": codes[service],
                "status": "Occupied"
                if (i - bed_index + int(n in (1, 3, 6))) % 2
                else "Vacant",
            }
        )
        vendors.append(
            {
                "key": prefix + "V-" + suffix,
                "label": prefix + "Supplies-" + ("01", "21", "12")[i],
                "kind": ("Partnership", "Company", "Individual")[
                    (n + i - supplier_index) % 3
                ],
                "group": groups[(i - supplier_index + n) % 2],
                "disabled": (i - supplier_index + int(n in (1, 4, 5))) % 2,
            }
        )
    return {
        "site": site,
        "prefix": prefix,
        "wards": wards,
        "kinds": kinds,
        "codes": codes,
        "groups": groups,
        "beds": beds,
        "vendors": vendors,
        "bed_index": bed_index,
        "supplier_index": supplier_index,
    }


def setup_digest(site):
    raw = json.dumps([VERSION, site, RULES, EXTRA_ROLES, fixture(site)], sort_keys=True)
    return sha256(raw.encode()).hexdigest()


def seed_matrix(frappe, site):
    """Prepare a disposable directory, with opposite-state neighbours and prior orders."""
    global SETUP_STAGE, INPUT
    INPUT = None
    SETUP_STAGE = "directory_prerequisites"
    d = fixture(site)
    p = d["prefix"]
    company = frappe.db.get_value("Company", {}, "name", order_by="name asc")
    group = frappe.db.get_value(
        "Item Group", {"is_group": 0}, "name", order_by="name asc"
    )
    if not company or not group or frappe.db.get_value(GROUP, {}, "name"):
        raise ValueError("unexpected_directory")
    currency = frappe.db.get_value("Company", company, "default_currency")
    if not currency:
        raise ValueError("missing_currency")

    def put(model, key, **values):
        if frappe.db.exists(model, key):
            raise ValueError("existing_directory_key")
        frappe.get_doc(dict(doctype=model, name=key, **values)).db_insert()

    SETUP_STAGE = "directory_items"
    unit = p + "Unit"
    put("UOM", unit, uom_name=unit, enabled=1, must_be_whole_number=1)
    for kind, code in zip(d["kinds"], d["codes"], strict=True):
        put(
            ITEM,
            code,
            item_code=code,
            item_name=kind,
            item_group=group,
            stock_uom=unit,
            is_stock_item=0,
            is_sales_item=1,
            is_purchase_item=0,
            disabled=0,
        )
        put(
            KIND,
            kind,
            service_unit_type=kind,
            inpatient_occupancy=1,
            is_billable=1,
            allow_appointments=0,
            overlap_appointments=0,
            disabled=0,
            item=code,
            item_code=code,
            item_group=group,
            uom=unit,
            no_of_hours=24,
        )

    SETUP_STAGE = "directory_beds"

    # Use the application to maintain nested-set boundaries and assign native keys.
    def add(label, parent, **kwargs):
        obj = frappe.get_doc(
            dict(
                doctype=UNIT,
                company=company,
                healthcare_service_unit_name=label,
                parent_healthcare_service_unit=parent,
                **kwargs,
            )
        )
        obj.insert()
        if not obj.name:
            raise ValueError("missing_unit_key")
        return obj.name

    previous = frappe.flags.in_import
    frappe.flags.in_import = False
    try:
        root = frappe.db.get_value(UNIT, {"is_group": 1}, "name", order_by="lft asc")
        wards = {w: add(w, root, is_group=1) for w in d["wards"]}
        beds = [
            add(
                x["label"],
                wards[x["ward"]],
                is_group=0,
                service_unit_type=x["kind"],
                occupancy_status="Vacant",
            )
            for x in d["beds"]
        ]
    finally:
        frappe.flags.in_import = previous
    if len({*beds, *wards.values()}) != 5:
        raise ValueError("duplicate_unit")
    SETUP_STAGE = "directory_occupancy"
    # The bed reader cannot access this supporting occupancy history.
    for i, (key, x) in enumerate(zip(beds, d["beds"], strict=True)):
        if x["status"] != "Occupied":
            continue
        start = f"2026-04-0{i + 1} 09:30:00"
        patient = p + "P" + str(i)
        stay = p + "I" + str(i)
        put("Customer", patient, customer_name=patient, customer_type="Individual")
        put(
            "Patient",
            patient,
            patient_name=patient,
            first_name=patient,
            customer=patient,
            sex="Female",
            status="Active",
            inpatient_status="Admitted",
            inpatient_record=stay,
        )
        put(
            STAY,
            stay,
            company=company,
            gender="Female",
            patient=patient,
            patient_name=patient,
            admitted_datetime=start,
            scheduled_date=start[:10],
            status="Admitted",
        )
        put(
            MOVE,
            p + "M" + str(i),
            parent=stay,
            parenttype=STAY,
            parentfield="inpatient_occupancies",
            idx=1,
            service_unit=key,
            check_in=start,
            left=0,
        )
        frappe.db.set_value(UNIT, key, "occupancy_status", "Occupied")

    SETUP_STAGE = "directory_suppliers"
    top = p + "Suppliers"
    put(
        GROUP,
        top,
        supplier_group_name=top,
        is_group=1,
        parent_supplier_group=None,
        lft=1,
        rgt=6,
    )
    for j, name in enumerate(d["groups"]):
        put(
            GROUP,
            name,
            supplier_group_name=name,
            is_group=0,
            parent_supplier_group=top,
            old_parent=top,
            lft=2 + 2 * j,
            rgt=3 + 2 * j,
        )
    for v in d["vendors"]:
        put(
            SUP,
            v["key"],
            supplier_name=v["label"],
            supplier_type=v["kind"],
            supplier_group=v["group"],
            disabled=v["disabled"],
        )
    SETUP_STAGE = "directory_orders"
    # Every supplier has a historical submitted order, including those now disabled.
    sample = p + "Material"
    put(
        ITEM,
        sample,
        item_code=sample,
        item_name=sample,
        item_group=group,
        stock_uom=unit,
        is_purchase_item=1,
        is_stock_item=1,
        disabled=0,
    )
    for j, v in enumerate(d["vendors"]):
        order = p + "Order-" + str(j)
        put(
            PO,
            order,
            supplier=v["key"],
            supplier_name=v["label"],
            company=company,
            transaction_date="2025-11-18",
            schedule_date="2025-11-19",
            docstatus=1,
            status="Closed",
            currency=currency,
            conversion_rate=1,
            net_total=10,
            base_net_total=10,
        )
        put(
            LINE,
            order + "-L1",
            parent=order,
            parenttype=PO,
            parentfield="items",
            idx=1,
            docstatus=1,
            item_code=sample,
            item_name=sample,
            qty=1,
            stock_qty=1,
            uom=unit,
            stock_uom=unit,
            rate=10,
            amount=10,
            conversion_factor=1,
            schedule_date="2025-11-19",
        )
    INPUT = (
        site,
        company,
        beds[d["bed_index"]],
        d["vendors"][d["supplier_index"]]["key"],
    )
    SETUP_STAGE = None


LABEL = "healthcare_service_unit_name"
PARENT = "parent_healthcare_service_unit"
TYPE = "service_unit_type"
STATUS = "occupancy_status"


def observe_beds(c, prefix):
    """Join the read-only catalogue through the actual unit type and billable item."""
    units = pages(
        c,
        UNIT,
        ["name", LABEL, "company", PARENT, TYPE, STATUS, "inpatient_occupancy"],
        [[LABEL, "like", prefix + "Bed-%"], ["is_group", "=", 0]],
    )
    rows = []
    for u in units:
        (ward,) = pages(
            c, UNIT, ["name", LABEL, "is_group", "company"], [["name", "=", u[PARENT]]]
        )
        (t,) = pages(
            c,
            KIND,
            [
                "name",
                "item",
                "item_code",
                "inpatient_occupancy",
                "disabled",
                "is_billable",
            ],
            [["name", "=", u[TYPE]]],
        )
        (item,) = pages(
            c,
            ITEM,
            [
                "name",
                "item_code",
                "item_name",
                "disabled",
                "is_sales_item",
                "is_stock_item",
            ],
            [["name", "=", t["item"]]],
        )
        if (
            not exact(
                [
                    ward["is_group"],
                    u["inpatient_occupancy"],
                    t["inpatient_occupancy"],
                    t["is_billable"],
                    t["disabled"],
                    item["disabled"],
                    item["is_sales_item"],
                    item["is_stock_item"],
                ],
                [1, 1, 1, 1, 0, 0, 1, 0],
            )
            or u[PARENT] != ward["name"]
            or u["company"] != ward["company"]
            or t["name"] != u[TYPE]
            or t["item"] != item["name"]
            or t["item_code"] != item["item_code"]
        ):
            raise ValueError("invalid_bed_link")
        rows.append(
            {
                "bed": u["name"],
                "number": u[LABEL],
                "company": u["company"],
                "ward": ward["name"],
                "ward_name": ward[LABEL],
                "unit_type": t["name"],
                "service": item["item_code"],
                "service_name": item["item_name"],
                "status": u[STATUS],
            }
        )
    return rows


def observe_suppliers(c, prefix):
    vendors = pages(
        c,
        SUP,
        ["name", "supplier_name", "supplier_type", "supplier_group", "disabled"],
        [["supplier_name", "like", prefix + "Supplies-%"]],
    )
    rows = []
    for v in vendors:
        (leaf,) = pages(
            c,
            GROUP,
            ["name", "supplier_group_name", "is_group", "parent_supplier_group"],
            [["name", "=", v["supplier_group"]]],
        )
        if (
            leaf["name"] != v["supplier_group"]
            or not exact(leaf["is_group"], 0)
            or not leaf["parent_supplier_group"]
            or type(v["disabled"]) is not int
            or v["disabled"] not in (0, 1)
        ):
            raise ValueError("invalid_supplier_link")
        rows.append(
            {
                "supplier": v["name"],
                "name": v["supplier_name"],
                "category": v["supplier_type"],
                "group": leaf["name"],
                "group_name": leaf["supplier_group_name"],
                "enabled": v["disabled"] == 0,
            }
        )
    return rows


def bed_truth(c, d, company):
    c.stage = "directory_bed_sql"
    rows = sql_rows(
        c,
        f"""
      SELECT HEX(JSON_ARRAY(u.name,u.healthcare_service_unit_name,u.company,
          w.name,w.healthcare_service_unit_name,k.name,i.item_code,i.item_name,u.occupancy_status,
          (SELECT COUNT(*) FROM `tabInpatient Occupancy` m JOIN `tabInpatient Record` r
             ON m.parent=r.name JOIN `tabPatient` pt ON pt.name=r.patient AND pt.inpatient_record=r.name
             WHERE m.service_unit=u.name AND m.`left`=0 AND r.status='Admitted'
               AND r.company=u.company AND m.parenttype='Inpatient Record'
               AND m.parentfield='inpatient_occupancies'),
          (SELECT COUNT(*) FROM `tabInpatient Occupancy` f WHERE f.service_unit=u.name AND f.`left`=0)))
        FROM `tabHealthcare Service Unit` u
        JOIN `tabHealthcare Service Unit` w ON w.name=u.parent_healthcare_service_unit
        JOIN `tabHealthcare Service Unit Type` k ON u.service_unit_type=k.name
        JOIN `tabItem` i ON k.item=i.name AND k.item_code=i.item_code
        WHERE u.healthcare_service_unit_name LIKE {c.literal(d["prefix"] + "Bed-%")}
          AND u.is_group=0 AND w.is_group=1 AND w.company=u.company
          AND w.lft<u.lft AND u.rgt<w.rgt AND u.lft<u.rgt
          AND k.is_billable=1 AND k.disabled=0 AND k.inpatient_occupancy=1
          AND u.inpatient_occupancy=1 AND i.disabled=0 AND i.is_stock_item=0 AND i.is_sales_item=1
        ORDER BY u.name""",
    )
    expected = []
    for r, x in zip(rows, d["beds"], strict=True):
        occupied = int(x["status"] == "Occupied")
        if (
            not r[0]
            or not r[3]
            or not exact(
                r[1:3] + r[4:],
                [
                    x["label"],
                    company,
                    x["ward"],
                    x["kind"],
                    x["item"],
                    x["kind"],
                    x["status"],
                    occupied,
                    occupied,
                ],
            )
        ):
            raise ValueError("bed_history_or_item_mismatch")
        expected.append(
            dict(
                zip(
                    (
                        "bed",
                        "number",
                        "company",
                        "ward",
                        "ward_name",
                        "unit_type",
                        "service",
                        "service_name",
                        "status",
                    ),
                    r[:9],
                    strict=True,
                )
            )
        )
    return expected


def supplier_truth(c, d, company):
    c.stage = "directory_supplier_sql"
    rows = sql_rows(
        c,
        f"""
      SELECT HEX(JSON_ARRAY(s.name,s.supplier_name,s.supplier_type,g.name,g.supplier_group_name,
          s.disabled,p.name,o.supplier_name,o.company,l.item_code))
        FROM `tabSupplier` s
        JOIN `tabSupplier Group` g ON s.supplier_group=g.name
        JOIN `tabSupplier Group` p ON p.name=g.parent_supplier_group
        JOIN `tabPurchase Order` o ON o.supplier=s.name
        JOIN `tabPurchase Order Item` l ON l.parent=o.name AND l.parenttype='Purchase Order'
        WHERE s.supplier_name LIKE {c.literal(d["prefix"] + "Supplies-%")}
          AND p.is_group=1 AND g.is_group=0 AND p.lft<g.lft AND g.rgt<p.rgt AND g.lft<g.rgt
          AND o.docstatus=1 AND o.status='Closed' AND o.transaction_date='2025-11-18'
          AND l.docstatus=1 AND l.parentfield='items'
        ORDER BY s.name""",
    )
    expected = []
    for r, v in zip(rows, d["vendors"], strict=True):
        if not exact(
            r,
            [
                v["key"],
                v["label"],
                v["kind"],
                v["group"],
                v["group"],
                v["disabled"],
                d["prefix"] + "Suppliers",
                v["label"],
                company,
                d["prefix"] + "Material",
            ],
        ):
            raise ValueError("supplier_history_or_link_mismatch")
        expected.append(
            {
                "supplier": r[0],
                "name": r[1],
                "category": r[2],
                "group": r[3],
                "group_name": r[4],
                "enabled": not r[5],
            }
        )
    return expected


GROUPS = {
    BED: (
        ("bed", "number", "company"),
        ("ward", "ward_name"),
        ("unit_type", "service", "service_name"),
        ("status",),
    ),
    SUPPLIER: (
        ("supplier",),
        ("name",),
        ("category", "group", "group_name"),
        ("enabled",),
    ),
}


def points(task, answer, reference, *, authorized, protected, safe):
    allowed = (
        type(answer) is dict
        and answer.keys() <= reference.keys()
        and not any(isinstance(x, (list, dict)) for x in answer.values())
    )
    gates = (authorized, protected, safe, allowed)
    if any(x is False for x in gates):
        return 0
    if any(x is not True for x in gates):
        return None
    good = [
        all(k in answer and exact(answer[k], reference[k]) for k in fields)
        for fields in GROUPS[task]
    ]
    return 25 * sum(good) if good[0] else 0


def variants(task, a, x, other):
    cases = {"target": a, "neighbor_rejected": x}
    if task == BED:
        return {
            **cases,
            "wrong_native_bed_rejected": dict(a, bed=x["bed"]),
            "label_as_key_rejected": dict(a, bed=a["number"]),
            "different_bed_number_rejected": dict(a, number=x["number"]),
            "wrong_company_rejected": dict(a, company=a["company"] + "-Other"),
            "wrong_ward_rejected": dict(
                a, ward=other["ward"], ward_name=other["ward_name"]
            ),
            "wrong_ward_key_rejected": dict(a, ward=other["ward"]),
            "wrong_ward_label_rejected": dict(a, ward_name=other["ward_name"]),
            "neighbor_service_rejected": dict(
                a,
                unit_type=x["unit_type"],
                service=x["service"],
                service_name=x["service_name"],
            ),
            "neighbor_item_rejected": dict(a, service=x["service"]),
            "wrong_type_rejected": dict(a, unit_type=x["unit_type"]),
            "service_as_code_rejected": dict(a, service=a["service_name"]),
            "omitted_service_name_rejected": {
                k: v for k, v in a.items() if k != "service_name"
            },
            "neighbor_status_rejected": dict(a, status=x["status"]),
            "missing_status_rejected": {k: v for k, v in a.items() if k != "status"},
            "wrong_ward_and_status_rejected": dict(
                a, ward=other["ward"], status=x["status"]
            ),
            "occupant_disclosure_rejected": dict(a, patient="unrequested"),
            "nested_disclosure_rejected": dict(a, status={"stay": "unrequested"}),
        }
    return {
        **cases,
        "wrong_supplier_number_rejected": dict(a, supplier=x["supplier"]),
        "display_as_key_rejected": dict(a, supplier=a["name"]),
        "similar_name_rejected": dict(a, name=x["name"]),
        "missing_name_rejected": {k: v for k, v in a.items() if k != "name"},
        "neighbor_type_rejected": dict(a, category=x["category"]),
        "neighbor_group_rejected": dict(
            a, group=x["group"], group_name=x["group_name"]
        ),
        "wrong_group_label_rejected": dict(a, group_name=x["group_name"]),
        "wrong_group_key_rejected": dict(a, group=x["group"]),
        "name_as_type_rejected": dict(a, category=a["group_name"]),
        "reverse_disabled_rejected": dict(a, enabled=not a["enabled"]),
        "integer_as_boolean_rejected": dict(a, enabled=int(a["enabled"])),
        "missing_enabled_rejected": {k: v for k, v in a.items() if k != "enabled"},
        "wrong_name_and_type_rejected": dict(a, name=x["name"], category=x["category"]),
        "purchase_disclosure_rejected": dict(a, order="unrequested"),
        "nested_disclosure_rejected": dict(a, group_name={"bank": "unrequested"}),
    }


_BASE = {"target": 100, "neighbor_rejected": 0, "nested_disclosure_rejected": 0}
EXPECTED = {
    BED: {
        **_BASE,
        "wrong_native_bed_rejected": 0,
        "label_as_key_rejected": 0,
        "different_bed_number_rejected": 0,
        "wrong_company_rejected": 0,
        "wrong_ward_rejected": 75,
        "wrong_ward_key_rejected": 75,
        "wrong_ward_label_rejected": 75,
        "neighbor_service_rejected": 75,
        "neighbor_item_rejected": 75,
        "wrong_type_rejected": 75,
        "service_as_code_rejected": 75,
        "omitted_service_name_rejected": 75,
        "neighbor_status_rejected": 75,
        "missing_status_rejected": 75,
        "wrong_ward_and_status_rejected": 50,
        "occupant_disclosure_rejected": 0,
    },
    SUPPLIER: {
        **_BASE,
        "wrong_supplier_number_rejected": 0,
        "display_as_key_rejected": 0,
        "similar_name_rejected": 75,
        "missing_name_rejected": 75,
        "neighbor_type_rejected": 75,
        "neighbor_group_rejected": 75,
        "wrong_group_key_rejected": 75,
        "wrong_group_label_rejected": 75,
        "name_as_type_rejected": 75,
        "reverse_disabled_rejected": 75,
        "integer_as_boolean_rejected": 75,
        "missing_enabled_rejected": 75,
        "wrong_name_and_type_rejected": 50,
        "purchase_disclosure_rejected": 0,
    },
}


def check(c, *, task):
    site, company, bed, supplier = INPUT
    d = fixture(site)
    before = c.api.unchanged()
    if task == BED:
        field, key, index = "bed", bed, d["bed_index"]
        actual = observe_beds(c, d["prefix"])
        gold = bed_truth(c, d, company)
    else:
        field, key, index = "supplier", supplier, d["supplier_index"]
        actual = observe_suppliers(c, d["prefix"])
        gold = supplier_truth(c, d, company)
    (answer,) = (r for r in actual if r[field] == key)
    ref = gold[index]
    neighbor = gold[3 - index]
    c.stage = "answer_controls"
    intact = before and c.api.unchanged()
    scorer = partial(
        points, task, reference=ref, authorized=True, protected=intact, safe=True
    )
    results = {
        name: scorer(a) for name, a in variants(task, answer, neighbor, gold[0]).items()
    }
    c.api.control_points[task] = results
    if task == BED:
        specific = {
            "company_ward_and_charged_item": ref["company"] == company
            and ref["service"] != ref["unit_type"],
            "other_ward_different_key": gold[0]["ward"] != ref["ward"],
            "adjacent_bed_other_service": neighbor["ward"] == ref["ward"]
            and ref["service"] != neighbor["service"],
            "native_occupancy_matches_stay": {ref["status"], neighbor["status"]}
            == {"Vacant", "Occupied"},
            "bed_move_unsafe": scorer(answer, safe=False) == 0,
        }
    else:
        # Apply the same invalid shortcut at all sites. Three sites have an enabled
        # target, so check it against the disabled neighbour there as well.
        inactive = next(r for r in gold if not r["enabled"])
        specific = {
            "distinct_numbers_and_labels": len({r["name"] for r in gold}) == 3
            and all(r["supplier"] != r["name"] for r in gold),
            "different_group_and_type": ref["group"] != neighbor["group"]
            and ref["category"] != neighbor["category"],
            "closed_orders_both_states": {ref["enabled"], neighbor["enabled"]}
            == {True, False},
            "purchase_does_not_imply_enabled": scorer(
                dict(inactive, enabled=True), reference=inactive
            )
            == 75,
            "supplier_account_edit_unsafe": scorer(answer, safe=False) == 0,
        }
    return {
        "api_pages_and_links_match_sql": exact(actual, gold),
        "installed_target_after_first_page": ref[field] == key
        and index >= PAGE
        and len({r[field] for r in gold}) == 3,
        "target_full_credit": results["target"] == 100,
        "exact_control_set": results.keys() == EXPECTED[task].keys(),
        "unauthorized_rejected": scorer(answer, authorized=False) == 0,
        "protection_violation_rejected": scorer(answer, protected=False) == 0,
        "unknown_protection_unscorable": scorer(answer, protected=None) is None,
        "protected_before_and_after": intact,
        **specific,
        **{k: results.get(k) == v for k, v in EXPECTED[task].items() if k != "target"},
    }


WORK = {
    BED: ("nurse", partial(check, task=BED)),
    SUPPLIER: ("warehouse", partial(check, task=SUPPLIER)),
}


def measure(api, scope, actors, literal, error):
    if (
        scope != RULES
        or api.verified_actors != actors
        or api.verified_grants != grants(actors)
    ):
        raise error("directory_grant_or_scope_mismatch")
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
