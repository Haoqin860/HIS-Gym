"""Service-account read feasibility. All ledger inputs are synthetic snapshots.

Invoice business date, payment date and visit date deliberately disagree.
The private worker only serves GET after initialization. No posting claims.
"""

import json
import sys

if __package__:
    from . import api_marley_sites as common
else:
    import period_common as common

VERSION = "marley-period-v1"
SCOPE = "marley-period-scope.json"
EXTRA_ROLES = {"ledger": ("Accounts User",), "review": ("Physician", "Accounts User")}
EXTRA_TABLES = ("Account", "Item", "UOM", "UOM Conversion Detail")
START = "2026-11-10"
DAY = "2026-11-11"
END = "2026-11-12"
BEFORE = "2026-11-09"


def name(key):
    return common.PREFIX + key


def fee():
    return 60 + int(common.PREFIX[-3:-1])


def seed_matrix(frappe, site):
    common.PREFIX = "Period-" + site[-3:] + "-"
    company = frappe.db.get_value("Company", {}, "name")
    if not company:
        raise ValueError("company_required")

    def put(model, key, **values):
        if frappe.db.exists(model, name(key)):
            raise ValueError("existing_fixture")
        frappe.get_doc({"doctype": model, "name": name(key), **values}).db_insert()

    for k in ("A", "B"):
        put("Customer", "Cust" + k, customer_name=name(k), customer_type="Individual")
        put(
            "Patient",
            k,
            first_name=name(k),
            patient_name=name(k),
            customer=name("Cust" + k),
            status="Active",
        )
    put("Medical Department", "Dept", department=name("Dept"))
    put(
        "Healthcare Practitioner",
        "Doctor",
        first_name=name("Doctor"),
        practitioner_name=name("Doctor"),
        department=name("Dept"),
        status="Active",
    )
    for unit in ("Each", "Bundle"):
        put("UOM", unit, uom_name=name(unit), enabled=1, must_be_whole_number=1)
    for acct in ("Fee", "Service"):
        put(
            "Account",
            "Revenue" + acct,
            company=company,
            account_name=name("Revenue" + acct),
            root_type="Income",
            report_type="Profit and Loss",
            is_group=0,
            disabled=0,
        )
        put(
            "Item",
            acct,
            item_code=name(acct),
            item_name=name(acct),
            description="Single service" if acct == "Fee" else "Four sessions per bundle",
            stock_uom=name("Each"),
            is_stock_item=0,
            disabled=0,
        )
        for i, unit in enumerate(("Each", "Bundle"), 1):
            put(
                "UOM Conversion Detail",
                acct + unit,
                parent=name(acct),
                parenttype="Item",
                parentfield="uoms",
                idx=i,
                uom=name(unit),
                conversion_factor=4 if i == 2 else 1,
            )

    for key, patient, bill, paid, time in [
        ("Reg", "A", "RegBill", fee(), 9),
        ("Near", "A", "OtherReg", 0, 10),
    ]:
        put(
            "Patient Appointment",
            key,
            patient=name(patient),
            company=company,
            practitioner=name("Doctor"),
            department=name("Dept"),
            appointment_for="Practitioner",
            appointment_date=START,
            appointment_time=f"{time:02}:00:00",
            duration=30,
            status="Checked In" if key == "Reg" else "Confirmed",
            invoiced=1,
            paid_amount=paid,
            ref_sales_invoice=name(bill),
            billing_item=name("Fee"),
        )
    for key, patient, day in (
        ("Old", "A", BEFORE),
        ("Visit", "A", START),
        ("Later", "A", DAY),
        ("Foreign", "B", START),
        ("Void", "A", START),
    ):
        put(
            "Patient Encounter",
            key,
            company=company,
            patient=name(patient),
            practitioner=name("Doctor"),
            medical_department=name("Dept"),
            encounter_date=day,
            encounter_time="10:15:00",
            docstatus=1,
            status="Completed",
        )

    # Current outstanding amounts intentionally include a collection AFTER cutoff.
    for key, patient, visit, posted, prices, outstanding, state in [
        ("PriorBill", "A", "Old", BEFORE, [75], 25, 1),
        ("Consult", "A", "Visit", DAY, [100, 40], 0, 1),
        ("LaterBill", "A", "Later", DAY, [15], 15, 1),
        ("OtherBill", "B", "Foreign", START, [310], 0, 1),
        ("VoidBill", "A", "Void", START, [77], 77, 2),
        ("RegBill", "A", "Reg", START, [fee()], 0, 1),
        ("OtherReg", "A", "Near", START, [fee()], fee(), 1),
    ]:
        total = sum(prices)
        put(
            "Sales Invoice",
            key,
            company=company,
            patient=name(patient),
            customer=name("Cust" + patient),
            posting_date=posted,
            posting_time="12:00:00",
            docstatus=state,
            total=total,
            currency="CNY",
            base_grand_total=total,
            grand_total=total,
            outstanding_amount=outstanding,
            status="Cancelled"
            if state == 2
            else "Paid"
            if not outstanding
            else "Unpaid"
            if outstanding == total
            else "Partly Paid",
        )
        for i, amount in enumerate(prices, 1):
            bundle = key == "Consult" and i == 1
            item = "Service" if bundle else "Fee"
            put(
                "Sales Invoice Item",
                key + str(i),
                parent=name(key),
                parenttype="Sales Invoice",
                parentfield="items",
                idx=i,
                docstatus=state,
                reference_dt="Patient Appointment" if visit in ("Near", "Reg") else "Patient Encounter",
                reference_dn=name(visit),
                item_code=name(item),
                item_name=name(item),
                description="Four sessions per bundle" if bundle else "Single service",
                stock_uom=name("Each"),
                uom=name("Bundle" if bundle else "Each"),
                qty=2 if bundle else 1,
                conversion_factor=4 if bundle else 1,
                stock_qty=8 if bundle else 1,
                income_account=name("Revenue" + item),
                rate=amount // 2 if bundle else amount,
                amount=amount,
            )
    for key, bill, day, value, status in [
        ("OldPay", "PriorBill", BEFORE, 20, 1),
        ("OldHere", "PriorBill", START, 30, 1),
        ("In", "Consult", DAY, 90, 1),
        ("Back", "Consult", DAY, -10, 1),
        ("After", "Consult", END, 60, 1),
        ("PaidReg", "RegBill", START, fee(), 1),
        ("FailedReg", "OtherReg", START, fee(), 2),
        ("NotFinal", "Consult", DAY, 45, 0),
        ("NotOurs", "OtherBill", START, 310, 1),
    ]:
        put(
            "Payment Entry",
            key,
            company=company,
            posting_date=day,
            party_type="Customer",
            party=name("CustB" if bill == "OtherBill" else "CustA"),
            docstatus=status,
            payment_type="Pay" if value < 0 else "Receive",
            paid_amount=abs(value),
            received_amount=abs(value),
            status={0: "Draft", 1: "Submitted", 2: "Cancelled"}[status],
        )
        put(
            "Payment Entry Reference",
            key + "Ref",
            parent=name(key),
            parenttype="Payment Entry",
            parentfield="references",
            idx=1,
            docstatus=status,
            reference_doctype="Sales Invoice",
            reference_name=name(bill),
            allocated_amount=value,
        )


def fields(doc, cols):
    return [doc[k] for k in cols]


def same(c, doctype, docs, cols, scope=""):
    return sorted(fields(d, cols) for d in docs) == c.sql(doctype, cols, scope)


def equal(c, field, value):
    return "AND " + field + "=" + c.literal(value)


def fetch_all(c, kind):
    refs = c.select(kind, ["name"], [])
    return [c.fetch(kind, x["name"].removeprefix(common.PREFIX)) for x in refs]


BILL = [
    "name",
    "patient",
    "customer",
    "posting_date",
    "company",
    "grand_total",
    "outstanding_amount",
    "docstatus",
]
ITEM = [
    "name",
    "parent",
    "reference_dt",
    "reference_dn",
    "item_code",
    "qty",
    "rate",
    "amount",
    "docstatus",
]
MOVE = [
    "name",
    "posting_date",
    "party",
    "payment_type",
    "paid_amount",
    "received_amount",
    "docstatus",
]
LINK = [
    "parent",
    "reference_doctype",
    "reference_name",
    "allocated_amount",
    "docstatus",
]


def ledger(c):
    bills = fetch_all(c, "Sales Invoice")
    payments = fetch_all(c, "Payment Entry")
    lines = [r for b in bills for r in b["items"]]
    refs = [r for p in payments for r in p["references"]]
    checks = {
        "all_invoice_headers": len(bills) == 7 and same(c, "Sales Invoice", bills, BILL),
        "all_invoice_lines": len(lines) == 8
        and same(c, "Sales Invoice Item", lines, ITEM)
        and all(
            b["grand_total"] == sum(x["amount"] for x in b["items"])
            and all(x["qty"] * x["rate"] == x["amount"] and x["parent"] == b["name"] for x in b["items"])
            for b in bills
        ),
        "all_flow_headers": len(payments) == 9 and same(c, "Payment Entry", payments, MOVE),
        "all_allocations": len(refs) == 9
        and same(c, "Payment Entry Reference", refs, LINK)
        and all(
            len(p["references"]) == 1
            and ref["parent"] == p["name"]
            and ref["reference_doctype"] == "Sales Invoice"
            and ref["allocated_amount"]
            == p["paid_amount"] * (1 if p["payment_type"] == "Receive" else -1)
            for p in payments
            for ref in p["references"]
        ),
    }
    return bills, payments, checks


def report(c):
    bills, moves, checks = ledger(c)
    invoices = {
        b["name"]: b
        for b in bills
        if b["customer"] == name("CustA")
        and b["patient"] == name("A")
        and b["docstatus"] == 1
        and b["posting_date"] < END
    }
    active = [
        (p["name"], p["posting_date"], x["reference_name"], x["allocated_amount"])
        for p in moves
        if p["docstatus"] == 1 and p["party"] == name("CustA")
        for x in p["references"]
        if x["docstatus"] == 1
    ]
    current = [r for r in active if START <= r[1] < END]
    billed = {k: b["grand_total"] for k, b in invoices.items() if b["posting_date"] >= START}
    balances = {
        k: b["grand_total"] - sum(x[3] for x in active if x[2] == k and x[1] < END)
        for k, b in invoices.items()
    }
    # Independently reconstruct cutoff balances via a correlated aggregate.
    # The REST path works from dated allocations, not the stored live balance.
    c.stage = "observe_cutoff"
    query = f"""SELECT HEX(JSON_ARRAY(i.name, i.grand_total -
        COALESCE((SELECT SUM(r.allocated_amount)
        FROM `tabPayment Entry Reference` AS r
        JOIN `tabPayment Entry` AS p ON p.name=r.parent AND p.party=i.customer
        WHERE r.reference_name=i.name AND r.reference_doctype='Sales Invoice'
          AND p.docstatus=1 AND r.docstatus=1 AND p.posting_date<'{END}'),0)))
        FROM `tabSales Invoice` AS i WHERE i.docstatus=1 AND i.posting_date<'{END}'
        AND i.customer={c.literal(name("CustA"))} AND i.patient={c.literal(name("A"))}"""
    independent = sorted(json.loads(bytes.fromhex(r)) for r in c.api.sql(query).splitlines())
    checks.update(
        independent_cutoff_balances=independent == sorted([k, v] for k, v in balances.items()),
        period_invoices=billed
        == {
            name("Consult"): 140,
            name("LaterBill"): 15,
            name("RegBill"): fee(),
            name("OtherReg"): fee(),
        },
        payments_independent_window={x[0] for x in current}
        == {name(k) for k in ("OldHere", "In", "Back", "PaidReg")}
        and sum(x[3] for x in current) == 110 + fee(),
        old_invoice_collected_now=any(x[2] == name("PriorBill") and x[3] == 30 for x in current),
        as_of_not_live=balances
        == {
            name("PriorBill"): 25,
            name("Consult"): 60,
            name("LaterBill"): 15,
            name("RegBill"): 0,
            name("OtherReg"): fee(),
        }
        and invoices[name("Consult")]["outstanding_amount"] == 0,
        balance_reconciled=sum(balances.values())
        == 55 + sum(billed.values()) - sum(x[3] for x in current)
        == 100 + fee(),
    )
    return checks


def measurement(c):
    bill = c.fetch("Sales Invoice", "Consult")
    row, other = sorted(bill["items"], key=lambda d: d["idx"])
    prod = c.fetch("Item", "Service")
    account = c.fetch("Account", "RevenueService")

    def exact(model, doc, keys):
        return same(c, model, [doc], ["name", *keys], equal(c, "name", doc["name"]))

    return {
        "original_bill_and_target": exact("Sales Invoice", bill, BILL[1:])
        and bill["docstatus"] == 1
        and exact(
            "Sales Invoice Item",
            row,
            ITEM[1:]
            + [
                "description",
                "uom",
                "stock_uom",
                "stock_qty",
                "conversion_factor",
                "income_account",
            ],
        )
        and row["parent"] == bill["name"]
        and row["name"] == name("Consult1")
        and other["name"] == name("Consult2"),
        "specified_product": exact("Item", prod, ["item_code", "stock_uom", "description"])
        and row["item_code"] == prod["item_code"] == prod["name"]
        and row["description"] == prod["description"] == "Four sessions per bundle",
        "bill_unit_over_default": row["uom"] == name("Bundle")
        and row["stock_uom"] == prod["stock_uom"] == name("Each")
        and row["stock_qty"] == row["qty"] * row["conversion_factor"] == 8
        and row["qty"] == 2,
        "actual_income_account": exact(
            "Account", account, ["company", "root_type", "is_group", "disabled"]
        )
        and row["income_account"] == account["name"] != other["income_account"]
        and account["company"] == bill["company"]
        and account["root_type"] == "Income"
        and not account["is_group"]
        and not account["disabled"],
    }


def registration(c):
    bills, moves, checks = ledger(c)
    visits = [c.fetch("Patient Appointment", k) for k in ("Reg", "Near")]
    checks["exact_patient_and_status"] = same(
        c,
        "Patient Appointment",
        visits,
        [
            "name",
            "patient",
            "appointment_date",
            "status",
            "invoiced",
            "paid_amount",
            "ref_sales_invoice",
            "billing_item",
        ],
    )
    for reg in visits:
        key = reg["name"]
        (bill,) = [b for b in bills if b["name"] == reg["ref_sales_invoice"]]
        (item,) = bill["items"]
        paid = sum(
            x["allocated_amount"]
            for p in moves
            if p["docstatus"] == 1 and p["party"] == bill["customer"]
            for x in p["references"]
            if x["reference_name"] == bill["name"] and x["docstatus"] == 1
        )
        checks["original_paid" if key == name("Reg") else "same_patient_equal_fee_unpaid"] = (
            reg["patient"] == bill["patient"] == name("A")
            and reg["status"] == ("Checked In" if key == name("Reg") else "Confirmed")
            and reg["invoiced"] == 1
            and bill["docstatus"] == 1
            and bill["customer"] == name("CustA")
            and reg["appointment_date"] == START
            and item["reference_dt"] == "Patient Appointment"
            and item["reference_dn"] == key
            and reg["billing_item"] == item["item_code"] == name("Fee")
            and bill["grand_total"] == fee()
            and reg["paid_amount"] == paid == (fee() if key == name("Reg") else 0)
            and bill["outstanding_amount"] == fee() - paid
        )
    return checks


def charges(c):
    visits = fetch_all(c, "Patient Encounter")
    bills = fetch_all(c, "Sales Invoice")
    hits = {
        v["name"]
        for v in visits
        if v["encounter_date"] == START and v["patient"] == name("A") and v["docstatus"] == 1
    }
    rows = [
        (b, x)
        for b in bills
        if b["docstatus"] == 1 and b["patient"] == name("A")
        for x in b["items"]
        if x["reference_dt"] == "Patient Encounter" and x["reference_dn"] in hits
    ]
    return {
        "all_encounters_and_dates": len(visits) == 5
        and same(
            c,
            "Patient Encounter",
            visits,
            ["name", "patient", "encounter_date", "docstatus"],
        ),
        "all_charges_and_dates": len(bills) == 7
        and same(c, "Sales Invoice", bills, BILL)
        and same(c, "Sales Invoice Item", [r for b in bills for r in b["items"]], ITEM),
        "by_visit_not_invoice_day": len(rows) == 2
        and all(
            b["posting_date"] == DAY
            and x["reference_dn"] == name("Visit")
            and x["parent"] == b["name"]
            and x["qty"] * x["rate"] == x["amount"]
            for b, x in rows
        ),
        "exact_items_exclude_other_patient_void_and_other_day": sorted(
            (x["name"], x["item_code"], x["amount"]) for b, x in rows
        )
        == [
            (name("Consult1"), name("Service"), 100),
            (name("Consult2"), name("Fee"), 40),
        ],
    }


WORK = {
    "UT-E24343CEAD58": ("ledger", report),
    "UT-FB88C9BD88B2": ("ledger", measurement),
    "UT-7AB3D8F31772": ("review", registration),
    "UT-6B266B20D4B5": ("review", charges),
}


def measure(api, scope, actors, literal, error):
    return common.measure(api, scope, actors, literal, error, work=WORK, roles=EXTRA_ROLES)


def run(project, evidence, tracking):
    return common.run(project, evidence, tracking, bank=sys.modules[__name__])
