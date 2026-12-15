"""Read a device's local day and time in native Vital Signs with the clinic Physician."""

import sys

if __package__:
    from . import observation_events as events
    from . import visit_marley_worker as visit
else:
    import observation_events as events
    import visit_marley_worker as visit

clinic, shared, check, guard = visit.clinic, visit.shared, visit.check, visit.guard
ACTOR, DATE_STYLE, ZONE = visit.ACTOR, visit.DATE_STYLE, "Asia/Shanghai"
ROLE = clinic.role_for(visit.COUNTS)
check(
    ROLE == "Physician" and clinic.VITAL == events.VITAL and clinic.UNITS == events.UNITS, "observation_role"
)


def fixture(profile):
    plan = events.events(profile)
    rows = []
    for item in plan:
        day, clock = item["stamp"].split(" ")
        measures = {k: (None if item[k] is None else item[k] + " " + u) for k, u in clinic.UNITS.items()}
        rows.append(
            dict(
                code=item["visit"],
                patient=item["patient"],
                day=day,
                clock=clock,
                state=int(item["completed"]),
                **measures,
            )
        )
    return dict(display=plan[0]["name"], birthdays={r["patient"]: r["dob"] for r in plan}, rows=rows)


def install(site, secret, task, cohort, profile):
    # Independent clone. Never add a privilege to the stock Physician or
    # borrow permission from Nursing User. The native site clock is unchanged.
    import frappe
    from frappe import defaults
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.utils.password import update_password

    check(task == events.VITAL and cohort == fixture(profile), "observation_seed")
    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        zone = frappe.db.get_single_value("System Settings", "time_zone")
        for app in clinic.marley.DESK_SETUP_APPS:
            enable_setup_wizard_complete(app)
        check(zone and frappe.is_setup_complete(), "observation_setup")
        check(frappe.db.exists("Role", ROLE) and not frappe.db.exists("User", ACTOR), "observation_actor")
        for table in ("DocPerm", "Custom DocPerm"):
            frappe.db.set_value(
                table, {"role": ROLE}, dict.fromkeys(clinic.RESTRICT, 0), update_modified=False
            )
        frappe.clear_cache()
        frappe.get_doc(
            doctype="User",
            email=ACTOR,
            first_name="Synthetic Clinic Reader",
            language="en",
            user_type="System User",
            time_zone=ZONE,
            send_welcome_email=0,
            enabled=1,
            roles=[{"role": ROLE}],
        ).insert()
        update_password(ACTOR, secret, logout_all_sessions=False)
        defaults.set_user_default("date_format", DATE_STYLE, user=ACTOR)
        check(defaults.get_defaults(user=ACTOR).get("date_format") == DATE_STYLE, "observation_format")
        guard("observation_insert", clinic._seed, frappe, task, cohort)
        frappe.db.commit()
        roles = set(frappe.get_roles(ACTOR))
        check(
            ROLE in roles
            and roles <= clinic._allowed(ROLE)
            and frappe.db.get_single_value("System Settings", "time_zone") == zone
            and frappe.db.get_value("User", ACTOR, "time_zone") == ZONE,
            "observation_identity",
        )
        check(frappe.has_permission(clinic.SIGNS, "read", user=ACTOR), "observation_no_read")
        for model in (
            clinic.ENCOUNTER,
            clinic.SIGNS,
            "Patient",
            "Medical Department",
            "Healthcare Practitioner",
        ):
            check(
                not any(frappe.has_permission(model, op, user=ACTOR) for op in clinic.RESTRICT)
                and not frappe.get_meta(model).get_permlevel_access("write", user=ACTOR),
                "observation_no_writes",
            )
    finally:
        frappe.destroy()


def _observed(projection):
    records = []
    for r in projection["rows"]:
        check(type(r["state"]) is int and r["state"] in (0, 1), "observation_state")
        measures = {k: (None if r[k] is None else clinic._measure(k, r[k])["value"]) for k in clinic.MEASURES}
        records.append(
            dict(
                visit=r["code"],
                patient=r["patient"],
                dob=projection["birthdays"][r["patient"]],
                name=projection["display"],
                completed=r["state"] == 1,
                stamp=r["day"] + " " + r["clock"],
                **measures,
            )
        )
    return records


class Oracle(clinic.Oracle):
    def __init__(self, sql, task, profile, cohort):
        self.profile, self.task, self.sql = profile, task, sql
        self.query, self.model, self.actor, self.role, self.offset = (
            events.query(task, profile),
            clinic.SIGNS,
            ACTOR,
            ROLE,
            480,
        )
        self.original = guard("observation_sql_projection", self.project)
        check(self.original == cohort and self.principal() and self.restricted(), "observation_initial")
        self.scope = {"Patient": set(cohort["birthdays"]), self.model: {r["code"] for r in cohort["rows"]}}
        self.columns = {}
        for name in ("Patient", clinic.ENCOUNTER, clinic.SIGNS):
            fields = [row.split("\t", 1)[0] for row in sql(f"SHOW COLUMNS FROM `tab{name}`").splitlines()]
            check({"name", "modified", "modified_by"} <= set(fields), "observation_columns")
            self.columns[name] = fields
        self.before, self.seen = guard("observation_snapshot", self.snapshot)
        guard("observation_sql_answer", self.answer, self.original)
        self.initial_witness = self.current_witness

    def principal(self):
        pref = self.rows(
            "tabDefaultValue", ["defvalue"], "defkey='date_format' AND parent=" + self.quote(self.actor)
        )
        tz = self.rows("tabUser", ["time_zone"], "name=" + self.quote(self.actor))
        return self.role == ROLE and super().principal() and pref == [[DATE_STYLE]] and tz == [[ZONE]]

    def project(self):
        data = super().project()
        people = self.rows(
            "tabPatient", ["name", "dob", "status"], "patient_name=" + self.quote(data["display"])
        )
        births = {k: dob for k, dob, state in people if state == "Active"}
        check(
            len(people) == len(births) == len(set(births.values())) == 2
            and set(births) == {r["patient"] for r in data["rows"]},
            "observation_links",
        )
        data["birthdays"] = births
        check(
            self.sql("SELECT COUNT(*) FROM `tabVital Signs` WHERE MICROSECOND(signs_time)=0") == "6",
            "observation_time_precision",
        )
        self.current_witness = events.witness(self.profile, _observed(data))
        return data

    def verify(self, sid, current):
        checked = super().verify(sid, current)
        return dict(checked, events_sha256=self.current_witness)


_FILTER = clinic._VITAL_FILTER.replace("[EM][A-F0-9]{7}", "EV[A-F0-9]{8}")
check(_FILTER != clinic._VITAL_FILTER, "observation_filter_binding")


class Desk(visit.Desk):
    def __init__(self, browser, task, query, fmt, offset):
        check(task == clinic.VITAL and fmt == DATE_STYLE and offset == 0, "observation_desk")
        super().__init__(browser, task, query, fmt, 480)

    def stable(self, key, script, *args, size=None):
        if script == clinic._VITAL_FILTER:
            script = _FILTER
        return super().stable(key, script, *args, size=size)

    def field(self, route, key):
        if key in ("visit", "patient"):
            return (yield from super().field(route, key))
        return (yield from clinic.Desk.field(self, route, key))

    def reference(self):
        q = self.query
        for route in self.routes:
            row = yield from self.open_row(route)
            if row is None:
                continue
            label = row["state"] or (yield from self.field(route, "state"))
            if not clinic._submitted(label):
                yield self.breadcrumb(self.base)
                continue
            code = (
                visit._key("visit", row["visit"]) if row["visit"] else (yield from self.field(route, "visit"))
            )
            check(route == self.base + "/" + code, "observation_code")
            if code != q["target"]:
                yield self.breadcrumb(self.base)
                continue
            patient = yield from self.field(route, "patient")
            day = yield from self.field(route, "day")
            clock = yield from self.field(route, "clock")
            check(day == q["day"], "observation_day")
            values, missing, uncertain = {}, {}, {}
            for key in clinic.MEASURES:
                item = yield from self.field(route, key)
                if isinstance(item, clinic._Unshown):
                    uncertain[key] = item.reason
                elif item is None:
                    missing[key] = True
                else:
                    values[key] = item
            if uncertain:
                check(len(uncertain) == 1, "observation_unknown")
                key, reason = next(iter(uncertain.items()))
                yield from self.confirm_empty(key, reason, code)
                missing[key] = True
            yield dict(
                record=dict(
                    patient_identifier=patient,
                    measurement_time_UTC=clinic._utc(day, clock, self.offset),
                    values=values,
                    missing=sorted(missing),
                )
            )
            return
        raise shared._Diagnostic("observation_entry")


def _entry(*args):
    try:
        visit._serve(*args, extension=sys.modules[__name__])
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    visit.marley._run_native = _entry
    visit.marley._worker()
