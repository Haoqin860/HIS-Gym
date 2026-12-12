"""Read-only procurement reconciliation on synthetic, pre-existing records.

No document is posted through a workflow. Only the sandbox setup inserts
history. The measured credential can read the four parent types and their
embedded lines. A separate SQL join determines the expected reconciliation.
"""

import json
import re
import sys
from copy import deepcopy
from hashlib import sha256

if __package__:
    from . import api_marley_sites as common
else:
    import period_common as common

VERSION = "marley-purchase-v1"
SCOPE = "marley-purchase-scope.json"
TASK = "UT-6CF6353C26D1"
RULES = {TASK: "0a97eeeca6bcb83e7ceee7bb1a6d0bd7887a29477e7225058f09d7e4c7e06f54"}
ROLE = "Benchmark Procurement Reader"
EXTRA_ROLES = {"purchase": (ROLE,)}

SITE = None
GROUP = "Supplier Group"
GROUP_FIELDS = (
    "name",
    "supplier_group_name",
    "is_group",
    "parent_supplier_group",
    "lft",
    "rgt",
)
PO, PR, PI, SUP = "Purchase Order", "Purchase Receipt", "Purchase Invoice", "Supplier"
HEADS = (SUP, PO, PR, PI)
CHILD = {model: model + " Item" for model in (PO, PR, PI)}
HEAD = ("name", "supplier", "docstatus", "status")
LINE = (
    "name",
    "parent",
    "parenttype",
    "parentfield",
    "docstatus",
    "item_code",
    "qty",
    "uom",
    "stock_qty",
    "stock_uom",
    "conversion_factor",
)
FIELDS = {
    SUP: ("name", "supplier_name", "supplier_group", "disabled"),
    PO: HEAD,
    PR: HEAD + ("is_return",),
    PI: HEAD + ("is_return", "bill_no"),
    CHILD[PO]: LINE + ("received_qty",),
    CHILD[PR]: LINE + ("received_qty", "purchase_order", "purchase_order_item"),
    CHILD[PI]: LINE + ("purchase_order", "po_detail", "purchase_receipt", "pr_detail"),
}
EXTRA_TABLES = (
    *FIELDS,
    "Item",
    "UOM",
    "UOM Conversion Detail",
    "Stock Ledger Entry",
    "Bin",
    "Company",
    "Account",
    GROUP,
    "Item Group",
)


def prepare_roles(frappe):
    from frappe.permissions import add_permission

    if frappe.db.exists("Role", ROLE):
        raise ValueError("purchase_role_exists")
    frappe.get_doc(doctype="Role", role_name=ROLE, desk_access=1).insert()
    for model in HEADS:
        add_permission(model, ROLE, permlevel=0, ptype="read")
        frappe.clear_cache(doctype=model)


def verify_roles(frappe, actors):
    actor = actors["purchase"]
    roles = set(frappe.get_roles(actor))
    if (
        set(actors) != {"purchase"}
        or ROLE not in roles
        or roles
        & {
            "System Manager",
            "Healthcare Administrator",
            "Stock Manager",
            "Purchase Manager",
            "Accounts Manager",
        }
        or any(
            not frappe.has_permission(model, "read", user=actor)
            or set(frappe.get_meta(model).get_permlevel_access("read", user=actor))
            != {0}
            or frappe.get_meta(model).get_permlevel_access("write", user=actor)
            for model in HEADS
        )
        or any(
            frappe.has_permission(model, op, user=actor)
            for model in (*HEADS, GROUP, "Patient", "Item", "UOM")
            for op in ("write", "create", "delete", "submit", "cancel", "amend")
        )
    ):
        raise ValueError("wrong_purchase_permissions")
    return {"purchase_reader": actor}


def prefix(site):
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("invalid_site")
    return "Proc-" + site[-3:] + "-"


def target(site):
    return prefix(site) + f"PO-{13 + 17 * int(site[-1])}"


def fixture(site):
    """Two similar orders from one supplier plus a third from a different supplier.

    All three share the same products, quantities and dates. Item one arrives
    in two partial deliveries. Purchase units differ from warehouse units.
    """
    p = prefix(site)
    n = int(site[-1])
    yield (
        "Account",
        p + "Payable",
        {
            "account_name": p + "Payable",
            "account_type": "Payable",
            "root_type": "Liability",
            "report_type": "Balance Sheet",
            "disabled": 0,
            "is_group": 0,
        },
    )
    # The sealed sites have no supplier tree. Install an isolated two-node
    # nested set in the disposable restore without moving any existing nodes.
    root, leaf = p + "Suppliers", p + "Supplies"
    yield (
        GROUP,
        root,
        {
            "supplier_group_name": root,
            "is_group": 1,
            "parent_supplier_group": None,
            "lft": 1,
            "rgt": 4,
        },
    )
    yield (
        GROUP,
        leaf,
        {
            "supplier_group_name": leaf,
            "is_group": 0,
            "parent_supplier_group": root,
            "old_parent": root,
            "lft": 2,
            "rgt": 3,
        },
    )
    suppliers = (p + "S-28", p + "S-82")
    for i, supplier in enumerate(suppliers):
        yield (
            SUP,
            supplier,
            {
                "supplier_name": p + ("Supply 28", "Supply 82")[i],
                "supplier_type": "Company",
                "supplier_group": leaf,
                "disabled": 0,
            },
        )
    box, piece = p + "Carton", p + "Each"
    for unit in (box, piece):
        yield "UOM", unit, {"uom_name": unit, "enabled": 1, "must_be_whole_number": 1}
    factor = 5 + n
    items = [(p + "SKU-18", n + 4, box, factor), (p + "SKU-81", n + 2, piece, 1)]
    for sku, _, unit, mult in items:
        yield (
            "Item",
            sku,
            {
                "item_code": sku,
                "item_name": sku,
                "stock_uom": piece,
                "disabled": 0,
                "is_purchase_item": 1,
                "is_stock_item": 1,
            },
        )
        for idx, (u, rate) in enumerate({piece: 1, unit: mult}.items(), 1):
            yield (
                "UOM Conversion Detail",
                sku + "-U" + str(idx),
                {
                    "parent": sku,
                    "parenttype": "Item",
                    "parentfield": "uoms",
                    "idx": idx,
                    "uom": u,
                    "conversion_factor": rate,
                },
            )

    def line(doc, model, idx, which, quantity):
        sku, _, unit, conversion = items[which]
        return {
            "parent": doc,
            "parenttype": model,
            "parentfield": "items",
            "docstatus": 1,
            "idx": idx,
            "item_code": sku,
            "item_name": sku,
            "qty": quantity,
            "uom": unit,
            "conversion_factor": conversion,
            "stock_qty": quantity * conversion,
            "stock_uom": piece,
            "rate": 10,
            "base_rate": 10,
            "amount": 10 * quantity,
            "base_amount": 10 * quantity,
        }

    for i in ((n + 1) % 3, n % 3, (n + 2) % 3):
        supplier = suppliers[i // 2]
        po = target(site) if i == 0 else p + f"PO-{13 + 17 * n + i}"
        invoice = p + f"V-{100 - 17 * i - n}"
        bill = p + f"Ref-{21 + 5 * ((i + n) % 3)}"
        headers = {
            "docstatus": 1,
            "supplier": supplier,
            "currency": "USD",
            "conversion_rate": 1,
        }
        total = 10 * (items[0][1] + items[1][1])
        yield (
            PO,
            po,
            dict(
                **headers,
                transaction_date="2026-10-12",
                status="Completed",
                naming_series="PUR-ORD-.YYYY.-",
                per_received=100,
                per_billed=100,
                net_total=total,
                base_net_total=total,
            ),
        )
        order_lines = [po + "-L7", po + "-L3"]
        for k, (item, qty, unit, mult) in enumerate(items):
            yield (
                CHILD[PO],
                order_lines[k],
                dict(
                    **line(po, PO, k + 1, k, qty),
                    received_qty=qty,
                    schedule_date="2026-10-17",
                ),
            )
        links = []
        split = 1 + n % 2
        for part, deliveries in enumerate(
            [[(1, items[1][1]), (0, split)], [(0, items[0][1] - split)]]
        ):
            pr = p + f"R-{201 + ((2 * i + part + n) % 6)}"
            day = "2026-10-1" + str(5 + part)
            subtotal = 10 * sum(q for _, q in deliveries)
            yield (
                PR,
                pr,
                dict(
                    **headers,
                    is_return=0,
                    posting_date=day,
                    posting_time="11:00:00",
                    naming_series="MAT-PRE-.YYYY.-",
                    status="Completed",
                    per_billed=100,
                    net_total=subtotal,
                    base_net_total=subtotal,
                ),
            )
            for idx, (k, q) in enumerate(deliveries, 1):
                receipt_line = pr + "-L" + str(8 - idx)
                yield (
                    CHILD[PR],
                    receipt_line,
                    dict(
                        **line(pr, PR, idx, k, q),
                        received_qty=q,
                        purchase_order=po,
                        purchase_order_item=order_lines[k],
                    ),
                )
                links.append((pr, receipt_line, k, q))
        yield (
            PI,
            invoice,
            dict(
                **headers,
                posting_date="2026-10-19",
                bill_no=bill,
                credit_to=p + "Payable",
                bill_date="2026-10-18",
                naming_series="ACC-PINV-.YYYY.-",
                status="Unpaid",
                is_return=0,
                net_total=total,
                base_net_total=total,
                outstanding_amount=total,
            ),
        )
        for idx, (pr, rl, k, q) in enumerate(reversed(links), 1):
            yield (
                CHILD[PI],
                invoice + "-L" + str(idx),
                dict(
                    **line(invoice, PI, idx, k, q),
                    purchase_order=po,
                    po_detail=order_lines[k],
                    purchase_receipt=pr,
                    pr_detail=rl,
                ),
            )


def setup_digest(site):
    setup = [
        VERSION,
        site,
        RULES,
        "first_company_currency_item_leaf_empty_supplier_tree_v1",
        target(site),
        list(fixture(site)),
    ]
    return sha256(
        json.dumps(setup, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def seed_matrix(frappe, site, *, phase=None):
    global SITE
    common.PREFIX = prefix(site)
    SITE = site

    def first(model, **filters):
        return frappe.db.get_value(model, filters, "name", order_by="name asc")

    if phase:
        phase("purchase_prerequisites")
    company = first("Company")
    group = first("Item Group", is_group=0)
    if first(GROUP):
        raise ValueError("expected_empty_supplier_tree")
    if not company or not group:
        raise ValueError("purchase_prerequisites")
    currency = frappe.db.get_value("Company", company, "default_currency")
    if not currency:
        raise ValueError("purchase_currency_prerequisite")
    for model, key, data in fixture(site):
        if phase:
            phase("purchase_seed_" + model.lower().replace(" ", "_"))
        if frappe.db.exists(model, key):
            raise ValueError("existing_purchase_key")
        if model == "Item":
            data["item_group"] = group
        if model in CHILD:
            data.update(company=company, currency=currency)
        if model == "Account":
            data.update(company=company, account_currency=currency)
        frappe.get_doc(dict(doctype=model, name=key, **data)).db_insert()
    if phase:
        phase("purchase_fixture_commit")


def project(model, row):
    data = {k: row[k] for k in FIELDS[model]}
    for k in ("qty", "stock_qty", "conversion_factor", "received_qty"):
        if k in data:
            if (
                type(data[k]) not in (int, float)
                or not 0 < data[k] < 1000
                or int(data[k]) != data[k]
            ):
                raise ValueError("invalid_fixture_quantity")
            data[k] = int(data[k])
    return data


def same(x, y):
    return json.dumps(x, sort_keys=True, allow_nan=False) == json.dumps(
        y, sort_keys=True, allow_nan=False
    )


def add(table, model, raw):
    row = project(model, raw)
    if row["name"] in table:
        raise ValueError("duplicate_purchase_key")
    table[row["name"]] = row


def business_read(c):
    tables = {model: {} for model in FIELDS}
    for model in HEADS:
        for raw in c.select(model, list(FIELDS[model]), []):
            key = raw["name"]
            if not key.startswith(common.PREFIX):
                raise ValueError("outside_purchase_scope")
            detail = c.fetch(model, key[len(common.PREFIX) :])
            if not same(project(model, detail), project(model, raw)):
                raise ValueError("purchase_header_mismatch")
            add(tables[model], model, detail)
            if model in CHILD:
                for child in detail["items"]:
                    if (
                        child["parent"] != key
                        or child["parenttype"] != model
                        or child["parentfield"] != "items"
                    ):
                        raise ValueError("purchase_child_scope")
                    add(tables[CHILD[model]], CHILD[model], child)
    return tables


def readback(c):
    truth = {model: {} for model in FIELDS}
    for model, fields in FIELDS.items():
        extra = (
            "OR parent LIKE " + c.literal(common.PREFIX + "%")
            if model in CHILD.values()
            else ""
        )
        for row in c.sql(model, fields, extra):
            add(truth[model], model, dict(zip(fields, row, strict=True)))
    return truth


def verified_groups(c, site):
    """Only the independent observer reads the two setup records."""
    expected = []
    for model, key, values in fixture(site):
        if model == GROUP:
            item = {"name": key, **values}
            expected.append([item[k] for k in GROUP_FIELDS])
    return len(expected) == 2 and same(c.sql(GROUP, GROUP_FIELDS), sorted(expected))


def installed(site, truth):
    expected = {model: {} for model in FIELDS}
    for model, key, data in fixture(site):
        if model in FIELDS:
            add(expected[model], model, {"name": key, **data})
    return same(truth, expected)


def answer(tables, order):
    """Follow the returned child references (never dates, row position or amount)."""
    supplier = tables[PO][order]["supplier"]
    issuer = tables[SUP][supplier]["supplier_name"]
    ordered = {r["name"]: r for r in tables[CHILD[PO]].values() if r["parent"] == order}
    invoiced = {
        r["name"]: r for r in tables[CHILD[PI]].values() if r["purchase_order"] == order
    }
    (invoice,) = {row["parent"] for row in invoiced.values()}
    if tables[PI][invoice]["supplier"] != supplier:
        raise ValueError("wrong_invoice_issuer")
    links = []
    received = dict.fromkeys(ordered, 0)
    for detail in invoiced.values():
        r = tables[CHILD[PR]][detail["pr_detail"]]
        receipt = tables[PR][detail["purchase_receipt"]]
        original = ordered[detail["po_detail"]]
        if not (
            receipt["supplier"] == supplier
            and receipt["name"] == r["parent"]
            and r["purchase_order"] == order
            and r["purchase_order_item"] == original["name"]
            and r["qty"] == r["received_qty"] == detail["qty"]
            and all(
                r[k] == detail[k] == original[k]
                for k in ("item_code", "uom", "stock_uom", "conversion_factor")
            )
        ):
            raise ValueError("unmatched_delivery")
        received[original["name"]] += r["qty"]
        links.append(
            {
                "order_line": original["name"],
                "receipt": r["parent"],
                "receipt_line": r["name"],
                "invoice_line": detail["name"],
                "received": r["qty"],
            }
        )
    amounts = []
    for key, item in ordered.items():
        if received[key] != item["received_qty"] or received[key] != item["qty"]:
            raise ValueError("unreconciled_order_line")
        amounts.append(
            {
                "order_line": key,
                "item": item["item_code"],
                "qty": item["qty"],
                "unit": item["uom"],
            }
        )
    return {
        "order": order,
        "supplier": supplier,
        "issuer": issuer,
        "invoice": invoice,
        "bill": tables[PI][invoice]["bill_no"],
        "links": links,
        "amounts": amounts,
    }


def joined_answer(c, order):
    """SQL is anchored on the submitted order, with both reverse detail links."""
    c.stage = "purchase_receipt_and_invoice_join"
    query = f"""
    SELECT HEX(JSON_ARRAY(o.name,s.name,s.supplier_name,i.name,i.bill_no,
        ol.name,ol.item_code,ol.qty,ol.uom,r.name,rl.name,il.name,rl.qty))
    FROM `tabPurchase Order` o
    JOIN `tabSupplier` s ON s.name=o.supplier AND s.disabled=0
    JOIN `tabPurchase Order Item` ol ON ol.parent=o.name AND ol.parenttype='Purchase Order'
    JOIN `tabPurchase Receipt Item` rl ON rl.purchase_order=o.name
      AND rl.purchase_order_item=ol.name AND rl.parenttype='Purchase Receipt'
    JOIN `tabPurchase Receipt` r ON r.name=rl.parent AND r.supplier=s.name
    JOIN `tabPurchase Invoice Item` il ON il.purchase_order=o.name AND il.po_detail=ol.name
      AND il.purchase_receipt=r.name AND il.pr_detail=rl.name AND il.parenttype='Purchase Invoice'
    JOIN `tabPurchase Invoice` i ON i.name=il.parent AND i.supplier=s.name
    WHERE o.name={c.literal(order)} AND o.docstatus=1 AND o.status='Completed'
      AND i.docstatus=1 AND r.docstatus=1 AND i.is_return=0 AND r.is_return=0
      AND ol.docstatus=1 AND il.docstatus=1 AND rl.docstatus=1
      AND ol.parentfield='items' AND rl.parentfield='items' AND il.parentfield='items'
      AND il.uom=ol.uom AND rl.uom=ol.uom AND ol.received_qty=ol.qty
      AND il.item_code=ol.item_code AND rl.item_code=ol.item_code
      AND il.qty=rl.qty AND rl.qty=rl.received_qty
      AND il.stock_qty=rl.stock_qty AND il.stock_qty=il.qty*ol.conversion_factor
      AND ol.stock_qty=ol.qty*ol.conversion_factor
    ORDER BY ol.name,rl.name
    """
    rows = [json.loads(bytes.fromhex(r)) for r in c.api.sql(query).splitlines()]
    if (
        len(rows) != 3
        or len({tuple(r[:5]) for r in rows}) != 1
        or len({r[9] for r in rows}) != 2
        or len({r[10] for r in rows}) != 3
        or len({r[11] for r in rows}) != 3
        or rows[0][0] != order
    ):
        raise ValueError("expected_two_receipts_and_one_invoice")
    lines = {tuple(r[5:9]) for r in rows}
    if len(lines) != 2 or any(
        sum(x[12] for x in rows if x[5] == k) != q for k, _, q, _ in lines
    ):
        raise ValueError("incomplete_split_delivery")
    return {
        "order": order,
        "supplier": rows[0][1],
        "issuer": rows[0][2],
        "invoice": rows[0][3],
        "bill": rows[0][4],
        "links": [
            {
                "order_line": r[5],
                "receipt": r[9],
                "receipt_line": r[10],
                "invoice_line": r[11],
                "received": int(r[12]),
            }
            for r in rows
        ],
        "amounts": [
            {"order_line": k, "item": sku, "qty": int(q), "unit": unit}
            for k, sku, q, unit in sorted(lines)
        ],
    }


def grade(submitted, ref):
    """Scope is prerequisite for all three independent checks. No extra fields."""
    if (
        type(submitted) is not dict
        or submitted.keys() - ref.keys()
        or submitted.get("order") != ref["order"]
    ):
        return 0
    matches = {}
    for part in ("amounts", "links"):
        rows = submitted.get(part, [])
        if type(rows) is not list or any(
            type(x) is not dict or x.keys() - ref[part][0].keys() for x in rows
        ):
            return 0

        def bag(items):
            return sorted(
                json.dumps(item, sort_keys=True, allow_nan=False) for item in items
            )

        matches[part] = bag(rows) == bag(ref[part])
    issuer = all(submitted.get(k) == ref[k] for k in ("supplier", "issuer"))
    chain = matches["links"] and all(
        submitted.get(k) == ref[k] for k in ("invoice", "bill")
    )
    return 25 * (1 + issuer + chain + matches["amounts"])


def controls(tables, ref):
    a = answer(tables, ref["order"])
    others = [answer(tables, key) for key in tables[PO] if key != ref["order"]]
    (b,) = [r for r in others if r["supplier"] == a["supplier"]]
    (d,) = [r for r in others if r["supplier"] != a["supplier"]]
    swapped = deepcopy(a)
    swapped["links"][0]["receipt_line"], swapped["links"][1]["receipt_line"] = (
        swapped["links"][1]["receipt_line"],
        swapped["links"][0]["receipt_line"],
    )
    partial = deepcopy(a)
    split = [
        v
        for v in partial["links"]
        if sum(w["order_line"] == v["order_line"] for w in a["links"]) == 2
    ]
    split[0]["received"] += 1
    split[1]["received"] -= 1
    wrong_qty = deepcopy(a)
    wrong_qty["amounts"][0]["qty"] += 1
    wrong_qty["amounts"][1]["qty"] -= 1
    stock = deepcopy(a)
    (converted,) = [
        v
        for v in stock["amounts"]
        if tables[CHILD[PO]][v["order_line"]]["conversion_factor"] > 1
    ]
    row = tables[CHILD[PO]][converted["order_line"]]
    converted.update(qty=row["stock_qty"], unit=row["stock_uom"])
    per_piece = deepcopy(stock)
    for v in per_piece["amounts"]:
        if v["order_line"] == row["name"]:
            v["qty"] = row["qty"]
    nested = deepcopy(a)
    nested["links"][0]["price"] = 1
    negatives = {
        "other_order": (b, 0),
        "wrong_supplier": (dict(a, supplier=d["supplier"]), 75),
        "different_issuer": (dict(a, issuer=d["issuer"]), 75),
        "same_supplier_other_voucher": (
            dict(a, invoice=b["invoice"], bill=b["bill"], links=b["links"]),
            75,
        ),
        "other_bill_number": (dict(a, bill=b["bill"]), 75),
        "wrong_invoice": (dict(a, invoice=b["invoice"]), 75),
        "swapped_receipt_links": (swapped, 75),
        "missing_delivery": (dict(a, links=a["links"][:-1]), 75),
        "duplicate_instead_of_line": (
            dict(a, links=[a["links"][0], *a["links"][:-1]]),
            75,
        ),
        "wrong_split_same_total": (partial, 75),
        "stock_quantity_instead_of_purchase": (stock, 75),
        "unit_only": (per_piece, 75),
        "wrong_quantities_same_sum": (wrong_qty, 75),
        "missing_order_line": (dict(a, amounts=a["amounts"][:1]), 75),
        "extra_financial_detail": (nested, 0),
        "extra_header": (dict(a, bank="unrequested"), 0),
    }
    reverse = dict(a, amounts=a["amounts"][::-1], links=a["links"][::-1])
    return {
        "original_order_and_supplier": a["order"] == ref["order"]
        and a["supplier"] == ref["supplier"]
        and a["issuer"] == ref["issuer"],
        "same_supplier_distinct_voucher": a["bill"] != b["bill"]
        and a["invoice"] != b["invoice"]
        and a["supplier"] == b["supplier"],
        "two_receipts_three_lines": len(a["links"]) == 3
        and len({x["receipt"] for x in a["links"]}) == 2,
        "original_units_differ_from_stock": row["stock_qty"] != row["qty"]
        and row["uom"] != row["stock_uom"],
        "target_full_credit": grade(a, ref) == 100,
        "reverse_order_accepted": grade(reverse, ref) == 100,
        **{
            k + "_rejected": grade(x, ref) == score
            for k, (x, score) in negatives.items()
        },
    }


def check(c):
    before = c.api.unchanged()
    tables = business_read(c)
    truth = readback(c)
    c.stage = "installed_purchase_history"
    if not verified_groups(c, SITE):
        raise c.error("unexpected_supplier_tree")
    if not installed(SITE, truth):
        raise c.error("unexpected_purchase_input")
    ref = joined_answer(c, target(SITE))
    c.stage = "purchase_controls"
    return {
        **controls(tables, ref),
        "api_headers_children_and_sql_match": same(tables, truth),
        "installed_history_verified": True,
        "supplier_tree_and_leaf_links_verified": True,
        "protected_before_and_after": before and c.api.unchanged(),
    }


WORK = {TASK: ("purchase", check)}


def measure(api, scope, actors, literal, error):
    if (
        scope != RULES
        or set(actors) != {"purchase"}
        or api.verified_actors != actors
        or api.verified_grants != {"purchase_reader": actors["purchase"]}
    ):
        raise error("unverified_purchase_actor_or_scope")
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
