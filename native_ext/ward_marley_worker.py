"""Marley ward statistics. Private, read-only native Desk controls.

The synthetic site snapshot is frozen at the query time. The native service
unit code contains its parent ward key. SQL checks the actual hierarchy and
the ordered occupancy intervals before the user sees the list.
"""
from collections import Counter
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import secrets
import sys
from urllib.parse import quote, urlencode

if __package__:
    from . import marley_worker as shared
else:
    import reader as shared

marley = shared.marley
check = shared.check
VERSION = "marley-census-gui-v1"
ROSTER, ADMISSIONS = TASKS = ("UT-31F69C622377", "UT-59EC10D261DC")
ROLE = "Benchmark Inpatient Statistics Reader"
BASIS = ("Marley · 站点本地时间。名册取冻结时点已入院且占床区间含该时点的登记，按当前床位父病区。"
         "入院人次按 admitted_datetime 取左闭右开自然日，按首次入住床位父病区。")
STAY = "Inpatient Record"
BED = "Healthcare Service Unit"
MOVEMENT = "Inpatient Occupancy"
CHILD = "inpatient_occupancies"
ACTOR = "census-reader@example.invalid"
GRANTS = ((STAY, 0), (STAY, 2), (BED, 0))
ROLE_SET = {ROLE, "All", "Guest", "Desk User"}
MUTATIONS = ("write", "create", "delete", "submit", "cancel", "amend", "share", "import")


def _guard(code, fn, *args):
    try:
        return fn(*args)
    except shared._Diagnostic:
        raise
    except Exception:
        raise shared._Diagnostic(code) from None


def _key(profile, kind, i):
    token = marley._sha(f"{VERSION}-{profile}-{kind}-{i}".encode()).upper()
    return kind + token[:3 if kind == "W" else 6]


def _clock(profile, minutes):
    t = datetime(2025, profile, 19) + timedelta(minutes=minutes)
    return t.isoformat(" ", timespec="seconds")


def parameters(task, profile):
    check(task in TASKS and type(profile) is int and 1 <= profile <= 6, "ward_scope")
    if task == ROSTER:
        return {"ward": _key(profile, "W", 0), "asof": _clock(profile, 2160 + profile)}
    return {"start": _clock(profile, 0), "end": _clock(profile, 1440)}


def _fixture(profile):
    point = 2160 + profile
    wards = [_key(profile, "W", i) for i in (0, 1)]
    # (patient, first ward, actual admission, discharge, transfer). The
    # outgoing transfer predates the window so first- vs last-ward counts differ.
    specs = [
        (0, 0, -1440, None, None),
        (1, 1, 0, None, point),
        (2, 0, -120, None, point - 60),
        (3, profile % 2, 60, 210, None),
        (3, 0, 510, point, None),
        (4, 1, 1440, None, None),
        (5, 0, None, None, None),
    ]
    if profile % 3:
        specs.append((6, 0 if profile % 3 == 1 else 1, 1439, None, None))
    rows = []
    for i, (person, first, start, stop, transfer) in enumerate(specs):
        name = _key(profile, "I", i)
        status = "Admission Scheduled" if start is None else "Discharged" if stop is not None else "Admitted"
        row = dict(name=name, patient=_key(profile, "P", person),
                   patient_name="Case " + _key(profile, "L", 0 if person == 1 else person),
                   status=status, scheduled_date=_clock(profile, 120 if start is None else start - 60)[:10],
                   admitted_datetime=None if start is None else _clock(profile, start),
                   discharge_datetime=None if stop is None else _clock(profile, stop), moves=[])
        if start is not None:
            intervals = [(first, start, stop)] if transfer is None else [
                (first, start, transfer), (1-first, transfer, stop)]
            for j, (area, entry, exit_at) in enumerate(intervals):
                ward = wards[area]
                serial = 2 * i + j + 1
                row["moves"].append(dict(name=_key(profile, "M", serial), ward=ward,
                                         service_unit=f"{ward}-B{serial:02}",
                                         check_in=_clock(profile, entry),
                                         check_out=None if exit_at is None else _clock(profile, exit_at),
                                         left=int(exit_at is not None)))
        rows.append(row)
    return {"wards": wards, "records": sorted(rows, key=lambda r: r["name"])}


def _seed(frappe, demo):
    companies = frappe.get_all("Company", fields=["name"], order_by="name asc", limit_page_length=1)
    check(companies, "ward_missing_company")
    company = companies[0]["name"]

    def put(model, name, **fields):
        check(not frappe.db.exists(model, name), "ward_key_collision")
        frappe.get_doc(dict(doctype=model, name=name, **fields)).db_insert()

    patients = {}
    for stay in demo["records"]:
        if stay["patient"] not in patients or stay["status"] == "Admitted":
            patients[stay["patient"]] = stay
    # A previously discharged patient may have no current inpatient link.
    for key, r in patients.items():
        title = r["patient_name"]
        linked = r["status"] != "Discharged"
        put("Customer", "C" + key, customer_name=title, customer_type="Individual")
        put("Patient", key, first_name=title, patient_name=title, sex="Female",
            customer="C" + key, status="Active", inpatient_status=r["status"] if linked else None,
            inpatient_record=r["name"] if linked else None)
    for ward in demo["wards"]:
        put(BED, ward, healthcare_service_unit_name=ward, is_group=1, company=company,
            parent_healthcare_service_unit=None, inpatient_occupancy=0, occupancy_status="Vacant")
    for stay in demo["records"]:
        row = stay.copy()
        moves = row.pop("moves")
        put(STAY, company=company, gender="Female", **row)
        for index, movement in enumerate(moves, 1):
            item = movement.copy()
            unit = item["service_unit"]
            put(BED, unit, healthcare_service_unit_name=unit, is_group=0, company=company,
                parent_healthcare_service_unit=item.pop("ward"), inpatient_occupancy=1,
                occupancy_status="Vacant" if item["left"] else "Occupied")
            put(MOVEMENT, parent=stay["name"], parenttype=STAY, parentfield=CHILD, idx=index, **item)


def _install(site, password, demo, *, actor=ACTOR, role=ROLE, title="Statistics Reader"):
    role_set = (ROLE_SET - {ROLE}) | {role}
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
            check(sum(a.app_name == app for a in apps) == 1, "ward_desk_apps")
            enable_setup_wizard_complete(app)
        check(frappe.is_setup_complete(), "ward_desk_setup")
        check(not frappe.db.exists("Role", role) and not frappe.db.exists("User", actor),
              "ward_role_collision")
        frappe.get_doc(doctype="Role", role_name=role, desk_access=1).insert()
        for model, level in GRANTS:
            add_permission(model, role, permlevel=level, ptype="read")
            update_permission_property(model, role, level, "share", 0)
            frappe.clear_cache(doctype=model)
        zone = frappe.db.get_single_value("System Settings", "time_zone")
        check(zone, "ward_site_timezone")
        frappe.get_doc(doctype="User", email=actor, first_name=title, language="en",
                       user_type="System User", time_zone=zone, enabled=1, send_welcome_email=0,
                       roles=[{"role": role}]).insert()
        update_password(actor, password, logout_all_sessions=False)
        _guard("ward_seed", _seed, frappe, demo)
        frappe.db.commit()
        roles = set(frappe.get_roles(actor))
        check(role in roles and roles <= role_set, "ward_actor")
        for model, levels in ((STAY, {0, 2}), (BED, {0})):
            access = frappe.get_meta(model).get_permlevel_access
            check(set(access("read", user=actor)) == levels and not access("write", user=actor)
                  and frappe.has_permission(model, "read", user=actor), "ward_permission_levels")
        for model in (STAY, BED, "Patient"):
            check(not any(frappe.has_permission(model, op, user=actor) for op in MUTATIONS),
                  "ward_role_write")
        check(frappe.db.get_value("User", actor, "time_zone") == zone, "ward_user_timezone")
        return zone
    finally:
        frappe.destroy()


def _stamp(value):
    if value is None:
        return None
    when = datetime.fromisoformat(value)
    check(not when.microsecond and when.tzinfo is None, "ward_clock_precision")
    return when.isoformat(" ", timespec="seconds")


def _expected(demo):
    rows = []
    for stay in demo["records"]:
        head = [stay[k] for k in ("name", "patient", "patient_name", "status", "admitted_datetime",
                                  "discharge_datetime", "scheduled_date")]
        if not stay["moves"]:
            rows.append(head + [None] * 7)
        for index, move in enumerate(stay["moves"], 1):
            rows.append(head + [index, move["service_unit"], move["ward"], move["check_in"],
                                move["check_out"], move["left"], "Vacant" if move["left"] else "Occupied"])
    return sorted(rows)


# Never pass a GUI-selected key set to this query. In particular the admission
# query includes every ward and every actual admission on the site.
_JOIN = """
 FROM `tabInpatient Record` r
 JOIN tabPatient p ON p.name=r.patient
 JOIN `tabInpatient Occupancy` m ON m.parent=r.name AND m.parenttype='Inpatient Record'
   AND m.parentfield='inpatient_occupancies'
 JOIN `tabHealthcare Service Unit` b ON m.service_unit=b.name AND b.is_group=0 AND b.inpatient_occupancy=1
 JOIN `tabHealthcare Service Unit` w ON b.parent_healthcare_service_unit=w.name AND w.is_group=1
 WHERE """
_HISTORY = """
SELECT HEX(JSON_ARRAY(r.name,r.patient,r.patient_name,r.status,r.admitted_datetime,
  r.discharge_datetime,r.scheduled_date,m.idx,m.service_unit,b.parent_healthcare_service_unit,
  m.check_in,m.check_out,m.`left`,b.occupancy_status))
FROM `tabInpatient Record` r JOIN tabPatient p ON p.name=r.patient AND p.patient_name=r.patient_name
LEFT JOIN `tabInpatient Occupancy` m ON m.parent=r.name AND m.parenttype='Inpatient Record'
  AND m.parentfield='inpatient_occupancies'
LEFT JOIN `tabHealthcare Service Unit` b ON b.name=m.service_unit AND b.is_group=0
  AND b.inpatient_occupancy=1 AND b.healthcare_service_unit_name=b.name
WHERE r.name IN ({ids})
"""
_TABLES = tuple(t for t in shared.TABLES if t != "tabInpatient Record") + (
    "tabInpatient Occupancy", "tabHealthcare Service Unit", "tabPatient")


def _groups(raw, rows):
    """Check separate plain integer columns against the independent stay rows."""
    groups = {}
    for line in raw.splitlines():
        fields = line.split("\t")
        check(len(fields) == 3, "ward_group_columns")
        label, count, unique = fields
        check(re.fullmatch("[0-9a-fA-F]{8}", label), "ward_group_encoding")
        key = bytes.fromhex(label)
        check(re.fullmatch(rb"W[A-F0-9]{3}", key), "ward_group_key")
        ward = key.decode("ascii")
        check(ward not in groups, "ward_group_duplicate")
        check(re.fullmatch("[1-9][0-9]*", count) and len(count) <= len(str(len(rows))),
              "ward_group_count")
        check(unique == count, "ward_group_nonunique")
        groups[ward] = int(count)
    expected = Counter(r[2] for r in rows)
    check(groups.keys() == expected.keys(), "ward_group_coverage")
    check(sum(groups.values()) == len(rows), "ward_group_total")
    check(groups == expected, "ward_group_mismatch")
    return groups


class Oracle:
    actor, role, allowed_roles = ACTOR, ROLE, ROLE_SET
    quote = staticmethod(shared.Oracle.quote)
    rows = shared.Oracle.rows

    def __init__(self, sql, demo, query):
        self.sql, self.query = sql, query
        self.keys = {s["name"] for s in demo["records"]}
        self.original = self.history()
        check(self.original == _expected(demo), "ward_history_mismatch")
        self.scope_keys = self.check_scope(demo)
        self.pristine = self.answer()
        # Require all admissions and current stays to be accounted for before
        # the UI is exposed. An unexpected qualifying stay blocks this clone.
        if "asof" in query:
            gold = self.pristine["entries"]
            check(len({e["patient"] for e in gold}) == len(gold) >= 2 and
                  all(e["stay"] in self.keys for e in gold), "ward_roster_scope")
        else:
            inside = [r for r in demo["records"] if r["admitted_datetime"]
                      and query["start"] <= r["admitted_datetime"] < query["end"]]
            check(self.pristine["total"] == len(inside) and len(self.pristine["by_ward"]) >= 2
                  and len({s["patient"] for s in inside}) < len(inside), "ward_admission_scope")
        check(self.principal() and self.grants(), "ward_role_sql")
        columns = [line.split("\t", 1)[0] for line in sql("SHOW COLUMNS FROM `tabInpatient Record`").splitlines()]
        check({"modified", "modified_by", "patient", "admitted_datetime", "status"} <= set(columns),
              "ward_columns")
        self.columns = [k for k in columns if k != "_seen"]
        self.receipts = self.seen() if "_seen" in columns else None
        self.before = self.snapshot()

    def fetch(self, statement):
        return [json.loads(bytes.fromhex(line)) for line in self.sql(statement).splitlines()]

    def history(self):
        ids = ",".join(self.quote(k) for k in sorted(self.keys))
        rows = self.fetch(_HISTORY.format(ids=ids))
        for row in rows:
            for i in (4, 5, 10, 11):
                row[i] = _stamp(row[i])
        return sorted(rows)

    def check_scope(self, demo):
        # Scan without any joins first. A missing bed or broken link must not
        # silently remove a qualifying stay from the census.
        q = self.query
        if "asof" in q:
            where = "status='Admitted' AND admitted_datetime<=" + self.quote(q["asof"])
            expected = {r["name"] for r in demo["records"] if r["status"] == "Admitted"}
        else:
            where = (f"admitted_datetime>={self.quote(q['start'])} "
                     f"AND admitted_datetime<{self.quote(q['end'])}")
            expected = {r["name"] for r in demo["records"] if r["admitted_datetime"]
                        and q["start"] <= r["admitted_datetime"] < q["end"]}
        actual = self.rows("tabInpatient Record", ["name"], where)
        check({row[0] for row in actual} == expected, "ward_unexpected_qualifying_stay")
        return expected

    def answer(self):
        query = self.query
        if "asof" in query:
            at = self.quote(query["asof"])
            where = f"""w.name={self.quote(query["ward"])} AND r.status='Admitted'
              AND r.admitted_datetime<={at} AND m.check_in<={at}
              AND (m.check_out IS NULL OR m.check_out>{at}) AND m.`left`=0
              AND b.occupancy_status='Occupied' AND p.inpatient_status='Admitted'
              AND p.inpatient_record=r.name"""
        else:
            where = f"""r.admitted_datetime>={self.quote(query["start"])}
              AND r.admitted_datetime<{self.quote(query["end"])}
              AND r.status IN ('Admitted','Discharged','Discharge Scheduled')
              AND m.check_in=r.admitted_datetime"""
        rows = self.fetch("SELECT HEX(JSON_ARRAY(r.name,p.name,w.name))" + _JOIN + where)
        check(rows and len(rows) == len({r[0] for r in rows}), "ward_nonunique_stays")
        if "asof" in query:
            return {**query, "entries": [{"stay": s, "patient": p} for s, p, _ in sorted(rows)]}
        check({r[0] for r in rows} == self.scope_keys, "ward_join_coverage")
        # Avoid MariaDB's aggregate-to-JSON coercions. Use the native batch
        # channel for both counts, with a hex-encoded ward identifier.
        totals = self.sql("SELECT HEX(w.name),COUNT(*),COUNT(DISTINCT r.name)"
                          + _JOIN + where + " GROUP BY w.name")
        groups = _groups(totals, rows)
        return {**query, "total": len(rows), "by_ward": groups}

    def principal(self):
        user = self.rows("tabUser", ["enabled", "user_type"], "name=" + self.quote(self.actor))
        roles = self.rows("tabHas Role", ["role"], "parenttype='User' AND parent=" + self.quote(self.actor))
        assigned = {r[0] for r in roles}
        return user == [[1, "System User"]] and self.role in assigned and assigned <= self.allowed_roles

    def grants(self):
        grants = self.rows("tabCustom DocPerm", ["parent", "permlevel", "read", *MUTATIONS],
                           "role=" + self.quote(self.role))
        return sorted(grants) == sorted([model, level, 1, *([0] * len(MUTATIONS))] for model, level in GRANTS)

    def seen(self):
        return dict(self.rows("tabInpatient Record", ["name", "_seen"]))

    def seen_ok(self):
        if self.receipts is None:
            return True
        current = self.seen()
        return (current.keys() == self.receipts.keys() and all(
            value == self.receipts[key] or (key in self.keys and json.loads(self.receipts[key] or "[]") == []
                                            and json.loads(value or "[]") == [self.actor])
            for key, value in current.items()))

    def snapshot(self):
        checks = self.sql("CHECKSUM TABLE " + ",".join(f"`{t}`" for t in _TABLES) + " EXTENDED")
        sums = {}
        for line in checks.splitlines():
            name, value = line.rsplit("\t", 1)
            name = name.rsplit(".", 1)[-1]
            check(name not in sums and value.isascii() and value.isdecimal(), "ward_checksum")
            sums[name] = value
        check(sums.keys() == set(_TABLES), "ward_scope_incomplete")
        sums["tabInpatient Record"] = self.rows("tabInpatient Record", self.columns)
        sums["tabUser"] = self.rows("tabUser", ["name", "enabled", "user_type", "time_zone"])
        return sums

    def verify(self, sid, current):
        session = self.sql("SELECT COUNT(*) FROM `tabSessions` WHERE user=" + self.quote(self.actor)
                           + " AND sid=" + self.quote(sid))
        check(session in {"0", "1"}, "ward_session_unknown")
        role = current == sid and session == "1" and self.principal()
        records = self.answer()
        intact = (self.snapshot() == self.before and self.seen_ok() and records == self.pristine
                  and self.history() == self.original)
        return {"records": records, "role": role, "read_only": role and self.grants() and intact,
                "preserved": intact, "tables": len(self.before)}


# The reference takes values from visible controls only. The current route is
# a page-transition guard; it cannot supply a missing on-screen identifier.
_DOM = shared._DOM + r"""
function visible(el) {
    const r = box(el);
    return r && r.top >= 0 && r.bottom <= innerHeight && r.left >= 0 && r.right <= innerWidth &&
        click(el, r) && el.scrollWidth <= el.clientWidth + 2;
}
function move(el) {
    const r = box(el);
    if (!r) return null;
    const dy = Math.round(r.y + r.height/2 - innerHeight/2);
    if (Math.abs(dy) < 100) return null;
    return {type:"scroll",dx:0,dy:Math.max(-420, Math.min(420,dy))};
}
function token(root, pattern) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
        const t = walker.currentNode, el = t.parentElement, m = t.data.match(pattern);
        if (!m || !box(el)) continue;
        const range = document.createRange();
        range.setStart(t, m.index);
        range.setEnd(t, m.index+m[0].length);
        const r = range.getBoundingClientRect(), y = r.y+r.height/2;
        if (r.width && r.top >= 0 && r.bottom <= innerHeight && click(el,r) &&
            [r.left+1,r.right-1].every(x=>el.contains(document.elementFromPoint(x,y)))) return m[0];
    }
    return null;
}
const stay = /\bI[A-F0-9]{6}\b/, patient = /\bP[A-F0-9]{6}\b/, unit = /\bW[A-F0-9]{3}-B[0-9]{2}\b/;
const statusText = /\b(Admission Scheduled|Discharged|Admitted)\b/i;
if ([...document.querySelectorAll("#freeze, .modal-backdrop")].some(box)) return null;
"""

# Some Desk installations start with an active-status filter. Clear it on
# the native list. A fresh list route with explicit statuses is an alternative
# for layouts without a visible reset button. No stay or patient keys are used.
_LIST_PATH = "/app/inpatient-record"
_STATES = ("Admission Scheduled", "Admitted", "Discharge Scheduled", "Discharged", "Cancelled")
_ALL_STATES = _LIST_PATH + "/view/list?" + urlencode(
    {"status": json.dumps(["in", _STATES], separators=(",", ":"))}, quote_via=quote)
_CLEAR = _DOM + r"""
if (!/^\/app\/inpatient-record(\/view\/list)?\/?$/i.test(location.pathname)) return null;
if (![...document.querySelectorAll(".list-row")].some(box)) return null;
for (const button of document.querySelectorAll(
    ".filter-x-button, .filter-section .clear-filters, .filter-section button, .filter-area button"
)) {
    if (!click(button) || button.disabled) continue;
    if (button.matches(".filter-x-button, .clear-filters") ||
        /^clear (all )?filters$/i.test(button.innerText.trim())) return click(button);
}
return null;
"""

_LIST = _DOM + r"""
if (!/^\/app\/inpatient-record(\/view\/list)?\/?$/i.test(location.pathname)) return null;
const rows = [...document.querySelectorAll(".list-row")].filter(box);
if (!rows.length) return null;
const entries = [];
for (const row of rows) {
    const a = [...row.querySelectorAll("a[href]")].find(a =>
        /^\/app\/inpatient-record\/I[A-F0-9]{6}\/?$/.test(a.pathname) && box(a));
    if (!a) return null;
    const action = click(a) || move(a);
    if (!action) return null;
    entries.push({route:a.pathname.replace(/\/$/, ""), action, stay:token(row,stay),
                  patient:token(row,patient), status:token(row,statusText)});
}
return entries;
"""

_FORM = _DOM + r"""
const [path,field] = arguments;
if (location.pathname.replace(/\/$/, "") !== path) return null;
if (field === "opened")
    return [...document.querySelectorAll(".form-layout")].some(box) || null;
if (field === "stay" || field === "status") {
    for (const node of document.querySelectorAll(".page-head, .form-sidebar")) {
        const value = token(node,field === "stay" ? stay : statusText);
        if (value) return {value};
    }
}
const key = {stay:"name",patient:"patient",status:"status",admission:"admitted_datetime",
             beds:"inpatient_occupancies"}[field];
let toggle, scroll;
for (const c of document.querySelectorAll(".form-layout [data-fieldname='" + key + "']")) {
    if (field === "beds") {
        const rows = [...c.querySelectorAll(".grid-body .grid-row")].filter(box);
        const beds = [];
        for (const row of rows) {
            const cell = [...row.querySelectorAll("[data-fieldname=service_unit]")].find(box) || row;
            const value = token(cell,unit);
            if (!value) {
                scroll ||= move(cell);
                const button = row.querySelector(".btn-open-row");
                if (click(button)) toggle ||= click(button);
                break;
            }
            beds.push(value);
        }
        if (rows.length && beds.length === rows.length) return {value:beds};
    } else {
        for (const el of c.querySelectorAll("input, .control-value, .like-disabled-input")) {
            if (!box(el)) continue;
            if (!visible(el)) { scroll ||= move(el); continue; }
            if (field === "admission") {
                const value = (el.tagName === "INPUT" ? el.value : el.innerText).trim();
                if (value) return {value};
            } else {
                const pattern = {stay,patient,status:statusText}[field];
                const value = el.tagName === "INPUT" ? el.value.match(pattern)?.[0] : token(el,pattern);
                if (value) return {value};
            }
        }
    }
    const pane = c.closest(".tab-pane");
    if (pane && !box(pane)) {
        for (const a of document.querySelectorAll("a.nav-link, [role=tab]")) {
            if ((a.hash === "#" + pane.id || a.getAttribute("aria-controls") === pane.id ||
                a.getAttribute("data-target") === "#" + pane.id) && click(a))
                toggle ||= click(a);
        }
    }
    const collapsed = c.closest(".form-section")?.querySelector(".section-head.collapsed");
    if (click(collapsed)) toggle ||= click(collapsed);
    scroll ||= move(c);
}
return (toggle || scroll) ? {action:toggle || scroll} : null;
"""

_BACK = _DOM + r"""
const [path, phase] = arguments;
const index = /^\/app\/inpatient-record(\/view\/list)?\/?$/i;
if (index.test(location.pathname)) {
    if (![...document.querySelectorAll(".list-row")].some(box)) return null;
    return {state:"list"};
}
if (location.pathname.replace(/\/$/, "") !== path) return {state:"unexpected"};
if (![...document.querySelectorAll(".form-layout")].some(box)) return null;
const isIndex = a => a && a.origin === location.origin && index.test(a.pathname)
    && a.target !== "_blank" && click(a);
if (phase === "link") {
    for (const a of document.querySelectorAll(
        "#navbar-breadcrumbs a[href], .breadcrumb a[href], .page-head a[href], .navbar a[href]"
    )) {
        if (isIndex(a)) return {state:"breadcrumb", action:click(a)};
    }
}
// A normal Desk search is a fallback only when a list link is unavailable
// or its click left the same document open. No document keys are typed.
if (phase === "result") {
    const matches = [...document.querySelectorAll(
        ".navbar .awesomplete li, .navbar [role=option], #navbar-search-results li"
    )].filter(el => {
        if (!click(el)) return false;
        const a = el.querySelector("a[href]");
        return a ? isIndex(a) :
            /^(?:inpatient record list|list (?:of )?inpatient records?)$/i.test(
                el.innerText.trim().replace(/\s+/g," "));
    });
    if (matches.length > 1) return {state:"ambiguous"};
    return matches.length ? {state:"result", action:click(matches[0])} : null;
}
const search = [...document.querySelectorAll(
    "input#navbar-search, .navbar .search-bar input[type=text], .navbar input[type=search]"
)].find(el => click(el) && !el.disabled && !el.readOnly);
if (phase === "focus")
    return search && document.activeElement === search && !search.value ? {state:"ready"} : null;
if (window.scrollY > 0)
    return {state:"scroll", action:{type:"scroll",dx:0,dy:-650}};
if (search && !search.value) return {state:"search", action:click(search)};
return {state:"no_control"};
"""


def _admission_day(text):
    # Only whole local days are queried, so a date display need not expose
    # seconds. Every fixture day is unambiguous even on a regional renderer.
    try:
        return shared._parse("dob", re.sub(r"(?<=\d)T(?=\d)", " ", text), "yyyy-mm-dd")
    except (TypeError, ValueError, shared._Diagnostic):
        raise shared._Diagnostic("ward_visible_date") from None


def _ward_keys(beds):
    check(type(beds) is list and 1 <= len(beds) <= 2 and
          all(isinstance(b, str) and re.fullmatch(r"W[A-F0-9]{3}-B[0-9]{2}", b) for b in beds)
          and len(set(beds)) == len(beds), "ward_visible_beds")
    return [b.split("-")[0] for b in beds]


def _visible_answer(query, rows):
    # The live role reads the snapshot as of the stated instant. For admitted
    # patients the last occupied unit is current; discharged rows are excluded.
    check(rows and len({r["stay"] for r in rows}) == len(rows), "ward_duplicate_stay")
    if "asof" in query:
        entries = [{"stay": r["stay"], "patient": r["patient"]} for r in rows
                   if r["status"] == "admitted" and r["wards"][-1] == query["ward"]]
        check(len(entries) >= 2 and len({e["patient"] for e in entries}) == len(entries),
              "ward_visible_roster")
        return {**query, "entries": sorted(entries, key=lambda e: e["stay"])}
    first = [r["wards"][0] for r in rows if r["status"] in {"admitted", "discharged"}
             and query["start"][:10] <= r["day"] < query["end"][:10]]
    check(len(set(first)) >= 2, "ward_visible_groups")
    return {**query, "by_ward": dict(Counter(first)), "total": len(first)}


class Desk:
    def __init__(self, browser, query):
        self.browser, self.query = browser, query

    def stable(self, field, script, *args, size=None):
        previous = None
        repeats = 0

        def probe():
            nonlocal previous, repeats
            current = self.browser.evaluate(script, *args)
            same = current == previous
            repeats = repeats + 1 if same else 1
            previous = current
            if size and current and len(current) < size and repeats < 8:
                return None  # wait for list redraws before touching filters
            if (script == _BACK and args[-1] == "after" and current
                    and current["state"] != "list" and repeats < 10):
                return None  # do not issue input during an in-flight transition
            return current if same else None

        try:
            return marley._wait(probe, "ward_unstable", timeout=10)
        except TimeoutError:
            raise shared._Diagnostic("ward_missing_visible_" + field) from None

    def clear_action(self):
        action = self.browser.evaluate(_CLEAR)
        if action:
            check(action.get("type") == "click" and action.keys() == {"type", "x", "y"},
                  "ward_queue_control")
        return action

    def open(self, size):
        self.browser.open(_LIST_PATH)
        listing = self.stable("list", _LIST, size=size)
        self.changed_filters = len(listing) < size
        if self.changed_filters:
            # Trusted pre-episode navigation. The model starts on a complete
            # mixed list. Return visits below use budgeted actions exclusively.
            action = self.clear_action()
            if action:
                self.browser.act(action)
                listing = self.stable("list_clear", _LIST, size=size)
            if len(listing) < size:
                self.browser.open(_ALL_STATES)
                listing = self.stable("list_states", _LIST, size=size)
        check(len(listing) >= size, "ward_queue_short")
        check(len(listing) == size, "ward_queue_extra")
        self.routes = [r["route"] for r in listing]
        check(len(set(self.routes)) == len(self.routes), "ward_list_duplicates")
        self.steps = self.reference()

    def field(self, route, field):
        for _ in range(8):
            found = self.stable(field, _FORM, route, field)
            if "action" not in found:
                return found["value"]
            yield found
        raise shared._Diagnostic("ward_navigation_" + field)

    def return_to_list(self, route):
        # WebDriver content keys need not trigger browser history. Use the
        # actual Desk index control even if the initial list was filtered.
        clicked = False
        for _ in range(6):
            phase = "after" if clicked else "link"
            step = self.stable("return_" + phase, _BACK, route, phase)
            state = step["state"]
            if state == "list":
                return
            check(state != "unexpected", "ward_return_wrong_page")
            check(state in ("scroll", "breadcrumb", "search"), "ward_return_no_control")
            yield {"action": step["action"]}
            if state == "search":
                self.stable("search_focus", _BACK, route, "focus")
                yield {"action": {"type": "type", "text": "Inpatient Record"}}
                option = self.stable("search_option", _BACK, route, "result")
                check(option["state"] == "result", "ward_return_ambiguous")
                yield {"action": option["action"]}
                check(self.stable("return_search", _BACK, route, "after")["state"] == "list",
                      "ward_return_search_failed")
                return
            clicked = state == "breadcrumb"
        raise shared._Diagnostic("ward_return_navigation")

    def open_row(self, route):
        for _ in range(6):
            listing = self.stable("return_list", _LIST, size=len(self.routes))
            if len(listing) < len(self.routes):
                clear = self.clear_action()
                check(clear, "ward_return_filtered")
                yield {"action": clear}
                continue
            check(len(listing) == len(self.routes), "ward_return_size")
            check({r["route"] for r in listing} == set(self.routes), "ward_list_changed")
            item = next(r for r in listing if r["route"] == route)
            check(item["action"], "ward_return_obscured_row")
            yield {"action": item["action"]}
            if item["action"]["type"] == "click":
                self.stable("opened", _FORM, route, "opened")
                return item
        raise shared._Diagnostic("ward_list_scroll")

    def reference(self):
        observed = []
        for route in self.routes:
            item = yield from self.open_row(route)
            stay = item["stay"] or (yield from self.field(route, "stay"))
            check("/app/inpatient-record/" + stay == route, "ward_stay_mismatch")
            status = (item["status"] or (yield from self.field(route, "status"))).lower()
            check(status in {"admission scheduled", "admitted", "discharged"}, "ward_visible_status")
            row = dict(stay=stay, status=status)
            if status == "admitted" and "asof" in self.query:
                row["patient"] = item["patient"] or (yield from self.field(route, "patient"))
                check(re.fullmatch("P[A-F0-9]{6}", row["patient"]), "ward_visible_patient")
                row["wards"] = _ward_keys((yield from self.field(route, "beds")))
            elif status != "admission scheduled" and "start" in self.query:
                row["day"] = _admission_day((yield from self.field(route, "admission")))
                if self.query["start"][:10] <= row["day"] < self.query["end"][:10]:
                    row["wards"] = _ward_keys((yield from self.field(route, "beds")))
            observed.append(row)
            if route != self.routes[-1]:
                yield from self.return_to_list(route)
        yield {"records": _visible_answer(self.query, observed)}


def _serve(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output):
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/"
          and baseline == case.baseline_sha256, "ward_restore_binding")
    task, profile = request["task"], request["profile"]
    query = parameters(task, profile)
    check(case == marley._CONTACT_CASES[f"p{profile:02}-contact"], "ward_site")
    demo = _fixture(profile)
    stage = Path("/work/native-phase")
    stage.write_text("site setup")
    appenv = shared._configure(base, env, password)
    stage.write_text("redis startup")
    redis = base.start(["/runtime/redis-server", "--bind", "127.0.0.1", "--port", "6379", "--save", "",
                        "--appendonly", "no", "--dir", "/work"],
                       {**env, "LD_LIBRARY_PATH": "/engine/lib/x86_64-linux-gnu"})
    marley._wait(lambda: shared._listen(redis, 6379), "Marley Redis startup", timeout=15)
    stage.write_text("station role bootstrap")
    secret = secrets.token_urlsafe(28)
    zone = _guard("ward_setup", _install, base.SITE, secret, demo)
    stage.write_text("baseline SQL readback")
    oracle = _guard("ward_sql_setup", Oracle, lambda stmt: sql(stmt, base.DB), demo, query)
    binding = marley._sha(json.dumps([zone, oracle.original], separators=(",", ":")).encode())
    marley._send(output, {"value": {"baseline": baseline, "role": ROLE, "cohort": binding}})
    browser = desk = sid = None

    def handle(msg):
        nonlocal browser, desk, sid
        op = msg["operation"]
        if op == "enter":
            check(browser is None, "ward_duplicate_login")
            stage.write_text("desk startup")
            app = base.start(
                ["/usr/bin/python3", "-B", "-m", "gunicorn", "--chdir", appenv["SITES_PATH"],
                 "--bind", "127.0.0.1:8000", "--workers", "1", "--threads", "4",
                 "--timeout", "70", "--error-logfile", "-", "wsgi_native:application"], appenv)
            marley._wait(lambda: shared._listen(app, 8000), "Marley Desk startup", timeout=20)
            stage.write_text("firefox session startup")
            browser = marley._Firefox(base, {**env, "TMPDIR": "/tmp", "FONTCONFIG_FILE": "/work/fonts.conf"})
            stage.write_text("scoped GUI login")
            browser.login(ACTOR, secret)
            sid = shared._sid(browser)
            check(sid and sid != "Guest", "ward_login")
            desk = Desk(browser, query)
            desk.open(len(oracle.keys))
            check(set(desk.routes) == {"/app/inpatient-record/" + k for k in oracle.keys},
                  "ward_queue_coverage")
            flags = oracle.verify(sid, shared._sid(browser))
            check(flags["role"] and flags["read_only"] and flags["preserved"], "ward_post_login")
            return
        check(desk is not None, "ward_not_entered")
        if op == "verify":
            return _guard("ward_sql_verify", oracle.verify, sid, shared._sid(browser))
        check(shared._sid(browser) == sid and browser.evaluate(
            "return location.origin === arguments[0] && location.pathname.startsWith('/app/')"
            " && !Array.from(document.querySelectorAll('input[type=password]'))"
            ".some(el => el.getClientRects().length)", marley.ORIGIN), "ward_unscoped_session")
        if op == "observe":
            return browser.command("/screenshot")
        if op == "act":
            return browser.act(msg["action"])
        if op == "next":
            return _guard("ward_navigation", next, desk.steps)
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
