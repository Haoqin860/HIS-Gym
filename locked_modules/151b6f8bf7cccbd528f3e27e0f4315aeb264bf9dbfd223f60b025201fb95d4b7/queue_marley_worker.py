"""Native Desk appointment lookup, protected records and terminal form evidence."""

import json
import secrets
import sys
from pathlib import Path

if __package__:
    from . import booking_marley_worker as booking
    from . import queue_events as events
    from . import queue_marley_ui as ui
else:
    import booking_marley_worker as booking
    import queue_events as events
    import queue_marley_ui as ui

ward, shared, check = booking.ward, booking.shared, booking.check
marley, paired = booking.marley, booking.paired
Desk = ui.Desk
ROLE = "Benchmark Encounter Link Reader"
ACTOR = "queue-links@example.invalid"
DEPT = "Queue-Review"
APPT, PAT, VISIT = "Patient Appointment", "Patient", "Patient Encounter"
MODELS = (APPT, PAT, VISIT)


def _fixture(profile, zone):
    return dict(profile=profile, records=events.events(profile))


def _seed(frappe, demo):
    company = frappe.db.get_value("Company", {}, "name")
    check(company, "booking_company")

    def put(model, key, **data):
        check(not frappe.db.exists(model, key), "booking_queue_collision")
        frappe.get_doc(dict(doctype=model, name=key, **data)).db_insert()

    rows = demo["records"]
    for key, label, dob in sorted({(r["patient"], r["name"], r["dob"]) for r in rows}):
        customer = "Customer-" + key
        put("Customer", customer, customer_name=label, customer_type="Individual")
        put(
            PAT,
            key,
            patient_name=label,
            first_name=label,
            customer=customer,
            dob=dob,
            sex="Female",
            status="Active",
        )
    put("Medical Department", DEPT, department=DEPT)
    for key in sorted({r["doctor"] for r in rows}):
        put(
            "Healthcare Practitioner",
            key,
            practitioner_name=key,
            first_name=key,
            department=DEPT,
            status="Active",
        )
    for r in rows:
        base = dict(patient=r["patient"], patient_name=r["name"], practitioner=r["doctor"], company=company)
        day, clock = r["booked"].split(" ")
        put(
            APPT,
            r["booking"],
            **base,
            title=r["booking"],
            practitioner_name=r["doctor"],
            department=DEPT,
            appointment_for="Practitioner",
            duration=30,
            appointment_date=day,
            appointment_time=clock + ":00",
            appointment_datetime=r["booked"] + ":00",
            status={"checked_in": "Checked In", "closed": "Closed", "confirmed": "Confirmed"}[r["queue"]],
            docstatus=0,
        )
        if r["visit"]:
            day, clock = r["started"].split(" ")
            put(
                VISIT,
                r["visit"],
                **base,
                appointment=r["booking"],
                medical_department=DEPT,
                encounter_date=day,
                encounter_time=clock + ":00",
                status="Open" if r["state"] == "open" else "Completed",
                docstatus=int(r["state"] == "closed"),
            )


def _install(site, secret, demo, zone):
    import frappe
    from frappe import defaults
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.permissions import add_permission, update_permission_property
    from frappe.utils.password import update_password

    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        for app in marley.DESK_SETUP_APPS:
            enable_setup_wizard_complete(app)
        check(
            frappe.is_setup_complete()
            and not frappe.db.exists("Role", ROLE)
            and not frappe.db.exists("User", ACTOR),
            "booking_queue_scope",
        )
        # The queue study's original doctor scope has exactly these three objects.
        frappe.get_doc(doctype="Role", role_name=ROLE, desk_access=1).insert()
        for model in MODELS:
            add_permission(model, ROLE, permlevel=0, ptype="read")
            for op in ("share", "print", "export", "email", "report"):
                update_permission_property(model, ROLE, 0, op, 0)
            frappe.clear_cache(doctype=model)
        frappe.get_doc(
            doctype="User",
            email=ACTOR,
            first_name="Queue Reviewer",
            language="en",
            user_type="System User",
            time_zone=paired.USER_ZONE,
            enabled=1,
            send_welcome_email=0,
            roles=[{"role": ROLE}],
        ).insert()
        update_password(ACTOR, secret, logout_all_sessions=False)
        defaults.set_user_default("date_format", shared.DATE_STYLE, user=ACTOR)
        ward._guard("booking_queue_seed", _seed, frappe, demo)
        frappe.db.commit()
        roles = set(frappe.get_roles(ACTOR))
        check(ROLE in roles and roles <= Oracle.allowed_roles, "booking_queue_actor")
        for model in MODELS:
            access = frappe.get_meta(model).get_permlevel_access
            check(
                set(access("read", user=ACTOR)) == {0}
                and not access("write", user=ACTOR)
                and frappe.has_permission(model, "read", user=ACTOR),
                "booking_queue_permission",
            )
        for model in (*MODELS, "Healthcare Practitioner"):
            check(
                not any(frappe.has_permission(model, op, user=ACTOR) for op in ward.MUTATIONS),
                "booking_queue_mutation",
            )
        check(
            defaults.get_defaults(user=ACTOR).get("date_format") == shared.DATE_STYLE
            and frappe.db.get_value("User", ACTOR, "time_zone") == paired.USER_ZONE
            and frappe.db.get_single_value("System Settings", "time_zone") == zone,
            "booking_queue_clock",
        )
    finally:
        frappe.destroy()


def _fields():
    return ("booking", "queue", "patient", "name", "dob", "doctor", "booked", "visit", "started", "state")


def _history(series):
    return f"""SELECT HEX(JSON_ARRAY(
             b.name,CASE b.status WHEN 'Checked In' THEN 'checked_in' WHEN 'Closed' THEN 'closed'
                 WHEN 'Confirmed' THEN 'confirmed' END,p.name,p.patient_name,DATE_FORMAT(p.dob,'%Y-%m-%d'),
             b.practitioner,DATE_FORMAT(b.appointment_datetime,'%Y-%m-%d %H:%i'),v.name,
             DATE_FORMAT(TIMESTAMP(v.encounter_date,v.encounter_time),'%Y-%m-%d %H:%i'),
             CASE v.status WHEN 'Completed' THEN 'closed' WHEN 'Open' THEN 'open' END))
            FROM `tabPatient Appointment` b JOIN tabPatient p ON p.name=b.patient
            JOIN `tabHealthcare Practitioner` d ON d.name=b.practitioner
            LEFT JOIN `tabPatient Encounter` v ON v.appointment=b.name
            WHERE b.name LIKE '{series}%' AND b.department='{DEPT}' AND b.docstatus=0 AND p.status='Active'
             AND b.patient_name=p.patient_name AND d.status='Active' AND b.appointment_for='Practitioner'
             AND b.appointment_datetime=TIMESTAMP(b.appointment_date,b.appointment_time) AND b.duration=30
             AND SECOND(b.appointment_time)=0 AND MICROSECOND(b.appointment_time)=0
             AND (v.name IS NULL OR (v.company=b.company AND v.patient=b.patient AND v.practitioner=b.practitioner
                AND v.medical_department=b.department AND v.patient_name=p.patient_name
                AND ((v.status='Completed' AND v.docstatus=1) OR (v.status='Open' AND v.docstatus=0))
                AND SECOND(v.encounter_time)=0 AND MICROSECOND(v.encounter_time)=0
                AND TIMESTAMP(v.encounter_date,v.encounter_time)>b.appointment_datetime))
            ORDER BY b.name"""


class Oracle(ward.Oracle):
    actor, role = ACTOR, ROLE
    allowed_roles = (ward.ROLE_SET - {ward.ROLE}) | {ROLE}

    def __init__(self, sql, demo, task, profile, zone):
        self.sql, self.zone, self.profile = sql, zone, profile
        self.query = events.query(task, profile)
        self.keys = {r["booking"] for r in demo["records"]}
        self.authorized = {
            "tab" + APPT: self.keys,
            "tab" + PAT: {r["patient"] for r in demo["records"]},
            "tab" + VISIT: {r["visit"] for r in demo["records"] if r["visit"]},
        }
        self.original = self.history()
        self.initial_witness = events.witness(profile, self.original)
        self.pristine = self.answer()
        check(self.principal() and self.grants(), "booking_queue_principal")
        self.columns = {}
        self.traced = []
        for table in self.authorized:
            cols = [s.split("\t")[0] for s in self.sql(f"SHOW COLUMNS FROM `{table}`").splitlines()]
            check({"name", "modified", "modified_by", "docstatus"} <= set(cols), "booking_queue_columns")
            self.columns[table] = [k for k in cols if k != "_seen"]
            if "_seen" in cols:
                self.traced.append(table)
        self.receipts = self.seen()
        self.before = self.snapshot()

    def principal(self):
        return (
            super().principal()
            and paired._site_zone(self.sql) == self.zone
            and self.rows("tabUser", ["time_zone"], "name=" + self.quote(ACTOR)) == [[paired.USER_ZONE]]
        )

    def grants(self):
        where = "role=" + self.quote(ROLE)
        cols = ["parent", "permlevel", "read", *booking.READ_ONLY]
        expected = sorted([[m, 0, 1, *([0] * len(booking.READ_ONLY))] for m in MODELS])
        return sorted(self.rows("tabCustom DocPerm", cols, where)) == expected and not self.rows(
            "tabDocPerm", ["name"], where
        )

    def seen(self):
        return {(t, k): v for t in self.traced for k, v in self.rows(t, ["name", "_seen"])}

    def seen_ok(self):
        after = self.seen()
        return after.keys() == self.receipts.keys() and all(
            self.receipts[(table, key)] == value
            or (
                key in self.authorized[table]
                and json.loads(self.receipts[(table, key)] or "[]") == []
                and json.loads(value or "[]") == [ACTOR]
            )
            for (table, key), value in after.items()
        )

    def history(self):
        series = self.query["series"]
        prefix = self.query["prefix"]
        counts = self.sql(f"""SELECT
           (SELECT count(*) FROM `tabPatient Appointment` WHERE name LIKE '{series}%' OR department='{DEPT}'),
           (SELECT count(*) FROM `tabPatient Encounter` WHERE name LIKE '{prefix}%' OR medical_department='{DEPT}'
                   OR appointment LIKE '{series}%')""")
        check(counts == "8\t6", "booking_queue_cardinality")
        return [dict(zip(_fields(), r, strict=True)) for r in self.fetch(_history(series))]

    def answer(self):
        # Requery the single reverse foreign key, independent of the event witness.
        key = self.quote(self.query["booking"])
        rows = self.fetch(f"""SELECT HEX(JSON_ARRAY(a.name,'checked_in',p.name,v.name,v.appointment,
                DATE_FORMAT(TIMESTAMP(v.encounter_date,v.encounter_time),'%Y-%m-%d %H:%i'),'open'))
            FROM `tabPatient Encounter` v JOIN tabPatient p ON p.name=v.patient
            JOIN `tabPatient Appointment` a ON a.name=v.appointment AND p.name=a.patient
            WHERE a.name={key} AND a.status='Checked In' AND a.docstatus=0 AND v.status='Open' AND v.docstatus=0
              AND v.medical_department=a.department AND v.practitioner=a.practitioner""")
        check(len(rows) == 1, "booking_queue_reverse")
        return dict(
            zip(
                ("booking", "queue", "patient", "visit", "backlink", "started", "state"), rows[0], strict=True
            )
        )

    def snapshot(self):
        tables = tuple(
            sorted((set(shared.TABLES) | {"tabVital Signs", "tabInpatient Occupancy"}) - set(self.authorized))
        )
        sql = "CHECKSUM TABLE " + ",".join(f"`{t}`" for t in tables) + " EXTENDED"
        sums = {}
        for row in self.sql(sql).splitlines():
            name, value = row.rsplit("\t", 1)
            k = name.rsplit(".", 1)[-1]
            check(k not in sums and value.isascii() and value.isdecimal(), "booking_queue_checksum")
            sums[k] = value
        check(set(sums) == set(tables), "booking_queue_protection")
        for table, cols in self.columns.items():
            sums[table] = self.rows(table, cols)
        sums["tabUser"] = self.rows("tabUser", ["name", "enabled", "user_type", "time_zone"])
        return sums

    def verify(self, sid, current, *, opened=False, active=None):
        proof = super().verify(sid, current)
        answer = proof["records"]
        records = dict(expected=answer, opened=opened, current=bool(opened and active == answer["visit"]))
        return dict(proof, records=records, events_sha256=events.witness(self.profile, self.history()))


def _serve(
    base,
    case,
    cfg,
    env,
    password,
    sql,
    reset,
    fingerprint,
    initial,
    request,
    output,
    *,
    station=None,
    list_path="/app/patient-appointment/",
):
    check(list_path == "/app/patient-appointment/", "paired_list_path")
    station = station or sys.modules[__name__]
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(
        len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/" and baseline == case.baseline_sha256,
        "ward_restore_binding",
    )
    task, profile = request["task"], request["profile"]
    query = station.events.query(task, profile)
    check(case == marley._CONTACT_CASES[f"p{profile:02}-contact"], "ward_site")
    db = lambda stmt: sql(stmt, base.DB)
    zone = ward._guard("paired_zone", paired._site_zone, db)
    demo = ward._guard("paired_design", station._fixture, profile, zone)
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
    ward._guard("paired_setup", station._install, base.SITE, secret, demo, zone)
    stage.write_text("baseline SQL readback")
    oracle = ward._guard("paired_sql_setup", station.Oracle, db, demo, task, profile, zone)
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
    opened = False

    def handle(msg):
        nonlocal browser, desk, sid, opened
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
            return ward._guard(
                "paired_sql_verify",
                lambda: oracle.verify(sid, shared._sid(browser), opened=opened, active=desk.active_visit()),
            )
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
            image = browser.command("/screenshot")
            if not opened and desk.active_booking() == query["booking"]:
                opened = True
            return image
        if op == "act":
            return browser.act(msg["action"])
        if op == "next":
            result = ward._guard("paired_navigation", next, desk.steps)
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
