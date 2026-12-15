"""Isolated Desk worker. Frappe setup runs before login. SQL never drives a click."""

import json
import re
import secrets
import sys
from collections import Counter
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

if __package__:
    from . import marley_worker as shared
else:
    import reader as shared

marley = shared.marley
check = shared.check
VERSION = "marley-clinic-gui-v1"
LINK, COUNTS, VITAL = TASKS = ("UT-3972D48426CE", "UT-DF2CC9475BE3", "UT-388BA2202412")
ROLE = "Physician"
SCALE = "°C"
BASIS = (
    "Marley · Physician 核对已提交门诊，按 encounter_date 本地自然日和就诊科室，"
    "独立核对 Patient 主档。Nursing User 读取已提交的 Vital Signs，"
    "按本站 signs_date、signs_time 定位，交接 UTC 分钟和各项原单位。"
)
ENCOUNTER = "Patient Encounter"
SIGNS = "Vital Signs"
RESTRICT = ("write", "create", "delete", "submit", "cancel", "amend", "share", "import")
MEASURES = {
    "temperature": "temperature",
    "respiratory_rate": "respiratory_rate",
    "systolic_bp": "bp_systolic",
    "diastolic_bp": "bp_diastolic",
}
UNITS = dict(zip(MEASURES, (SCALE, "breaths/min", "mmHg", "mmHg"), strict=True))


def role_for(task):
    check(task in TASKS, "clinic_bad_task")
    return "Nursing User" if task == VITAL else ROLE


def _guard(code, operation, *args):
    try:
        return operation(*args)
    except shared._Diagnostic:
        raise
    except Exception:  # noqa: BLE001 - never forward a native exception containing private data
        raise shared._Diagnostic(code) from None


def _key(task, profile, kind, index):
    return (
        kind
        + marley._sha(f"{VERSION}/{task}/{profile}/{kind}/{index}".encode())[:7].upper()
    )


def parameters(task, profile):
    check(
        task in TASKS and type(profile) is int and 1 <= profile <= 6, "clinic_bad_scope"
    )
    q = {"day": date(2030, 5, 17 + profile).isoformat()}
    if task == LINK:
        q.update(
            target=_key(task, profile, "E", int(profile in (2, 3, 6))),
            display="Case " + _key(task, profile, "L", 0),
            dob=date(1984, 4, 17 + profile).isoformat(),
        )
    if task == VITAL:
        q["target"] = _key(task, profile, "M", 0)
    return q


def _fixture(task, profile):
    q = parameters(task, profile)
    display = "Case " + _key(task, profile, "L", 0)
    day = date.fromisoformat(q["day"])
    rows = []
    if task == VITAL:
        for i, (person, minute) in enumerate(((0, 0), (1, 0), (0, 30))):
            values = [
                f"36.{profile + i} °C",
                f"{0 if not i else 15 + i} breaths/min",
                f"{110 + profile + i} mmHg",
                f"{65 + profile + i} mmHg",
            ]
            if not i:
                values[(0, 2, 3)[profile % 3]] = None
            rows.append(
                dict(
                    code=_key(task, profile, "M", i),
                    patient=_key(task, profile, "P", person),
                    day=q["day"],
                    clock=f"09:{10 + profile + minute}:00",
                    state=1,
                    **dict(zip(MEASURES, values, strict=True)),
                )
            )
    else:
        # Two active namesakes, repeated visits, both midnight edges and lifecycle controls.
        slots = [(0, 0, 0, "00:00:00", 1), (1, 1, 0, "23:59:59", 1)]
        if task == COUNTS:
            slots.extend(
                [
                    (0, profile % 2, 0, "12:30:00", 1),
                    (1, 0, -1, "23:59:59", 1),
                    (0, 1, 1, "00:00:00", 1),
                    (1, 1, 0, "12:30:00", 2),
                    (0, 0, 0, "14:00:00", 0),
                ]
            )
            if profile % 3 == 0:
                slots.append((1, 0, 0, "08:30:00", 1))
        for i, (person, dept, shift, clock, state) in enumerate(slots):
            rows.append(
                {
                    "code": _key(task, profile, "E", i),
                    "patient": _key(task, profile, "P", person),
                    "department": _key(task, profile, "D", dept),
                    "doctor": _key(task, profile, "H", dept),
                    "day": (day + timedelta(days=shift)).isoformat(),
                    "clock": clock,
                    "state": state,
                }
            )
    data = {"display": display, "rows": sorted(rows, key=lambda row: row["code"])}
    if task == LINK:
        data["birthdays"] = {
            _key(task, profile, "P", i): (
                date.fromisoformat(q["dob"]) + timedelta(days=i * 29)
            ).isoformat()
            for i in range(2)
        }
    return data


def _seed(frappe, task, cohort):
    def put(model, key, **fields):
        check(not frappe.db.exists(model, key), "clinic_existing_key")
        frappe.get_doc(dict(doctype=model, name=key, **fields)).db_insert()

    companies = frappe.get_all(
        "Company", fields=["name"], order_by="name asc", limit_page_length=1
    )
    check(companies and companies[0]["name"], "clinic_missing_company")
    company = companies[0]["name"]
    display, rows = cohort["display"], cohort["rows"]
    check(
        not frappe.db.exists("Patient", {"patient_name": display}),
        "clinic_existing_name",
    )
    for key in sorted({row["patient"] for row in rows}):
        put("Customer", "C" + key, customer_name=display, customer_type="Individual")
        put(
            "Patient",
            key,
            first_name=display,
            patient_name=display,
            customer="C" + key,
            sex="Female",
            status="Active",
            dob=cohort.get("birthdays", {}).get(key),
        )
    if task != VITAL:
        for dept, doctor in sorted({(r["department"], r["doctor"]) for r in rows}):
            put("Medical Department", dept, department=dept)
            put(
                "Healthcare Practitioner",
                doctor,
                practitioner_name=doctor,
                first_name=doctor,
                department=dept,
                status="Active",
            )
    for row in rows:
        common = {
            "patient": row["patient"],
            "patient_name": display,
            "docstatus": row["state"],
            "company": company,
        }
        if task == VITAL:
            put(
                SIGNS,
                row["code"],
                signs_date=row["day"],
                signs_time=row["clock"],
                **common,
                **{field: row[label] for label, field in MEASURES.items()},
            )
        else:
            put(
                ENCOUNTER,
                row["code"],
                encounter_date=row["day"],
                encounter_time=row["clock"],
                medical_department=row["department"],
                practitioner=row["doctor"],
                **common,
            )


def _offset(zone, q):
    """Bind the local UTC offset without modifying the site's timezone."""
    stamp = datetime.fromisoformat(q["day"] + " " + q["clock"])
    local = stamp.replace(tzinfo=ZoneInfo(zone))
    check(
        local.utcoffset() == local.replace(fold=1).utcoffset(), "clinic_ambiguous_clock"
    )
    seconds = local.utcoffset().total_seconds()
    check(seconds % 60 == 0, "clinic_offset_seconds")
    return int(seconds // 60)


def _allowed(role):
    return {role, "All", "Guest", "Desk User"}


def _install(site, actor, secret, task, cohort):
    import frappe
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.utils.password import update_password

    role = role_for(task)
    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        for app in marley.DESK_SETUP_APPS:
            enable_setup_wizard_complete(app)
        check(frappe.is_setup_complete(), "clinic_desk_setup")
        check(
            frappe.db.exists("Role", role) and not frappe.db.exists("User", actor),
            "clinic_role_setup",
        )
        # Only remove mutation privileges from this clone's existing task role.
        for table in ("DocPerm", "Custom DocPerm"):
            frappe.db.set_value(
                table, {"role": role}, dict.fromkeys(RESTRICT, 0), update_modified=False
            )
        frappe.clear_cache()
        frappe.get_doc(
            doctype="User",
            email=actor,
            first_name="Synthetic Clinic Reader",
            language="en",
            user_type="System User",
            send_welcome_email=0,
            enabled=1,
            roles=[{"role": role}],
        ).insert()
        update_password(actor, secret, logout_all_sessions=False)
        _guard("clinic_seed_failed", _seed, frappe, task, cohort)
        frappe.db.commit()
        roles = set(frappe.get_roles(actor))
        check(role in roles and roles <= _allowed(role), "clinic_unexpected_role")
        required = (SIGNS,) if task == VITAL else (ENCOUNTER, "Patient")
        for model in (
            ENCOUNTER,
            SIGNS,
            "Patient",
            "Medical Department",
            "Healthcare Practitioner",
        ):
            if model in required:
                check(
                    frappe.has_permission(model, "read", user=actor),
                    "clinic_missing_read_grant",
                )
            check(
                not any(frappe.has_permission(model, op, user=actor) for op in RESTRICT)
                and not frappe.get_meta(model).get_permlevel_access(
                    "write", user=actor
                ),
                "clinic_not_read_only",
            )
        fmt = frappe.db.get_single_value("System Settings", "date_format")
        check(fmt, "clinic_no_date_format")
        zone = frappe.db.get_single_value("System Settings", "time_zone")
        offset = 0
        if task == VITAL:
            offsets = {
                _guard("clinic_site_timezone", _offset, zone, row)
                for row in cohort["rows"]
            }
            check(len(offsets) == 1, "clinic_offset_transition")
            offset = offsets.pop()
        return fmt, offset
    finally:
        frappe.destroy()


def _measure(key, text):
    match = re.fullmatch(r"(-?[0-9]{1,10}(?:[.][0-9]{1,12})?) (\S+)", text)
    check(match and match[2] == UNITS[key], "clinic_measurement_" + key)
    return {"value": match[1], "unit": match[2]}


def _clock(value):
    match = re.fullmatch(
        r"([0-9]{1,2}):([0-5][0-9])(?::([0-5][0-9])(?:\.0+)?)?\s*(AM|PM)?",
        value.strip(),
        re.IGNORECASE,
    )
    check(match, "clinic_invalid_clock")
    hour = int(match[1])
    if match[4]:
        check(1 <= hour <= 12, "clinic_invalid_clock")
        hour = hour % 12 + 12 * (match[4].upper() == "PM")
    check(hour < 24, "clinic_invalid_clock")
    return f"{hour:02}:{match[2]}:{match[3] or '00'}"


def _utc(day, clock, offset):
    local = datetime.fromisoformat(day + " " + clock)
    check(local.second == 0, "clinic_nonminute")
    local = local.replace(tzinfo=timezone(timedelta(minutes=offset)))
    return local.astimezone(UTC).strftime("%Y-%m-%d %H:%M")


class Oracle:
    """SQL reads the full queue independently. Never supply values to Desk."""

    quote = staticmethod(shared.Oracle.quote)
    rows = shared.Oracle.rows

    def __init__(self, sql, actor, task, query, offset, cohort):
        self.sql, self.actor, self.task, self.query = sql, actor, task, query
        self.role, self.offset = role_for(task), offset
        self.model = SIGNS if task == VITAL else ENCOUNTER
        self.original = _guard("clinic_sql_projection", self.project)
        check(self.original == cohort, "clinic_sql_seed_mismatch")
        check(self.principal() and self.restricted(), "clinic_sql_actor")
        self.scope = {
            "Patient": {r["patient"] for r in cohort["rows"]},
            self.model: {r["code"] for r in cohort["rows"]},
        }
        self.columns = {}
        for model in ("Patient", ENCOUNTER, SIGNS):
            fields = [
                x.split("\t", 1)[0]
                for x in sql(f"SHOW COLUMNS FROM `tab{model}`").splitlines()
            ]
            check(
                {"name", "modified", "modified_by"} <= set(fields), "clinic_sql_columns"
            )
            self.columns[model] = fields
        self.before, self.seen = _guard("clinic_sql_snapshot", self.snapshot)
        _guard("clinic_sql_answer", self.answer, self.original)

    def select(self, fields, source):
        raw = self.sql(f"SELECT HEX(JSON_ARRAY({fields})) FROM {source}")
        return [json.loads(bytes.fromhex(line)) for line in raw.splitlines()]

    def project(self):
        # An unrelated record, missing join, or duplicate fails calibration.
        extra = list(MEASURES) if self.task == VITAL else ["department", "doctor"]
        names = ["code", "patient", "day", "clock", "state", *extra]
        fields = "e.signs_date,e.signs_time,e.docstatus,e.temperature,e.respiratory_rate,e.bp_systolic,e.bp_diastolic"
        source = (
            f"`tab{self.model}` e JOIN tabPatient p ON p.name=e.patient AND p.patient_name=e.patient_name "
            "AND p.status='Active' JOIN tabCustomer c ON c.name=p.customer "
        )
        if self.task != VITAL:
            fields = "e.encounter_date,e.encounter_time,e.docstatus,d.department,h.name"
            source += (
                "JOIN `tabMedical Department` d ON d.name=e.medical_department "
                "JOIN `tabHealthcare Practitioner` h ON h.name=e.practitioner "
                "AND h.department=d.name AND h.status='Active' "
            )
        records = self.select(
            "p.patient_name,e.name,e.patient," + fields, source + "ORDER BY e.name"
        )
        count = self.sql(f"SELECT COUNT(*) FROM `tab{self.model}`")
        check(
            records
            and count == str(len(records))
            and len({r[1] for r in records}) == len(records),
            "clinic_sql_cardinality",
        )
        check(
            len({r[0] for r in records}) == 1 and len({r[2] for r in records}) == 2,
            "clinic_sql_twins",
        )
        rows = [dict(zip(names, r[1:], strict=True)) for r in records]
        for row in rows:
            row["clock"] = _clock(row["clock"])
        result = {"display": records[0][0], "rows": rows}
        if self.task == LINK:
            master = self.rows(
                "tabPatient",
                ["name", "dob", "status"],
                "patient_name=" + self.quote(self.query["display"]),
            )
            birthdays = {key: dob for key, dob, state in master if state == "Active"}
            check(
                len(set(birthdays.values())) == len(birthdays) == len(master) == 2
                and set(birthdays) == {r["patient"] for r in rows},
                "clinic_master_scope",
            )
            result["birthdays"] = birthdays
        return result

    def answer(self, projection):
        q = self.query
        hits = [
            r for r in projection["rows"] if r["state"] == 1 and r["day"] == q["day"]
        ]
        if self.task == LINK:
            target = [r for r in hits if r["code"] == q["target"]]
            check(len(hits) == 2 and len(target) == 1, "clinic_link_scope")
            ids = [
                key for key, dob in projection["birthdays"].items() if dob == q["dob"]
            ]
            check(len(ids) == 1, "clinic_master_dob")
            row = target[0]
            code = ids[0]
            return {
                "visit": row["code"],
                "patient": row["patient"],
                "master": code,
                "same": row["patient"] == code,
            }
        if self.task == VITAL:
            target = [r for r in hits if r["code"] == q["target"]]
            check(len(target) == 1 and len(hits) == 3, "clinic_vital_scope")
            row = target[0]
            check(
                len({(r["patient"], r["clock"]) for r in hits}) == 3
                and sum(r["patient"] == row["patient"] for r in hits) == 2
                and sum(r["clock"] == row["clock"] for r in hits) == 2,
                "clinic_sql_group",
            )
            values = {k: _measure(k, row[k]) for k in MEASURES if row[k] is not None}
            check(
                len(values) == 3
                and values.get("respiratory_rate", {}).get("value") == "0",
                "clinic_sql_missing_zero",
            )
            return {
                "patient_identifier": row["patient"],
                "measurement_time_UTC": _utc(row["day"], row["clock"], self.offset),
                "values": values,
                "missing": [k for k in MEASURES if k not in values],
            }
        # Keep the DATE predicate on the native, local encounter column. Avoid
        # passing grouped aggregates through MariaDB's JSON rendering layer.
        source = (
            "`tabPatient Encounter` WHERE docstatus=1 AND encounter_date=DATE("
            + self.quote(q["day"])
            + ")"
        )
        selected = self.select(
            "name,patient,medical_department", source + " ORDER BY name"
        )
        check(
            selected == [[r["code"], r["patient"], r["department"]] for r in hits],
            "clinic_sql_day_membership",
        )
        groups = {}
        grouped = self.sql(
            "SELECT HEX(medical_department),COUNT(DISTINCT name) FROM "
            + source
            + " GROUP BY medical_department"
        )
        for line in grouped.splitlines():
            pair = line.split("\t")
            check(
                len(pair) == 2
                and re.fullmatch("[0-9A-Fa-f]{16}", pair[0])
                and re.fullmatch("[1-9][0-9]*", pair[1]),
                "clinic_sql_group_format",
            )
            key = bytes.fromhex(pair[0]).decode("ascii")
            check(key not in groups, "clinic_sql_duplicate_group")
            groups[key] = int(pair[1])
        check(
            groups == Counter(r["department"] for r in hits) and len(groups) == 2,
            "clinic_sql_department_counts",
        )
        totals = self.sql(
            "SELECT COUNT(DISTINCT name),COUNT(DISTINCT patient) FROM " + source
        ).split("\t")
        check(
            totals == [str(len(hits)), str(len({r["patient"] for r in hits}))]
            and sum(groups.values()) == len(hits) > int(totals[1]),
            "clinic_sql_totals",
        )
        return {
            "date": q["day"],
            "by_department": groups,
            "total": int(totals[0]),
            "people": int(totals[1]),
        }

    def principal(self):
        user = self.rows(
            "tabUser", ["enabled", "user_type"], "name=" + self.quote(self.actor)
        )
        roles = self.rows(
            "tabHas Role",
            ["role"],
            "parenttype='User' AND parent=" + self.quote(self.actor),
        )
        assigned = {r[0] for r in roles}
        return (
            user == [[1, "System User"]]
            and self.role in assigned
            and assigned <= _allowed(self.role)
        )

    def restricted(self):
        grants = []
        for table in ("tabDocPerm", "tabCustom DocPerm"):
            grants.extend(
                self.rows(
                    table,
                    ["parent", "read", *RESTRICT],
                    "role=" + self.quote(self.role),
                )
            )
        readable = {model for model, read, *_ in grants if read == 1}
        return (
            self.model in readable
            and (self.task == VITAL or "Patient" in readable)
            and all(all(value == 0 for value in flags) for _, _, *flags in grants)
        )

    def snapshot(self):
        # Desk may append a read receipt. Track full column hashes (including
        # audit metadata) plus exact _seen lists for these three tables.
        tables = [name for name in shared.TABLES if name != "tab" + ENCOUNTER]
        checks = self.sql(
            "CHECKSUM TABLE " + ",".join(f"`{name}`" for name in tables) + " EXTENDED"
        )
        sums = {}
        for line in checks.splitlines():
            name, value = line.rsplit("\t", 1)
            key = name.rsplit(".", 1)[-1]
            check(
                key not in sums and value.isascii() and value.isdecimal(),
                "clinic_bad_checksum",
            )
            sums[key] = value
        check(sums.keys() == set(tables), "clinic_missing_checksum")
        sums["tabUser"] = self.rows("tabUser", ["name", "enabled", "user_type"])
        seen = {}
        for model, columns in self.columns.items():
            fields = ",".join(f"`{c}`" for c in columns if c != "_seen")
            hashes = self.sql(
                f"SELECT SHA2(JSON_ARRAY({fields}),256) FROM `tab{model}` ORDER BY name"
            )
            check(
                str(len(hashes.splitlines()))
                == self.sql(f"SELECT COUNT(*) FROM `tab{model}`")
                and all(re.fullmatch("[a-f0-9]{64}", h) for h in hashes.splitlines()),
                "clinic_snapshot_rows",
            )
            sums["tab" + model] = marley._sha(hashes.encode())
            if "_seen" in columns:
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
                if value != old[key] and (
                    key not in self.scope.get(model, ())
                    or json.loads(old[key] or "[]") != []
                    or json.loads(value or "[]") != [self.actor]
                ):
                    return False
        return True

    def verify(self, sid, current):
        match = self.sql(
            "SELECT COUNT(*) FROM `tabSessions` WHERE user="
            + self.quote(self.actor)
            + " AND sid="
            + self.quote(sid)
        )
        check(match in {"0", "1"}, "clinic_session_unknown")
        role = current == sid and match == "1" and self.principal()
        projection = self.project()
        state, seen = self.snapshot()
        intact = (
            state == self.before
            and projection == self.original
            and self.receipts_ok(seen)
        )
        return {
            "records": self.answer(projection),
            "role": role,
            "preserved": intact,
            "read_only": role and self.restricted() and intact,
            "tables": len(self.before),
        }


# Only rendered text and visible controls can populate the reference.
_DOM = (
    shared._DOM
    + r"""
function visible(el) {
    const r = box(el);
    return r && click(el, r) && r.top >= 0 && r.bottom <= innerHeight &&
        r.left >= 0 && r.right <= innerWidth && el.scrollWidth <= el.clientWidth + 2;
}
function exposed(el, r) {
    if (!r || !r.width || !r.height || r.left < 0 || r.right > innerWidth ||
        r.top < 0 || r.bottom > innerHeight) return false;
    let surface = el;
    while (surface && getComputedStyle(surface).pointerEvents === "none")
        surface = surface.parentElement;
    if (!surface || !surface.closest(".page-head, .form-sidebar, .form-layout, .list-row, #navbar-breadcrumbs"))
        return false;
    return [r.left+1,r.left+r.width/2,r.right-1].every(x => {
        const hit = document.elementFromPoint(x,r.top + r.height/2);
        return hit && (el.contains(hit) || hit === surface);
    });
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
        if (exposed(el, range.getBoundingClientRect())) return m[0];
    }
    return null;
}
const patterns = {visit:/\b[EM][A-F0-9]{7}\b/, master:/\bP[A-F0-9]{7}\b/,
                  patient:/\bP[A-F0-9]{7}\b/, department:/\bD[A-F0-9]{7}\b/,
                  state:/\b(Submitted|Cancelled|Canceled|Draft)\b/i};
if ([...document.querySelectorAll("#freeze, .modal-backdrop")].some(box)) return null;
"""
)

_LIST = (
    _DOM
    + r"""
const base = arguments[0];
const here = location.pathname.replace(/\/$/,"").toLowerCase();
if (here !== base && here !== base + "/view/list") return null;
const rows = [...document.querySelectorAll(".list-row")].filter(box);
if (!rows.length) return null;
const result = [];
for (const row of rows) {
    const a = [...row.querySelectorAll("a[href]")].find(a =>
        a.pathname.startsWith(base + "/") && /\/[EM][A-F0-9]{7}\/?$/.test(a.pathname) && box(a));
    if (!a) return null;
    const action = click(a);
    result.push({route:a.pathname.replace(/\/$/, ""), action, scroll:move(a),
        visit:token(row,patterns.visit), state:token(row,patterns.state)});
}
return result;
"""
)

_BREADCRUMB = (
    _DOM
    + r"""
const base = arguments[0];
for (const a of document.querySelectorAll("#navbar-breadcrumbs a[href], .breadcrumb a[href]")) {
    const target = a.pathname.replace(/\/$/,"").toLowerCase();
    if ((target === base || target === base + "/view/list") && click(a)) return click(a);
}
return null;
"""
)

_CLEAR = (
    _DOM
    + r"""
if (!/^\/app\/patient-encounter(\/view\/list)?\/?$/i.test(location.pathname) ||
    ![...document.querySelectorAll(".list-row")].some(box)) return null;
for (const button of document.querySelectorAll(
    ".filter-x-button, .filter-section .clear-filters, .filter-section button, .filter-area button"
)) {
    if (!click(button) || button.disabled) continue;
    if (button.matches(".filter-x-button, .clear-filters") ||
        /^clear (all )?filters$/i.test(button.innerText.trim())) return click(button);
}
return null;
"""
)

_FORM = (
    _DOM
    + r"""
const [path, key, field] = arguments;
if (location.pathname.replace(/\/$/, "") !== path ||
    ![...document.querySelectorAll(".form-layout")].some(box)) return null;
if (key === "opened") return true;
if (key === "display") {
    for (const el of document.querySelectorAll(".page-head .title-text, .page-head .page-title")) {
        const value = token(el, /\bCase L[A-F0-9]{7}\b/);
        if (value) return {value};
    }
}
if (key === "master") {
    // A Patient page may show only the person's name as its title. The
    // standard Patient index also renders a document ID in the row.
    const seen = new Set();
    for (const el of document.querySelectorAll(
        ".page-head, .form-sidebar, .form-layout [data-fieldname=name], .form-layout [data-fieldname=patient_id], #navbar-breadcrumbs")) {
        const value = token(el, patterns.master);
        if (value) seen.add(value);
    }
    if (seen.size > 1) return {problem:"ambiguous"};
    if (seen.size) return {value:[...seen][0]};
    for (const a of document.querySelectorAll("#navbar-breadcrumbs a[href], .breadcrumb a[href]"))
        if (/^\/app\/patient(\/view\/list)?\/?$/i.test(a.pathname) && click(a))
            return {index:click(a)};
    return {problem:"no_index"};
}
if (["visit","state"].includes(key)) {
    for (const el of document.querySelectorAll(".page-head, .form-sidebar, .form-layout [data-fieldname=name]")) {
        const value = token(el, patterns[key]);
        if (value) return {value};
    }
    return null;
}
let scroll, toggle, shown = false;
const vital = ["temperature","respiratory_rate","bp_systolic","bp_diastolic"].includes(field);
const controls = new Set(document.querySelectorAll(".form-layout [data-fieldname='" + field + "']"));
if (key === "display") {
    for (const el of document.querySelectorAll(".form-layout [data-fieldname=first_name]"))
        controls.add(el);
}
for (const c of controls) {
    if (key === "link") {
        for (const a of c.querySelectorAll("a[href]")) {
            if (!/^\/app\/patient\/P[A-F0-9]{7}\/?$/.test(a.pathname)) continue;
            if (click(a)) return {follow:click(a), route:a.pathname.replace(/\/$/, "")};
            scroll ||= move(a);
        }
    } else {
        const selector = "input, .control-value, .like-disabled-input, .static-area";
        const nodes = [...c.querySelectorAll(selector)];
        if (c.matches(selector)) nodes.push(c);
        for (const el of nodes) {
            if (!box(el)) continue;
            shown = true;
            if (!visible(el) && !(vital && exposed(el,box(el)) && el.scrollWidth <= el.clientWidth + 2)) {
                scroll ||= move(el); continue;
            }
            const text = (el.tagName === "INPUT" ? el.value : el.innerText).trim();
            if (patterns[key]) {
                const value = el.tagName === "INPUT" ? text.match(patterns[key])?.[0] : token(el,patterns[key]);
                if (value) return {value};
            } else if (vital && !text
                       && [...c.querySelectorAll(".control-label, label")].some(l =>
                           l.innerText.trim() && exposed(l,box(l)))
                       && !nodes.some(v => box(v) && (v.tagName === "INPUT" ? v.value : v.innerText).trim())
                       && !el.querySelector("input, img, svg, a, [data-fieldname]")) {
                // An absent/hidden widget is never evidence for a missing measurement.
                return {blank:true};
            } else if (text) {
                return {value:text};
            }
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
    else if (collapsed) scroll ||= move(collapsed);
}
if (vital && !scroll && !toggle) {
    for (const a of document.querySelectorAll(".form-layout button, .page-head button, .form-sidebar a")) {
        if (click(a) && /^show (all )?(empty|blank) fields$/i.test(a.innerText.trim()))
            return {action:click(a)};
    }
    return {problem:shown ? "obscured" : controls.size ? "hidden" : "no_field"};
}
return scroll || toggle || null;
"""
)

_MASTER_ROW = (
    _DOM
    + r"""
const [path, openRow] = arguments;
if (!/^\/app\/patient(\/view\/list)?\/?$/i.test(location.pathname)) return null;
const rows = [...document.querySelectorAll(".list-row")].filter(box);
if (!rows.length) return null;
const matches = rows.filter(row => [...row.querySelectorAll("a[href]")].some(
    a => a.pathname.replace(/\/$/, "") === path && box(a)));
if (matches.length !== 1) return {problem:matches.length ? "ambiguous" : "no_row"};
const row = matches[0];
const value = token(row,patterns.master);
const link = [...row.querySelectorAll("a[href]")].find(
        a => a.pathname.replace(/\/$/, "") === path && click(a));
if (link && openRow && (value || token(row,/\bCase L[A-F0-9]{7}\b/)))
    return {follow:click(link),value};
if (link && value) return {value};
const scroll = move(row);
return scroll || {problem:"no_id"};
"""
)

_VITAL_FILTER = (
    _DOM
    + r"""
const [stage, key] = arguments;
if (!/^\/app\/vital-signs(\/view\/list)?\/?$/i.test(location.pathname)) return null;
const labels = {
    temperature:/^(?:body )?temperature(?: \([^)]*\))?$/i,
    respiratory_rate:/^respiratory rate(?: \([^)]*\))?$/i,
    systolic_bp:/^(?:(?:bp|blood pressure) (?:- )?)?systolic(?: (?:bp|blood pressure))?(?: \((?:mmhg|vital signs)\))?$/i,
    diastolic_bp:/^(?:(?:bp|blood pressure) (?:- )?)?diastolic(?: (?:bp|blood pressure))?(?: \((?:mmhg|vital signs)\))?$/i
};
const matches = text => labels[key].test(text.replace(/_/g," ").replace(/\s+/g," ")
    .replace(/\s+\(?vital signs\)?$/i, "")
    .replace(/\((systolic|diastolic)\)/i,"$1").trim());
function unique(selector, ok=()=>true) {
    const nodes = [...document.querySelectorAll(selector)].filter(e => click(e) && ok(e));
    return nodes.length === 1 ? nodes[0] : null;
}
if (stage === "open") {
    const button = unique("button.filter-button, .filter-selector > button, button.filter-selector");
    return click(button) || click(unique("button", b => /^filters?$/i.test(b.innerText.trim())));
}
const badge = () => unique("button.filter-button", el =>
    visible(el) && /^filters\s+1$/i.test(el.innerText.trim().replace(/\s+/g," ")) &&
    [...el.querySelectorAll(".filter-label")].filter(node=>box(node) &&
        node.innerText.trim()==="1" && click(node)).length===1
);
if (stage === "result" || stage === "result_state") {
    // Require both the applied condition and the actual visible document ID.
    const chips = [...document.querySelectorAll(".filter-tag, .filter-pill, .filter-area .btn-group, .filter-button, .filter-tag button, .filter-area .filter-label")];
    const applied = chips.some(el => {
        if (!visible(el)) return false;
        const m = el.innerText.trim().replace(/\s+/g," ").match(/^(.+?)\s+is\s+not set\s*$/i);
        return m && matches(m[1]);
    });
    const rows = [...document.querySelectorAll(".list-row")].filter(box);
    const value = rows.length===1 && token(rows[0], patterns.visit);
    const target = value && [...rows[0].querySelectorAll("a[href]")].some(
        a => click(a) && a.pathname.replace(/\/$/,"") === "/app/vital-signs/" + value);
    const counted=badge();
    const anyTag=chips.some(el=>el.matches(".filter-tag,.filter-pill") && box(el));
    if (stage==="result_state") return {badge:!!counted, chip:!!applied, tag:anyTag,
        empty:!rows.length, single:rows.length===1, multiple:rows.length>1, code:!!value, link:!!target};
    if (!target) return null;
    if (applied) return {value,applied:true};
    // Desk renders a counter rather than a full chip on the standard
    // List page. Require the *applied* single filter, a unique visible
    // result and an independent inspection of the reopened filter.
    if (!anyTag && counted && ![...document.querySelectorAll(".filter-popover")].some(box))
        return {value,reopen:click(counted)};
    return null;
}
// Desk versions differ in their filter editor wrappers. Locate the open
// popover by its visible controls, never a search box on the underlying list.
const add = unique("button, a", b => /^\+?\s*add (a )?filter$/i.test(b.innerText.trim()));
const apply = unique("button", b => /^apply( filters?)?$/i.test(b.innerText.trim()));
const anchor = add || apply;
const editSelector = ".filter-edit-area, .filter-box, .filter-group, .filter-list, .filter-popover, .filter-selector .dropdown-menu, .popover, .dropdown-menu.show";
const eligible = el => !!click(el) && !el.disabled && !el.readOnly &&
    !el.closest(".list-row, .list-filters, .standard-filter-section, .navbar");
const inputs = "input:not([type]), input[type=text], input[type=search], select";
let editor;
for (let root=anchor?.parentElement; root && root!==document.body; root=root.parentElement) {
    if (root.matches(".page-container, .page-body, .list-view-container, .layout-main-section")) break;
    if ((root.matches(editSelector) || (apply && add && root.contains(apply) && root.contains(add))) &&
            [...root.querySelectorAll(inputs)].some(eligible)) { editor=root; break; }
}
// Frappe renders two autocomplete inputs for the default Link filter.
// The .filter-field control holds a *value*, even when it has its own list.
const namedFields = [...document.querySelectorAll(
    ".fieldname-select-area input, .fieldname-select-area select, .fieldname-select input, " +
    ".filter-fieldname input, .filter-edit-area .fieldname input, .filter-edit-area select.fieldname"
)].filter(eligible);
if (namedFields.length>1) return null;
const explicit=namedFields[0];
if (!editor && explicit) editor = explicit.closest(editSelector);
const controls = editor ? [...editor.querySelectorAll(inputs)].filter(eligible) : [];
const other=el=>el.closest(".filter-field, .filter-value, .condition, .filter-condition, .value");
const fallback=controls.filter(el=>!other(el) && el.tagName==="INPUT");
// Do not type into a native value selector or a different open filter.
const field=explicit || (fallback.length===1 ? fallback[0] : null);
if (stage === "field" || stage === "added") {
    if (field) return {focus:click(field),select:field.tagName==="SELECT"};
    if (stage === "field" && add) return {add:click(add)};
    return null;
}
if (stage === "focused") return !!field && field === document.activeElement;
if (stage === "suggestion" || stage === "diagnostic") {
    // Filter menus may be moved to a floating list. The native item has a
    // visible <p> child. Duplicate li/role selectors must not be counted twice.
    const items = [...new Set([...document.querySelectorAll(
        ".awesomplete li, .filter-field-select, [role=option], .autocomplete-list li"
    )].map(e=>e.closest("li.filter-field-select, li[role=option]") || e))].filter(e=>click(e));
    const local=field?.closest(".awesomplete");
    const own=items.filter(e=>!e.closest(".filter-field,.filter-value") &&
        (!e.closest(".awesomplete") || e.closest(".awesomplete")===local));
    const options = own.filter(e=>visible(e) && matches(e.innerText));
    if (stage === "diagnostic") {
        const text=field?.value||"";
        return {field:!!field, focused:!!field && document.activeElement===field,
            autocomplete:!!field?.closest(".awesomplete"), typed:matches(text),
            named:!!explicit, options:!!own.length, match:!!options.length, ambiguous:options.length>1,
            narrow:own.some(e=>!visible(e)), blood:own.some(e=>visible(e) && /pressure/i.test(e.innerText)),
            form:!!editor, operator:controls.some(e=>e!==field && e.tagName==="SELECT")};
    }
    if (options.length===1) return click(options[0]);
    return null;
}
const selects = controls.filter(e=>e!==field && e.tagName==="SELECT");
const op = unique(".condition select, .filter-condition select, .filter-edit-area select.condition") || selects[0];
const value = unique(".filter-field select, .filter-value select, .filter-edit-area .value select", eligible) ||
    selects.find(e=>e!==op);
const shown = el => el && visible(el) && el.selectedOptions.length === 1
    ? el.selectedOptions[0].text.trim().toLowerCase() : "";
const label = field?.tagName === "SELECT" ? shown(field) : field?.value;
if (stage === "selected_field") {
    if (!field || field !== document.activeElement || !label) return null;
    return {matched: matches(label)};
}
if (!label || !matches(label)) return null;
if (stage === "operator") return click(op);
if (shown(op) !== "is") return null;
if (stage === "review") {
    if (!badge() || !explicit || !apply || !editor || !editor.contains(field) ||
        !editor.contains(op) || !editor.contains(value) || shown(value)!=="not set")
        return null;
    return {applied:true};
}
if (stage === "unset") return shown(value) === "not set" ? {selected:true} : click(value);
if (stage === "apply" && shown(value) === "not set")
    return click(apply);
return null;
"""
)


class _Unshown:
    """An unreadable widget is not a missing value. Require separate list evidence."""

    def __init__(self, reason):
        self.reason = reason


def _submitted(label):
    text = label.lower()
    check(
        text in {"submitted", "cancelled", "canceled", "draft"}, "clinic_unknown_state"
    )
    return text == "submitted"


def _key_text(key, value):
    prefix = {"visit": "[EM]", "patient": "P", "master": "P", "department": "D"}[key]
    check(re.fullmatch(prefix + "[A-F0-9]{7}", value), "clinic_invalid_visible_" + key)
    return value


class Desk:
    """Only the task query, date/time conventions and visible Desk widgets."""

    def __init__(self, browser, task, query, fmt, offset):
        self.browser, self.task, self.query = browser, task, query
        self.fmt, self.offset = fmt, offset
        self.base = "/app/vital-signs" if task == VITAL else "/app/patient-encounter"

    def stable(self, key, script, *args, size=None):
        previous = None
        repeats = 0

        def probe():
            nonlocal previous, repeats
            result = self.browser.evaluate(script, *args)
            same = previous == result
            repeats = repeats + 1 if same else 1
            previous = result
            if size and result and len(result) < size and repeats < 8:
                return None  # allow an asynchronous redraw before clearing a filter
            return result if same else None

        try:
            return marley._wait(probe, "clinic_not_ready", timeout=9)
        except TimeoutError:
            raise shared._Diagnostic("clinic_missing_visible_" + key) from None

    def clear_action(self):
        action = self.browser.evaluate(_CLEAR)
        if action:
            check(
                action.get("type") == "click" and action.keys() == {"type", "x", "y"},
                "clinic_queue_control",
            )
        return action

    def open(self, size):
        self.browser.open(self.base)
        rows = self.stable("list", _LIST, self.base, size=size)
        if self.task == COUNTS and len(rows) < size:
            # Desk may initially hide cancelled encounters. Restore the full
            # mixed queue before the episode, with no patient or day predicate.
            for _ in range(3):
                action = self.clear_action()
                if not action:
                    break
                self.browser.act(action)
                rows = self.stable("list_clear", _LIST, self.base, size=size)
                if len(rows) >= size:
                    break
            if len(rows) < size:
                statuses = urlencode(
                    {"docstatus": json.dumps(["in", [0, 1, 2]], separators=(",", ":"))}
                )
                self.browser.open(self.base + "/view/list?" + statuses)
                rows = self.stable("list_all_states", _LIST, self.base, size=size)
        check(len(rows) >= size, "clinic_queue_short")
        check(len(rows) == size, "clinic_queue_extra")
        self.routes = [r["route"] for r in rows]
        check(len(set(self.routes)) == len(rows), "clinic_duplicate_queue")
        self.steps = self.reference()

    def field(self, route, key):
        fields = {
            "patient": "patient",
            "link": "patient",
            "display": "patient_name",
            "day": "signs_date" if self.task == VITAL else "encounter_date",
            "clock": "signs_time",
            "department": "medical_department",
            "dob": "dob",
            **MEASURES,
        }
        for _ in range(10):
            found = self.stable(key, _FORM, route, key, fields.get(key))
            if key in MEASURES and "problem" in found:
                reason = found["problem"]
                check(
                    reason in {"obscured", "hidden", "no_field"},
                    "clinic_measure_unknown",
                )
                return _Unshown(reason)
            if "action" in found:
                yield found
                continue
            if key == "link":
                return found
            if key in MEASURES and found.get("blank") is True:
                return None
            value = found["value"].strip()
            check(value, "clinic_empty_visible_" + key)
            if key in {"visit", "patient", "master", "department"}:
                return _key_text(key, value)
            if key in {"day", "dob"}:
                try:
                    return shared._parse("dob", value, self.fmt)
                except RuntimeError:
                    raise shared._Diagnostic("clinic_invalid_visible_date") from None
            if key == "clock":
                return _clock(value)
            if key in MEASURES:
                return _measure(key, value)
            return value
        raise shared._Diagnostic("clinic_navigation_" + key)

    def confirm_empty(self, key, reason, visit):
        """Require the exact visible filter and matching document after applying it."""
        label = {
            "temperature": "Temperature",
            "respiratory_rate": "Respiratory rate",
            "systolic_bp": "Blood Pressure (systolic)",
            "diastolic_bp": "Blood Pressure (diastolic)",
        }[key]

        def probe(stage):
            try:
                return self.stable(key + "_" + reason + "_" + stage, _VITAL_FILTER, stage, key)
            except shared._Diagnostic:
                # Surface flags only. Never emit a label, value, key or screenshot.
                mode = "result_state" if stage == "result" else "diagnostic"
                data = self.browser.evaluate(_VITAL_FILTER, mode, key) or {}
                flags = ("field","focused","autocomplete","typed","named","options","match",
                         "ambiguous","narrow","blood","form","operator","badge","tag",
                         "empty","single","multiple","code","link","chip")
                suffix = "_".join(k for k in flags if data.get(k) is True)
                raise shared._Diagnostic("clinic_filter_" + stage + "_" + (suffix or "none")) from None

        def press(name):
            return {"action": {"type": "press", "key": name}}

        yield self.breadcrumb(self.base)
        rows = self.stable("vital_return", _LIST, self.base)
        check(
            len(rows) == len(self.routes)
            and {r["route"] for r in rows} == set(self.routes),
            "clinic_vital_queue_changed",
        )
        yield {"action": probe("open")}
        field = probe("field")
        if "add" in field:
            yield {"action": field["add"]}
            # The Add button remains visible during and after the redraw.
            # In this phase wait for an actual field, never accept Add twice.
            field = probe("added")
        check("focus" in field, "clinic_filter_no_field")
        yield {"action": field["focus"]}
        if field.get("select") is True:
            # Inspect only the label currently displayed in the closed select.
            yield press("Escape")
            check(probe("focused") is True, "clinic_filter_focus")
            yield press("Home")
            for _ in range(40):
                if probe("selected_field").get("matched") is True:
                    break
                yield press("ArrowDown")
            else:
                raise shared._Diagnostic("clinic_filter_measure_unavailable")
        else:
            check(probe("focused") is True, "clinic_filter_focus")
            yield press("Control+a")
            yield {"action": {"type": "type", "text": label}}
            yield {"action": probe("suggestion")}
        yield {"action": probe("operator")}
        yield press("i")
        yield press("s")
        yield press("Enter")
        unset = probe("unset")
        if unset.get("selected") is not True:
            yield {"action": unset}
            yield press("n")
            yield press("Enter")
        yield {"action": probe("apply")}
        result = probe("result")
        if "reopen" in result:
            check(result.get("value") == visit, "clinic_vital_null_unconfirmed")
            yield {"action": result["reopen"]}
            result["applied"] = probe("review").get("applied")
        check(
            result.get("applied") is True and result.get("value") == visit,
            "clinic_vital_null_unconfirmed",
        )

    def master_id(self, path):
        """Accept the code only as visible text on the chart or its linked index row."""
        location = "form"
        for _ in range(8):
            if location == "form":
                result = self.stable("master_header", _FORM, path, "master", None)
            else:
                result = self.stable("patient_index", _MASTER_ROW, path, False)
            if "problem" in result:
                reason = result["problem"]
                check(
                    reason in {"ambiguous", "no_row", "no_index", "no_id"},
                    "clinic_master_unknown",
                )
                raise shared._Diagnostic("clinic_master_" + location + "_" + reason)
            if "index" in result and location == "form":
                yield {"action": result["index"]}
                location = "index"
                continue
            if "action" in result:
                yield {"action": result["action"]}
                continue
            master = _key_text("master", result["value"])
            check(path == "/app/patient/" + master, "clinic_master_mismatch")
            return master, location == "index"
        raise shared._Diagnostic("clinic_master_navigation")

    def breadcrumb(self, base):
        action = self.stable(
            "breadcrumb_" + base.split("/")[-1].replace("-", "_"), _BREADCRUMB, base
        )
        check(action.get("type") == "click", "clinic_breadcrumb_control")
        return {"action": action}

    def other_patient(self, path):
        for _ in range(8):
            row = self.stable("other_patient", _MASTER_ROW, path, True)
            if "action" in row:
                yield {"action": row["action"]}
                continue
            check("follow" in row, "clinic_patient_selection")
            if row.get("value"):
                check(
                    path == "/app/patient/" + _key_text("master", row["value"]),
                    "clinic_patient_row_mismatch",
                )
            yield {"action": row["follow"]}
            return
        raise shared._Diagnostic("clinic_patient_scroll")

    def open_row(self, route):
        for _ in range(8):
            rows = self.stable("return_list", _LIST, self.base, size=len(self.routes))
            if self.task == COUNTS and len(rows) < len(self.routes):
                clear = self.clear_action()
                check(clear, "clinic_return_filtered")
                yield {"action": clear}
                continue
            check(
                len(rows) == len(self.routes)
                and {r["route"] for r in rows} == set(self.routes),
                "clinic_queue_changed",
            )
            row = next(r for r in rows if r["route"] == route)
            if not row["action"]:
                check(row["scroll"], "clinic_obscured_row")
                yield row["scroll"]
                continue
            if row["state"] and not _submitted(row["state"]):
                return None
            yield {"action": row["action"]}
            self.stable("opened", _FORM, route, "opened", None)
            return row
        raise shared._Diagnostic("clinic_queue_scroll")

    def reference(self):
        q = self.query
        visits = {}
        masters = {}
        links = {}
        for route in self.routes:
            row = yield from self.open_row(route)
            if row is None:
                continue
            state = row["state"] or (yield from self.field(route, "state"))
            if not _submitted(state):
                yield self.breadcrumb(self.base)
                continue
            day = yield from self.field(route, "day")
            if day != q["day"]:
                yield self.breadcrumb(self.base)
                continue
            visit = (
                _key_text("visit", row["visit"])
                if row["visit"]
                else (yield from self.field(route, "visit"))
            )
            check(
                route == self.base + "/" + visit and visit not in visits,
                "clinic_visit_mismatch",
            )
            patient = yield from self.field(route, "patient")
            if self.task == VITAL:
                clock = yield from self.field(route, "clock")
                if visit == q["target"]:
                    values, missing, unresolved = {}, [], {}
                    for key in MEASURES:
                        item = yield from self.field(route, key)
                        if isinstance(item, _Unshown):
                            unresolved[key] = item.reason
                        elif item is None:
                            missing.append(key)
                        else:
                            values[key] = item
                    if unresolved:
                        check(len(unresolved) == 1, "clinic_multiple_unreadable_vitals")
                        name, reason = next(iter(unresolved.items()))
                        yield from self.confirm_empty(name, reason, visit)
                        missing.append(name)
                    check(values, "clinic_empty_measurement_group")
                    yield {
                        "record": {
                            "patient_identifier": patient,
                            "measurement_time_UTC": _utc(day, clock, self.offset),
                            "values": values,
                            "missing": missing,
                        }
                    }
                    return
                yield self.breadcrumb(self.base)
                continue
            if self.task == COUNTS:
                visits[visit] = (patient, (yield from self.field(route, "department")))
            else:
                # Collect both encounter-side keys first. Follow the final
                # encounter link, then use the native Patient index for the
                # other chart. Never send browser-history keys into Desk.
                link = yield from self.field(route, "link")
                check(
                    link["route"] == "/app/patient/" + patient,
                    "clinic_patient_link_mismatch",
                )
                links[visit] = (patient, link["route"])
            if route != self.routes[-1]:
                yield self.breadcrumb(self.base)
        if self.task == LINK:
            check(
                len(links) == 2 and len({p for p, _ in links.values()}) == 2,
                "clinic_encounter_pair",
            )
            yield {"action": link["follow"]}
            at_index = False
            for index, (visit, (patient, master_view)) in enumerate(
                reversed(links.items())
            ):
                if index:
                    if not at_index:
                        yield self.breadcrumb("/app/patient")
                    yield from self.other_patient(master_view)
                self.stable("patient_page", _FORM, master_view, "opened", None)
                display = yield from self.field(master_view, "display")
                check(display == q["display"], "clinic_wrong_display")
                birthday = yield from self.field(master_view, "dob")
                master, at_index = yield from self.master_id(master_view)
                masters[master] = birthday
                visits[visit] = (patient, master)
            check(
                len(masters) == len(visits) == 2
                and len(set(masters.values())) == 2
                and len({p for p, _ in visits.values()}) == 2
                and all(patient == master for patient, master in visits.values()),
                "clinic_namesakes_missing",
            )
            check(q["target"] in visits, "clinic_no_target")
            visit = next(v for v in visits if v == q["target"])
            patient = visits[visit][0]
            matched = [key for key, dob in masters.items() if dob == q["dob"]]
            check(len(matched) == 1, "clinic_no_master_dob")
            master = matched[0]
            yield {
                "record": {
                    "visit": visit,
                    "patient": patient,
                    "master": master,
                    "same": patient == master,
                }
            }
        elif self.task == COUNTS and visits:
            yield {
                "record": {
                    "date": q["day"],
                    "by_department": dict(Counter(d for _, d in visits.values())),
                    "total": len(visits),
                    "people": len({p for p, _ in visits.values()}),
                }
            }
        else:
            raise shared._Diagnostic("clinic_no_visible_record")


def _serve(
    base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output
):
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(
        len(initial) == 806
        and sql("SELECT @@datadir") == "/work/data/"
        and baseline == case.baseline_sha256,
        "clinic_restore_binding",
    )
    task, profile = request["task"], request["profile"]
    query = parameters(task, profile)
    check(
        case == marley._CONTACT_CASES[f"p{profile:02}-contact"], "clinic_site_binding"
    )
    cohort = _fixture(task, profile)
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
    marley._wait(
        lambda: shared._listen(redis, 6379), "Marley Redis startup", timeout=15
    )
    stage.write_text("station role bootstrap")
    actor = "clinic-reader@example.invalid"
    secret = secrets.token_urlsafe(28)
    date_format, offset = _guard(
        "clinic_setup_failed", _install, base.SITE, actor, secret, task, cohort
    )
    stage.write_text("baseline SQL readback")
    oracle = _guard(
        "clinic_sql_setup",
        Oracle,
        lambda query: sql(query, base.DB),
        actor,
        task,
        query,
        offset,
        cohort,
    )
    binding = marley._sha(
        json.dumps(oracle.original, sort_keys=True, separators=(",", ":")).encode()
    )
    marley._send(
        output,
        {
            "value": {
                "baseline": baseline,
                "role": role_for(task),
                "cohort": binding,
                "offset": offset,
                "date_format": date_format,
            }
        },
    )
    browser = desk = sid = None

    def handle(msg):
        nonlocal browser, desk, sid
        op = msg["operation"]
        if op == "enter":
            check(browser is None, "clinic_duplicate_login")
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
            marley._wait(
                lambda: shared._listen(app, 8000), "Marley Desk startup", timeout=20
            )
            stage.write_text("firefox session startup")
            browser = marley._Firefox(
                base, {**env, "TMPDIR": "/tmp", "FONTCONFIG_FILE": "/work/fonts.conf"}
            )
            stage.write_text("scoped GUI login")
            browser.login(actor, secret)
            sid = shared._sid(browser)
            check(sid and sid != "Guest", "clinic_login")
            desk = Desk(browser, task, query, date_format, offset)
            desk.open(len(cohort["rows"]))
            check(
                set(desk.routes)
                == {desk.base + "/" + r["code"] for r in cohort["rows"]},
                "clinic_unexpected_queue",
            )
            receipt = oracle.verify(sid, shared._sid(browser))
            check(
                receipt["role"] and receipt["read_only"] and receipt["preserved"],
                "clinic_post_login",
            )
            return
        check(desk is not None, "clinic_not_entered")
        if op == "verify":
            return _guard("clinic_sql_verify", oracle.verify, sid, shared._sid(browser))
        check(
            shared._sid(browser) == sid
            and browser.evaluate(
                "return location.origin === arguments[0] && location.pathname.startsWith('/app/')"
                " && !Array.from(document.querySelectorAll('input[type=password]'))"
                ".some(el => el.getClientRects().length)",
                marley.ORIGIN,
            ),
            "clinic_unscoped_session",
        )
        if op == "observe":
            return browser.command("/screenshot")
        if op == "act":
            return browser.act(msg["action"])
        if op == "next":
            return _guard("clinic_navigation_failed", next, desk.steps)
        raise shared._Diagnostic("clinic_unknown_command")

    shared._commands(base, handle, sys.stdin, output)


def _entry(*args):
    try:
        _serve(*args)
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    marley._run_native = _entry
    marley._worker()
