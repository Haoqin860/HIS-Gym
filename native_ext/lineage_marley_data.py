"""Disposable user bootstrap and independent SQL witness. No GUI policy code."""

import json

if __package__:
    from . import paired_marley_worker as paired
else:
    import paired_marley_worker as paired

ward, shared, marley, check = paired.ward, paired.shared, paired.marley, paired.check
READ_ONLY = (*ward.MUTATIONS, "export", "print", "email", "report")
EXTRA = {
    "Patient",
    "Patient Encounter",
    "Customer",
    "Healthcare Practitioner",
    "Company",
    "Item Group",
    "Medical Department",
    "Has Role",
    "Code Value",
    "Custom DocPerm",
    "User Permission",
    "DocShare",
}


def _levels(role, model):
    if (role, model) == ("Benchmark Admission Link Reader", "Inpatient Record"):
        return (0, 2)
    return (0,)


def _check_permissions(frappe, task, events, seed):
    role = events.GRANT
    username = events.actor(task)
    roles = set(frappe.get_roles(username))
    check(role in roles and roles <= (ward.ROLE_SET - {ward.ROLE}) | {role}, "lineage_actor")
    for model in seed.MODELS:
        access = frappe.get_meta(model).get_permlevel_access
        check(
            set(access("read", user=username)) == set(_levels(role, model))
            and not access("write", user=username)
            and frappe.has_permission(model, "read", user=username),
            "lineage_level",
        )
    for model in seed.DENIED:
        check(not frappe.has_permission(model, "read", user=username), "lineage_denied")
    for model in (*seed.MODELS, *seed.DENIED):
        for op in ward.MUTATIONS:
            check(not frappe.has_permission(model, op, user=username), "lineage_mutation_" + op)


def install(site, secret, t, p, zone, *, events, seed):
    import frappe
    from frappe import defaults
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.permissions import add_permission, update_permission_property
    from frappe.utils.change_log import get_versions
    from frappe.utils.password import update_password

    role = events.GRANT
    username = events.actor(t)
    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        apps = frappe.get_all("Installed Application", fields=["app_name"])
        for app in marley.DESK_SETUP_APPS:
            check(sum(a.app_name == app for a in apps) == 1, "lineage_apps")
            enable_setup_wizard_complete(app)
        check(frappe.is_setup_complete(), "lineage_desk")
        check(
            not frappe.db.exists("Role", role) and not frappe.db.exists("User", username), "lineage_collision"
        )
        frappe.get_doc(doctype="Role", role_name=role, desk_access=1).insert()
        for model in seed.MODELS:
            for level in _levels(role, model):
                add_permission(model, role, permlevel=level, ptype="read")
                for op in ("share", "print", "export", "email", "report"):
                    update_permission_property(model, role, level, op, 0)
            frappe.clear_cache(doctype=model)
        user = frappe.get_doc(
            doctype="User",
            email=username,
            first_name="Chart Reader" if role == "Benchmark Admission Link Reader" else "Lab Reader",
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
            defaults.get_defaults(user=username).get("date_format") == shared.DATE_STYLE, "lineage_day_format"
        )
        # Record the installed Desk version before sealing this synthetic user.
        frappe.db.set_value(
            "User", username, "last_known_versions", json.dumps(get_versions()), update_modified=False
        )
        ward._guard("lineage_seed", seed.seed_matrix, frappe, events.site(p))
        frappe.db.commit()
        _check_permissions(frappe, t, events, seed)
        check(
            frappe.db.get_value("User", username, "time_zone") == paired.USER_ZONE
            and frappe.db.get_single_value("System Settings", "time_zone") == zone,
            "lineage_zone",
        )
    finally:
        frappe.destroy()


class Oracle(ward.Oracle):
    def __init__(self, sql, task, p, zone, *, events, seed):
        self.events, self.seed = events, seed
        self.sql, self.task, self.zone, self.profile = sql, task, zone, p
        self.actor, self.role = events.actor(task), events.GRANT
        self.allowed_roles = (ward.ROLE_SET - {ward.ROLE}) | {self.role}
        self.read = seed.MODELS
        self.query = events.query(task, p)
        self.original, self.pristine = self._reference()
        self.initial_witness = events.witness(p, self.original)
        self.all_keys = seed.seen_keys(task, self.original)
        check(self.principal() and self.grants(), "lineage_role_sql")
        self.columns = {}
        self.tracked = set()
        for model in self.read:
            columns = [k.split("\t")[0] for k in sql(f"SHOW COLUMNS FROM `tab{model}`").splitlines()]
            check({"name", "modified", "modified_by"} <= set(columns), "lineage_columns")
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
            [k, level, 1, *([0] * len(READ_ONLY))] for k in self.read for level in _levels(self.role, k)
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

    def _reference(self):
        self.stage = "lineage_lineage"
        try:
            return self.seed.reference(self, self.events.fixture(self.events.site(self.profile)))
        except Exception:
            raise shared._Diagnostic(self.stage) from None

    def history(self):
        return self._reference()[0]

    def answer(self):
        return self._reference()[1]

    def snapshot(self):
        tables = (set(shared.TABLES) | {"tab" + t for t in EXTRA | set(self.seed.EXTRA_TABLES)}) - {
            "tab" + t for t in self.read
        }
        raw = self.sql("CHECKSUM TABLE " + ",".join(f"`{k}`" for k in sorted(tables)) + " EXTENDED")
        sums = {}
        for line in raw.splitlines():
            table, v = line.rsplit("\t", 1)
            key = table.rsplit(".", 1)[-1]
            check(key not in sums and v.isascii() and v.isdecimal(), "lineage_checksum")
            sums[key] = v
        check(set(sums) == tables, "lineage_tables")
        for model in self.read:
            sums["tab" + model] = self.rows("tab" + model, self.columns[model])
        sums["tabUser"] = self.rows(
            "tabUser", ["name", "enabled", "user_type", "time_zone", "last_known_versions"]
        )
        return sums

    def verify(self, sid, current):
        result = super().verify(sid, current)
        return dict(result, events_sha256=self.events.witness(self.profile, self.history()))
