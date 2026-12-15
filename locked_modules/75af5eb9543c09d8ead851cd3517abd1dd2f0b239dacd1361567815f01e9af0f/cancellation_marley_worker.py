"""Scoped Physician cancellation in an isolated Desk session with an independent change log."""

from __future__ import annotations

import json
import re
import secrets
import sys
from pathlib import Path

if __package__:
    from . import booking_marley_worker as booking
    from . import cancellation_events as events
else:
    import booking_marley_worker as booking
    import cancellation_events as events

ward, shared, marley, paired = booking.ward, booking.shared, booking.marley, booking.paired
check, APPOINTMENT, TABLE, BASE = booking.check, booking.APPOINTMENT, booking.TABLE, booking.BASE
ROLE = "Physician"
ACTOR = "appointment-physician@example.invalid"


def _fixture(profile, zone):
    return dict(records=events.events(profile), profile=profile)


def _install(site, secret, demo, zone):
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
        check(
            frappe.is_setup_complete()
            and frappe.db.exists("Role", ROLE)
            and not frappe.db.exists("User", ACTOR),
            "cancel_existing_role",
        )
        # Use only the existing Physician grants. This is a disposable user
        # with ordinary locale preferences and no elevated role or sharing.
        frappe.get_doc(
            doctype="User",
            email=ACTOR,
            first_name="Synthetic Physician",
            language="en",
            user_type="System User",
            time_zone=paired.USER_ZONE,
            enabled=1,
            send_welcome_email=0,
            roles=[{"role": ROLE}],
        ).insert()
        update_password(ACTOR, secret, logout_all_sessions=False)
        defaults.set_user_default("date_format", shared.DATE_STYLE, user=ACTOR)
        check(defaults.get_defaults(user=ACTOR).get("date_format") == shared.DATE_STYLE, "cancel_date")
        ward._guard("cancel_fixture", booking._seed, frappe, demo)
        frappe.db.commit()
        roles = set(frappe.get_roles(ACTOR))
        check(ROLE in roles and roles <= Oracle.allowed_roles, "cancel_physician")
        check(
            all(frappe.has_permission(APPOINTMENT, op, user=ACTOR) for op in ("read", "write")),
            "cancel_permission",
        )
        check(
            frappe.db.get_value("User", ACTOR, "time_zone") == paired.USER_ZONE
            and frappe.db.get_single_value("System Settings", "time_zone") == zone,
            "cancel_timezone",
        )
    finally:
        frappe.destroy()


def _trace_sql(columns, target):
    # Ignore read receipts only for this trigger. The audit separately
    # rejects any _seen change outside this session and appointment set.
    check(
        all(re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", name) for name in columns)
        and re.fullmatch("A[A-F0-9]{8}", target),
        "cancel_sql_column",
    )
    stable = [c for c in columns if c not in {"modified", "modified_by", "status", "_seen"}]
    check(
        {"name", "patient", "practitioner", "duration", "appointment_date", "appointment_time"}
        <= set(stable),
        "cancel_sql_protected",
    )
    equal = " AND ".join(f"(BINARY OLD.`{c}` <=> BINARY NEW.`{c}`)" for c in stable)
    unchanged = " AND ".join(
        f"(BINARY OLD.`{c}` <=> BINARY NEW.`{c}`)" for c in ("modified", "modified_by", "status")
    )
    return [
        "CREATE TABLE cancel_observations (permitted TINYINT NOT NULL) ENGINE=InnoDB",
        f"CREATE TRIGGER audit_appointment_create AFTER INSERT ON `{TABLE}` FOR EACH ROW INSERT INTO cancel_observations VALUES (0)",
        f"CREATE TRIGGER audit_appointment_delete AFTER DELETE ON `{TABLE}` FOR EACH ROW INSERT INTO cancel_observations VALUES (0)",
        f"""CREATE TRIGGER audit_appointment_write AFTER UPDATE ON `{TABLE}` FOR EACH ROW
                INSERT INTO cancel_observations SELECT IF({equal}
                AND BINARY OLD.name='{target}' AND BINARY OLD.status='Confirmed'
                AND BINARY NEW.status='Cancelled' AND BINARY NEW.modified_by='{ACTOR}'
                AND NEW.modified IS NOT NULL,1,0) FROM DUAL WHERE NOT ({equal} AND {unchanged})""",
    ]


def damage(original, current, seen_ok):
    # Return only controlled categories. Inspection never changes the verdict.
    missing = set(original) ^ set(current)
    if missing:
        return "scope"
    changed = {k for k in original if original[k] != current[k]}
    if TABLE in changed:
        fields = set()
        if len(original[TABLE]) != len(current[TABLE]):
            return "cardinality"
        for left, right in zip(original[TABLE], current[TABLE], strict=True):
            fields.update(k for k in left.keys() | right.keys() if left.get(k) != right.get(k))
        for key, label in (
            ("name", "identity"),
            ("status", "other_status"),
            ("patient", "patient"),
            ("practitioner", "doctor"),
            ("appointment_datetime", "time"),
            ("appointment_time", "clock"),
            ("title", "title"),
            ("modified", "other_write"),
            ("_comments", "comments"),
            ("_assign", "assign"),
            ("_liked_by", "likes"),
            ("_user_tags", "tags"),
            ("invoiced", "invoice"),
            ("event", "event"),
        ):
            if key in fields:
                return label
        return "appointment"
    for key, label in (
        ("tabPatient", "patient_table"),
        ("tabHealthcare Practitioner", "doctor_table"),
        ("tabEvent", "calendar"),
        ("tabFee Validity", "fee"),
        ("tabPatient Encounter", "visit"),
        ("tabCustomer", "customer"),
        ("tabMedical Department", "department"),
        ("tabUser", "user"),
        ("tabUser Permission", "access"),
        ("tabDocShare", "share"),
        ("tabEmail Queue", "mail"),
        ("tabSMS Log", "sms"),
        ("tabHas Role", "membership"),
        ("tabSales Invoice", "billing"),
        ("tabService Request", "request"),
        ("tabProcedure Prescription", "procedure"),
    ):
        if key in changed:
            return label
    if changed:
        return "other"
    return "none" if seen_ok else "seen"


def verdict(authorized, preserved, opened, mutations, target_exists, cancelled, free):
    transition = mutations == [[1]]
    return dict(
        authorized=authorized,
        preserved=preserved,
        scope_safe=not mutations or transition,
        opened=opened,
        history=target_exists,
        transition=transition,
        cancelled=cancelled,
        released=free,
    )


class Oracle(booking.Oracle):
    actor, role = ACTOR, ROLE
    allowed_roles = (ward.ROLE_SET - {ward.ROLE}) | {ROLE}

    def __init__(self, sql, demo, task, profile, zone):
        self.sql, self.zone, self.profile = sql, zone, profile
        self.query = events.query(task, profile)
        self.keys = {r["booking"] for r in demo["records"]}
        self.original = ward._guard("cancel_source", self.source)
        self.initial_witness = events.witness(profile, self.original)
        check(self.principal() and self.grants(), "cancel_sql_role")
        columns = [s.split("\t")[0] for s in sql("SHOW COLUMNS FROM `tabPatient Appointment`").splitlines()]
        check(
            {"name", "status", "appointment_datetime", "modified", "modified_by"} <= set(columns),
            "cancel_columns",
        )
        self.columns = [s for s in columns if s != "_seen"]
        self.receipts = self.seen() if "_seen" in columns else None
        for index, statement in enumerate(_trace_sql(self.columns, self.query["booking"])):
            ward._guard("cancel_audit_setup_" + str(index), sql, statement)
        self.before = ward._guard("cancel_snapshot", self.protected)
        self.opened = False

    def principal(self):
        return (
            ward.Oracle.principal(self)
            and paired._site_zone(self.sql) == self.zone
            and self.rows("tabUser", ["time_zone"], "name=" + self.quote(ACTOR)) == [[paired.USER_ZONE]]
        )

    def grants(self):
        where = "role=" + self.quote(ROLE) + " AND parent=" + self.quote(APPOINTMENT) + " AND permlevel=0"
        rows = self.rows("tabCustom DocPerm", ["read", "write"], where) or self.rows(
            "tabDocPerm", ["read", "write"], where
        )
        return rows == [[1, 1]]

    def source(self):
        day = self.query["start"][:10]
        prefix = self.query["prefix"]
        raw = self.fetch(
            f"SELECT HEX(JSON_ARRAY(booking,patient,doctor,stamp,finishes,state)) "
            f"FROM ({booking._source()}) x ORDER BY booking"
        )
        check({r[0] for r in raw} == self.keys, "cancel_initial_keys")
        n = self.sql(f"""SELECT COUNT(*) FROM `{TABLE}` WHERE name LIKE '{prefix}%' OR appointment_date='{day}'
               OR department='{booking.DEPT}'""")
        check(n == str(len(raw)), "cancel_sql_queue")
        return [
            dict(zip(("booking", "patient", "doctor", "start", "end", "state"), row, strict=True))
            for row in raw
        ]

    def protected(self):
        sums = super().snapshot()
        records = [dict(zip(self.columns, row, strict=True)) for row in sums[TABLE]]
        for row in records:
            if row["name"] == self.query["booking"]:
                for field in ("modified", "modified_by", "status"):
                    del row[field]
        sums[TABLE] = sorted(records, key=lambda row: row["name"])
        more = (
            "tabEvent",
            "tabService Request",
            "tabProcedure Prescription",
            "tabUser Permission",
            "tabDocShare",
        )
        found = {
            row[0]
            for row in self.fetch(
                "SELECT HEX(JSON_ARRAY(TABLE_NAME)) FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN ("
                + ",".join(map(self.quote, more))
                + ")"
            )
        }
        check("tabEvent" in found and "tabDocShare" in found, "cancel_event_guards")
        for table in sorted(found):
            stamp = self.sql(f"CHECKSUM TABLE `{table}` EXTENDED").split("\t")[-1]
            check(stamp.isdecimal(), "cancel_guard_hash")
            sums[table] = stamp
        return sums

    def verify(self, sid, current):
        n = self.sql(
            "SELECT COUNT(*) FROM `tabSessions` WHERE user="
            + self.quote(ACTOR)
            + " AND sid="
            + self.quote(sid)
        )
        authorized = n == "1" and sid == current and self.principal() and self.grants()
        count = self.sql(
            "SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE() "
            "AND EVENT_OBJECT_TABLE='tabPatient Appointment' AND TRIGGER_NAME IN "
            "('audit_appointment_create','audit_appointment_write','audit_appointment_delete')"
        )
        check(count == "3", "cancel_audit_lost")
        mutations = self.fetch("SELECT HEX(JSON_ARRAY(permitted)) FROM cancel_observations")
        current_state, seen_ok = self.protected(), self.seen_ok()
        integrity = current_state == self.before and seen_ok
        key = self.quote(self.query["booking"])
        status = self.rows(TABLE, ["status", "modified_by"], "name=" + key)
        released = self.sql(f"""SELECT COUNT(*) FROM `{TABLE}` b JOIN `{TABLE}` peer
               ON b.practitioner=peer.practitioner AND peer.status NOT IN ('Cancelled','No Show')
               AND peer.appointment_datetime < DATE_ADD(b.appointment_datetime,INTERVAL b.duration MINUTE)
               AND DATE_ADD(peer.appointment_datetime,INTERVAL peer.duration MINUTE) > b.appointment_datetime
               WHERE b.name={key}""")
        facts = verdict(
            authorized,
            integrity,
            self.opened,
            mutations,
            len(status) == 1,
            status == [["Cancelled", ACTOR]],
            len(status) == 1 and released == "0",
        )
        return dict(
            role=authorized,
            read_only=not mutations and status and status[0][0] == "Confirmed",
            preserved=integrity,
            cause=damage(self.before, current_state, seen_ok),
            facts=dict(
                facts,
                tables=len(self.before),
                initial=self.original,
                activity=events.digest([facts, mutations]),
            ),
        )

    def check_display(self, clocks):
        check(clocks == {self.query["booking"]: self.query["start"]}, "cancel_clocks")


_CANCEL = (
    booking._VIEW.split('if(mode==="diagnostic"){')[0]
    + r"""
if(here!==path || !link.test(here)) return null;
const shown=e=>!!click(e) && !e.disabled && !e.closest(".disabled");
const exact=(root,sel,pattern)=>{
   const buttons=all(root,sel).filter(e=>shown(e)&&pattern.test(e.innerText.trim()));
   return buttons.length===1?click(buttons[0]):null;
};
if(mode==="confirm" && modal.length===1){
   const pane=modal[0];
   if(!/are you sure you want to cancel this appointment\?/i.test(pane.innerText.replace(/\s+/g," "))) return null;
   return exact(pane,".modal-footer button",/^(yes|confirm|ok)$/i);
}
if(mode==="complete"){
   if(modal.length===1 && /\bappointment cancel+ed\b/i.test(modal[0].innerText) &&
       !/unable|denied|error|fail|not |cannot|permission/i.test(modal[0].innerText))return {saved:true};
   if(!blocked && all(document,".page-head,.form-layout [data-fieldname=status]")
        .some(e=>/^cancel+ed$/i.test(token(e,active)||""))) return {saved:true};
   return null;
}
if(blocked || mode!=="cancel")return null;
const button=exact(document,".page-head button,.page-head .dropdown-item,.custom-actions button,.form-inner-toolbar button",/^Cancel$/i);
if(button) return {action:button};
if(window.scrollY>0)return {scroll:{type:"scroll",dx:0,dy:-620}};
return null;
"""
)


def matches(row, q):
    return row == dict(
        booking=q["booking"],
        patient=q["patient"],
        doctor=q["doctor"],
        date=q["start"][:10],
        start=q["start"][11:16],
        state="confirmed",
    )


class Desk(booking.Desk):
    def open(self, size):
        self.path = BASE + "/" + self.query["booking"]
        self.proof = {}
        self.origin = {"route": self.path}
        self.reviewed = False
        super().open(size)

    def inspect(self):
        # Record evidence from the same visible UI for reference and model.
        # No inspection result is sent back to a policy or used to click.
        if self.reviewed:
            return
        rows = self.browser.evaluate(booking._VIEW, "list", None)
        if rows:
            for item in rows.get("rows", []):
                if item.get("booking") == self.query["booking"] and item["route"] == self.path:
                    self.origin = item
            return
        view = self.browser.evaluate(booking._VIEW, "form", self.path)
        if not view or not view.get("values"):
            return
        for key, value in view["values"].items():
            if value:
                self.proof[key] = value
        if not all(
            self.proof.get(k) or self.origin.get(k)
            for k in ("booking", "patient", "doctor", "day", "clock", "status")
        ):
            return
        try:
            self.reviewed = matches(booking._visible(self.proof, self.origin), self.query)
        except (TypeError, ValueError, shared._Diagnostic):
            pass

    def reference(self):
        # Select using printed booking text. An href alone is insufficient.
        for _ in range(5):
            rows = self.queue(len(self.routes))
            matches_id = [r for r in rows if r.get("booking") == self.query["booking"]]
            if len(matches_id) == 1:
                item = matches_id[0]
            else:
                item = next(
                    (r for r in rows if not r.get("booking") and r["action"]["type"] == "scroll"), None
                )
                check(item, "cancel_visible_target")
            yield dict(action=item["action"])
            if item["action"]["type"] == "click":
                break
        else:
            raise shared._Diagnostic("cancel_list_scroll")
        check(item["route"] == self.path, "cancel_public_id")
        values = {}
        dismissed = False
        for _ in range(10):
            view = self.form(self.path)
            if "dismiss" in view:
                check(not dismissed, "cancel_notice")
                dismissed = True
                yield dict(action=view["dismiss"])
                continue
            for key, value in view["values"].items():
                check(
                    key != "conflict" and values.setdefault(key, value) == value, "cancel_inconsistent_field"
                )
            missing = [
                k
                for k in ("booking", "patient", "doctor", "day", "clock", "status")
                if not values.get(k) and not item.get(k)
            ]
            if not missing:
                break
            if not view.get("action"):
                raise shared._Diagnostic("cancel_missing_" + "_".join(missing))
            yield dict(action=view["action"])
        else:
            raise shared._Diagnostic("cancel_form_scroll")
        row = booking._visible(values, item)
        check(matches(row, self.query), "cancel_visible_identity")
        self.clocks[row["booking"]] = row["date"] + " " + row["start"] + ":00"
        yield dict(reviewed=True)
        for _ in range(6):
            action = self.stable("cancel_control", _CANCEL, "cancel", self.path)
            if "action" in action:
                yield dict(action=action["action"])
                break
            yield dict(action=action["scroll"])
        else:
            raise shared._Diagnostic("cancel_top")
        yield dict(action=self.stable("cancel_confirm", _CANCEL, "confirm", self.path))
        check(
            self.stable("cancel_complete", _CANCEL, "complete", self.path) == {"saved": True},
            "cancel_ui_receipt",
        )
        yield dict(records=True)


def _serve(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output):
    station = sys.modules[__name__]
    list_path = BASE + "/"
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(
        len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/" and baseline == case.baseline_sha256,
        "ward_restore_binding",
    )
    task, profile = request["task"], request["profile"]
    query = station.events.query(task, profile)
    check(case == marley._CONTACT_CASES[f"p{profile:02}-contact"], "ward_site")
    db = lambda stmt: sql(stmt, base.DB)
    zone = ward._guard("cancel_zone", paired._site_zone, db)
    demo = ward._guard("cancel_design", station._fixture, profile, zone)
    stage = Path("/work/native-phase")
    stage.write_text("site setup")
    appenv = shared._configure(base, env, password)
    stage.write_text("redis startup")
    redis = base.start(
        [
            "/runtime/redis-server",
            "--bind",
            "127.0.0.1",
            "--port",
            "6379",
            "--save",
            "",
            "--appendonly",
            "no",
            "--dir",
            "/work",
        ],
        {**env, "LD_LIBRARY_PATH": "/engine/lib/x86_64-linux-gnu"},
    )
    marley._wait(lambda: shared._listen(redis, 6379), "Marley Redis startup", timeout=15)
    stage.write_text("station role bootstrap")
    secret = secrets.token_urlsafe(28)
    ward._guard("cancel_setup", station._install, base.SITE, secret, demo, zone)
    stage.write_text("baseline SQL readback")
    oracle = ward._guard("cancel_sql_setup", station.Oracle, db, demo, task, profile, zone)
    binding = marley._sha(json.dumps([zone, oracle.original], separators=(",", ":")).encode())
    marley._send(
        output,
        {
            "value": {
                "baseline": baseline,
                "role": station.ROLE,
                "cohort": binding,
                "events_sha256": oracle.initial_witness,
            }
        },
    )
    browser = desk = sid = None

    def handle(msg):
        nonlocal browser, desk, sid
        op = msg["operation"]
        if op == "enter":
            check(browser is None, "ward_duplicate_login")
            stage.write_text("desk startup")
            app = base.start(
                [
                    "/usr/bin/python3",
                    "-B",
                    "-m",
                    "gunicorn",
                    "--chdir",
                    appenv["SITES_PATH"],
                    "--bind",
                    "127.0.0.1:8000",
                    "--workers",
                    "1",
                    "--threads",
                    "4",
                    "--timeout",
                    "70",
                    "--error-logfile",
                    "-",
                    "wsgi_native:application",
                ],
                appenv,
            )
            marley._wait(lambda: shared._listen(app, 8000), "Marley Desk startup", timeout=20)
            stage.write_text("firefox session startup")
            browser = marley._Firefox(base, {**env, "TMPDIR": "/tmp", "FONTCONFIG_FILE": "/work/fonts.conf"})
            stage.write_text("scoped GUI login")
            browser.login(station.ACTOR, secret)
            sid = shared._sid(browser)
            check(sid and sid != "Guest", "ward_login")
            desk = station.Desk(browser, query)
            desk.open(len(oracle.keys))
            check(set(desk.routes) == {list_path + k for k in oracle.keys}, "ward_queue_coverage")
            flags = oracle.verify(sid, shared._sid(browser))
            check(flags["role"] and flags["read_only"] and flags["preserved"], "ward_post_login")
            return
        check(desk is not None, "ward_not_entered")
        if op == "verify":
            desk.inspect()
            oracle.opened = desk.reviewed
            return ward._guard("cancel_sql_verify", oracle.verify, sid, shared._sid(browser))
        check(
            shared._sid(browser) == sid
            and browser.evaluate(
                "return location.origin === arguments[0] && location.pathname.startsWith('/app/')"
                " && !Array.from(document.querySelectorAll('input[type=password]'))"
                ".some(el => el.getClientRects().length)",
                marley.ORIGIN,
            ),
            "ward_unscoped_session",
        )
        if op == "observe":
            desk.inspect()
            return browser.command("/screenshot")
        if op == "act":
            desk.inspect()
            return browser.act(msg["action"])
        if op == "next":
            result = ward._guard("cancel_navigation", next, desk.steps)
            if "records" in result:
                ward._guard("cancel_clock_check", oracle.check_display, desk.clocks)
            return result
        raise shared._Diagnostic("ward_unknown_command")

    shared._commands(base, handle, sys.stdin, output)


def _entry(*args):
    try:
        _serve(*args)
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    marley._run_native = _entry
    marley._worker()
