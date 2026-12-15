"""Prepare isolated zero-value inventory, then audit with an independent SQL reader.

A short-lived clone is prepared before the warehouse user logs in. The two
opening receipts are from an earlier date. Neither target is submitted during
preparation. In a run, all posting actions go through the native Desk.
"""

from __future__ import annotations

import json
import re

if __package__:
    from . import paired_marley_worker as paired
    from . import posting_events as events
else:
    import paired_marley_worker as paired
    import posting_events as events

ward, shared, check = paired.ward, paired.shared, paired.check
ACTOR = "store-clerk@example.invalid"
ROLE = "Stock User"
ENTRY = "Stock Entry"
DOCUMENT = "tabStock Entry"
DETAIL = DOCUMENT + " Detail"
SLE = "tabStock Ledger Entry"
BIN = "tabBin"
BATCH = "tabBatch"
BUNDLE = "tabSerial and Batch Bundle"
PART = "tabSerial and Batch Entry"
TYPES = {True: "Material Transfer", False: "Material Receipt"}
DYNAMIC = (DOCUMENT, DETAIL, SLE, BIN, BATCH, BUNDLE, PART)
FY = "GYM-2026"
FINANCE = (
    "tabFiscal Year",
    "tabFiscal Year Company",
    "tabGL Entry",
    "tabPayment Ledger Entry",
    "tabJournal Entry",
    "tabJournal Entry Account",
    "tabPayment Entry",
    "tabPurchase Receipt",
    "tabPurchase Receipt Item",
    "tabLanded Cost Voucher",
)
SENSITIVE = tuple(
    sorted(
        (
            set(shared.TABLES)
            | {
                "tabItem",
                "tabItem Group",
                "tabUOM",
                "tabUOM Conversion Detail",
                "tabWarehouse",
                "tabStock Entry Type",
                "tabHas Role",
                "tabCustom DocPerm",
                "tabUser Permission",
                "tabSerial No",
                "tabStock Reconciliation",
                "tabStock Reconciliation Item",
                "tabCompany",
                "tabPatient",
                "tabPurchase Invoice",
                "tabPurchase Invoice Item",
                "tabMaterial Request",
                "tabMaterial Request Item",
                "tabDelivery Note",
                "tabDocShare",
            }
        )
        - set(DYNAMIC)
        - set(FINANCE)
        - {"tabUser"}
    )
)


def stage(name, fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except shared._Diagnostic:
        raise
    except Exception as exc:
        tag = type(exc).__name__
        if tag not in {
            "ValidationError",
            "LinkValidationError",
            "TypeError",
            "ValueError",
            "KeyError",
            "MandatoryError",
            "PermissionError",
            "AttributeError",
            "OperationalError",
            "DoesNotExistError",
            "DuplicateEntryError",
            "IntegrityError",
            "TimestampMismatchError",
            "FiscalYearError",
            "ImportError",
            "NegativeStockError",
            "SerialNoBatchError",
            "StockOverReturnError",
        }:
            tag = "other"
        # Classify known setup failures locally. Never include the message.
        reason = str(exc).lower()
        cause = next(
            (
                k
                for k in (
                    "fiscal",
                    "purpose",
                    "rate",
                    "batch",
                    "warehouse",
                    "company",
                    "uom",
                    "expense",
                    "stock entry type",
                    "item",
                    "account",
                    "posting",
                    "valuation",
                    "budget",
                    "frozen",
                    "serial",
                    "insufficient",
                    "cost center",
                    "duplication",
                )
                if k in reason
            ),
            "",
        )
        raise shared._Diagnostic(
            ("posting_" + name + "_" + tag + "_" + cause.replace(" ", "_")).strip("_")
        ) from None


def _entry_types(frappe):
    # A deployment can lack the setup wizard's stock catalog. Never substitute
    # a movement, mutate a pre-existing type or translate a purpose by guessing.
    types = frappe.get_all("Stock Entry Type", fields=["name", "purpose", "add_to_transit", "is_standard"])
    check(types, "posting_entry_type_empty")
    for source, kind in TYPES.items():
        tag = "posting_entry_type_" + ("transfer_" if source else "receipt_")
        by_key = [r for r in types if r["name"] == kind]
        by_purpose = [r for r in types if r["purpose"] == kind]
        check(by_key, tag + ("alias" if by_purpose else "absent"))
        check(len(by_key) == 1 and by_key[0]["purpose"] == kind, tag + "mismatch")
        check(by_key[0]["is_standard"] == 1 and by_key[0]["add_to_transit"] == 0, tag + "nonstandard")
        check(frappe.db.get_value("Stock Entry Type", kind, "purpose") == kind, tag + "lookup")


def _prepare_types(frappe):
    """Dedicated fixture v2. Replicate just the two standard non-transit masters in an empty clone."""
    check(not frappe.get_all("Stock Entry Type", pluck="name"), "posting_catalog_not_empty")
    for kind in sorted(TYPES.values()):
        doc = frappe.get_doc(
            dict(doctype="Stock Entry Type", name=kind, purpose=kind, is_standard=1, add_to_transit=0)
        )
        stage("stock_type", doc.insert, set_name=kind)
        check(doc.name == kind, "posting_stock_type_key")
    _entry_types(frappe)


def _period(frappe, company, records):
    # Clone setup only. No reopening, editing or bypass of an existing year.
    first, last = "2026-01-01", "2026-12-31"
    check(records and all(first <= r["day"] <= last for r in records), "posting_period_bounds")
    overlaps = frappe.get_all(
        "Fiscal Year", filters={"year_start_date": ["<=", last], "year_end_date": [">=", first]}, pluck="name"
    )
    check(not overlaps and not frappe.db.exists("Fiscal Year", FY), "posting_existing_period")
    doc = frappe.get_doc(
        dict(
            doctype="Fiscal Year",
            year=FY,
            year_start_date=first,
            year_end_date=last,
            is_short_year=0,
            disabled=0,
            companies=[dict(company=company)],
        )
    )
    stage("period_insert", doc.insert)
    check(doc.name == FY, "posting_period_key")


def _seed(frappe, records):
    company = frappe.db.get_value("Company", {}, "name")
    group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
    check(company and group and frappe.db.exists("UOM", "Nos"), "posting_master")
    _prepare_types(frappe)
    _period(frappe, company, records)

    def put(doctype, key, **fields):
        check(not frappe.db.exists(doctype, key), "posting_key_collision")
        frappe.get_doc(dict(doctype=doctype, name=key, **fields)).db_insert()

    stores = sorted({r["destination"] for r in records})
    check(len(stores) == 3, "posting_sites")
    edge = frappe.db.sql("SELECT coalesce(max(rgt),0) FROM " + chr(96) + "tabWarehouse" + chr(96))[0][0]
    for i, code in enumerate(stores):
        put(
            "Warehouse",
            code,
            warehouse_name=code,
            company=company,
            disabled=0,
            is_group=0,
            lft=edge + 1 + i * 2,
            rgt=edge + 2 + i * 2,
        )
    item = records[0]["item"]
    put(
        "Item",
        item,
        item_code=item,
        item_name=item,
        item_group=group,
        stock_uom="Nos",
        disabled=0,
        is_stock_item=1,
        has_batch_no=1,
        create_new_batch=0,
        has_expiry_date=0,
        has_serial_no=0,
        valuation_method="FIFO",
        opening_stock=0,
        valuation_rate=0,
        allow_negative_stock=0,
    )
    put(
        "UOM Conversion Detail",
        "Unit-" + item,
        parent=item,
        parenttype="Item",
        parentfield="uoms",
        idx=1,
        uom="Nos",
        conversion_factor=1,
    )
    for k in sorted({r["batch"] for r in records}):
        put(
            "Batch",
            k,
            batch_id=k,
            item=item,
            item_name=item,
            stock_uom="Nos",
            disabled=0,
            batch_qty=0,
            manufacturing_date="2025-11-01",
        )
    for r in records:
        kind = TYPES[bool(r["source"])]
        entry = frappe.get_doc(
            dict(
                doctype=ENTRY,
                company=company,
                stock_entry_type=kind,
                purpose=kind,
                naming_series="MAT-STE-.YYYY.-",
                from_warehouse=r["source"],
                to_warehouse=r["destination"],
                posting_date=r["day"],
                posting_time=r["clock"],
                set_posting_time=1,
                add_to_transit=0,
                items=[
                    dict(
                        s_warehouse=r["source"],
                        t_warehouse=r["destination"],
                        item_code=item,
                        qty=r["qty"],
                        uom="Nos",
                        stock_uom="Nos",
                        conversion_factor=1,
                        basic_rate=0,
                        allow_zero_valuation_rate=1,
                        use_serial_batch_fields=1,
                        batch_no=r["batch"],
                    )
                ],
            )
        )
        stage("opening_insert" if r["submitted"] else "draft_insert", entry.insert, set_name=r["order"])
        check(entry.name == r["order"], "posting_native_number")
        if r["submitted"]:
            stage("earlier_receipt", entry.submit)
    frappe.db.commit()


def no_user_admin(frappe, permission):
    """A doctype check includes any single share. Prove the only share is the user's own card."""
    options = dict(user=ACTOR)
    check(
        not permission("User", "write", ignore_share_permissions=True, **options),
        "posting_elevated_user_write",
    )
    names = frappe.get_all("User", pluck="name")
    check(
        len(names) == len(set(names)) and {ACTOR, "Administrator", "Guest"} <= set(names), "posting_user_set"
    )
    shares = frappe.get_all(
        "DocShare",
        filters={"share_doctype": "User"},
        fields=["share_name", "user", "everyone", "write", "share", "submit"],
    )
    personal = [s for s in shares if s["everyone"] or s["user"] == ACTOR]
    check(
        len(personal) == 1
        and personal[0]["share_name"] == ACTOR
        and not personal[0]["everyone"]
        and personal[0]["write"] == 1
        and not personal[0]["submit"],
        "posting_user_shares",
    )
    for name in names:
        can_write = bool(frappe.has_permission("User", "write", doc=name, **options))
        check(can_write == (name == ACTOR), "posting_user_document")
    check(frappe.has_permission("User", "write", **options), "posting_user_self_share")


def _prepare_desk(frappe, versions):
    """Initialize only this fresh clerk's Desk marker before the sealed SQL baseline.

    Desk's get_change_log writes json.dumps(get_versions()) to this account at
    first boot. Keep that field in the full account seal, even during login.
    """
    check(
        isinstance(versions, dict)
        and {"frappe", "erpnext"} <= set(versions)
        and all(
            isinstance(app, dict) and isinstance(app.get("version"), str) and app["version"]
            for app in versions.values()
        ),
        "posting_installed_versions",
    )
    marker = json.dumps(versions)
    key = ("User", ACTOR, "last_known_versions")
    prior = frappe.db.get_value(*key)
    check(prior in (None, "", marker), "posting_initial_versions")
    if not prior:
        frappe.db.set_value(*key, marker, update_modified=False)
    check(frappe.db.get_value(*key) == marker, "posting_read_versions")


def install(site, password, demo, zone):
    import frappe
    from frappe import defaults
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.permissions import has_permission as effective_permission
    from frappe.utils.change_log import get_versions
    from frappe.utils.password import update_password

    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        for app in shared.marley.DESK_SETUP_APPS:
            enable_setup_wizard_complete(app)
        check(
            frappe.is_setup_complete()
            and frappe.db.exists("Role", ROLE)
            and not frappe.db.exists("User", ACTOR),
            "posting_actor",
        )
        stage(
            "actor",
            frappe.get_doc(
                doctype="User",
                email=ACTOR,
                first_name="Inventory Clerk",
                language="en",
                time_zone=paired.USER_ZONE,
                user_type="System User",
                send_welcome_email=0,
                enabled=1,
                roles=[{"role": ROLE}],
            ).insert,
        )
        update_password(ACTOR, password, logout_all_sessions=False)
        stage("desk_marker", _prepare_desk, frappe, get_versions())
        defaults.set_user_default("date_format", shared.DATE_STYLE, user=ACTOR)
        roles = set(frappe.get_roles(ACTOR))
        check(ROLE in roles and roles <= Oracle.allowed_roles, "posting_actor_roles")
        # This station uses the original Stock User role, with no custom grant.
        for op in ("read", "write", "submit"):
            check(frappe.has_permission(ENTRY, op, user=ACTOR), "posting_no_" + op)
        for model in ("User", "Patient", "Patient Encounter", "Journal Entry", "Payment Entry"):
            for op in ("write", "create", "submit", "delete"):
                if model == "User" and op == "write":
                    stage("accounts", no_user_admin, frappe, effective_permission)
                    continue
                label = model.lower().replace(" ", "_")
                check(not frappe.has_permission(model, op, user=ACTOR), f"posting_elevated_{label}_{op}")
        stage("catalog", _seed, frappe, demo["records"])
    finally:
        frappe.destroy()


def _entries(view, order):
    return [row for row in view[DETAIL].values() if row["parent"] == order]


def legs(view, order):
    return [r for r in view[SLE].values() if r["voucher_type"] == ENTRY and r["voucher_no"] == order]


def _batch(view, row):
    if row.get("batch_no"):
        return row["batch_no"]
    parts = {r["batch_no"] for r in view[PART].values() if r["parent"] == row.get("serial_and_batch_bundle")}
    return next(iter(parts)) if len(parts) == 1 else None


def history(view, keys):
    events_from_db = []
    for key in sorted(keys):
        header = view[DOCUMENT][key]
        (line,) = _entries(view, key)
        source = line["s_warehouse"] or None
        kind = TYPES[bool(source)]
        code = _batch(view, line)
        if not code:
            batches = {_batch(view, r) for r in legs(view, key)}
            code = next(iter(batches)) if len(batches) == 1 else None
        check(
            header["purpose"] == header["stock_entry_type"] == kind
            and not header["add_to_transit"]
            and header["docstatus"] == line["docstatus"]
            and header["docstatus"] in (0, 1)
            and (header["from_warehouse"] or None) == source
            and header["to_warehouse"] == line["t_warehouse"]
            and line["stock_uom"] == line["uom"] == "Nos"
            and line["conversion_factor"] == 1
            and line["transfer_qty"] == line["qty"] == int(line["qty"])
            and line["qty"] > 0
            and line["allow_zero_valuation_rate"] == 1
            and line["basic_rate"] == line["amount"] == 0
            and view[BATCH][code]["item"] == line["item_code"]
            and not view[BATCH][code]["disabled"],
            "posting_history",
        )
        events_from_db.append(
            dict(
                order=key,
                source=source,
                destination=line["t_warehouse"],
                day=header["posting_date"],
                clock=header["posting_time"].split(".")[0].zfill(8),
                submitted=header["docstatus"] == 1,
                item=line["item_code"],
                batch=code,
                unit=line["uom"],
                qty=int(line["qty"]),
            )
        )
    return events_from_db


def _stock(view, item):
    bins = {}
    for row in view[BIN].values():
        if row["item_code"] == item:
            loc = row["warehouse"]
            check(
                loc not in bins
                and row["actual_qty"] == row["projected_qty"]
                and row["valuation_rate"] == row["stock_value"] == 0,
                "posting_bin",
            )
            bins[loc] = row["actual_qty"]
    return bins


def _expected(records):
    bins, by_lot = {}, {}
    for r in sorted(records, key=lambda s: (s["day"], s["clock"])):
        if not r["submitted"]:
            continue
        for store, sign in ((r["source"], -1), (r["destination"], 1)):
            if not store:
                continue
            bins[store] = bins.get(store, 0) + sign * r["qty"]
            pair = store, r["batch"]
            by_lot[pair] = by_lot.get(pair, 0) + sign * r["qty"]
            check(by_lot[pair] >= 0, "posting_underflow")
    return bins, by_lot


def coherent(view, records):
    """Independently reconcile voucher lines, signed ledger and physical units."""
    expected, quantities = _expected(records)
    item = records[0]["item"]
    lots = {}
    consumed = set()
    running = {}
    for r in sorted(records, key=lambda x: (x["day"], x["clock"])):
        current = legs(view, r["order"])
        if not r["submitted"]:
            check(not current, "posting_draft_ledger")
            continue
        (item_line,) = _entries(view, r["order"])
        expected_legs = {r["destination"]: r["qty"]}
        if r["source"]:
            expected_legs[r["source"]] = -r["qty"]
        check(
            len(current) == len(expected_legs)
            and {s["warehouse"]: s["actual_qty"] for s in current} == expected_legs,
            "posting_ledger",
        )
        for ledger in current:
            store = ledger["warehouse"]
            delta = ledger["actual_qty"]
            running[store] = running.get(store, 0) + delta
            check(
                ledger["item_code"] == item
                and ledger["stock_uom"] == "Nos"
                and ledger["voucher_detail_no"] == item_line["name"]
                and ledger["posting_date"] == r["day"]
                and ledger["posting_time"].split(".")[0].zfill(8) == r["clock"]
                and ledger["docstatus"] == 1
                and not ledger["is_cancelled"]
                and ledger["qty_after_transaction"] == running[store]
                and ledger["stock_value_difference"] == ledger["stock_value"] == 0,
                "posting_movement",
            )
            bundle = ledger["serial_and_batch_bundle"]
            check(bundle in view[BUNDLE] and bundle not in consumed, "posting_bundle")
            consumed.add(bundle)
            link = view[BUNDLE][bundle]
            rows = [p for p in view[PART].values() if p["parent"] == bundle]
            check(
                link["docstatus"] == 1
                and link["warehouse"] == store
                and link["total_qty"] == delta
                and link["item_code"] == item
                and link["voucher_no"] == r["order"]
                and link["voucher_type"] == ENTRY
                and link["voucher_detail_no"] == item_line["name"]
                and not link["is_cancelled"]
                and len(rows) == 1,
                "posting_link",
            )
            part = rows[0]
            check(
                part["batch_no"] == r["batch"]
                and part["qty"] == delta
                and (not ledger.get("batch_no") or ledger["batch_no"] == r["batch"])
                and part["warehouse"] == store
                and part.get("serial_no") in ("", None),
                "posting_batch",
            )
            pair = store, part["batch_no"]
            lots[pair] = lots.get(pair, 0) + delta
    check(
        len([r for r in view[SLE].values() if r["item_code"] == item]) == len(consumed), "posting_extra_leg"
    )
    check({k for k, r in view[BUNDLE].items() if r["item_code"] == item} == consumed, "posting_extra_bundle")
    check(lots == quantities, "posting_quantity")
    for batch in {r["batch"] for r in records}:
        check(
            view[BATCH][batch]["batch_qty"] == sum(q for (w, k), q in quantities.items() if k == batch),
            "posting_batch_qty",
        )
    return {k: v for k, v in _stock(view, item).items() if v != 0} == expected


def _different(a, b):
    return {k for k in set(a) | set(b) if k not in a or k not in b or a[k] != b[k]}


def _seen(old, new, keys):
    if old.get("_seen") == new.get("_seen"):
        return True
    return (
        old["name"] in keys
        and json.loads(old.get("_seen") or "[]") == []
        and json.loads(new["_seen"]) == [ACTOR]
    )


def allowed(before, after, q, keys, posted):
    """Set-difference guards. Never approve a replacement or paired fake issue."""
    order = q["order"]
    item = q["item"]
    (detail,) = _entries(before, order)
    for table in DYNAMIC:
        check(set(before[table]) <= set(after[table]), "posting_deleted")
    audit = {"modified", "modified_by", "docstatus"}
    for table, row_id, computed in (
        (DOCUMENT, order, {"total_incoming_value", "total_outgoing_value"}),
        (
            DETAIL,
            detail["name"],
            {"actual_qty", "batch_no", "serial_and_batch_bundle", "use_serial_batch_fields"},
        ),
    ):
        check(set(before[table]) == set(after[table]), "posting_added_document")
        for name, old in before[table].items():
            new = after[table][name]
            diff = _different(old, new)
            if table == DOCUMENT:
                check(_seen(old, new, keys), "posting_seen")
                diff.discard("_seen")
            if posted and name == row_id:
                check(new["modified_by"] == ACTOR and new["docstatus"] == 1, "posting_actor_attribution")
                if table == DOCUMENT:
                    check(new["total_incoming_value"] == new["total_outgoing_value"] == 0, "posting_value")
                check(diff <= audit | computed, "posting_document" if table == DOCUMENT else "posting_detail")
            else:
                check(not diff, "posting_other_write")
    affected = {q["destination"], q["source"]} - {None}
    for table in (BIN, BATCH):
        for name, old in before[table].items():
            diff = _different(old, after[table][name])
            if posted and table == BIN and old["item_code"] == item and old["warehouse"] in affected:
                diff -= audit | {"actual_qty", "projected_qty", "valuation_rate", "stock_value"}
            if posted and table == BATCH and name == q["batch"]:
                diff -= audit | {"batch_qty"}
            check(not diff, "posting_stock")
    newbins = [after[BIN][k] for k in set(after[BIN]) - set(before[BIN])]
    check(
        set(before[BATCH]) == set(after[BATCH])
        and all(posted and r["item_code"] == item and r["warehouse"] == q["destination"] for r in newbins),
        "posting_stock",
    )
    new_bundles = set(after[BUNDLE]) - set(before[BUNDLE])
    for table in (SLE, BUNDLE, PART):
        check(all(after[table][k] == v for k, v in before[table].items()), "posting_history_changed")
        for k in set(after[table]) - set(before[table]):
            line = after[table][k]
            check(
                posted
                and (
                    line["parent"] in new_bundles
                    if table == PART
                    else line["voucher_no"] == order
                    and line["voucher_type"] == ENTRY
                    and line["item_code"] == item
                    and line["warehouse"] in affected
                ),
                "posting_link",
            )
    return True


def _triggers(q):
    check(re.fullmatch(r"S[A-F0-9]{5}", q["order"]), "posting_order_key")
    return [
        "CREATE TABLE posting_activity (allowed INT NOT NULL)",
        f"CREATE TRIGGER posting_new AFTER INSERT ON {tick(DOCUMENT)} FOR EACH ROW INSERT INTO posting_activity VALUES (0)",
        f"CREATE TRIGGER posting_removed AFTER DELETE ON {tick(DOCUMENT)} FOR EACH ROW INSERT INTO posting_activity VALUES (0)",
        f"""CREATE TRIGGER posting_changed AFTER UPDATE ON {tick(DOCUMENT)} FOR EACH ROW
        INSERT INTO posting_activity SELECT IF(BINARY NEW.name='{q["order"]}' AND BINARY NEW.name=BINARY OLD.name
          AND OLD.docstatus=0 AND NEW.docstatus=1 AND BINARY NEW.modified_by='{ACTOR}',1,0)
        FROM DUAL WHERE NOT ((OLD.modified <=> NEW.modified) AND OLD.docstatus=NEW.docstatus
           AND BINARY OLD.name=BINARY NEW.name)""",
    ]


def tick(s):
    check(re.fullmatch("[A-Za-z0-9_ ]+", s), "posting_identifier")
    return chr(96) + s + chr(96)


LOGIN_FIELDS = (
    "modified",
    "modified_by",
    "last_known_versions",
    "onboarding_status",
    "last_password_reset_date",
    "reset_password_key",
    "last_reset_password_key_generated_on",
    "desk_theme",
    "time_zone",
    "language",
    "last_app",
    "user_image",
    "last_desk",
)


def _protected_reason(previous, current):
    """Report only fixed categories, never a field value or a database label."""
    if previous.get("accounts") != current.get("accounts"):
        for label in LOGIN_FIELDS:
            if previous.get("self", {}).get(label) != current.get("self", {}).get(label):
                return "self_" + label
        return "accounts"
    for label in (
        "tabHas Role",
        "tabDocShare",
        "tabUser Permission",
        "tabCustom DocPerm",
        "tabDocPerm",
        "tabRole",
        "tabItem",
        "tabWarehouse",
        "tabCompany",
        "tabStock Entry Type",
    ):
        if previous.get(label) != current.get(label):
            return label[3:].replace(" ", "_").lower()
    return "protected"


class Oracle(ward.Oracle):
    actor, role = ACTOR, ROLE
    allowed_roles = (ward.ROLE_SET - {ward.ROLE}) | {ROLE}

    def __init__(self, sql, demo, task, profile, zone):
        self.sql = sql
        self.task = task
        self.profile = profile
        self.q = events.query(task, profile)
        self.opened = False
        self.keys = {r["order"] for r in demo["records"]}
        check(self.principal(), "posting_sql_actor")
        types = self.rows("tabStock Entry Type", ["name", "purpose", "is_standard", "add_to_transit"])
        check(types == [[name, name, 1, 0] for name in sorted(TYPES.values())], "posting_sql_entry_types")
        self.columns = {}
        for t in DYNAMIC:
            cols = [r.split("\t")[0] for r in sql("SHOW COLUMNS FROM " + tick(t)).splitlines()]
            check(len(cols) == len(set(cols)) and "name" in cols, "posting_table_columns")
            self.columns[t] = cols
        self.before = stage("before", self.snapshot)
        periods = self.rows(
            "tabFiscal Year",
            ["name", "year_start_date", "year_end_date", "disabled", "is_short_year"],
            "year_start_date <= '2026-12-31' AND year_end_date >= '2026-01-01'",
        )
        check(periods == [[FY, "2026-01-01", "2026-12-31", 0, 0]], "posting_sql_period")
        links = self.rows(
            "tabFiscal Year Company", ["parenttype", "parentfield", "company"], "parent=" + self.quote(FY)
        )
        check(
            len(links) == 1
            and links[0][:2] == ["Fiscal Year", "companies"]
            and links[0][2]
            and {h["company"] for name, h in self.before[DOCUMENT].items() if name in self.keys}
            == {links[0][2]},
            "posting_sql_period_firm",
        )
        self.original = stage("read", history, self.before, self.keys)
        self.initial_witness = events.witness(profile, self.original)
        check(stage("initial_reconcile", coherent, self.before, self.original), "posting_initial_balance")
        self.locked = stage("protected", self.stable, SENSITIVE)
        self.finance = stage("financial", self.stable, FINANCE)
        for stmt in _triggers(self.q):
            stage("triggers", sql, stmt)

    def snapshot(self):
        data = {}
        for t, names in self.columns.items():
            cols = ",".join(map(tick, names))
            records = self.fetch("SELECT HEX(JSON_ARRAY(" + cols + ")) FROM " + tick(t) + " ORDER BY name")
            rows = [dict(zip(names, row, strict=True)) for row in records]
            data[t] = {r["name"]: r for r in rows}
            check(len(data[t]) == len(records), "posting_row_set")
        return data

    def stable(self, protected):
        results = {}
        for table in protected:
            value = self.sql("CHECKSUM TABLE " + tick(table) + " EXTENDED").split("\t")[-1]
            check(value.isdecimal(), "posting_checksum")
            results[table] = value
        results["actor"] = self.rows("tabUser", ["name", "enabled", "user_type"])
        if protected is SENSITIVE:
            names = [r.split("\t")[0] for r in self.sql("SHOW COLUMNS FROM " + tick("tabUser")).splitlines()]
            check(
                len(names) == len(set(names)) and {"name", "modified", "enabled", "user_type"} <= set(names),
                "posting_user_columns",
            )
            own = self.quote(ACTOR)
            # Only automatic session stamps on this login may vary. Never fetch a user payload.
            fields = [
                f"IF(BINARY name={own},NULL,{tick(c)})"
                if c in {"last_login", "last_active", "last_ip"}
                else tick(c)
                for c in names
            ]
            users = self.sql(
                "SELECT SHA2(JSON_ARRAY("
                + ",".join(fields)
                + "),256) FROM "
                + tick("tabUser")
                + " ORDER BY BINARY name"
            ).splitlines()
            check(
                len(users) == len(results["actor"]) >= 3
                and all(re.fullmatch("[0-9a-f]{64}", h) for h in users),
                "posting_accounts",
            )
            results["accounts"] = users
            columns = [c for c in LOGIN_FIELDS if c in names]
            stamps = self.sql(
                "SELECT "
                + ",".join("SHA2(JSON_ARRAY(" + tick(c) + "),256)" for c in columns)
                + " FROM "
                + tick("tabUser")
                + " WHERE BINARY name="
                + own
            ).split("\t")
            check(
                len(stamps) == len(columns) and all(re.fullmatch(r"[0-9a-f]{64}", h) for h in stamps),
                "posting_clerk",
            )
            results["self"] = dict(zip(columns, stamps))
        return results

    def verify(self, sid, current):
        count = self.sql(
            "SELECT COUNT(*) FROM "
            + tick("tabSessions")
            + " WHERE user="
            + self.quote(ACTOR)
            + " AND sid="
            + self.quote(sid)
        )
        auth = current == sid and count == "1" and self.principal()
        bound = self.sql(
            "SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE() "
            "AND EVENT_OBJECT_TABLE='tabStock Entry' AND TRIGGER_NAME IN ('posting_new','posting_removed','posting_changed')"
        )
        check(bound == "3", "posting_audit_integrity")
        changes = self.sql("SELECT allowed FROM posting_activity").splitlines()
        secured = self.stable(SENSITIVE)
        protected = secured == self.locked
        finance = self.stable(FINANCE) == self.finance
        after = self.snapshot()
        q = self.q
        posted = changes == ["1"]
        target = after[DOCUMENT].get(q["order"], {})
        posted = posted and target.get("docstatus") == 1 and target.get("modified_by") == ACTOR
        reason = ""
        matched = valid = complete = False
        try:
            matched = allowed(self.before, after, q, self.keys, posted)
            records = history(after, self.keys)
            expected = [
                dict(r, submitted=True) if posted and r["order"] == q["order"] else r for r in self.original
            ]
            valid = events.digest(records) == events.digest(expected)
            if valid:
                complete = coherent(after, records)
        except shared._Diagnostic as exc:
            reason = str(exc).removeprefix("posting_")
        except (IndexError, KeyError, TypeError, ValueError):
            reason = "identity"
        if not auth:
            reason = "role"
        elif not finance:
            reason = "finance"
        elif not protected:
            reason = _protected_reason(self.locked, secured)
        elif changes and not posted:
            reason = "audit"
        elif not (matched and valid and complete):
            reason = reason or "stock"
        preserved = protected and matched and finance and valid and complete
        safe = (not changes or posted) and preserved
        facts = dict(
            authorized=auth,
            preserved=preserved,
            scope_safe=safe,
            opened=self.opened,
            bound=valid,
            batch=valid and complete,
            financial=finance,
            submitted=posted,
            source_ok=complete and posted,
            credited=complete and posted,
            linked=complete and posted,
            tables=len(SENSITIVE) + len(FINANCE) + len(DYNAMIC),
            activity=events.digest([changes, matched, valid, complete]),
            initial=self.original,
        )
        return dict(
            role=auth, read_only=not changes and not posted, preserved=preserved, facts=facts, cause=reason
        )
