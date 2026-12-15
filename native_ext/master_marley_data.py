"""Disposable user bootstrap and independent SQL witness. No GUI policy code."""

import json

if __package__:
    from . import master_events as events
    from . import master_marley_seed as seed
    from . import master_marley_sql as projection
    from . import paired_marley_worker as paired
else:
    import master_events as events
    import master_marley_seed as seed
    import master_marley_sql as projection
    import paired_marley_worker as paired

ward, shared, marley, check = paired.ward, paired.shared, paired.marley, paired.check
READ_ONLY = (*ward.MUTATIONS, "export", "print", "email", "report")
EXTRA = {
    "Patient",
    "Vital Signs",
    "Lab Test",
    "Supplier",
    "Supplier Group",
    "Company",
    "Item Group",
    "Price List",
    "UOM",
    "Medication",
    "Medication Class",
    "Medication Linked Item",
    "Item",
    "UOM Conversion Detail",
    "Healthcare Service Unit",
    "Healthcare Service Unit Type",
    "Purchase Order",
    "Purchase Order Item",
    "Inpatient Occupancy",
    "Has Role",
    "Custom DocPerm",
}


def actor(t):
    return "catalog-" + events.ROLES[t].replace("_", "-") + "@example.invalid"


def _check_permissions(frappe, task):
    role = events.GRANT[task]
    username = actor(task)
    roles = set(frappe.get_roles(username))
    check(role in roles and roles <= (ward.ROLE_SET - {ward.ROLE}) | {role}, "master_actor")
    for model in seed.READ[task]:
        access = frappe.get_meta(model).get_permlevel_access
        check(
            set(access("read", user=username)) == {0}
            and not access("write", user=username)
            and frappe.has_permission(model, "read", user=username),
            "master_level",
        )
    for model in seed.DENIED:
        check(not frappe.has_permission(model, "read", user=username), "master_denied")
    for model in (*seed.READ[task], *seed.DENIED):
        for op in ward.MUTATIONS:
            check(not frappe.has_permission(model, op, user=username), "master_mutation_" + op)


def _deny_inherited_share(frappe, model, update):
    # The built-in Desk User can share Item even with a read-only custom role.
    # Limit the *disposable* site to the predeclared read-only contract. Only
    # touch an existing grant. No DocPerm creation or grant of extra rights.
    if model != seed.ITEM:
        return
    filters = dict(parent=model, role="Desk User", permlevel=0, if_owner=0)
    rows = frappe.get_all("Custom DocPerm", filters=filters, fields=["name", "share"])
    check(len(rows) <= 1, "master_desk_item_perm")
    if rows and rows[0]["share"]:
        update(model, "Desk User", 0, "share", 0)
        check(not frappe.db.get_value("Custom DocPerm", rows[0]["name"], "share"), "master_inherited_share")


def install(site, secret, t, p, zone):
    import frappe
    from frappe import defaults
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.permissions import add_permission, update_permission_property
    from frappe.utils.change_log import get_versions
    from frappe.utils.password import update_password

    role = events.GRANT[t]
    username = actor(t)
    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        apps = frappe.get_all("Installed Application", fields=["app_name"])
        for app in marley.DESK_SETUP_APPS:
            check(sum(a.app_name == app for a in apps) == 1, "master_apps")
            enable_setup_wizard_complete(app)
        check(frappe.is_setup_complete(), "master_desk")
        check(
            not frappe.db.exists("Role", role) and not frappe.db.exists("User", username), "master_collision"
        )
        frappe.get_doc(doctype="Role", role_name=role, desk_access=1).insert()
        for model in seed.READ[t]:
            add_permission(model, role, permlevel=0, ptype="read")
            for op in ("share", "print", "export", "email", "report"):
                update_permission_property(model, role, 0, op, 0)
            _deny_inherited_share(frappe, model, update_permission_property)
            frappe.clear_cache(doctype=model)
        user = frappe.get_doc(
            doctype="User",
            email=username,
            first_name="Directory Reader",
            language="en",
            user_type="System User",
            time_zone=paired.USER_ZONE,
            enabled=1,
            send_welcome_email=0,
            roles=[{"role": role}],
        )
        user.insert()
        update_password(username, secret, logout_all_sessions=False)
        defaults.set_user_default("date_format", shared.DATE_STYLE, user=username)
        check(
            defaults.get_defaults(user=username).get("date_format") == shared.DATE_STYLE, "master_day_format"
        )
        # Record the installed Desk version before sealing this synthetic user.
        frappe.db.set_value(
            "User", username, "last_known_versions", json.dumps(get_versions()), update_modified=False
        )
        setup = {
            events.RESOURCE: seed._resource,
            events.BED: seed._directory,
            events.SUPPLIER: seed._directory,
            events.DRUG: seed._drug,
        }[t]
        ward._guard("master_seed_" + events.SLUG[t], setup, frappe, events.site(p))
        frappe.db.commit()
        _check_permissions(frappe, t)
        check(
            frappe.db.get_value("User", username, "time_zone") == paired.USER_ZONE
            and frappe.db.get_single_value("System Settings", "time_zone") == zone,
            "master_zone",
        )
    finally:
        frappe.destroy()


def seen_keys(t, rows):
    if t == events.BED:
        return {
            seed.UNIT: {r[k] for k in ("bed", "ward") for r in rows},
            seed.KIND: {r["unit_type"] for r in rows},
            seed.ITEM: {r["service"] for r in rows},
        }
    if t == events.SUPPLIER:
        return {seed.SUP: {r["supplier"] for r in rows}, seed.GROUP: {r["group"] for r in rows}}
    if t == events.RESOURCE:
        return {seed.UNIT: {r["resource"] for r in rows}, seed.KIND: {r["type"] for r in rows}}
    if t == events.DRUG:
        return {
            seed.MED: {r["definition"] for r in rows},
            seed.ITEM: {x["code"] for r in rows for x in r["products"]},
        }
    raise ValueError("master_role")


class Oracle(ward.Oracle):
    def __init__(self, sql, task, p, zone):
        self.sql, self.task, self.zone, self.profile = sql, task, zone, p
        self.actor, self.role = actor(task), events.GRANT[task]
        self.allowed_roles = (ward.ROLE_SET - {ward.ROLE}) | {self.role}
        self.read = seed.READ[task]
        self.query = events.query(task, p)
        self.original = self.history()
        self.initial_witness = events.witness(task, p, self.original)
        self.pristine = self.answer()
        self.all_keys = seen_keys(task, self.original)
        check(self.principal() and self.grants(), "master_role_sql")
        self.columns = {}
        self.tracked = set()
        for model in self.read:
            columns = [k.split("\t")[0] for k in sql(f"SHOW COLUMNS FROM `tab{model}`").splitlines()]
            check({"name", "modified", "modified_by"} <= set(columns), "master_columns")
            self.columns[model] = [k for k in columns if k != "_seen"]
            if "_seen" in columns:
                self.tracked.add(model)
        self.receipts = self.seen()
        self.before = self.snapshot()

    def principal(self):
        return (
            super().principal()
            and paired._site_zone(self.sql) == self.zone
            and self.rows("tabUser", ["time_zone"], "name=" + self.quote(self.actor)) == [[paired.USER_ZONE]]
        )

    def grants(self):
        where = "role=" + self.quote(self.role)
        rows = self.rows("tabCustom DocPerm", ["parent", "permlevel", "read", *READ_ONLY], where)
        return sorted(rows) == sorted(
            [k, 0, 1, *([0] * len(READ_ONLY))] for k in self.read
        ) and not self.rows("tabDocPerm", ["name"], where)

    def seen(self):
        return {(m, k): v for m in self.tracked for k, v in self.rows("tab" + m, ["name", "_seen"])}

    def seen_ok(self):
        after = self.seen()
        if after.keys() != self.receipts.keys():
            return False
        for pair, value in after.items():
            before = self.receipts[pair]
            if before == value:
                continue
            model, key = pair
            if (
                key not in self.all_keys[model]
                or json.loads(before or "[]") != []
                or json.loads(value or "[]") != [self.actor]
            ):
                return False
        return True

    def history(self):
        self.stage = "master_sql_" + events.SLUG[self.task]
        try:
            return projection.directory_rows(self, self.task, self.profile)
        except Exception:
            raise shared._Diagnostic(self.stage) from None

    def answer(self):
        matches = [r for r in self.history() if r[events.PRIMARY[self.task]] == self.query["target"]]
        check(len(matches) == 1, "master_unique_target")
        return matches[0]

    def snapshot(self):
        tables = (set(shared.TABLES) | {"tab" + t for t in EXTRA}) - {"tab" + t for t in self.read}
        raw = self.sql("CHECKSUM TABLE " + ",".join(f"`{k}`" for k in sorted(tables)) + " EXTENDED")
        sums = {}
        for line in raw.splitlines():
            table, v = line.rsplit("\t", 1)
            key = table.rsplit(".", 1)[-1]
            check(key not in sums and v.isascii() and v.isdecimal(), "master_checksum")
            sums[key] = v
        check(set(sums) == tables, "master_tables")
        for model in self.read:
            sums["tab" + model] = self.rows("tab" + model, self.columns[model])
        sums["tabUser"] = self.rows(
            "tabUser", ["name", "enabled", "user_type", "time_zone", "last_known_versions"]
        )
        return sums

    def verify(self, sid, current):
        result = super().verify(sid, current)
        return dict(result, events_sha256=events.witness(self.task, self.profile, self.history()))
