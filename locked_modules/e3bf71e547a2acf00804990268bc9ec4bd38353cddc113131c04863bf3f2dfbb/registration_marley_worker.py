"""Visit the Patient list and switch to the stock Desk report in the same read-only session."""

import json
import re
import sys
from datetime import datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

if __package__:
    from . import registration_events as events
    from . import visit_marley_worker as visit
else:
    import registration_events as events
    import visit_marley_worker as visit

clinic, shared, check, guard = visit.clinic, visit.shared, visit.check, visit.guard
ACTOR, DATE_STYLE, ZONE = visit.ACTOR, visit.DATE_STYLE, "Asia/Shanghai"
ROLE = clinic.role_for(visit.COUNTS)
marley = visit.marley
check(ROLE == "Physician", "registration_role")


def _clock(value, source, target):
    wall = datetime.fromisoformat(value)
    local = wall.replace(tzinfo=ZoneInfo(source))
    dest = local.astimezone(ZoneInfo(target))
    for t in (local, dest):
        check(
            t.utcoffset() == t.replace(fold=1).utcoffset() and t.microsecond == 0, "registration_transition"
        )
        if t.tzinfo.key == ZONE:
            check(t.utcoffset() == timedelta(hours=8), "registration_clock")
    check(dest.astimezone(local.tzinfo).replace(tzinfo=None) == wall, "registration_gap")
    return dest.strftime(events.FORMAT)


def fixture(profile):
    return dict(rows=[dict(r, code=r["patient"]) for r in events.events(profile)])


def _seed(frappe, cohort, zone):
    display = cohort["rows"][0]["name"]
    check(not frappe.db.exists("Patient", {"patient_name": display}), "registration_name")
    for r in cohort["rows"]:
        key = r["code"]
        customer = "C" + key
        check(
            not frappe.db.exists("Patient", key) and not frappe.db.exists("Customer", customer),
            "registration_existing_key",
        )
        frappe.get_doc(
            dict(doctype="Customer", name=customer, customer_name=display, customer_type="Individual")
        ).db_insert()
        frappe.get_doc(
            dict(
                doctype="Patient",
                name=key,
                first_name=display,
                patient_name=display,
                customer=customer,
                sex={"F": "Female", "M": "Male"}[r["gender"]],
                dob=r["birthday"],
                status="Active",
                creation=_clock(r["created"], ZONE, zone),
                modified=_clock(r["modified"], ZONE, zone),
            )
        ).db_insert()


def _preferences(display):
    # A user-selected column set for the ordinary Report view. No calculated
    # measures, aggregates, date filters, sort clues or list layout changes.
    return {
        "Report": {
            "fields": [
                [k, "Patient"] for k in ("name", "sex", "creation", "modified", "patient_name", "status")
            ],
            "filters": [["Patient", "patient_name", "=", display]],
        }
    }


def _verify_setup(task, cohort, profile):
    check(task == events.PATIENT and cohort == fixture(profile), "registration_seed")


def install(site, secret, task, cohort, profile):
    _verify_setup(task, cohort, profile)
    # Independent clone. Never add a privilege to the stock Physician or
    # borrow permission from Nursing User. The native site clock is unchanged.
    import frappe
    from frappe import defaults
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.utils.password import update_password

    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        zone = frappe.db.get_single_value("System Settings", "time_zone")
        for app in clinic.marley.DESK_SETUP_APPS:
            enable_setup_wizard_complete(app)
        check(zone and frappe.is_setup_complete(), "registration_setup")
        check(frappe.db.exists("Role", ROLE) and not frappe.db.exists("User", ACTOR), "registration_actor")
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
        check(defaults.get_defaults(user=ACTOR).get("date_format") == DATE_STYLE, "registration_format")
        guard("registration_insert", _seed, frappe, cohort, zone)
        frappe.db.commit()
        roles = set(frappe.get_roles(ACTOR))
        check(
            ROLE in roles
            and roles <= clinic._allowed(ROLE)
            and frappe.db.get_single_value("System Settings", "time_zone") == zone
            and frappe.db.get_value("User", ACTOR, "time_zone") == ZONE,
            "registration_identity",
        )
        check(
            all(frappe.has_permission("Patient", right, user=ACTOR) for right in ("read", "report")),
            "registration_no_report",
        )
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
                "registration_no_writes",
            )

        step = "settings_import"
        try:
            from frappe.model.utils import user_settings as pref

            step = "settings_actor"
            frappe.set_user(ACTOR)
            preferred = _preferences(cohort["rows"][0]["name"])
            step = "settings_write"
            pref.update_user_settings("Patient", preferred)
            step = "settings_read"
            raw = pref.get_user_settings("Patient")
            result = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
            check(result["Report"] == preferred["Report"], "registration_report_settings")
        except shared._Diagnostic:
            raise
        except Exception as exc:
            error = type(exc).__name__
            if error not in {
                "ModuleNotFoundError",
                "AttributeError",
                "TypeError",
                "ImportError",
                "KeyError",
                "ValueError",
            }:
                error = "other"
            raise shared._Diagnostic("registration_" + step + "_" + error) from None
    finally:
        frappe.destroy()


class Oracle(clinic.Oracle):
    def __init__(self, sql, task, profile, cohort):
        self.profile, self.task, self.sql = profile, task, sql
        self.query, self.model, self.actor, self.role, self.offset = (
            events.query(task, profile),
            "Patient",
            ACTOR,
            ROLE,
            480,
        )
        self.original = guard("registration_sql_projection", self.project)
        check(self.original == cohort and self.principal() and self.restricted(), "registration_initial")
        self.scope = {"Patient": {r["code"] for r in cohort["rows"]}}
        self.columns = {}
        for name in ("Patient", clinic.ENCOUNTER, clinic.SIGNS):
            fields = [row.split("\t", 1)[0] for row in sql(f"SHOW COLUMNS FROM `tab{name}`").splitlines()]
            check({"name", "modified", "modified_by"} <= set(fields), "registration_columns")
            self.columns[name] = fields
        self.before, self.seen = guard("registration_snapshot", self.snapshot)
        guard("registration_sql_answer", self.answer, self.original)
        self.initial_witness = self.current_witness

    def principal(self):
        pref = self.rows(
            "tabDefaultValue", ["defvalue"], "defkey='date_format' AND parent=" + self.quote(self.actor)
        )
        tz = self.rows("tabUser", ["time_zone"], "name=" + self.quote(self.actor))
        return self.role == ROLE and super().principal() and pref == [[DATE_STYLE]] and tz == [[ZONE]]

    def project(self):
        data = self.sql(
            "SELECT HEX(value) FROM tabSingles WHERE doctype='System Settings' AND field='time_zone'"
        )
        check(re.fullmatch(r"(?:[a-fA-F0-9]{2})+", data), "registration_site_clock")
        zone = bytes.fromhex(data).decode("ascii")
        raw = self.rows(
            "tabPatient",
            ["name", "patient_name", "dob", "sex", "creation", "modified", "status", "customer"],
            "patient_name=" + self.quote(self.query["name"]),
        )
        rows = []
        for key, label, birth, sex, opened, updated, state, customer in raw:
            check(
                state == "Active" and customer == "C" + key and sex in {"Female", "Male"},
                "registration_patient",
            )
            rows.append(
                dict(
                    patient=key,
                    name=label,
                    birthday=birth,
                    gender=sex[0],
                    created=_clock(opened, zone, ZONE),
                    modified=_clock(updated, zone, ZONE),
                )
            )
        self.current_witness = events.witness(self.profile, rows)
        return dict(rows=[dict(r, code=r["patient"]) for r in rows])

    def answer(self, projection):
        return dict(
            start=self.query["start"],
            through=self.query["through"],
            rows=[
                dict(patient=r["patient"], gender=r["gender"], day=r["created"][:10])
                for r in projection["rows"]
            ],
        )

    def verify(self, sid, current):
        result = super().verify(sid, current)
        return dict(result, events_sha256=self.current_witness)


_DISPLAY = (
    clinic._DOM
    + r"""
const [phase] = arguments;
const path=location.pathname.replace(/\/$/,"").toLowerCase();
const find=(root,sel)=>Array.from(root.querySelectorAll(sel)).filter(box);
const top=()=>find(document,".page-head button,.page-head a,.page-head .dropdown-item,.standard-actions button,.list-paging-area button,.page-actions button,.dropdown-menu a,.list-sidebar a").filter(e=>!!click(e));
const norm=e=>e.innerText.replace(/\s+/g," ").trim();
const menu=e=>/^(?:list|list view|list view selector|view)$/i.test(norm(e));
const report=e=>/^report(?: view)?$/i.test(norm(e));
const root="/app/patient";
if(phase==="list"){
    if(path!==root&&path!==root+"/view/list")return null;
    const rows=find(document,".list-row");
    if(!rows.length) return null;
    const targets=[];
    for(const row of rows){
        const link=find(row,"a[href]").find(e=>/^\/app\/patient\/RG[A-F0-9]{7}\/?$/.test(e.pathname));
        if(!link) return null;
        targets.push(link.pathname.replace(/\/$/,""));
    }
    return targets;
}
if(phase==="view"||phase==="report"){
    const items=top(), dest=items.find(report);
    if(dest)return {go:true,action:click(dest)};
    const button=items.find(menu);
    return phase==="view"&&button?{go:false,action:click(button)}:null;
}
const body=find(document,".dt-scrollable .dt-row").filter(e=>!e.matches(".dt-row-filter,.dt-row-header"));
const cols=find(document,".dt-row-header .dt-cell");
const index=(re)=>cols.findIndex(c=>click(c)&&re.test(norm(c)));
const ref=index(/^(?:id|name|patient id)\b/i);
const gen=index(/^(?:gender|sex)\b/i);
const day=index(/^created (?:on|at)\b/i);
function read(cell,pattern){
    if(!cell)return null;
    const w=document.createTreeWalker(cell,NodeFilter.SHOW_TEXT);
    while(w.nextNode()){
        const t=w.currentNode,el=t.parentElement,v=t.data.match(pattern);
        if(!v||!box(el))continue;
        const range=document.createRange();
        range.setStart(t,v.index);
        range.setEnd(t,v.index+v[0].length);
        const r=range.getBoundingClientRect();
        if(!r.width||r.top<0||r.bottom>innerHeight||r.left<0||r.right>innerWidth||range.getClientRects().length!==1)continue;
        const y=r.top+r.height/2;
        if([Math.ceil(r.left+1),r.left+r.width/2,Math.floor(r.right-1)].every(x=>cell.contains(document.elementFromPoint(x,y))))return v[0];
    }
    return null;
}
const seen=[], stats={view:top().some(menu),option:top().some(report),list:path===root||path===root+"/view/list",
    report:path.startsWith(root+"/view/report"),cols:!!cols.length,rows:!!body.length,
    id:ref>=0,gender:gen>=0,created:day>=0};
for(const row of body){
    const cells=find(row,".dt-cell");
    const patient=read(cells[ref],/\bRG[A-F0-9]{7}\b/);
    const gender=read(cells[gen],/\b(?:Female|Male)\b/i);
    const created=read(cells[day],/\b\d{4}-\d\d-\d\d\b/);
    if(!patient)stats.nokey=true;
    if(!gender)stats.nosex=true;
    if(!created)stats.noday=true;
    if(patient&&gender&&created)seen.push({patient,gender:gender[0].toUpperCase(),day:created});
}
if(phase==="diagnostic")return stats;
if(stats.report && seen.length && seen.length===body.length)return seen;
return null;
"""
)


class Desk(clinic.Desk):
    def __init__(self, browser, task, query, fmt, offset):
        self.browser, self.query = browser, query
        self.base = "/app/patient"

    def page(self, phase, size=None):
        try:
            return self.stable("registration_" + phase, _DISPLAY, phase, size=size)
        except shared._Diagnostic:
            stats = self.browser.evaluate(_DISPLAY, "diagnostic") or {}
            keys = (
                "view",
                "option",
                "list",
                "report",
                "cols",
                "rows",
                "id",
                "gender",
                "created",
                "nokey",
                "nosex",
                "noday",
            )
            raise shared._Diagnostic(
                "registration_" + phase + "_" + "_".join(k for k in keys if stats.get(k) is True)
            ) from None

    def open(self, size):
        self.browser.open(self.base + "/view/list?" + urlencode({"patient_name": self.query["name"]}))
        self.routes = self.page("list", size)
        check(len(self.routes) == len(set(self.routes)) == size, "registration_list")
        self.steps = self.reference()

    def reference(self):
        choice = self.page("view")
        yield {"action": choice["action"]}
        if not choice["go"]:
            yield {"action": self.page("report")["action"]}
        rows = self.page("report_rows", len(self.routes))
        check(
            len(rows) == len(self.routes)
            and {self.base + "/" + r["patient"] for r in rows} == set(self.routes),
            "registration_report_coverage",
        )
        yield {"record": dict(start=self.query["start"], through=self.query["through"], rows=rows)}


def _entry(*args):
    try:
        visit._serve(*args, extension=sys.modules[__name__])
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    marley._run_native = _entry
    marley._worker()
