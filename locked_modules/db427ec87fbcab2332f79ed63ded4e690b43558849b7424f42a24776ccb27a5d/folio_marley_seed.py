"""Prepare an isolated synthetic billing ledger before native login."""

from zoneinfo import ZoneInfo

if __package__:
    from . import folio_events as events
    from . import ward_marley_worker as ward
else:
    import folio_events as events
    import ward_marley_worker as ward

shared, marley, check = ward.shared, ward.marley, ward.check
PREPARATION = "desk-allocated-accounts-v2"
ROLE = "Accounts User"
ACTOR = "ledger-review@example.invalid"
ALLOWED = (ward.ROLE_SET - {ward.ROLE}) | {ROLE}


def install(site, secret, data):
    import frappe
    from frappe import defaults
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.utils.password import update_password

    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        for app in marley.DESK_SETUP_APPS:
            enable_setup_wizard_complete(app)
        zone = frappe.db.get_single_value("System Settings", "time_zone")
        ZoneInfo(zone)
        check(
            frappe.is_setup_complete()
            and frappe.db.exists("Role", ROLE)
            and not frappe.db.exists("User", ACTOR),
            "folio_actor",
        )
        frappe.get_doc(
            doctype="User",
            email=ACTOR,
            first_name="Billing Review",
            language="en",
            user_type="System User",
            time_zone=zone,
            enabled=1,
            send_welcome_email=0,
            roles=[{"role": ROLE}],
        ).insert()
        update_password(ACTOR, secret, logout_all_sessions=False)
        defaults.set_user_default("date_format", shared.DATE_STYLE, user=ACTOR)
        ward._guard("folio_fixture", seed, frappe, data)
        frappe.db.commit()
        roles = set(frappe.get_roles(ACTOR))
        check(ROLE in roles and roles <= ALLOWED, "folio_membership")
        check(frappe.db.get_value("User", ACTOR, "time_zone") == zone, "folio_user_clock")
        check(
            all(frappe.has_permission(dt, "read", user=ACTOR) for dt in ("Sales Invoice", "Payment Entry")),
            "folio_grants",
        )
        return zone
    finally:
        frappe.destroy()


def seed(frappe, plan):
    p = plan["profile"]
    demo = plan["events"]

    def uid(k, i):
        return events.code(p, k, i)

    company = frappe.db.get_value("Company", {}, "name")
    check(company, "folio_company")

    def put(model, key, **row):
        check(not frappe.db.exists(model, key), "folio_fixture_collision")
        frappe.get_doc(dict(doctype=model, name=key, **row)).db_insert()

    dept, doctor = uid("D", 0), uid("M", 0)
    put("Medical Department", dept, department=dept)
    put(
        "Healthcare Practitioner",
        doctor,
        first_name=doctor,
        practitioner_name=doctor,
        department=dept,
        status="Active",
    )
    for i in range(2):
        patient, customer = uid("P", i), uid("C", i)
        put("Customer", customer, customer_name=customer, customer_type="Individual")
        put("Patient", patient, first_name=patient, patient_name=patient, customer=customer, status="Active")
        put("Mode of Payment", uid("H", i), mode_of_payment=uid("H", i), type="Cash", enabled=1)
        put("UOM", uid("U", i), uom_name=uid("U", i), enabled=1, must_be_whole_number=1)
        put(
            "Account",
            uid("R", i),
            company=company,
            account_name=uid("R", i),
            root_type="Income",
            report_type="Profit and Loss",
            is_group=0,
            disabled=0,
            account_currency="CNY",
        )
    for i in range(2):
        item = uid("S", i)
        put(
            "Item",
            item,
            item_code=item,
            item_name=item,
            description=item,
            stock_uom=uid("U", 0),
            is_stock_item=0,
            disabled=0,
        )
        factor = next(r["factor"] for r in demo["items"] if r["product"] == item)
        for j in range(i + 1):
            put(
                "UOM Conversion Detail",
                item + str(j),
                parent=item,
                parenttype="Item",
                parentfield="uoms",
                idx=j + 1,
                uom=uid("U", j),
                conversion_factor=factor if j else 1,
            )
    invoices = {}
    for r in demo["invoices"]:
        invoices[r["invoice"]] = r
        put(
            "Patient Encounter",
            r["visit"],
            company=company,
            patient=r["patient"],
            patient_name=r["patient"],
            practitioner=doctor,
            medical_department=dept,
            encounter_date=r["visit_date"],
            encounter_time="10:15:00",
            docstatus=1,
            status="Completed",
        )
        amount = r["gross"]
        put(
            "Sales Invoice",
            r["invoice"],
            company=company,
            customer=r["customer"],
            customer_name=r["customer"],
            patient=r["patient"],
            posting_date=r["date"],
            due_date=r["date"],
            posting_time="12:00:00",
            docstatus=r["posted"],
            currency="CNY",
            conversion_rate=1,
            total=amount,
            base_total=amount,
            net_total=amount,
            base_net_total=amount,
            base_grand_total=amount,
            grand_total=amount,
            rounded_total=amount,
            base_rounded_total=amount,
            outstanding_amount=r["due"],
            status=r["status"],
        )
    for row in demo["items"]:
        parent = invoices[row["invoice"]]
        put(
            "Sales Invoice Item",
            row["invoice"] + str(row["line"]),
            parent=row["invoice"],
            parenttype="Sales Invoice",
            parentfield="items",
            idx=row["line"],
            docstatus=parent["posted"],
            reference_dt="Patient Encounter",
            reference_dn=row["visit"],
            item_code=row["product"],
            item_name=row["product"],
            description=row["product"],
            stock_uom=row["stock_uom"],
            uom=row["uom"],
            qty=row["qty"],
            conversion_factor=row["factor"],
            stock_qty=row["stock_qty"],
            income_account=row["income"],
            rate=row["rate"],
            amount=row["amount"],
            net_rate=row["rate"],
            net_amount=row["amount"],
            base_rate=row["rate"],
            base_amount=row["amount"],
            base_net_rate=row["rate"],
            base_net_amount=row["amount"],
        )
    # The stock Reference section depends on both payment accounts. Every
    # synthetic document must satisfy the same account linkage before login.
    receivable, cashbox = uid("A", 0), uid("A", 1)
    for account, kind in ((receivable, "Receivable"), (cashbox, "Cash")):
        put(
            "Account",
            account,
            company=company,
            account_name=account,
            root_type="Asset",
            report_type="Balance Sheet",
            account_type=kind,
            is_group=0,
            disabled=0,
            account_currency="CNY",
        )
    for r in demo["flows"]:
        cash = abs(r["amount"])
        put(
            "Payment Entry",
            r["payment"],
            company=company,
            posting_date=r["date"],
            party_type="Customer",
            party=r["customer"],
            party_name=r["customer"],
            docstatus=r["posted"],
            payment_type=r["direction"],
            paid_from=receivable if r["direction"] == "Receive" else cashbox,
            paid_to=cashbox if r["direction"] == "Receive" else receivable,
            mode_of_payment=r["channel"],
            paid_from_account_currency="CNY",
            paid_to_account_currency="CNY",
            source_exchange_rate=1,
            target_exchange_rate=1,
            paid_amount=cash,
            received_amount=cash,
            base_paid_amount=cash,
            base_received_amount=cash,
            total_allocated_amount=cash,
            status=r["status"],
        )
        put(
            "Payment Entry Reference",
            r["payment"] + "A",
            parent=r["payment"],
            parenttype="Payment Entry",
            parentfield="references",
            idx=1,
            docstatus=r["posted"],
            reference_doctype="Sales Invoice",
            reference_name=r["invoice"],
            total_amount=invoices[r["invoice"]]["gross"],
            allocated_amount=r["amount"],
        )
