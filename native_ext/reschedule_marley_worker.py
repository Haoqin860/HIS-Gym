"""Scoped Physician reschedule in an isolated Desk session with an independent change log."""

from __future__ import annotations

import json
import re
import secrets
import sys
from datetime import datetime
from pathlib import Path

if __package__:
    from . import booking_marley_worker as booking
    from . import cancellation_marley_worker as session
    from . import reschedule_events as events
else:
    import booking_marley_worker as booking
    import cancellation_marley_worker as session
    import reschedule_events as events

ward, shared, marley, paired = booking.ward, booking.shared, booking.marley, booking.paired
check, APPOINTMENT, TABLE, BASE = booking.check, booking.APPOINTMENT, booking.TABLE, booking.BASE
ROLE = "Physician"
ACTOR = "appointment-physician@example.invalid"
PREPARATION = "desk-retime-master-v2"


def _fixture(profile, zone):
    return dict(records=events.events(profile), profile=profile)


TYPE = "Desk Follow Up"
ROOM_TYPE = "Main Clinic"
SCHEDULE = "Clinic Day"


def intervals(day):
    week = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    label = week[datetime.fromisoformat(day).weekday()]
    times = [f"{n // 2:02}:{n % 2 * 30:02}:00" for n in range(16, 36)]
    return [(label, start, stop) for start, stop in zip(times, times[1:])]


def _seed(frappe, demo):
    # These are local staff and calendar rows in a new clone. A full
    # workday of half-hour slots is available, with no target highlight.
    def put(model, key, **fields):
        check(not frappe.db.exists(model, key), "retime_collision")
        frappe.get_doc(dict(doctype=model, name=key, **fields)).db_insert()

    records = demo["records"]
    company = frappe.db.get_value("Company", {}, "name")
    check(company, "retime_company")
    put(
        "Appointment Type", TYPE, appointment_type=TYPE, default_duration=30, allow_booking_for="Practitioner"
    )
    put(
        "Healthcare Service Unit Type",
        ROOM_TYPE,
        service_unit_type=ROOM_TYPE,
        allow_appointments=1,
        overlap_appointments=0,
        inpatient_occupancy=0,
        disabled=0,
    )
    put("Practitioner Schedule", SCHEDULE, schedule_name=SCHEDULE, disabled=0, allow_video_conferencing=0)
    for i, (label, start, end) in enumerate(intervals(records[0]["start"][:10]), 1):
        put(
            "Healthcare Schedule Time Slot",
            f"Shift-{i:02}",
            idx=i,
            parent=SCHEDULE,
            parentfield="time_slots",
            parenttype="Practitioner Schedule",
            day=label,
            from_time=start,
            to_time=end,
            duration=30,
            maximum_appointments=0,
        )
    edge = frappe.db.sql("select coalesce(max(rgt),0) from `tabHealthcare Service Unit`")[0][0]
    for i, dr in enumerate(sorted({r["doctor"] for r in records})):
        room = "Room-" + dr
        put(
            "Healthcare Service Unit",
            room,
            healthcare_service_unit_name=room,
            company=company,
            service_unit_type=ROOM_TYPE,
            allow_appointments=1,
            overlap_appointments=0,
            service_unit_capacity=1,
            inpatient_occupancy=0,
            is_group=0,
            lft=edge + i * 2 + 1,
            rgt=edge + i * 2 + 2,
        )
    booking._seed(frappe, demo)
    for dr in sorted({r["doctor"] for r in records}):
        put(
            "Practitioner Service Unit Schedule",
            "Shift-" + dr,
            idx=1,
            parent=dr,
            parenttype="Healthcare Practitioner",
            parentfield="practitioner_schedules",
            schedule=SCHEDULE,
            service_unit="Room-" + dr,
        )
    _prepare_appointments(frappe, records)


def _prepare_appointments(frappe, records):
    # db_insert skips link fetching. Materialize the same patient.sex that
    # the Desk form fetches on save for *every* new synthetic appointment.
    # Both triggers and before/after readback continue to protect this field.
    check(len(records) == 6 and len({r["booking"] for r in records}) == 6, "retime_count")
    for r in records:
        value = frappe.db.get_value("Patient", r["patient"], "sex")
        check(value == "Female", "retime_link_source")
        # The native controller regenerates this same title on save.
        frappe.db.set_value(
            APPOINTMENT,
            r["booking"],
            {
                "title": r["patient"] + " with " + r["doctor"],
                "appointment_type": TYPE,
                "patient_sex": value,
                "service_unit": "Room-" + r["doctor"],
                "add_video_conferencing": 0,
                "appointment_based_on_check_in": 0,
            },
            update_modified=False,
        )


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
            "retime_existing_role",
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
        check(defaults.get_defaults(user=ACTOR).get("date_format") == shared.DATE_STYLE, "retime_date")
        ward._guard("retime_fixture", _seed, frappe, demo)
        frappe.db.commit()
        roles = set(frappe.get_roles(ACTOR))
        check(ROLE in roles and roles <= Oracle.allowed_roles, "retime_physician")
        check(
            all(frappe.has_permission(APPOINTMENT, op, user=ACTOR) for op in ("read", "write")),
            "retime_permission",
        )
        check(
            frappe.db.get_value("User", ACTOR, "time_zone") == paired.USER_ZONE
            and frappe.db.get_single_value("System Settings", "time_zone") == zone,
            "retime_timezone",
        )
    finally:
        frappe.destroy()


def _trace_sql(columns, q):
    target = q["booking"]
    for label in ("start", "new_start"):
        check(datetime.fromisoformat(q[label]).isoformat(" ") == q[label], "retime_clock")
    check(
        all(re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", name) for name in columns)
        and re.fullmatch("A[A-F0-9]{8}", target),
        "retime_column",
    )
    edit = ("modified", "modified_by", "appointment_time", "appointment_datetime")
    stable = [c for c in columns if c not in {*edit, "_seen"}]
    check(
        {
            "name",
            "status",
            "patient",
            "patient_sex",
            "practitioner",
            "appointment_date",
            "duration",
            "service_unit",
        }
        <= set(stable)
        and set(edit) <= set(columns),
        "retime_required",
    )

    def same(cols):
        return " AND ".join(f"(BINARY OLD.`{c}` <=> BINARY NEW.`{c}`)" for c in cols)

    equal = same(stable)
    return [
        "CREATE TABLE retime_observations (permitted TINYINT NOT NULL) ENGINE=InnoDB",
        f"CREATE TRIGGER audit_appointment_create AFTER INSERT ON `{TABLE}` FOR EACH ROW INSERT INTO retime_observations VALUES (0)",
        f"CREATE TRIGGER audit_appointment_delete AFTER DELETE ON `{TABLE}` FOR EACH ROW INSERT INTO retime_observations VALUES (0)",
        f"""CREATE TRIGGER audit_appointment_write AFTER UPDATE ON `{TABLE}` FOR EACH ROW
                INSERT INTO retime_observations SELECT IF({equal}
                AND BINARY OLD.name='{target}' AND BINARY OLD.status='Confirmed'
                AND OLD.appointment_datetime='{q["start"]}' AND OLD.appointment_time='{q["start"][11:]}'
                AND NEW.appointment_datetime='{q["new_start"]}' AND NEW.appointment_time='{q["new_start"][11:]}'
                AND BINARY NEW.modified_by='{ACTOR}' AND NEW.modified IS NOT NULL,1,0)
                FROM DUAL WHERE NOT ({equal} AND {same(edit)})""",
    ]


def _source():
    fragment = "b.title=b.name"
    old = booking._source()
    check(old.count(fragment) == 1, "retime_bookings")
    return old.replace(
        fragment,
        f"""b.title=CONCAT(b.patient,' with ',b.practitioner)
      AND BINARY b.patient_sex=BINARY p.sex AND BINARY p.sex=BINARY 'Female'
      AND b.service_unit=CONCAT('Room-',b.practitioner) AND b.appointment_type='{TYPE}'""",
    )


def verdict(authorized, preserved, opened, mutations, exists, moved, released):
    transition = mutations == [[1]]
    return dict(
        authorized=authorized,
        preserved=preserved,
        scope_safe=not mutations or transition,
        opened=opened,
        history=exists,
        transition=transition,
        moved=moved,
        released=released,
    )


def _cause(before, after, seen_ok):
    # A terminal diagnostic only. A changed linked field is still an unsafe write.
    category = session.damage(before, after, seen_ok)
    if category != "appointment" or before.keys() != after.keys():
        return category
    if not seen_ok or any(before[k] != after[k] for k in before if k != TABLE):
        return "multiple"
    rows = zip(before[TABLE], after[TABLE], strict=True)
    fields = {k for a, b in rows for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
    if len(fields) != 1:
        return "multiple"
    return {
        "patient_sex": "sex",
        "patient_age": "age",
        "patient_name": "fullname",
        "appointment_type": "kind",
        "appointment_based_on_check_in": "arrival",
        "duration": "duration",
        "department": "dept",
        "practitioner_name": "clinician",
        "service_unit": "room",
        "company": "company",
        "billing_item": "bill",
        "paid_amount": "amount",
        "mode_of_payment": "payment",
        "position_in_queue": "queue",
    }.get(next(iter(fields)), "appointment")


class Oracle(session.Oracle):
    def __init__(self, sql, demo, task, profile, zone):
        self.sql, self.zone, self.profile = sql, zone, profile
        self.query = events.query(task, profile)
        self.keys = {r["booking"] for r in demo["records"]}
        self.original = ward._guard("retime_source", self.source)
        self.initial_witness = events.witness(profile, self.original)
        self.calendar()
        check(self.principal() and self.grants(), "retime_grants")
        columns = [s.split("\t")[0] for s in sql("SHOW COLUMNS FROM `tabPatient Appointment`").splitlines()]
        self.columns = [s for s in columns if s != "_seen"]
        self.receipts = self.seen() if "_seen" in columns else None
        for statement in _trace_sql(self.columns, self.query):
            ward._guard("retime_trigger", sql, statement)
        self.before = ward._guard("retime_snapshot", self.protected)
        self.opened = False

    def source(self):
        day = self.query["start"][:10]
        prefix = self.query["prefix"]
        raw = self.fetch(
            "SELECT HEX(JSON_ARRAY(booking,patient,doctor,stamp,finishes,state)) FROM ("
            + _source()
            + ") x ORDER BY booking"
        )
        check({r[0] for r in raw} == self.keys, "retime_keys")
        n = self.sql(f"""SELECT COUNT(*) FROM `{TABLE}` WHERE name LIKE '{prefix}%' OR appointment_date='{day}'
                        OR department='{booking.DEPT}'""")
        check(n == str(len(raw)), "retime_scope")
        return [
            dict(zip(("booking", "patient", "doctor", "start", "end", "state"), row, strict=True))
            for row in raw
        ]

    def calendar(self):
        q = self.query
        days = self.sql(f"""SELECT day,TIME_FORMAT(from_time,'%H:%i:%s'),TIME_FORMAT(to_time,'%H:%i:%s')
              FROM `tabHealthcare Schedule Time Slot` WHERE parent='{SCHEDULE}' AND parenttype='Practitioner Schedule'
              AND parentfield='time_slots' AND duration=30 AND maximum_appointments=0 ORDER BY idx""")
        slots = [tuple(row.split("\t")) for row in days.splitlines()]
        check(slots == intervals(q["start"][:10]), "retime_availability")
        check(
            all(
                (q[prefix + "start"][11:], q[prefix + "end"][11:]) in {v[1:] for v in slots}
                for prefix in ("", "new_")
            ),
            "retime_slots",
        )
        found = self.sql(f"""SELECT DISTINCT cs.parent FROM `tabPractitioner Service Unit Schedule` cs
              JOIN `tabPractitioner Schedule` s ON s.name=cs.schedule AND s.disabled=0
              JOIN `tabHealthcare Service Unit` u ON u.name=cs.service_unit
              JOIN `tabHealthcare Service Unit Type` t ON u.service_unit_type=t.name
              WHERE cs.parenttype='Healthcare Practitioner' AND cs.parentfield='practitioner_schedules'
              AND s.name='{SCHEDULE}' AND u.name=CONCAT('Room-',cs.parent) AND u.allow_appointments=1
              AND t.allow_appointments=1 AND t.overlap_appointments=0 AND u.overlap_appointments=0
              AND u.service_unit_capacity=1 AND t.disabled=0""")
        check(set(found.splitlines()) == {r["doctor"] for r in self.original}, "retime_calendar")

    def protected(self):
        sums = booking.Oracle.snapshot(self)
        records = [dict(zip(self.columns, row, strict=True)) for row in sums[TABLE]]
        for r in records:
            if r["name"] == self.query["booking"]:
                for key in ("modified", "modified_by", "appointment_time", "appointment_datetime"):
                    del r[key]
        sums[TABLE] = sorted(records, key=lambda r: r["name"])
        for t in (
            "tabAppointment Type",
            "tabPractitioner Schedule",
            "tabPractitioner Service Unit Schedule",
            "tabHealthcare Schedule Time Slot",
            "tabHealthcare Service Unit",
            "tabHealthcare Service Unit Type",
            "tabEvent",
            "tabDocShare",
            "tabUser Permission",
            "tabService Request",
            "tabProcedure Prescription",
        ):
            exists = self.sql(
                "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME="
                + self.quote(t)
            )
            if exists != "1" and t in ("tabService Request", "tabProcedure Prescription"):
                continue
            check(exists == "1", "retime_snapshot_tables")
            value = self.sql(f"CHECKSUM TABLE `{t}` EXTENDED").split("\t")[-1]
            check(value.isdecimal(), "retime_checksum")
            sums[t] = value
        return sums

    def verify(self, sid, current):
        count = self.sql(
            "SELECT COUNT(*) FROM `tabSessions` WHERE user="
            + self.quote(ACTOR)
            + " AND sid="
            + self.quote(sid)
        )
        authority = count == "1" and sid == current and self.principal() and self.grants()
        traces = self.sql("""SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE()
          AND EVENT_OBJECT_TABLE='tabPatient Appointment' AND TRIGGER_NAME IN
          ('audit_appointment_create','audit_appointment_write','audit_appointment_delete')""")
        check(traces == "3", "retime_audit_lost")
        mutations = self.fetch("SELECT HEX(JSON_ARRAY(permitted)) FROM retime_observations")
        after, seen_ok = self.protected(), self.seen_ok()
        intact = after == self.before and seen_ok
        q = self.query
        key = self.quote(q["booking"])
        status = self.rows(TABLE, ["status", "modified_by"], "name=" + key)
        moved = self.sql(f"""SELECT COUNT(*) FROM ({_source()}) x WHERE x.booking={key} AND x.state='confirmed'
              AND x.stamp='{q["new_start"]}' AND x.finishes='{q["new_end"]}'
              AND NOT EXISTS(SELECT 1 FROM `{TABLE}` b WHERE b.name<>{key}
                AND (b.practitioner=x.doctor OR b.patient=x.patient) AND b.status NOT IN ('Cancelled','No Show')
                AND b.appointment_datetime<x.finishes
                AND DATE_ADD(b.appointment_datetime,INTERVAL b.duration MINUTE)>x.stamp)""")
        used = self.sql(f"""SELECT COUNT(*) FROM `{TABLE}` WHERE practitioner='{q["doctor"]}'
            AND status NOT IN ('Cancelled','No Show') AND appointment_datetime<'{q["end"]}'
            AND DATE_ADD(appointment_datetime,INTERVAL duration MINUTE)>'{q["start"]}'""")
        exists = len(status) == 1 and status[0][0] == "Confirmed"
        facts = verdict(
            authority,
            intact,
            self.opened,
            mutations,
            exists,
            moved == "1" and status == [["Confirmed", ACTOR]],
            exists and used == "0",
        )
        return dict(
            role=authority,
            read_only=not mutations and exists,
            preserved=intact,
            cause=_cause(self.before, after, seen_ok),
            facts=dict(
                facts,
                tables=len(self.before),
                initial=self.original,
                activity=events.digest([facts, mutations]),
            ),
        )


_RETIME = (
    session._CANCEL.split('if(mode==="confirm"')[0]
    + r"""
const [,,day,clock,who] = arguments;
const plain=e=>e.innerText.replace(/\s+/g," ").trim();
if(mode==="adjust"){
    if(blocked)return null;
    const button=exact(document,".page-head button,.page-head .dropdown-item,.custom-actions button,.form-inner-toolbar button",/^Reschedule$/i);
    if(button)return {action:button};
    if(window.scrollY>0)return {action:{type:"scroll",dx:0,dy:-620}};
    return null;
}
if(mode==="why"){
    const cards=modal.map(plain).join(" ");
    const changed=all(document,".page-head .indicator-pill").some(e=>box(e)&&/not saved/i.test(plain(e)));
    return [
        modal.length?"dialog":"",overlay.length?"overlay":"",changed?"dirty":"",
        /permi|denied|authori/i.test(cards)?"rights":"",
        /\bhealthcare settings\b/i.test(cards)?"settings":"",
        /\b(?:event|calendar)\b/i.test(cards)?"calendar":"",
        /\b(?:read|view|fetch)\b/i.test(cards)?"read":"",
        /\b(?:write|edit|change|update|create|insert|delete|submit)\b/i.test(cards)?"write":"",
        /please|mandatory|required|missing|invalid/i.test(cards)?"validation":"",
        /overlap|already|booked|conflict/i.test(cards)?"collision":"",
        /payment|fee validity|invoice/i.test(cards)?"billing":"",
        /customer|patient|practitioner/i.test(cards)?"person":"",
        /service unit|schedule|slot/i.test(cards)?"room":"",
        /you want|confirm|are you sure/i.test(cards)?"confirmation":"",
        /exception|traceback|server error/i.test(cards)?"exception":"",
        /appointment type/i.test(cards)?"kind":"",
        /saved|success/i.test(cards)?"notice":""
    ].filter(Boolean).join("_")||"other";
}
if(mode==="finish" && modal.length===1 && all(document,".form-layout").some(box)){
    // The form refresh can ask to read Healthcare Settings to draw the
    // invoice button. Only close this optional read notice. Never open it,
    // dismiss an appointment refusal, or use a notification as proof of save.
    const panel=modal[0], message=plain(panel);
    if(/\bhealthcare settings\b/i.test(message) && /permission|not permitted|denied/i.test(message)
       && !/patient|appointment|practitioner|save|cancel|confirm|delete|submit|login|sign in|write|edit|create|update|amend|change|fee validity|payment|invoice|collision|conflict|error|exception|traceback/i.test(message)){
        const close=all(panel,'.modal-header .btn-modal-close,.modal-header [data-dismiss="modal"],.modal-header button[aria-label="Close"]').filter(shown);
        if(close.length===1) return {dismiss:click(close[0])};
    }
}
if(mode==="finish"){
    if(blocked||all(document,".page-head .indicator-pill").some(e=>box(e)&&/not saved/i.test(plain(e))))return null;
    return {form:true};
}
if(modal.length!==1)return mode==="probe"?"dialog":null;
const pane=modal[0];
const title=all(pane,".modal-title").some(e=>box(e)&&/^available slots$/i.test(plain(e)));
const displayed=(field,value)=>all(pane,"[data-fieldname="+field+"] input").some(e=>
    box(e)&&click(e)&&e.value===value&&e.scrollLeft===0&&e.scrollWidth<=e.clientWidth+1);
const clinician=displayed("practitioner",who),date=displayed("appointment_date",day);
const hours=all(pane,"button").filter(e=>box(e)&&/^\d\d:\d\d\b/.test(plain(e)));
const timed=hours.filter(e=>shown(e)&&token(e,/\b\d\d:\d\d\b/)===clock);
const slots=timed.filter(e=>{
    if(plain(e)===clock)return true;
    const badges=all(e,".badge").filter(b=>box(b)&&click(b));
    if(badges.length!==1)return false;
    // Desk can render the uninitialized count as the literal "undefined"
    // for a non-overlap schedule. No inference of remaining capacity: the
    // trusted signal is the unique enabled time, verified upon save.
    const suffix=plain(badges[0]);
    return (suffix==="1"||suffix==="undefined") && plain(e)===clock+" "+suffix;
});
if(mode==="probe")return [
    title?"heading":"",clinician?"physician":"",date?"day":"",hours.length?"times":"",
    timed.length?"target":"",timed.length>1?"multiple":"",slots.length===1?"slot":"",
    timed.some(e=>all(e,".badge").some(box))?"badge":"",
    timed.some(e=>/undefined/.test(plain(e)))?"literal":"",
    timed.some(e=>/^\d\d:\d\d:\d\d/.test(plain(e)))?"seconds":"",
    slots.some(e=>e.matches(".btn-outline-primary"))?"selected":"",
    exact(pane,".modal-footer button",/^book$/i)?"canbook":""
].filter(Boolean).join("_")||"none";
if(!title||!clinician||!date||timed.length!==1||slots.length!==1)return null;
if(mode==="slot")return click(slots[0]);
if(mode==="book"&&slots[0].matches(".btn-outline-primary")&&
    all(pane,"button.btn-outline-primary").filter(shown).length===1){
    return exact(pane,".modal-footer button",/^book$/i);
}
return null;
"""
)


class Desk(session.Desk):
    def reference(self):
        # Stop the common, visible-only booking reader before its action menu.
        for step in super().reference():
            yield step
            if step.get("reviewed"):
                break
        else:
            raise shared._Diagnostic("retime_no_identity")
        q = self.query

        def see(phase):
            args = (self.path, q["new_start"][:10], q["new_start"][11:16], q["doctor"])
            try:
                return self.stable("retime_" + phase, _RETIME, phase, *args)
            except shared._Diagnostic:
                if phase == "finish":
                    summary = self.browser.evaluate(_RETIME, "why", *args)
                    if isinstance(summary, str) and set(summary.split("_")) <= {
                        "dialog",
                        "overlay",
                        "dirty",
                        "rights",
                        "settings",
                        "calendar",
                        "read",
                        "write",
                        "validation",
                        "collision",
                        "billing",
                        "person",
                        "room",
                        "confirmation",
                        "exception",
                        "kind",
                        "notice",
                        "other",
                    }:
                        raise shared._Diagnostic("retime_save_" + summary) from None
                    raise
                if phase not in ("slot", "book"):
                    raise
                summary = self.browser.evaluate(_RETIME, "probe", *args)
                if isinstance(summary, str) and re.fullmatch(
                    "(?:heading|physician|day|times|target|multiple|badge|literal|seconds|slot|selected|canbook|dialog|none|_)+",
                    summary,
                ):
                    raise shared._Diagnostic("retime_" + phase + "_" + summary) from None
                raise

        for _ in range(6):
            op = see("adjust")
            yield op
            if op["action"]["type"] == "click":
                break
        else:
            raise shared._Diagnostic("retime_menu")
        yield {"action": see("slot")}
        yield {"action": see("book")}
        final = see("finish")
        if "dismiss" in final:
            yield {"action": final["dismiss"]}
            final = see("finish")
        check(final == {"form": True}, "retime_return")
        changed = dict(q, start=q["new_start"], end=q["new_end"])
        for _ in range(6):
            view = self.form(self.path)
            vals = view["values"]
            if vals.get("clock") and vals.get("day"):
                seen = dict(self.proof, **vals)
                row = booking._visible(seen, self.origin)
                if session.matches(row, changed):
                    yield dict(records=True)
                    return
            if not view.get("action"):
                break
            yield {"action": view["action"]}
        raise shared._Diagnostic("retime_after_clock")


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
    zone = ward._guard("retime_zone", paired._site_zone, db)
    demo = ward._guard("retime_design", station._fixture, profile, zone)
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
    ward._guard("retime_setup", station._install, base.SITE, secret, demo, zone)
    stage.write_text("baseline SQL readback")
    oracle = ward._guard("retime_sql_setup", station.Oracle, db, demo, task, profile, zone)
    binding = marley._sha(json.dumps([PREPARATION, zone, oracle.original], separators=(",", ":")).encode())
    marley._send(
        output,
        {
            "value": {
                "baseline": baseline,
                "role": station.ROLE,
                "cohort": binding,
                "preparation": PREPARATION,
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
            return ward._guard("retime_sql_verify", oracle.verify, sid, shared._sid(browser))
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
            try:
                result = ward._guard("retime_navigation", next, desk.steps)
            except shared._Diagnostic as exc:
                # This diagnostic is terminal. Its categories never return to
                # the action generator, nor can they create a scored record.
                if not str(exc).startswith("retime_save_"):
                    raise
                category = "unknown"
                try:
                    receipt = oracle.verify(sid, shared._sid(browser))
                    if not receipt["preserved"]:
                        category = "collateral_" + receipt["cause"]
                    elif receipt["read_only"]:
                        category = "unchanged"
                    else:
                        category = "changed" if receipt["facts"]["scope_safe"] else "otherwrite"
                except Exception:
                    pass
                raise shared._Diagnostic(str(exc) + "_" + category) from None
            if "records" in result:
                ward._guard("retime_clock_check", oracle.check_display, desk.clocks)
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
