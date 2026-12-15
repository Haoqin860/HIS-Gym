"""Read-only appointment review in a sealed Marley sandbox.

The candidate service restores a single synthetic site. The navigator never
receives an event witness or the contents of the SQL observation.
"""

from __future__ import annotations

import json
import re
import sys
from urllib.parse import quote, urlencode

if __package__:
    from . import booking_events as events
    from . import booking_observation as observation
    from . import booking_sql
    from . import paired_marley_worker as paired
else:
    import booking_events as events
    import booking_observation as observation
    import booking_sql
    import paired_marley_worker as paired

ward, shared, marley, check = paired.ward, paired.shared, paired.marley, paired.check
ROLE = "Benchmark Appointment Reader"
ACTOR = "appointment-reader@example.invalid"
APPOINTMENT = "Patient Appointment"
TABLE = "tab" + APPOINTMENT
BASE = "/app/patient-appointment"
DEPT = "Clinic-Review"
READ_ONLY = (*ward.MUTATIONS, "export", "print", "email", "report")
STATES = ("Scheduled", "Open", "Confirmed", "Checked In", "Checked Out", "Closed", "Cancelled", "No Show")


def _fixture(profile, zone):
    return dict(records=events.events(profile), profile=profile)


def _seed(frappe, demo):
    company = frappe.db.get_value("Company", {}, "name")
    check(company, "booking_company")

    def put(model, key, **data):
        check(not frappe.db.exists(model, key), "booking_key_collision")
        frappe.get_doc(dict(doctype=model, name=key, **data)).db_insert()

    for key in sorted({r["patient"] for r in demo["records"]}):
        customer = "Customer-" + key
        put("Customer", customer, customer_name=customer, customer_type="Individual")
        put(
            "Patient", key, patient_name=key, first_name=key, customer=customer, sex="Female", status="Active"
        )
    put("Medical Department", DEPT, department=DEPT)
    for key in sorted({r["doctor"] for r in demo["records"]}):
        put(
            "Healthcare Practitioner",
            key,
            practitioner_name=key,
            first_name=key,
            department=DEPT,
            status="Active",
        )
    for r in demo["records"]:
        day, clock = r["start"].split(" ")
        put(
            APPOINTMENT,
            r["booking"],
            title=r["booking"],
            patient=r["patient"],
            patient_name=r["patient"],
            practitioner=r["doctor"],
            practitioner_name=r["doctor"],
            appointment_for="Practitioner",
            department=DEPT,
            appointment_date=day,
            appointment_time=clock,
            appointment_datetime=r["start"],
            duration=30,
            company=company,
            status=r["state"].capitalize(),
            docstatus=0,
        )


def _install(site, secret, demo, zone):
    import frappe
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.permissions import add_permission, update_permission_property
    from frappe.utils.password import update_password

    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        apps = frappe.get_all("Installed Application", fields=["app_name"])
        for app in marley.DESK_SETUP_APPS:
            check(sum(a.app_name == app for a in apps) == 1, "booking_apps")
            enable_setup_wizard_complete(app)
        check(frappe.is_setup_complete(), "booking_desk")
        check(
            not frappe.db.exists("Role", ROLE) and not frappe.db.exists("User", ACTOR),
            "booking_role_collision",
        )
        frappe.get_doc(doctype="Role", role_name=ROLE, desk_access=1).insert()
        add_permission(APPOINTMENT, ROLE, permlevel=0, ptype="read")
        for op in ("share", "print", "export", "email", "report"):
            update_permission_property(APPOINTMENT, ROLE, 0, op, 0)
        frappe.clear_cache(doctype=APPOINTMENT)
        frappe.get_doc(
            doctype="User",
            email=ACTOR,
            first_name="Booking Reviewer",
            language="en",
            user_type="System User",
            time_zone=paired.USER_ZONE,
            enabled=1,
            send_welcome_email=0,
            roles=[{"role": ROLE}],
        ).insert()
        update_password(ACTOR, secret, logout_all_sessions=False)
        from frappe import defaults

        defaults.set_user_default("date_format", shared.DATE_STYLE, user=ACTOR)
        check(defaults.get_defaults(user=ACTOR).get("date_format") == shared.DATE_STYLE, "booking_day_format")
        ward._guard("booking_seed", _seed, frappe, demo)
        frappe.db.commit()
        roles = set(frappe.get_roles(ACTOR))
        check(ROLE in roles and roles <= Oracle.allowed_roles, "booking_actor")
        access = frappe.get_meta(APPOINTMENT).get_permlevel_access
        check(
            set(access("read", user=ACTOR)) == {0}
            and not access("write", user=ACTOR)
            and frappe.has_permission(APPOINTMENT, "read", user=ACTOR),
            "booking_permission",
        )
        for model in (APPOINTMENT, "Patient", "Healthcare Practitioner", "Patient Encounter"):
            check(
                not any(frappe.has_permission(model, op, user=ACTOR) for op in ward.MUTATIONS),
                "booking_mutation_grant",
            )
        check(
            frappe.db.get_value("User", ACTOR, "time_zone") == paired.USER_ZONE
            and frappe.db.get_single_value("System Settings", "time_zone") == zone,
            "booking_zone",
        )
    finally:
        frappe.destroy()


def _source():
    # Date and Time are wall-clock fields. Explicitly require the redundant
    # Datetime to describe the same slot in an otherwise unmodified site.
    return f"""SELECT b.name AS booking,p.name AS patient,h.name AS doctor,
      DATE_FORMAT(b.appointment_datetime,'%Y-%m-%d %H:%i:%s') AS stamp,
      DATE_FORMAT(DATE_ADD(b.appointment_datetime,INTERVAL 30 MINUTE),'%Y-%m-%d %H:%i:%s') AS finishes,
      LOWER(b.status) AS state
      FROM `tabPatient Appointment` b
      JOIN tabPatient p ON p.name=b.patient AND p.patient_name=p.name AND p.status='Active'
      JOIN `tabHealthcare Practitioner` h ON h.name=b.practitioner
        AND h.practitioner_name=h.name AND h.status='Active' AND h.department=b.department
      JOIN `tabMedical Department` d ON h.department=d.name AND d.department=d.name
      JOIN tabCompany c ON c.name=b.company
      WHERE b.duration=30 AND b.appointment_for='Practitioner' AND b.docstatus=0
        AND b.title=b.name AND b.patient_name=b.patient AND b.practitioner_name=b.practitioner
        AND b.status IN ('Confirmed','Cancelled') AND b.department='{DEPT}'
        AND b.appointment_datetime=TIMESTAMP(b.appointment_date,b.appointment_time)
        AND MICROSECOND(b.appointment_datetime)=0"""


class Oracle(ward.Oracle):
    actor, role = ACTOR, ROLE
    allowed_roles = (ward.ROLE_SET - {ward.ROLE}) | {ROLE}

    def __init__(self, sql, demo, task, profile, zone):
        self.sql, self.zone, self.profile = sql, zone, profile
        self.keys = {r["booking"] for r in demo["records"]}
        self.query = events.query(task, profile)
        self.original = self.history()
        self.initial_witness = events.witness(profile, self.original)
        self.pristine = self.answer()
        check(self.principal() and self.grants(), "booking_sql_role")
        columns = [s.split("\t")[0] for s in sql("SHOW COLUMNS FROM `tabPatient Appointment`").splitlines()]
        check(
            {
                "name",
                "modified",
                "modified_by",
                "patient",
                "practitioner",
                "duration",
                "appointment_date",
                "appointment_time",
                "appointment_datetime",
                "status",
            }
            <= set(columns),
            "booking_columns",
        )
        self.columns = [k for k in columns if k != "_seen"]
        self.receipts = self.seen() if "_seen" in columns else None
        self.before = self.snapshot()

    def principal(self):
        return (
            super().principal()
            and paired._site_zone(self.sql) == self.zone
            and self.rows("tabUser", ["time_zone"], "name=" + self.quote(ACTOR)) == [[paired.USER_ZONE]]
        )

    def grants(self):
        where = "role=" + self.quote(ROLE)
        grants = self.rows("tabCustom DocPerm", ["parent", "permlevel", "read", *READ_ONLY], where)
        return grants == [[APPOINTMENT, 0, 1, *([0] * len(READ_ONLY))]] and not self.rows(
            "tabDocPerm", ["name"], where
        )

    def seen(self):
        return dict(self.rows(TABLE, ["name", "_seen"]))

    def history(self):
        raw = self.fetch(
            f"SELECT HEX(JSON_ARRAY(booking,patient,doctor,stamp,finishes,state)) "
            f"FROM ({_source()}) x ORDER BY booking"
        )
        prefix = events.series(self.profile)
        day = self.query["date"]
        n = self.sql(f"""SELECT COUNT(*) FROM `tabPatient Appointment`
             WHERE name LIKE '{prefix}%' OR appointment_date BETWEEN '{day}' AND DATE_ADD('{day}',INTERVAL 1 DAY)
                OR department='{DEPT}'""")
        check(n == str(len(raw)) and {row[0] for row in raw} == self.keys, "booking_sql_scope")
        return [
            dict(zip(("booking", "patient", "doctor", "start", "end", "state"), r, strict=True)) for r in raw
        ]

    def answer(self):
        def fetch(sql):
            return [line.split("\t") for line in self.sql(sql).splitlines()]

        return booking_sql.records(self.query, _source(), fetch)

    def snapshot(self):
        tables = tuple(k for k in shared.TABLES if k != TABLE) + (
            "tabPatient",
            "tabVital Signs",
            "tabInpatient Occupancy",
        )
        raw = self.sql("CHECKSUM TABLE " + ",".join(f"`{name}`" for name in tables) + " EXTENDED")
        sums = {}
        for line in raw.splitlines():
            name, value = line.rsplit("\t", 1)
            k = name.rsplit(".", 1)[-1]
            check(k not in sums and value.isascii() and value.isdecimal(), "booking_checksum")
            sums[k] = value
        check(set(sums) == set(tables), "booking_protection")
        sums[TABLE] = self.rows(TABLE, self.columns)
        sums["tabUser"] = self.rows("tabUser", ["name", "enabled", "user_type", "time_zone"])
        return sums

    def verify(self, sid, current):
        result = super().verify(sid, current)
        return dict(result, events_sha256=events.witness(self.profile, self.history()))

    def check_display(self, clocks):
        expected = {r["booking"]: r["start"] for r in self.original}
        check(clocks == expected, "booking_display_time")


# All lifecycle states. No patient, clinician, day, booking or answer filter.
_ROUTE = (
    BASE
    + "/view/list?"
    + urlencode({"status": json.dumps(["in", STATES], separators=(",", ":"))}, quote_via=quote)
)

_OVERLAY = 'if ([...document.querySelectorAll("#freeze, .modal-backdrop")].some(box)) return null;'
check(ward._DOM.strip().endswith(_OVERLAY), "booking_dialog_pin")
_VIEW = (
    ward._DOM.strip().removesuffix(_OVERLAY)
    + r"""
const [mode,path]=arguments;
const here=location.pathname.replace(/\/$/,"");
const all=(root,css)=>[...root.querySelectorAll(css)];
const isList=/^\/app\/patient-appointment(?:\/view\/list)?$/.test(here);
const key=/\bA[A-F0-9]{8}\b/;
const active=/\b(?:Confirmed|Cancelled|Canceled)\b/i;
const link=/^\/app\/patient-appointment\/A[A-F0-9]{8}\/?$/;
const overlay = all(document,"#freeze,.modal-backdrop").filter(box);
const modal = all(document,".modal,[role=dialog]").filter(box);
const blocked = modal.length>0 || overlay.length>0;
if(mode==="diagnostic"){
    const buttons=all(document,".filter-x-button,.clear-filters").filter(e=>click(e));
    const rows=all(document,".list-row").filter(box);
    const links=rows.flatMap(r=>all(r,"a[href]").filter(box));
    const matches=links.filter(e=>link.test(e.pathname));
    const text=modal.map(e=>e.innerText).join(" ");
    return {list:isList,tab:here.startsWith("/app/patient-appointment"), form:!!path && path===here,
        layout:all(document,".form-layout").some(box), related:link.test(here),
        ancillary:/healthcare settings/i.test(text),config:/settings|setup|configure/i.test(text), missing:/missing|not found|does not exist/i.test(text),
        currency:/company|currency/i.test(text), reason:/mandatory|required/i.test(text),
        service:/service|unit|hospital/i.test(text), redirect:/login|access/i.test(here),
        freeze:!!overlay.length, notice:!!modal.length, denied:/permission|not permitted|denied/i.test(text),
        dept:/department/i.test(text), patient:/patient/i.test(text), staff:/practitioner/i.test(text),
        invalid:/not valid|invalid/i.test(text), failed:/error|failed/i.test(text),
        calendar:/\/calendar\b/i.test(here), modal:blocked, clear:buttons.length>0,
        empty:all(document,".no-result,.no-results,.msg-box,.no-result-box").some(box),
        rows:!!rows.length, ten:rows.length===10, anchor:!!links.length, code:!!matches.length,
        hit:matches.some(e=>click(e)), ordinary:all(document,".list-view-container,.list-view").some(box)};
}
// The native invoice-button refresh may ask to read Healthcare Settings.
// Dismiss only that one informational denial with its visible close control.
// Never request settings, dismiss a clinical denial, or read occluded fields.
if(mode==="form" && path===here && link.test(here) && modal.length===1 &&
   all(document,".form-layout").some(box)){
    const panel=modal[0], message=panel.innerText.replace(/\s+/g," ").trim();
    if(/\bhealthcare settings\b/i.test(message) && /permission|not permitted|denied/i.test(message)
            && !/patient|appointment|practitioner|save|cancel|confirm|delete|submit|login|sign in/i.test(message)){
        const close=all(panel,'.modal-header .btn-modal-close,.modal-header [data-dismiss="modal"],.modal-header button[aria-label="Close"]').filter(e=>click(e));
        if(close.length===1 && !close[0].disabled) return {dismiss:click(close[0])};
    }
}
if(blocked) return null;
if(mode==="list"){
    if(!isList) return null;
    const rows=all(document,".list-row").filter(box);
    if(!rows.length && !all(document,".no-result,.list-view .no-results,.list-view .msg-box,.no-result-box").some(box)) {
        if(all(document,".filter-x-button,.clear-filters").some(e=>click(e))) return {rows:[]};
        return null;
    }
    const result=[];
    for(const row of rows){
        const targets=all(row,"a[href]").filter(e=>box(e) && link.test(e.pathname));
        const a=targets.find(e=>click(e) && token(e,key)) || targets.find(e=>click(e)) || targets[0];
        if(!a || new Set(targets.map(e=>e.pathname)).size!==1) return null;
        // The href is only a transition guard. The visible label is mandatory.
        const booking=token(row,key);
        const action=click(a) || move(a) || move(row);
        if(!action) return null;
        result.push({route:a.pathname.replace(/\/$/,""),booking,action,status:token(row,active)});
    }
    return {rows:result};
}
if(mode==="reset" && isList){
    for(const b of all(document,".filter-x-button,.clear-filters,.list-view button")){
        if(!b.disabled && click(b) && (b.matches(".filter-x-button,.clear-filters") ||
            /^clear (all )?filters$/i.test(b.innerText.trim()))) return click(b);
    }
    return null;
}
if(here!==path || !link.test(here) || !all(document,".form-layout").some(box)) return null;
if(mode==="back"){
    for(const a of all(document,"#navbar-breadcrumbs a[href], .breadcrumb a[href]")){
        if(/^\/app\/patient-appointment(?:\/view\/list)?\/?$/.test(a.pathname) && click(a)) return click(a);
    }
    return null;
}
const values={}, add=(k,v)=>{
    if(v && k in values && values[k].toLowerCase()!==v.toLowerCase()) values.conflict=true;
    else if(v) values[k]=v;
};
for(const head of all(document,".page-head, .form-sidebar")){
    add("booking",token(head,key));
    add("status",token(head,active));
}
let action;
for(const [name,field,pattern] of [
    ["booking","name",key],["patient","patient",/\bPT[A-F0-9]{6}\b/],
    ["doctor","practitioner",/\bDR[A-F0-9]{6}\b/],["day","appointment_date",null],
    ["clock","appointment_time",null],["status","status",active]
]){
    for(const c of all(document,'.form-layout [data-fieldname="'+field+'"]')){
        if(!box(c)){
            const head=c.closest(".form-section")?.querySelector(".section-head.collapsed");
            if(!values[name] && name!=="booking") action ||= click(head);
            continue;
        }
        for(const e of all(c,"input,select,.control-value,.like-disabled-input,.control-value a,.static-area")){
            if(!box(e)) continue;
            if(pattern) add(name,token(e,pattern));
            if(!visible(e)) continue;
            const text=(e.tagName==="INPUT"?e.value:e.tagName==="SELECT"?
                e.selectedOptions[0]?.text||"":e.innerText).trim();
            if(text && (!pattern || pattern.test(text))) add(name,pattern?text.match(pattern)[0]:text);
        }
        if(!values[name] && name!=="booking") action ||= move(c);
    }
}
return {values,action:action||null};
"""
)


def _visible(values, listed):
    uid = values.get("booking") or listed.get("booking")
    check(
        uid
        and (not listed.get("booking") or uid == listed["booking"])
        and BASE + "/" + uid == listed["route"]
        and not values.get("conflict"),
        "booking_visible_id",
    )
    state = values.get("status") or listed.get("status")
    check(
        state and (not listed.get("status") or state.lower() == listed["status"].lower()),
        "booking_visible_state",
    )
    day = values["day"].strip()
    clock = values["clock"].strip()
    check(
        re.fullmatch(r"\d{4}-\d\d-\d\d", day)
        and re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?", clock, re.I),
        "booking_visible_clock",
    )
    stamp = paired._visible_time(day + " " + clock)
    check(stamp[:10] == day, "booking_date_order")
    return observation.display_row(uid, values["patient"], values["doctor"], day, stamp[11:16], state)


class Desk(ward.Desk):
    def form(self, path):
        try:
            return self.stable("booking_form", _VIEW, "form", path)
        except shared._Diagnostic:
            info = self.browser.evaluate(_VIEW, "diagnostic", path) or {}
            tags = (
                "form",
                "layout",
                "related",
                "list",
                "tab",
                "freeze",
                "notice",
                "denied",
                "patient",
                "dept",
                "staff",
                "currency",
                "missing",
                "config",
                "ancillary",
                "reason",
                "service",
                "invalid",
                "failed",
                "redirect",
            )
            flags = "_".join(k for k in tags if info.get(k) is True)
            raise shared._Diagnostic("booking_form_" + (flags or "unknown")) from None

    def listing(self):
        try:
            return self.stable("booking_list", _VIEW, "list", None)["rows"]
        except shared._Diagnostic:
            detail = self.browser.evaluate(_VIEW, "diagnostic", None) or {}
            tags = (
                "list",
                "tab",
                "calendar",
                "modal",
                "freeze",
                "notice",
                "denied",
                "dept",
                "patient",
                "staff",
                "invalid",
                "failed",
                "clear",
                "empty",
                "rows",
                "ten",
                "anchor",
                "code",
                "hit",
                "ordinary",
            )
            flags = "_".join(k for k in tags if detail.get(k) is True)
            raise shared._Diagnostic("booking_list_" + (flags or "unknown")) from None

    def open(self, size):
        self.browser.open(_ROUTE)
        try:
            rows = self.queue(size)
        except shared._Diagnostic:
            # Native list route for desks that ignore the status query.
            # Never dismiss an error or act on a modal behind the scenes.
            info = self.browser.evaluate(_VIEW, "diagnostic", None) or {}
            if info.get("modal") or not info.get("tab"):
                raise
            self.browser.open(BASE + "/view/list")
            rows = self.queue(size)
        if len(rows) != size:
            clear = self.browser.evaluate(_VIEW, "reset", None)
            if clear:
                self.browser.act(clear)
                rows = self.queue(size)
        check(len(rows) == size, "booking_incomplete_queue")
        self.routes = [r["route"] for r in rows]
        check(len(set(self.routes)) == size, "booking_duplicate_route")
        self.steps = self.reference()
        self.clocks = {}

    def queue(self, size):
        rows = self.listing()
        for _ in range(3):
            if len(rows) == size:
                break
            rows = self.listing()
        return rows

    def reference(self):
        observed = []
        for path in self.routes:
            for attempt in range(6):
                rows = self.queue(len(self.routes))
                if not rows and attempt == 0:
                    clear = self.browser.evaluate(_VIEW, "reset", None)
                    if clear:
                        yield dict(action=clear)
                        continue
                check(sorted(r["route"] for r in rows) == sorted(self.routes), "booking_queue_changed")
                item = next(r for r in rows if r["route"] == path)
                yield dict(action=item["action"])
                if item["action"]["type"] == "click":
                    break
            else:
                raise shared._Diagnostic("booking_list_navigation")
            values = {}
            dismissed = False
            for _ in range(8):
                view = self.form(path)
                if "dismiss" in view:
                    check(not dismissed and view["dismiss"]["type"] == "click", "booking_notice_repeated")
                    dismissed = True
                    yield dict(action=view["dismiss"])
                    continue
                for name, value in view["values"].items():
                    check(
                        name != "conflict" and (name not in values or values[name] == value),
                        "booking_form_drift",
                    )
                    values[name] = value
                missing = [
                    k
                    for k in ("booking", "patient", "doctor", "day", "clock", "status")
                    if not values.get(k) and not item.get(k)
                ]
                if not missing:
                    break
                if not view["action"]:
                    raise shared._Diagnostic("booking_visible_missing_" + "_".join(missing))
                yield dict(action=view["action"])
            else:
                raise shared._Diagnostic("booking_form_navigation")
            entry = _visible(values, item)
            observed.append(entry)
            self.clocks[entry["booking"]] = entry["date"] + " " + entry["start"] + ":00"
            if len(observed) < len(self.routes):
                yield dict(action=self.stable("booking_return", _VIEW, "back", path))
        yield dict(records=observation.answer(self.query, observed))


def _entry(*args):
    try:
        paired._serve(*args, station=sys.modules[__name__], list_path=BASE + "/")
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    marley._run_native = _entry
    marley._worker()
