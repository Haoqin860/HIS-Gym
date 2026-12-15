"""Private Frappe worker for synthetic submitted laboratory reports.

Only native records in the restored clone are seeded. Result dates are local
calendar dates. A visit time, collection timestamp or registration date cannot
substitute for result_date. The role reduction applies to the clone alone.
"""
from datetime import date, timedelta
import json
from pathlib import Path
import re
import secrets
import sys
from urllib.parse import urlencode

if __package__:
    from . import marley_worker as shared
else:
    import reader as shared

marley = shared.marley
check = shared.check
VERSION = "marley-lab-gui-v1"
RESULT, LEDGER = TASKS = ("UT-FE43FF30FF65", "UT-3D2646F1D192")
ROLE = "Laboratory User"
BASIS = ("Marley · Lab Test.result_date 本地自然日，单个检验科，Completed 且 docstatus=1。"
         "两题分别使用原生 Laboratory User 账号，副本内收窄角色写权限。")
LAB = "Lab Test"
COLLECTION = "Sample Collection"
TEMPLATE = "Lab Test Template"
MATERIAL = "Lab Test Sample"
UOM = "Lab Test UOM"
CHILD = "Normal Test Result"
MODELS = (LAB, COLLECTION, TEMPLATE, MATERIAL, UOM)
RESTRICT = ("write", "create", "delete", "submit", "cancel", "amend", "share", "import")
ALLOWED = {ROLE, "All", "Guest", "Desk User"}


def _guard(code, operation, *args):
    """Keep stage-specific failures without crossing the private SQL boundary."""
    try:
        return operation(*args)
    except shared._Diagnostic:
        raise
    except Exception:
        raise shared._Diagnostic(code) from None


def _key(profile, kind, index):
    return kind + marley._sha(f"{VERSION}/{profile}/{kind}/{index}".encode())[:7].upper()


def parameters(task, profile):
    check(task in TASKS and type(profile) is int and 1 <= profile <= 6, "lab_bad_scope")
    query = {"department": _key(profile, "D", 0)}
    if task == RESULT:
        query["target"] = _key(profile, "R", 0)
    else:
        query["day"] = date(2030, 4, 15 + profile).isoformat()
    return query


def _fixture(profile):
    """Two same-name people, two assays, seven lifecycle and date combinations."""
    day = date.fromisoformat(parameters(LEDGER, profile)["day"])
    people = [_key(profile, "P", i) for i in range(2)]
    tests = [_key(profile, "T", i) for i in range(2)]
    rows = []
    for n, (person, assay, registered, result, status, state, bump) in enumerate((
        (0, 0, -1, 0, "Completed", 1, 0), (0, 1, 0, 0, "Completed", 1, 0),
        (1, 0, 0, 0, "Completed", 1, 3), (0, 0, -2, -1, "Completed", 1, 4),
        (1, 0, 0, 1, "Completed", 1, 5), (0, 0, 0, 0, "Cancelled", 2, 6),
        (0, 1, 0, 0, "Draft", 0, 7),
    )):
        rows.append(dict(
            report=_key(profile, "R", n), patient=people[person], test=tests[assay],
            sample=_key(profile, "S", n), child=_key(profile, "N", n),
            specimen=("Plasma", "Serum")[assay], unit=("AU/mL", "AU/L")[assay],
            value=f"{10 + profile + bump}.20", status=status, state=state,
            date=(day + timedelta(days=result)).isoformat(),
            registered=(day + timedelta(days=registered)).isoformat(),
        ))
    return {"department": parameters(RESULT, profile)["department"],
            "display": "Case " + _key(profile, "L", 0), "rows": rows}


def _seed(frappe, cohort):
    def first(model):
        rows = frappe.get_all(model, fields=["name"], order_by="name asc", limit_page_length=1)
        check(rows and rows[0]["name"], "lab_missing_catalogue")
        return rows[0]["name"]

    def put(model, key, **fields):
        check(not frappe.db.exists(model, key), "lab_existing_key")
        frappe.get_doc(dict(doctype=model, name=key, **fields)).db_insert()

    def concept(model, key, column):
        # Use the real native material and unit as the link title as well as
        # the key. An existing directory entry must agree exactly.
        if frappe.db.exists(model, key):
            check(frappe.db.get_value(model, key, column) == key, "lab_directory_conflict")
        else:
            put(model, key, **{column: key})

    group, company = first("Item Group"), first("Company")
    dept, display, rows = cohort["department"], cohort["display"], cohort["rows"]
    check(not frappe.db.exists("Patient", {"patient_name": display}), "lab_patient_collision")
    put("Medical Department", dept, department=dept)
    for patient in sorted({r["patient"] for r in rows}):
        put("Customer", "C" + patient, customer_name=display, customer_type="Individual")
        put("Patient", patient, first_name=display, patient_name=display, customer="C" + patient,
            sex="Female", status="Active")
    for r in {r["test"]: r for r in rows}.values():
        concept(MATERIAL, r["specimen"], "sample")
        concept(UOM, r["unit"], "lab_test_uom")
        put(TEMPLATE, r["test"], lab_test_name=r["test"], lab_test_template_type="Single",
            lab_test_group=group, department=dept, disabled=0, is_billable=0,
            sample=r["specimen"], lab_test_uom=r["unit"])
    for r in sorted(rows, key=lambda row: row["report"]):
        put(COLLECTION, r["sample"], patient=r["patient"], patient_name=display,
            company=company, sample=r["specimen"], status="Collected",
            collected_time=r["registered"] + " 09:30:00")
        put(LAB, r["report"], patient=r["patient"], patient_name=display, patient_sex="Female",
            template=r["test"], lab_test_name=r["test"], company=company, lab_test_group=group,
            department=dept, date=r["registered"], time="10:00:00", result_date=r["date"],
            docstatus=r["state"], status=r["status"], sample=r["sample"], normal_toggle=1)
        put(CHILD, r["child"], idx=1, parent=r["report"], parenttype=LAB,
            parentfield="normal_test_items", template=r["test"], docstatus=r["state"],
            lab_test_name=r["test"], lab_test_uom=r["unit"], result_value=r["value"],
            require_result_value=1, allow_blank=0)


def _install(site, actor, password, cohort):
    import frappe
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.utils.password import update_password

    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        for app in marley.DESK_SETUP_APPS:
            enable_setup_wizard_complete(app)
        check(frappe.is_setup_complete(), "lab_desk_setup")
        check(frappe.db.exists("Role", ROLE) and not frappe.db.exists("User", actor), "lab_role_setup")
        # Narrow existing direct grants without adding any read privilege.
        for table in ("DocPerm", "Custom DocPerm"):
            frappe.db.set_value(table, {"role": ROLE}, dict.fromkeys(RESTRICT, 0), update_modified=False)
        frappe.clear_cache()
        frappe.get_doc(doctype="User", email=actor, first_name="Synthetic Lab Reader", language="en",
                       user_type="System User", send_welcome_email=0, enabled=1,
                       roles=[{"role": ROLE}]).insert()
        update_password(actor, password, logout_all_sessions=False)
        _guard("lab_seed_failed", _seed, frappe, cohort)
        frappe.db.commit()
        roles = set(frappe.get_roles(actor))
        check(ROLE in roles and roles <= ALLOWED, "lab_unexpected_role")
        for model in (*MODELS, "Patient"):
            if model in MODELS:
                check(frappe.has_permission(model, "read", user=actor), "lab_missing_read_grant")
            check(not any(frappe.has_permission(model, op, user=actor) for op in RESTRICT)
                  and not frappe.get_meta(model).get_permlevel_access("write", user=actor),
                  "lab_not_read_only")
        return frappe.db.get_single_value("System Settings", "date_format")
    finally:
        frappe.destroy()


# SQL keys are selected from the entire department, never from UI observations.
_PROJECTION = """
SELECT HEX(JSON_ARRAY(l.name, l.patient, l.template, l.result_date, l.date, l.status, l.docstatus,
    c.name, m.sample, n.name, n.result_value, u.lab_test_uom, p.patient_name))
FROM `tabLab Test` l
JOIN tabPatient p ON p.name=l.patient AND p.patient_name=l.patient_name AND p.status='Active'
JOIN `tabSample Collection` c ON c.name=l.sample AND c.patient=l.patient AND c.status='Collected'
JOIN `tabLab Test Sample` m ON m.name=c.sample
JOIN `tabNormal Test Result` n ON n.parent=l.name AND n.parenttype='Lab Test'
    AND n.parentfield='normal_test_items' AND n.idx=1 AND n.docstatus=l.docstatus AND n.template=l.template
JOIN `tabLab Test UOM` u ON u.name=n.lab_test_uom
JOIN `tabLab Test Template` t ON t.name=l.template AND t.disabled=0 AND t.sample=m.name
    AND t.lab_test_uom=u.name AND t.lab_test_name=n.lab_test_name AND t.department=l.department
WHERE l.department={dept} ORDER BY l.name"""
_FIELDS = ("report", "patient", "test", "date", "registered", "status", "state",
           "sample", "specimen", "child", "value", "unit", "display")
_EXTRA = (LAB, CHILD, COLLECTION, TEMPLATE, UOM, MATERIAL, "Item Group", "Patient")


def _readback(rows, query, totals=None):
    eligible = [r for r in rows if r["status"] == "Completed" and r["state"] == 1]
    if "target" in query:
        matches = [r for r in eligible if r["report"] == query["target"]]
        check(len(matches) == 1, "lab_sql_report_cardinality")
        return {k: matches[0][k] for k in ("report", "patient", "test", "date", "specimen", "value", "unit")}
    hits = [r for r in eligible if r["date"] == query["day"]]
    check(totals == [len(hits), len({r["patient"] for r in hits})] == [3, 2], "lab_sql_totals")
    return {"date": query["day"], "records": [
        {k: row[k] for k in ("report", "patient", "test")} for row in sorted(hits, key=lambda r: r["report"])
    ], "total": totals[0], "people": totals[1]}


class Oracle:
    quote = staticmethod(shared.Oracle.quote)
    rows = shared.Oracle.rows

    def __init__(self, sql, actor, query, cohort):
        self.sql, self.actor, self.query = sql, actor, query
        self.dept = self.quote(query["department"])
        self.scope = {model: set() for model in _EXTRA}
        for row in cohort["rows"]:
            for model, key in ((LAB, "report"), (COLLECTION, "sample"), (TEMPLATE, "test"),
                               (MATERIAL, "specimen"), (UOM, "unit"), ("Patient", "patient")):
                self.scope[model].add(row[key])
        self.original = _guard("lab_sql_projection", self.project)
        expected = sorted([dict(r, display=cohort["display"]) for r in cohort["rows"]], key=lambda r: r["report"])
        check(self.original == expected, "lab_sql_seed_mismatch")
        check(self.principal() and self.restricted(), "lab_sql_actor")
        self.columns = {}
        for model in _EXTRA:
            cols = [x.split("\t", 1)[0] for x in sql(f"SHOW COLUMNS FROM `tab{model}`").splitlines()]
            check({"name", "modified", "modified_by"} <= set(cols), "lab_sql_columns")
            self.columns[model] = cols
        self.before, self.seen = _guard("lab_sql_snapshot", self.snapshot)
        self.answer(self.original)

    def project(self):
        stmt = _PROJECTION.format(dept=self.dept)
        rows = [dict(zip(_FIELDS, json.loads(bytes.fromhex(line)), strict=True))
                for line in self.sql(stmt).splitlines()]
        cardinality = self.sql(
            "SELECT COUNT(*),COUNT(DISTINCT l.name) FROM `tabLab Test` l LEFT JOIN "
            "`tabNormal Test Result` n ON n.parent=l.name WHERE l.department=" + self.dept)
        check(cardinality == "7\t7" and len(rows) == 7 == len({r["report"] for r in rows}),
              "lab_sql_join_cardinality")
        return rows

    def answer(self, rows):
        totals = None
        if "day" in self.query:
            result = self.sql(
                "SELECT HEX(JSON_ARRAY(COUNT(*), COUNT(DISTINCT patient))) FROM `tabLab Test`"
                " WHERE docstatus=1 AND status='Completed' AND department=" + self.dept +
                " AND result_date=" + self.quote(self.query["day"]))
            totals = json.loads(bytes.fromhex(result))
        return _readback(rows, self.query, totals)

    def principal(self):
        user = self.rows("tabUser", ["enabled", "user_type"], "name=" + self.quote(self.actor))
        roles = self.rows("tabHas Role", ["role"], "parenttype='User' AND parent=" + self.quote(self.actor))
        assigned = {r[0] for r in roles}
        return user == [[1, "System User"]] and ROLE in assigned and assigned <= ALLOWED

    def restricted(self):
        grants = []
        for table in ("tabDocPerm", "tabCustom DocPerm"):
            grants.extend(self.rows(table, ["parent", "read", *RESTRICT], "role=" + self.quote(ROLE)))
        return (any(p == LAB and read == 1 for p, read, *_ in grants)
                and all(all(value == 0 for value in flags) for _, _, *flags in grants))

    def snapshot(self):
        sums = shared._checksums(self.sql("CHECKSUM TABLE " + ",".join(
            f"`{table}`" for table in shared.TABLES) + " EXTENDED"))
        sums["tabUser"] = self.rows("tabUser", ["name", "enabled", "user_type"])
        seen = {}
        for model, cols in self.columns.items():
            fields = ",".join(f"`{col}`" for col in cols if col != "_seen")
            hashes = self.sql(f"SELECT SHA2(JSON_ARRAY({fields}),256) FROM `tab{model}` ORDER BY name")
            check(hashes and all(re.fullmatch("[a-f0-9]{64}", h) for h in hashes.splitlines()),
                  "lab_snapshot_incomplete")
            sums[model] = marley._sha(hashes.encode())
            if "_seen" in cols:
                seen[model] = dict(self.rows("tab" + model, ["name", "_seen"]))
        return sums, seen

    def receipts_ok(self, seen):
        if self.seen.keys() != seen.keys():
            return False
        for model, rows in seen.items():
            old = self.seen[model]
            if rows.keys() != old.keys():
                return False
            for key, value in rows.items():
                if value == old[key]:
                    continue
                prior, after = json.loads(old[key] or "[]"), json.loads(value or "[]")
                if (key not in self.scope[model] or not isinstance(prior, list) or self.actor in prior
                        or after != [*prior, self.actor]):
                    return False
        return True

    def verify(self, sid, current):
        match = self.sql("SELECT COUNT(*) FROM `tabSessions` WHERE user=" + self.quote(self.actor)
                         + " AND sid=" + self.quote(sid))
        check(match in {"0", "1"}, "lab_session_unknown")
        role = current == sid and match == "1" and self.principal()
        rows = self.project()
        state, seen = self.snapshot()
        intact = state == self.before and rows == self.original and self.receipts_ok(seen)
        return {"records": self.answer(rows), "role": role, "preserved": intact,
                "read_only": role and self.restricted() and intact, "tables": len(self.before)}


# Native markup only. Routes prevent reading a stale form, never populate an
# answer. The sole query filter is the department, not report IDs or status.
_DOM = shared._DOM + r"""
function visible(el) {
    const r = box(el);
    return r && click(el, r) && r.top >= 0 && r.bottom <= innerHeight &&
        r.left >= 0 && r.right <= innerWidth && el.scrollWidth <= el.clientWidth + 2;
}
function move(el) {
    const r = box(el);
    if (!r) return null;
    const dy = Math.round(r.top + r.height/2 - innerHeight/2);
    if (Math.abs(dy) < 120) return null;
    return {action: {type: "scroll", dx: 0, dy: Math.max(-450, Math.min(450, dy))}};
}
function token(root, re) {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (w.nextNode()) {
        const t = w.currentNode, el = t.parentElement, m = t.data.match(re);
        if (!m || !box(el)) continue;
        const range = document.createRange();
        range.setStart(t, m.index);
        range.setEnd(t, m.index + m[0].length);
        const r = range.getBoundingClientRect(), y = r.top + r.height/2;
        if (r.width && r.top >= 0 && r.bottom <= innerHeight && click(el, r) &&
            [r.left+1,r.right-1].every(x => el.contains(document.elementFromPoint(x,y)))) return m[0];
    }
    return null;
}
const report = /\bR[A-F0-9]{7}\b/, patient = /\bP[A-F0-9]{7}\b/, test = /\bT[A-F0-9]{7}\b/;
const state = /\b(Completed|Submitted|Cancelled|Canceled|Draft)\b/i;
if ([...document.querySelectorAll("#freeze, .modal-backdrop")].some(box)) return null;
"""

_LIST = _DOM + r"""
const rows = [...document.querySelectorAll(".list-row")].filter(box);
if (rows.length !== 7) return null;
const entries = [];
for (const row of rows) {
    const a = [...row.querySelectorAll("a[href]")].find(a =>
        /^\/app\/lab-test\/R[A-F0-9]{7}\/?$/.test(a.pathname) && box(a));
    if (!a) return null;
    const action = click(a);
    if (!action) return null;
    const dateCell = [...row.querySelectorAll("[data-fieldname=result_date]")].find(visible);
    entries.push({route:a.pathname.replace(/\/$/, ""), action,
        resultDate:dateCell?.innerText?.trim() || null,
        report:token(row,report), patient:token(row,patient), test:token(row,test), status:token(row,state)});
}
return entries;
"""

_FORM = _DOM + r"""
const [path, field] = arguments;
if (location.pathname.replace(/\/$/, "") !== path) return null;
if (field === "opened")
    return [...document.querySelectorAll(".form-layout")].some(box) || null;
if (field === "report" || field === "status") {
    for (const el of document.querySelectorAll(".page-head, .form-sidebar")) {
        const value = token(el, field === "report" ? report : state);
        if (value) return {value};
    }
}
const fields = {patient:["patient"], status:["status"], report:["name"],
    date:["result_date"], test:["template","lab_test_name"],
    value:["result_value"], unit:["lab_test_uom"], link:["sample"]};
const grid = field === "unit" || field === "value";
const prefix = grid ? "[data-fieldname=normal_test_items] " : ".form-layout ";
const candidates = fields[field].flatMap(f =>
    [...document.querySelectorAll(prefix + "[data-fieldname='" + f + "']")]);
let scroll, toggle;
for (const c of candidates) {
    if (c.closest(".grid-heading-row, .grid-heading-row-container, .grid-footer")) continue;
    if (field === "link") {
        for (const a of c.querySelectorAll("a[href]")) {
            if (!/^\/app\/sample-collection\/S[A-F0-9]{7}\/?$/.test(a.pathname)) continue;
            const label = token(a, /\bS[A-F0-9]{7}\b/);
            if (label && click(a) && a.pathname.replace(/\/$/, "") === "/app/sample-collection/" + label)
                return {action: click(a), sample:label};
            scroll ||= move(a);
        }
    } else {
        const nodes = [...c.querySelectorAll("input, .control-value, .like-disabled-input, .static-area")];
        if (c.classList.contains("grid-static-col")) nodes.push(c);
        for (const el of nodes) {
            if (!box(el)) continue;
            if (!visible(el)) { scroll ||= move(el); continue; }
            const value = (el.tagName === "INPUT" ? el.value : el.innerText).trim();
            if (!value) continue;
            if (field === "patient" || field === "test" || field === "report") {
                const pattern = {patient, test, report}[field];
                const key = el.tagName === "INPUT" ? value.match(pattern)?.[0] : token(el,pattern);
                if (key) return {value:key};
                continue;
            }
            return {value};
        }
    }
    const pane = c.closest(".tab-pane");
    if (pane && !box(pane)) {
        for (const a of document.querySelectorAll("a.nav-link, [role=tab]")) {
            if ((a.hash === "#" + pane.id || a.getAttribute("aria-controls") === pane.id ||
                a.getAttribute("data-target") === "#" + pane.id) && click(a))
                toggle ||= {action:click(a)};
        }
    }
    const collapsed = c.closest(".form-section")?.querySelector(".section-head.collapsed");
    if (click(collapsed)) toggle ||= {action:click(collapsed)};
}
if (scroll || toggle) return scroll || toggle;
if (grid) {
    for (const button of document.querySelectorAll("[data-fieldname=normal_test_items] .btn-open-row")) {
        if (click(button)) return {action:click(button)};
        if (move(button)) return move(button);
    }
}
return null;
"""

# On Sample Collection the material is itself a Link. Desk can render it
# outside .control-value, or make the surrounding control non-interactive.
# Match the visible text range, not the width/hitbox of its wrapper. The
# native collection list is a second view of that same document only.
_SPECIMEN = _DOM + r"""
const [path, list] = arguments;
const here = location.pathname.replace(/\/$/, "");
const listPath = /^\/app\/sample-collection(\/view\/list)?$/i;
if (list ? !listPath.test(here) : here !== path) return null;
let roots, back, preview;
if (list) {
    const rows = [...document.querySelectorAll(".list-row")].filter(box);
    if (!rows.length) return null;
    roots = rows.filter(row => {
        const key = token(row, /\bS[A-F0-9]{7}\b/);
        return key && "/app/sample-collection/" + key === path &&
            [...row.querySelectorAll("a[href]")].some(a =>
                a.pathname.replace(/\/$/, "") === path && click(a));
    });
    if (roots.length !== 1) return {problem: roots.length ? "multiple_rows" : "no_row"};
} else {
    roots = [...document.querySelectorAll(".form-layout")].filter(box);
    if (!roots.length) return null;
    for (const a of document.querySelectorAll("#navbar-breadcrumbs a[href], .breadcrumb a[href]"))
        if (listPath.test(a.pathname.replace(/\/$/, "")) && click(a)) back = click(a);
    // Only the standard Desk form toolbar or an explicit Desk preview
    // link. Never dispatch Ctrl+P, print a document or download a file.
    for (const el of document.querySelectorAll(
        ".page-head a[href], .page-head .page-icon-group button, .page-head button.page-icon-group"
    )) {
        if (!click(el) || el.disabled || el.target === "_blank") continue;
        const link = el.pathname && decodeURIComponent(el.pathname).replace(/\/$/, "");
        const title = el.getAttribute("data-original-title") || el.getAttribute("title") || "";
        const icon = el.querySelector("svg use");
        if (link === "/app/print/Sample Collection/" + path.split("/").pop() ||
            (el.tagName === "BUTTON" && /^Print(?: Preview)?(?:\s*\(.*\))?$/i.test(title) &&
             icon && /print/i.test(icon.getAttribute("href") || icon.getAttribute("xlink:href") || "")))
            preview = click(el);
    }
}
const nodes = new Set(), labels = /^(?:Lab Test Sample|Sample|Sample Type|Specimen|Specimen Type)\s*[:*]?$/i;
let fields = 0, shown = 0, scroll, toggle;
for (const root of roots) {
    // Link destination identifies the widget type only. Never decode its key.
    for (const a of root.querySelectorAll("a[href]"))
        if (/^\/app\/lab-test-sample\/[^/]+\/?$/.test(a.pathname)) nodes.add(a);
    if (list) {
        for (const cell of root.querySelectorAll("[data-fieldname=sample], [data-filter^='sample,']"))
            nodes.add(cell);
        // In some list layouts the field name is present only on the
        // column header. Use one rendered cell in exactly that column.
        for (const head of document.querySelectorAll(".list-row-head .list-row-col")) {
            if (!visible(head) || !labels.test(head.innerText.trim())) continue;
            const cells = [...root.querySelectorAll(".list-row-col")].filter(el =>
                box(el) && Math.abs(box(head).left-box(el).left) < 3 &&
                Math.abs(box(head).right-box(el).right) < 3);
            if (cells.length === 1) nodes.add(cells[0]);
        }
        continue;
    }
    const controls = new Set(root.querySelectorAll("[data-fieldname=sample]"));
    for (const label of root.querySelectorAll(".control-label, label")) {
        if (box(label) && labels.test(label.innerText.trim())) {
            const control = label.closest(".frappe-control, .form-group");
            if (control) controls.add(control);
        }
    }
    for (const c of controls) {
        if (c.closest(".grid-heading-row, .grid-footer")) continue;
        fields++;
        const widget = "input, .control-value, .like-disabled-input, .static-area, .link-title, " +
                       ".control-input, .value, a[href]";
        if (c.matches(widget)) nodes.add(c);
        for (const el of c.querySelectorAll(widget)) nodes.add(el);
        const pane = c.closest(".tab-pane");
        if (pane && !box(pane)) {
            for (const a of document.querySelectorAll("a.nav-link, [role=tab]"))
                if ((a.hash === "#" + pane.id || a.getAttribute("aria-controls") === pane.id ||
                     a.getAttribute("data-target") === "#" + pane.id) && click(a))
                    toggle ||= {action:click(a)};
        }
        const head = c.closest(".form-section")?.querySelector(".section-head.collapsed");
        if (click(head)) toggle ||= {action:click(head)};
        else if (head) scroll ||= move(head);
    }
}
function exposed(el, r) {
    if (!r.width || !r.height || r.top < 0 || r.bottom > innerHeight ||
        r.left < 0 || r.right > innerWidth) return false;
    let surface = el;
    while (surface && getComputedStyle(surface).pointerEvents === "none")
        surface = surface.parentElement;
    if (!surface || !surface.closest(".form-layout, .list-row")) return false;
    return [r.left+1, r.left+r.width/2, r.right-1].every(x => {
        const hit = document.elementFromPoint(x, r.top+r.height/2);
        return hit && (el.contains(hit) || hit === surface);
    });
}
const values = new Set();
for (const el of nodes) {
    const rect = box(el);
    if (!rect) continue;
    shown++;
    if (rect.top < 0 || rect.bottom > innerHeight) scroll ||= move(el);
    if (el.tagName === "INPUT") {
        if (exposed(el,rect) && el.scrollWidth <= el.clientWidth + 2 && el.value.trim())
            values.add(el.value.trim());
        continue;
    }
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
        const text = walker.currentNode, host = text.parentElement;
        if (!box(host) || host.closest("button, .control-label, .help-box, .text-muted .icon")) continue;
        const m = text.data.match(/\S(?:[\s\S]*\S)?/);
        if (!m) continue;
        const range = document.createRange();
        range.setStart(text, m.index);
        range.setEnd(text, m.index + m[0].length);
        const r = range.getBoundingClientRect();
        if (exposed(host,r)) values.add(m[0]);
        else scroll ||= move(host);
    }
}
if (values.size > 1) return {problem:"ambiguous"};
if (values.size === 1) return {value:[...values][0]};
if (toggle || scroll) return toggle || scroll;
return {problem:shown ? "unreadable" : fields || nodes.size ? "hidden" : "no_field", back, preview};
"""

_PREVIEW = _DOM + r"""
const path = arguments[0], key = path.split("/").pop();
const here = decodeURIComponent(location.pathname).replace(/\/$/, "");
if (here === path) return {problem:"no_transition"};
if (here !== "/app/print/Sample Collection/" + key &&
    here !== "/app/print/sample-collection/" + key) return {problem:"route"};
const candidates = [];
for (const frame of [null, ...document.querySelectorAll("iframe")]) {
    if (frame && !box(frame)) continue;
    const doc = frame ? frame.contentDocument : document;
    if (!doc) continue;
    const page = [...doc.querySelectorAll(".print-format")].find(box);
    if (!page) continue;
    // Check geometry and occlusion in the print frame AND the screen.
    const readable = el => {
        const r = box(el), view = doc.defaultView;
        if (!r || r.top < 0 || r.left < 0 || r.bottom > view.innerHeight ||
            r.right > view.innerWidth || el.scrollWidth > el.clientWidth + 2) return false;
        const y = r.y + r.height / 2;
        return [r.left+2, r.left+r.width/2, r.right-2].every(x => {
            if (!el.contains(doc.elementFromPoint(x, y))) return false;
            if (!frame) return true;
            const fr = box(frame);
            return document.elementFromPoint(fr.left+frame.clientLeft+x, fr.top+frame.clientTop+y) === frame;
        });
    };
    const ids = new Set();
    for (const h of page.querySelectorAll(".print-heading, [data-fieldname=name] .value")) {
        if (readable(h)) for (const id of h.innerText.match(/\bS[A-F0-9]{7}\b/g) || []) ids.add(id);
    }
    for (const h of document.querySelectorAll(".page-head .title-text, .page-head .page-title")) {
        const code = token(h, /\bS[A-F0-9]{7}\b/);
        if (code) ids.add(code);
    }
    if (ids.size > 1 || (ids.size && !ids.has(key))) return {problem:"identity"};
    if (!ids.has(key)) return {problem:"no_header"};
    for (const field of page.querySelectorAll("[data-fieldname=sample], .data-field")) {
        const label = field.querySelector("label, .label-area, .label");
        if (!field.matches("[data-fieldname=sample]") &&
            !(label && readable(label) && /^(?:Sample|Lab Test Sample|Specimen)\s*:?$/i.test(label.innerText.trim())))
            continue;
        for (const el of field.querySelectorAll(".value, .value-area")) {
            if (readable(el) && el.innerText.trim()) candidates.push(el.innerText.trim());
        }
    }
}
const values = new Set(candidates);
if (values.size > 1) return {problem:"ambiguous"};
if (values.size === 1) return {value:[...values][0]};
return {problem:"no_field"};
"""

# Report View is the native read-only tabular alternative. Never construct
# a report URL, change columns, export, or use data from non-rendered rows.
_REPORT = _DOM + r"""
const [path, opened, selected] = arguments;
const here = location.pathname.replace(/\/$/, "");
if (/^\/app\/sample-collection(\/view\/list)?$/i.test(here)) {
    if (selected) return null;
    for (const a of document.querySelectorAll(".dropdown-menu a, .dropdown-menu button")) {
        if (click(a) && /^(?:Report|Report View)$/i.test(a.innerText.trim()) &&
            (!a.pathname || a.pathname === here || /^\/app\/sample-collection\/view\/report\/?$/i.test(a.pathname)))
            return {action:click(a), selected:true};
    }
    if (!opened) {
        for (const b of document.querySelectorAll(".page-head .dropdown-toggle, .list-view-select button, .view-switcher button"))
            if (click(b) && /^(?:List|List View)$/i.test(b.innerText.trim()))
                return {action:click(b), opened:true};
    }
    return {problem:"unavailable"};
}
if (!/^\/app\/sample-collection\/view\/report(?:\/.*)?$/i.test(here)) return {problem:"route"};
const headers = [...document.querySelectorAll(".dt-row-header .dt-cell, .dt-header .dt-cell")].filter(visible);
const sample = headers.filter(h => /^(?:Sample|Lab Test Sample|Specimen|Sample Type)$/i.test(h.innerText.trim()));
if (sample.length !== 1) return {problem:sample.length ? "ambiguous" : "no_column"};
const rows = [...document.querySelectorAll(".dt-scrollable .dt-row")].filter(row => box(row) &&
    "/app/sample-collection/" + token(row, /\bS[A-F0-9]{7}\b/) === path);
if (rows.length !== 1) return {problem:rows.length ? "ambiguous" : "no_row"};
const cells = [...rows[0].querySelectorAll(".dt-cell")].filter(c => box(c) &&
    Math.abs(box(c).left-box(sample[0]).left)<2 && Math.abs(box(c).right-box(sample[0]).right)<2);
if (cells.length !== 1) return {problem:cells.length ? "ambiguous" : "no_cell"};
const label = cells[0].querySelector(".dt-cell__content") || cells[0];
if (!visible(label) || !label.innerText.trim()) return {problem:"unreadable"};
return {value:label.innerText.trim()};
"""

_BACK = _DOM + r"""
for (const a of document.querySelectorAll("#navbar-breadcrumbs a[href], .breadcrumb a[href]"))
    if (/^\/app\/lab-test(\/view\/list)?\/?$/i.test(a.pathname) && click(a)) return click(a);
return {type:"press",key:"Alt+ArrowLeft"};
"""


def _status(text):
    label = text.strip().lower()
    # The seeded department has exactly three lifecycle combinations. The
    # SQL observer separately checks every business status and docstatus.
    check(label in {"completed", "submitted", "draft", "cancelled", "canceled"}, "lab_unknown_status")
    return label in {"completed", "submitted"}


def _display(field, value, date_format):
    value = value.strip()
    if field == "date":
        try:
            return shared._parse("dob", value, date_format)
        except RuntimeError:
            raise shared._Diagnostic("lab_invalid_visible_result_date") from None
    patterns = {"report": "R[A-F0-9]{7}", "patient": "P[A-F0-9]{7}", "test": "T[A-F0-9]{7}",
                "value": r"[0-9]+\.[0-9]{2}", "unit": r"[A-Za-z]+/[A-Za-z]+",
                "specimen": r"[A-Za-z][A-Za-z -]{0,39}"}
    check(re.fullmatch(patterns[field], value), "lab_invalid_visible_" + field)
    return value


class Desk:
    """Reference sees only visible values, the query parameters and GUI hitboxes."""

    def __init__(self, browser, query, date_format):
        self.browser, self.query, self.date_format = browser, query, date_format

    def stable(self, key, script, *args):
        previous = None
        repeats = 0

        def probe():
            nonlocal previous, repeats
            result = self.browser.evaluate(script, *args)
            same = previous == result
            repeats = repeats + 1 if same else 1
            previous = result
            if script in (_SPECIMEN, _PREVIEW, _REPORT) and result and "problem" in result and repeats < 8:
                return None  # allow asynchronously rendered fields to settle
            return result if same else None

        try:
            return marley._wait(probe, "lab_not_ready", timeout=9)
        except TimeoutError:
            raise shared._Diagnostic("lab_missing_visible_" + key) from None

    def open(self):
        self.browser.open("/app/lab-test?" + urlencode({"department": self.query["department"]}))
        rows = self.stable("list", _LIST)
        self.routes = [r["route"] for r in rows]
        check(len(set(self.routes)) == 7, "lab_queue_cardinality")
        self.steps = self.reference()

    def field(self, route, field):
        for _ in range(10):
            found = self.stable(field, _FORM, route, field)
            if "sample" in found:
                yield {"action": found["action"]}
                return "/app/sample-collection/" + found["sample"]
            if "action" in found:
                yield found
                continue
            if field == "status":
                return _status(found["value"])
            return _display(field, found["value"], self.date_format)
        raise shared._Diagnostic("lab_navigation_" + field)

    def report_material(self, route, stage):
        opened = selected = False
        for _ in range(3):
            result = self.stable("specimen_report", _REPORT, route, opened, selected)
            if "value" in result:
                check(selected, "lab_specimen_report_transition")
                return _display("specimen", result["value"], self.date_format)
            if "action" in result:
                opened |= result.get("opened") is True
                selected |= result.get("selected") is True
                yield {"action": result["action"]}
                continue
            problem = result.get("problem")
            check(problem in ("unavailable", "no_row", "no_column", "no_cell", "unreadable",
                              "ambiguous", "route"), "lab_specimen_report_unknown")
            raise shared._Diagnostic("lab_specimen_" + stage + "_report_" + problem)
        raise shared._Diagnostic("lab_specimen_report_navigation")

    def specimen(self, route, patient):
        # No template or fixture fallback. A list lookup must match both
        # the visible collection code and the link followed from the report.
        prior = ""
        preview = ""
        for _ in range(10):
            stage = prior + "list" if prior else "form"
            result = self.stable("specimen_" + stage, _SPECIMEN, route, bool(prior))
            if "value" in result:
                return _display("specimen", result["value"], self.date_format)
            if "action" in result:
                yield {"action": result["action"]}
                continue
            problem = result.get("problem")
            check(problem in ("no_field", "hidden", "unreadable", "ambiguous", "no_row", "multiple_rows"),
                  "lab_specimen_unknown")
            if not prior and not preview and problem in ("no_field", "hidden", "unreadable") and result.get("preview"):
                yield {"action": result["preview"]}
                view = self.stable("specimen_preview", _PREVIEW, route)
                if "value" in view:
                    return _display("specimen", view["value"], self.date_format)
                reason = view.get("problem")
                check(reason in ("no_field", "no_header", "ambiguous", "identity", "route", "no_transition"),
                      "lab_specimen_preview_unknown")
                if reason not in ("no_field", "no_header", "no_transition"):
                    raise shared._Diagnostic("lab_specimen_preview_" + reason)
                preview = "preview_" + reason + "_"
                if reason != "no_transition":
                    yield {"action": {"type": "press", "key": "Alt+ArrowLeft"}}
                self.stable("collection_return", _FORM, route, "opened")
                check((yield from self.field(route, "patient")) == patient, "lab_sample_patient_mismatch")
                continue
            if not prior and problem in ("no_field", "hidden", "unreadable") and result.get("back"):
                prior = "form_" + problem + "_" + preview
                yield {"action": result["back"]}
                continue
            if prior and problem in ("no_field", "hidden", "unreadable"):
                return (yield from self.report_material(route, stage + "_" + problem))
            raise shared._Diagnostic("lab_specimen_" + stage + "_" + problem)
        raise shared._Diagnostic("lab_specimen_navigation_" + stage)

    def reference(self):
        target = self.query.get("target")
        for route in self.routes:
            rows = self.stable("return_list", _LIST)
            check(set(self.routes) == {r["route"] for r in rows}, "lab_queue_changed")
            row = next(r for r in rows if r["route"] == route)
            if target and row["report"] and row["report"] != target:
                continue
            if row["status"] and not _status(row["status"]):
                continue
            yield {"action": row["action"]}
            self.stable("opened", _FORM, route, "opened")
            code = row["report"] or (yield from self.field(route, "report"))
            check(route == "/app/lab-test/" + code, "lab_report_mismatch")
            hit = target is None or code == target
            if hit and not row["status"]:
                hit = yield from self.field(route, "status")
            if hit:
                if row.get("resultDate"):
                    day = _display("date", row["resultDate"], self.date_format)
                else:
                    day = yield from self.field(route, "date")
                if target or day == self.query["day"]:
                    record = {"report": code, "date": day}
                    for key in ("patient", "test"):
                        record[key] = row[key] or (yield from self.field(route, key))
                    if target:
                        for key in ("value", "unit"):
                            record[key] = yield from self.field(route, key)
                        sample = yield from self.field(route, "link")
                        self.stable("collection", _FORM, sample, "opened")
                        who = yield from self.field(sample, "patient")
                        check(who == record["patient"], "lab_sample_patient_mismatch")
                        record["specimen"] = yield from self.specimen(sample, who)
                        yield {"record": record, "done": True}
                        return
                    yield {"record": record}
            yield {"action": self.stable("return", _BACK)}
        yield {"done": True}



def _serve(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output):
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/"
          and baseline == case.baseline_sha256, "lab_restore_binding")
    task, profile = request["task"], request["profile"]
    query = parameters(task, profile)
    check(case == marley._CONTACT_CASES[f"p{profile:02}-contact"], "lab_site_binding")
    cohort = _fixture(profile)
    stage = Path("/work/native-phase")
    stage.write_text("site setup")
    appenv = shared._configure(base, env, password)
    stage.write_text("redis startup")
    redis = base.start(["/runtime/redis-server", "--bind", "127.0.0.1", "--port", "6379", "--save", "",
                        "--appendonly", "no", "--dir", "/work"],
                       {**env, "LD_LIBRARY_PATH": "/engine/lib/x86_64-linux-gnu"})
    marley._wait(lambda: shared._listen(redis, 6379), "Marley Redis startup", timeout=15)
    stage.write_text("station role bootstrap")
    actor = "lab-report@example.invalid" if task == RESULT else "lab-ledger@example.invalid"
    secret = secrets.token_urlsafe(28)
    date_format = _guard("lab_setup_failed", _install, base.SITE, actor, secret, cohort)
    stage.write_text("baseline SQL readback")
    oracle = _guard("lab_sql_setup", Oracle, lambda query: sql(query, base.DB), actor, query, cohort)
    binding = marley._sha(json.dumps(oracle.original, sort_keys=True, separators=(",", ":")).encode())
    marley._send(output, {"value": {"baseline": baseline, "role": ROLE, "cohort": binding}})
    browser = desk = sid = None

    def handle(msg):
        nonlocal browser, desk, sid
        op = msg["operation"]
        if op == "enter":
            check(browser is None, "lab_duplicate_login")
            stage.write_text("desk startup")
            app = base.start(
                ["/usr/bin/python3", "-B", "-m", "gunicorn", "--chdir", appenv["SITES_PATH"],
                 "--bind", "127.0.0.1:8000", "--workers", "1", "--threads", "4",
                 "--timeout", "70", "--error-logfile", "-", "wsgi_native:application"], appenv)
            marley._wait(lambda: shared._listen(app, 8000), "Marley Desk startup", timeout=20)
            stage.write_text("firefox session startup")
            browser = marley._Firefox(base, {**env, "TMPDIR": "/tmp", "FONTCONFIG_FILE": "/work/fonts.conf"})
            stage.write_text("scoped GUI login")
            browser.login(actor, secret)
            sid = shared._sid(browser)
            check(sid and sid != "Guest", "lab_login")
            desk = Desk(browser, query, date_format)
            desk.open()
            check(set(desk.routes) == {"/app/lab-test/" + r["report"] for r in cohort["rows"]},
                  "lab_unexpected_queue")
            receipt = oracle.verify(sid, shared._sid(browser))
            check(receipt["role"] and receipt["read_only"] and receipt["preserved"], "lab_post_login")
            return
        check(desk is not None, "lab_not_entered")
        if op == "verify":
            return oracle.verify(sid, shared._sid(browser))
        check(shared._sid(browser) == sid and browser.evaluate(
            "return location.origin === arguments[0] && location.pathname.startsWith('/app/')"
            " && !Array.from(document.querySelectorAll('input[type=password]'))"
            ".some(el => el.getClientRects().length)", marley.ORIGIN), "lab_unscoped_session")
        if op == "observe":
            return browser.command("/screenshot")
        if op == "act":
            return browser.act(msg["action"])
        if op == "next":
            return _guard("lab_navigation_failed", next, desk.steps)
        raise shared._Diagnostic("lab_unknown_command")

    shared._commands(base, handle, sys.stdin, output)


def _entry(*args):
    try:
        _serve(*args)
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    marley._run_native = _entry
    marley._worker()
