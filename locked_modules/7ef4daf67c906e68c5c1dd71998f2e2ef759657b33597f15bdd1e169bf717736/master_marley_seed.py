"""Setup in a disposable clone. Contains no credentials, policy or scoring code.

Adapted from the three local fixture generators in master_events.
The directory recipe retains the occupied beds and old orders, even
though neither actor may read the other's records.
"""

if __package__:
    from . import master_events as events
else:
    import master_events as events

MED, ITEM, LINK = events.MED, events.ITEM, events.LINK
UNIT, KIND = "Healthcare Service Unit", "Healthcare Service Unit Type"
GROUP, SUP, PO, LINE = "Supplier Group", "Supplier", "Purchase Order", "Purchase Order Item"
MOVE, STAY = "Inpatient Occupancy", "Inpatient Record"
READ = {
    events.RESOURCE: (UNIT, KIND),
    events.BED: (UNIT, KIND, ITEM),
    events.SUPPLIER: (SUP, GROUP),
    events.DRUG: (MED, ITEM),
}
DENIED = ("Patient", "Patient Encounter", "Lab Test", "Purchase Order", "Inpatient Record")


def _resource(frappe, site):
    """Only setup writes. Use native validation and nested-set insertion, with no chart."""
    d = events.resource(site)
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
        root = frappe.db.get_value(UNIT, {"is_group": 1}, "name", order_by="lft asc")
        branch = add(
            doctype=UNIT,
            healthcare_service_unit_name=d["branch"],
            company=company,
            parent_healthcare_service_unit=root,
            is_group=1,
        )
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
    finally:
        frappe.flags.in_import = previous


def _directory(frappe, site):
    """Prepare a disposable directory, with opposite-state neighbours and prior orders."""
    d = events.directory(site)
    p = d["prefix"]
    company = frappe.db.get_value("Company", {}, "name", order_by="name asc")
    group = frappe.db.get_value("Item Group", {"is_group": 0}, "name", order_by="name asc")
    if not company or not group or frappe.db.get_value(GROUP, {}, "name"):
        raise ValueError("unexpected_directory")
    currency = frappe.db.get_value("Company", company, "default_currency")
    if not currency:
        raise ValueError("missing_currency")

    def put(model, key, **values):
        if frappe.db.exists(model, key):
            raise ValueError("existing_directory_key")
        frappe.get_doc(dict(doctype=model, name=key, **values)).db_insert()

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


def _drug(frappe, site):

    def first(model, **filters):
        return frappe.db.get_value(model, filters, "name", order_by="name asc")

    group = first("Item Group", is_group=0)
    price = first("Price List", selling=1, enabled=1)
    if not group or not price:
        raise ValueError("catalog_prerequisite_missing")
    for model, name, fields in events.drug(site):
        if frappe.db.exists(model, name):
            raise ValueError("existing_drug_input")
        if model in (ITEM, LINK):
            fields["item_group"] = group
        if model == MED:
            fields["price_list"] = price
        frappe.get_doc(dict(doctype=model, name=name, **fields)).db_insert()
