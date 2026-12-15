"""Synthetic preparation and independent SQL observation. Never consulted by the click policy."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

if __package__:
    from . import occupancy_events as events
    from . import ward_marley_worker as ward
else:
    import occupancy_events as events
    import ward_marley_worker as ward

shared, marley, check = ward.shared, ward.marley, ward.check
ROLE = "Nursing User"
ACTOR = "nursing-handoff@example.invalid"
STAY, BED, MOVE, PT = (
    "tabInpatient Record",
    "tabHealthcare Service Unit",
    "tabInpatient Occupancy",
    "tabPatient",
)
KIND = "tabHealthcare Service Unit Type"
ALLOWED = (ward.ROLE_SET - {ward.ROLE}) | {ROLE}
TABLES = {"order": STAY, "bed": BED, "history": MOVE, "patient": PT}


def seed(frappe, data):
    companies = frappe.get_all("Company", fields=["name"], order_by="name asc", limit_page_length=1)
    check(companies, "occupancy_company")
    company = companies[0]["name"]

    def put(model, key, **row):
        check(not frappe.db.exists(model, key), "occupancy_collision")
        frappe.get_doc(dict(doctype=model, name=key, **row)).db_insert()

    put(
        KIND[3:],
        data["kind"],
        service_unit_type=data["kind"],
        allow_appointments=0,
        inpatient_occupancy=1,
        is_billable=0,
        disabled=0,
    )
    for person in data["patients"]:
        name, title = person["name"], person["title"]
        put("Customer", "C" + name, customer_name=title, customer_type="Individual")
        put(
            "Patient",
            name,
            first_name=title,
            patient_name=title,
            sex="Female",
            customer="C" + name,
            status="Active",
            inpatient_status=person["state"],
            inpatient_record=person["active"],
        )
    for key in data["wards"]:
        put(
            ward.BED,
            key,
            healthcare_service_unit_name=key,
            is_group=1,
            company=company,
            parent_healthcare_service_unit=None,
            inpatient_occupancy=0,
            occupancy_status="Vacant",
        )
    for room in data["beds"]:
        put(
            ward.BED,
            room["name"],
            healthcare_service_unit_name=room["name"],
            company=company,
            is_group=0,
            parent_healthcare_service_unit=room["ward"],
            inpatient_occupancy=1,
            occupancy_status=room["state"],
            service_unit_type=data["kind"],
        )
    for stay in data["stays"]:
        put(
            ward.STAY,
            stay["name"],
            patient=stay["patient"],
            patient_name=stay["title"],
            company=company,
            gender="Female",
            scheduled_date=stay["scheduled"],
            status=stay["status"],
            admission_service_unit_type=data["kind"],
            admitted_datetime=stay["admitted"],
            discharge_datetime=stay["discharged"],
        )
    for row in data["history"]:
        put(
            ward.MOVEMENT,
            row["name"],
            parent=row["stay"],
            parenttype=ward.STAY,
            parentfield=ward.CHILD,
            idx=row["ordinal"],
            service_unit=row["bed"],
            check_in=row["start"],
            check_out=row["end"],
            left=row["left"],
        )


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
            "occupancy_actor",
        )
        frappe.get_doc(
            doctype="User",
            email=ACTOR,
            first_name="Nurse Review",
            language="en",
            user_type="System User",
            time_zone=zone,
            enabled=1,
            send_welcome_email=0,
            roles=[{"role": ROLE}],
        ).insert()
        update_password(ACTOR, secret, logout_all_sessions=False)
        defaults.set_user_default("date_format", shared.DATE_STYLE, user=ACTOR)
        ward._guard("occupancy_fixture", seed, frappe, data)
        frappe.db.commit()
        roles = set(frappe.get_roles(ACTOR))
        check(ROLE in roles and roles <= ALLOWED, "occupancy_membership")
        check(frappe.db.get_value("User", ACTOR, "time_zone") == zone, "occupancy_user_clock")
        check(
            all(frappe.has_permission(ward.STAY, op, user=ACTOR) for op in ("read", "write"))
            and frappe.has_permission(ward.BED, "read", user=ACTOR)
            and not frappe.has_permission(ward.BED, "write", user=ACTOR),
            "occupancy_grants",
        )
        return zone
    finally:
        frappe.destroy()


def audit_ok(labels, admission, changed):
    """The native transfer closes an occupancy, saves, then appends and saves again."""
    if not changed:
        return labels == []
    count = {k: labels.count(k) for k in labels}
    if admission:
        return count == {"order": 1, "start": 1, "bed": 1, "patient": 1}
    return count == {"order": 2, "end": 1, "release": 1, "start": 1, "bed": 1} and labels.index(
        "end"
    ) < labels.index("start")


def _equal(fields):
    return " AND ".join(f"(BINARY OLD.`{f}` <=> BINARY NEW.`{f}`)" for f in sorted(fields)) or "1"


def _changed(table, columns, target, old):
    """Return an exact allowed transition, or an explicit denial for every other business write."""
    admit = target["task"] == events.ADMIT
    label = next(k for k, v in TABLES.items() if v == table)
    for value in (
        target["stay"],
        target["patient"],
        target["bed"],
        target["origin"] or "NONE",
        old or "NONE",
    ):
        check(re.fullmatch("[A-Z0-9-]+", value), "occupancy_keys")
    fields = set(columns) - {"_seen"}
    check(
        {"modified", "modified_by", "name"} <= fields
        and all(re.fullmatch("[a-zA-Z0-9_]+", x) for x in fields),
        "occupancy_columns",
    )
    meta = {"modified", "modified_by"}
    ins = final = "'other_record'"
    test = f"BINARY NEW.modified_by='{ACTOR}' AND NEW.modified IS NOT NULL"
    stay, patient, bed = target["stay"], target["patient"], target["bed"]
    if table == STAY:
        stable = fields - meta - ({"status", "admitted_datetime"} if admit else set())
        only = (
            "OLD.status='Admission Scheduled' AND NEW.status='Admitted' AND OLD.admitted_datetime IS NULL AND NEW.admitted_datetime IS NOT NULL"
            if admit
            else "OLD.status='Admitted'"
        )
        final = (
            f"IF({test} AND BINARY OLD.name='{stay}' AND {only} AND {_equal(stable)},'order','order_changed')"
        )
    elif table == PT and admit:
        only = "OLD.inpatient_status='Admission Scheduled' AND NEW.inpatient_status='Admitted'"
        stable = fields - meta - {"inpatient_status"}
        final = f"IF({test} AND BINARY OLD.name='{patient}' AND {only} AND {_equal(stable)},'patient','patient_changed')"
    elif table == BED:
        stable = fields - meta - {"occupancy_status"}
        origin = target["origin"] or "NONE"
        final = f"""CASE WHEN NOT ({test} AND {_equal(stable)}) THEN 'bed_changed'
            WHEN BINARY OLD.name='{bed}' AND OLD.occupancy_status='Vacant' AND NEW.occupancy_status='Occupied' THEN 'bed'
            WHEN {int(not admit)} AND BINARY OLD.name='{origin}' AND OLD.occupancy_status='Occupied' AND NEW.occupancy_status='Vacant' THEN 'release'
            ELSE 'bed_changed' END"""
    elif table == MOVE:
        rank = 1 if admit else 3
        ins = f"""IF({test} AND BINARY NEW.owner='{ACTOR}' AND NEW.creation IS NOT NULL
            AND NEW.parenttype='Inpatient Record' AND NEW.parentfield='inpatient_occupancies'
            AND BINARY NEW.parent='{stay}' AND NEW.idx={rank} AND BINARY NEW.service_unit='{bed}'
            AND NEW.check_in IS NOT NULL AND NEW.check_out IS NULL AND NEW.`left`=0
            AND NEW.docstatus=0 AND COALESCE(NEW.invoiced,0)=0,'start','new_row')"""
        if not admit:
            # A Frappe parent save may refresh only the metadata of existing child rows.
            stable = fields - meta - {"left", "check_out"}
            final = f"""CASE
               WHEN {test} AND BINARY OLD.name='{old}' AND {_equal(stable)}
                    AND OLD.`left`=0 AND NEW.`left`=1 AND OLD.check_out IS NULL AND NEW.check_out IS NOT NULL THEN 'end'
               WHEN {test} AND BINARY OLD.parent='{stay}' AND {_equal(fields - meta)} THEN 'meta'
               ELSE 'history_changed' END"""
    prefix = "CREATE TRIGGER oc_" + label
    write = " FOR EACH ROW INSERT INTO nursing_audit(kind) "
    return [
        prefix + f"_del AFTER DELETE ON `{table}`" + write + "VALUES ('deleted')",
        prefix + f"_ins AFTER INSERT ON `{table}`" + write + f"VALUES ({ins})",
        prefix
        + f"_upd AFTER UPDATE ON `{table}`"
        + write
        + f"SELECT {final} FROM DUAL WHERE NOT ({_equal(fields)})",
    ]


def reason(steps, issue):
    if issue:
        return issue
    for item in steps:
        if item in ("bed_changed", "order_changed", "patient_changed", "history_changed"):
            return item.split("_")[0]
        if item in ("other_record", "new_row", "deleted"):
            return "other_record" if item == "deleted" else item
    return "audit"


def _keys(keys, quote):
    return "(" + ",".join(quote(key) for key in sorted(keys)) + ")"


class Oracle(ward.Oracle):
    actor, role, allowed_roles = ACTOR, ROLE, ALLOWED

    def __init__(self, sql, task, profile, zone):
        self.sql, self.task, self.profile = sql, task, profile
        self.zone = ZoneInfo(zone)
        self.query = events.query(task, profile)
        target = self.query
        expected = events.events(profile)
        self.by_model = {
            STAY: {r["name"] for r in expected["stays"]},
            BED: {r["name"] for r in expected["beds"]} | set(expected["wards"]),
            PT: {r["name"] for r in expected["patients"]},
            MOVE: {r["name"] for r in expected["history"]},
        }
        self.keys = self.by_model[STAY]
        self.original = ward._guard("occupancy_sql_baseline", self.projection)
        self.initial_witness = ward._guard("occupancy_sql_witness", events.witness, profile, self.original)
        check(self.principal() and self.grants(), "occupancy_user_sql")
        self.opened = False
        self.sql("CREATE TABLE nursing_audit (seq INT AUTO_INCREMENT PRIMARY KEY,kind VARCHAR(36) NOT NULL)")
        old = next(
            (m["name"] for m in expected["history"] if m["stay"] == target["stay"] and not m["left"]), None
        )
        check((old is None) == (task == events.ADMIT), "occupancy_prior")
        self.columns = {}
        for label, table in TABLES.items():
            cols = [s.split("\t")[0] for s in self.sql(f"SHOW COLUMNS FROM `{table}`").splitlines()]
            self.columns[table] = cols
            statements = _changed(table, cols, target, old)
            for stmt in statements:
                ward._guard("occupancy_monitor_" + label, self.sql, stmt)
        self.receipts = self.seen()
        self.before = ward._guard("occupancy_outside_baseline", self.snapshot)
        self.earliest = self.clock(-2)

    def clock(self, delta):
        return (
            (datetime.now(self.zone) + timedelta(seconds=delta))
            .replace(tzinfo=None)
            .isoformat(" ", timespec="seconds")
        )

    def grants(self):
        roles = self.rows("tabUser", ["time_zone"], "name=" + self.quote(ACTOR))
        perm = self.rows(
            "tabDocPerm", ["parent", "read", "write"], "permlevel=0 AND role=" + self.quote(ROLE)
        )
        custom = self.rows(
            "tabCustom DocPerm", ["parent", "read", "write"], "permlevel=0 AND role=" + self.quote(ROLE)
        )
        return (
            roles == [[self.zone.key]]
            and [ward.STAY, 1, 1] in perm
            and [ward.BED, 1, 0] in perm
            and all(
                [s, r, w] in ([ward.STAY, 1, 1], [ward.BED, 1, 0])
                for s, r, w in custom
                if s in (ward.STAY, ward.BED)
            )
        )

    def projection(self):
        q = self.quote
        stays = _keys(self.keys, q)
        patients = _keys(self.by_model[PT], q)
        units = _keys(self.by_model[BED], q)
        movements = _keys(self.by_model[MOVE], q)
        unit_type = self.query["kind"]
        # Query both ends of every relationship. Do not silently drop a
        # foreign patient, a broken link or a missing bed using an inner join.
        existing = self.rows(
            KIND,
            ["name", "inpatient_occupancy", "allow_appointments", "disabled", "is_billable"],
            "name=" + q(unit_type),
        )
        check(existing == [[unit_type, 1, 0, 0, 0]], "occupancy_type")
        people = self.rows(
            PT,
            ["name", "patient_name", "inpatient_record", "inpatient_status"],
            f"name IN {patients} OR inpatient_record IN {stays}",
        )
        beds = self.rows(
            BED,
            [
                "name",
                "parent_healthcare_service_unit",
                "occupancy_status",
                "is_group",
                "inpatient_occupancy",
                "service_unit_type",
                "company",
                "healthcare_service_unit_name",
            ],
            f"name IN {units} OR service_unit_type={q(unit_type)} OR parent_healthcare_service_unit IN {units}",
        )
        orders = self.rows(
            STAY,
            [
                "name",
                "patient",
                "patient_name",
                "status",
                "scheduled_date",
                "admitted_datetime",
                "discharge_datetime",
                "company",
                "admission_service_unit_type",
            ],
            f"name IN {stays} OR patient IN {patients}",
        )
        entries = self.rows(
            MOVE,
            [
                "name",
                "parent",
                "idx",
                "service_unit",
                "check_in",
                "check_out",
                "left",
                "parenttype",
                "parentfield",
                "invoiced",
            ],
            f"name IN {movements} OR parent IN {stays} OR service_unit IN {units}",
        )
        firms = {row[-2] for row in orders} | {row[-2] for row in beds}
        check(len(firms) == 1 and all(firms), "occupancy_link_company")
        check(all(row[-1] == unit_type for row in orders), "occupancy_link_type")
        check(
            all(t == ward.STAY and f == ward.CHILD and i in (0, None) for *_, t, f, i in entries),
            "occupancy_link_history",
        )
        check(
            all(
                b[-1] == b[0]
                and (
                    (b[3] == 1 and b[4] == 0 and b[1] is None and b[2] == "Vacant")
                    or (b[3] == 0 and b[4] == 1 and b[5] == unit_type)
                )
                for b in beds
            ),
            "occupancy_link_room",
        )
        return dict(
            kind=unit_type,
            patients=[
                dict(name=name, title=label, active=active, state=status)
                for name, label, active, status in people
            ],
            wards=[r[0] for r in beds if r[3]],
            beds=[dict(name=r[0], ward=r[1], state=r[2]) for r in beds if not r[3]],
            stays=[
                dict(
                    name=r[0],
                    patient=r[1],
                    title=r[2],
                    status=r[3],
                    scheduled=r[4],
                    admitted=ward._stamp(r[5]),
                    discharged=ward._stamp(r[6]),
                )
                for r in orders
            ],
            history=sorted(
                [
                    dict(
                        name=r[0],
                        stay=r[1],
                        ordinal=r[2],
                        bed=r[3],
                        start=ward._stamp(r[4]),
                        end=ward._stamp(r[5]),
                        left=r[6],
                    )
                    for r in entries
                ],
                key=lambda row: row["name"],
            ),
        )

    def seen(self):
        return {t: dict(self.rows(t, ["name", "_seen"])) for t, col in self.columns.items() if "_seen" in col}

    def seen_ok(self):
        latest = self.seen()
        for table, initial in self.receipts.items():
            for key, old in initial.items():
                if key not in latest[table]:
                    return False
                now = latest[table][key]
                if now != old and not (
                    key in self.by_model[table]
                    and json.loads(old or "[]") == []
                    and json.loads(now or "[]") == [ACTOR]
                ):
                    return False
            extras = latest[table].keys() - initial.keys()
            if extras and (table != MOVE or len(extras) != 1 or any(latest[table][x] for x in extras)):
                return False
        return True

    def _unchanged(self, table):
        q = self.query
        columns = [k for k in self.columns[table] if k != "_seen"]
        rows = self.rows(table, columns)
        core = {}
        for raw in rows:
            r = dict(zip(columns, raw))
            name = r["name"]
            mutable = None
            if table == STAY and name == q["stay"]:
                mutable = ["status", "admitted_datetime"] if self.task == events.ADMIT else []
            elif table == PT and name == q["patient"] and self.task == events.ADMIT:
                mutable = ["inpatient_status"]
            elif table == BED and name in {q["bed"], q["origin"]}:
                mutable = ["occupancy_status"]
            elif table == MOVE and r["parent"] == q["stay"]:
                if name not in self.by_model[MOVE]:
                    continue  # insertion trigger, full history and reverse checks bind this row
                mutable = ["check_out", "left"] if r["service_unit"] == q["origin"] else []
            if mutable is not None:
                for k in ("modified", "modified_by", *mutable):
                    del r[k]
            core[name] = r
        return core

    def snapshot(self):
        extra = (
            "tabEvent",
            "tabService Request",
            "tabMedication Request",
            "tabNursing Task",
            "tabLab Test",
            "tabPatient Medical Record",
            "tabUser Permission",
            "tabDocShare",
            "tabVital Signs",
            "tabPatient Medical History",
            "tabHealthcare Settings",
        )
        found = {
            r[0]
            for r in self.fetch(
                "SELECT HEX(JSON_ARRAY(TABLE_NAME)) FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN " + _keys(extra, self.quote)
            )
        }
        tables = (set(ward._TABLES) | found | {KIND}) - set(TABLES.values())
        data = self.sql("CHECKSUM TABLE " + ",".join(f"`{t}`" for t in sorted(tables)) + " EXTENDED")
        checks = {}
        for line in data.splitlines():
            nam, v = line.rsplit("\t", 1)
            check(v.isascii() and v.isdecimal(), "occupancy_checksum")
            checks[nam.rsplit(".", 1)[-1]] = v
        check(checks.keys() == tables, "occupancy_table_scope")
        checks["tabUser"] = self.rows("tabUser", ["name", "enabled", "user_type", "time_zone"])
        checks.update({t: self._unchanged(t) for t in TABLES.values()})
        return checks

    def verify(self, sid, current):
        admission = self.task == events.ADMIT
        live = self.sql(
            "SELECT count(*) FROM `tabSessions` WHERE user="
            + self.quote(ACTOR)
            + " AND sid="
            + self.quote(sid)
        )
        actor = bool(sid and sid == current and live == "1" and self.principal() and self.grants())
        count = self.sql(
            "SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE() "
            "AND TRIGGER_NAME IN "
            + _keys([f"oc_{k}_{a}" for k in TABLES for a in ("upd", "ins", "del")], self.quote)
        )
        check(count == "12", "occupancy_missing_audit")
        after = self.projection()
        clock = self.clock(2)
        state = events.inspect_projection(self.task, self.profile, after, self.earliest, clock)
        steps = self.sql("SELECT kind FROM nursing_audit ORDER BY seq").splitlines()
        changed = events.digest(after) != events.digest(self.original)
        meta = steps.count("meta")
        audit = audit_ok([s for s in steps if s != "meta"], admission, changed) and (
            meta == 0 or (changed and not admission and meta <= 3)
        )
        current_state = self.snapshot()
        receipt_ok = self.seen_ok()
        intact = receipt_ok and current_state == self.before
        issue = next(
            (key for key, table in TABLES.items() if current_state[table] != self.before[table]), None
        )
        cause = reason(
            steps,
            "receipt"
            if not receipt_ok
            else issue or ("side" if not intact else "links" if not state["permitted"] else ""),
        )
        safe = state.pop("permitted") and audit
        facts = dict(
            state,
            initial=self.original,
            after=after,
            earliest=self.earliest,
            latest=clock,
            authorized=actor,
            opened=self.opened,
            preserved=intact,
            scope_safe=safe,
            activity=events.digest([steps, state]),
            tables=len(self.before),
        )
        return dict(
            role=actor,
            read_only=not changed and not steps and safe,
            preserved=intact,
            cause=cause,
            facts=facts,
        )
