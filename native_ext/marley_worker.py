"""Private Marley S017 worker, mounted alongside the pinned pilot in the disposable jail."""
import base64
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sys
import unicodedata
from urllib.parse import quote, urlencode

if __package__:  # offline unit checks
    from pilot import marley
else:
    import pilot_marley as marley

ROLE = "Benchmark Patient Reader"
ACTOR = "desk-reader@example.invalid"
DATE_STYLE = "yyyy-mm-dd"
FIELDS = ("name", "patient_name", "dob", "mobile", "status", "docstatus")
TABLES = (*marley.PROTECTED_TABLES, "tabContact", "tabContact Phone", "tabDynamic Link",
          "tabSales Invoice Item", "tabFee Validity", "tabFee Validity Reference", "tabPayment Entry",
          "tabPayment Entry Reference", "tabCustomer", "tabHealthcare Practitioner",
          "tabMedical Department", "tabGL Entry", "tabPayment Ledger Entry", "tabRole", "tabDocPerm")


class _Diagnostic(RuntimeError):
    """Fixed worker messages safe to report across the controller boundary."""


def check(ok, reason):
    if not ok:
        raise _Diagnostic(reason)


def _cohort(hospital, inputs):
    check([x["active"] for x in inputs] == [True, True, False]
          and len({x["name"] for x in inputs}) == 1, "Marley invalid cohort")
    rows = []
    for number, row in enumerate(inputs):
        key = f"s017-v3/{hospital}/{row['name']}/{number}"
        code = str(10000000 + int(marley._sha(key.encode())[:8], 16) % 90000000)
        rows.append([code, row["name"], row["birthDate"], row["telephone"],
                     "Active" if row["active"] else "Disabled", 0])
    check(len({r[0] for r in rows}) == 3, "Marley key collision")
    return rows


def _reader_display(defaults):
    """Provision an unambiguous date display for this newly created user only."""
    defaults.set_user_default("date_format", DATE_STYLE, user=ACTOR)
    check(defaults.get_defaults(user=ACTOR).get("date_format") == DATE_STYLE, "Marley reader format")
    return DATE_STYLE


def _install(site, password, rows):
    import frappe
    from frappe import defaults
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.permissions import add_permission, update_permission_property
    from frappe.utils.password import update_password

    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        apps = frappe.get_all("Installed Application", fields=["app_name", "is_setup_complete"])
        for app in marley.DESK_SETUP_APPS:
            check(sum(a.app_name == app for a in apps) == 1, "Marley Desk applications")
            enable_setup_wizard_complete(app)
        check(frappe.is_setup_complete(), "Marley incomplete Desk")
        check(not frappe.db.exists("Role", ROLE) and not frappe.db.exists("User", ACTOR),
              "Marley unexpected principal")
        frappe.get_doc(doctype="Role", role_name=ROLE, desk_access=1).insert()
        add_permission("Patient", ROLE)
        update_permission_property("Patient", ROLE, 0, "read", 1)
        update_permission_property("Patient", ROLE, 0, "share", 0)
        frappe.clear_cache(doctype="Patient")
        frappe.get_doc(doctype="User", email=ACTOR, first_name="Synthetic Reader", language="en",
                       user_type="System User", send_welcome_email=0, enabled=1,
                       roles=[{"role": ROLE}]).insert()
        update_password(ACTOR, password, logout_all_sessions=False)
        date_format = _reader_display(defaults)
        check(not frappe.db.exists("Patient", {"patient_name": rows[0][1]}),
              "Marley existing synthetic name")
        for row in rows:
            customer = "Case-" + row[0]
            check(not frappe.db.exists("Patient", row[0]) and not frappe.db.exists("Customer", customer),
                  "Marley existing synthetic key")
            # Deliberate duplicate phones, without invoking customer/contact deduplication.
            frappe.get_doc({"doctype": "Customer", "name": customer, "customer_name": row[1],
                            "customer_type": "Individual"}).db_insert()
            frappe.get_doc({"doctype": "Patient", "first_name": row[1], "customer": customer,
                            "sex": "Female", **dict(zip(FIELDS, row, strict=True))}).db_insert()
        frappe.db.commit()
        roles = set(frappe.get_roles(ACTOR))
        check(ROLE in roles and roles <= {ROLE, "All", "Guest", "Desk User"}, "Marley elevated role")
        for doc in [None, *(frappe.get_doc("Patient", row[0]) for row in rows[:2])]:
            check(frappe.has_permission("Patient", "read", doc=doc, user=ACTOR)
                  and not any(frappe.has_permission("Patient", op, doc=doc, user=ACTOR)
                              for op in ("write", "create", "delete", "submit", "cancel", "amend", "share")),
                  "Marley effective grant")
        return date_format
    finally:
        frappe.destroy()


def _checksums(raw):
    sums = {}
    for line in raw.splitlines():
        key, value = line.rsplit("\t", 1)
        name = key.rsplit(".", 1)[-1]
        check(name not in sums and value.isascii() and value.isdecimal(), "Marley invalid checksum")
        sums[name] = value
    check(sums.keys() == set(TABLES), "Marley incomplete checksums")
    return sums


class Oracle:
    """Operator session. Never used to fill in a rendered record."""
    quote = staticmethod(marley._Oracle.quote)

    def __init__(self, query, rows):
        self.sql = query
        self.title = rows[0][1]
        self.expected = sorted(rows)
        check(self.cohort() == self.expected, "Marley cold cohort mismatch")
        check(self.actor() and self.grant(), "Marley reader SQL scope")
        columns = [x.split("\t", 1)[0] for x in query("SHOW COLUMNS FROM `tabPatient`").splitlines()]
        # Desk may maintain its own read receipts. Include the modification audit fields.
        self.columns = [c for c in columns if c != "_seen"]
        self.seen = self.receipts() if "_seen" in columns else None
        check(set(FIELDS) | {"modified", "modified_by"} <= set(self.columns),
              "Marley missing protected fields")
        self.before = self.snapshot()

    def rows(self, table, columns, where="1"):
        fields = ",".join(f"`{c}`" for c in columns)
        lines = self.sql(f"SELECT HEX(JSON_ARRAY({fields})) FROM `{table}` WHERE {where} ORDER BY name")
        return [json.loads(bytes.fromhex(line)) for line in lines.splitlines()]

    def cohort(self):
        return self.rows("tabPatient", FIELDS, "patient_name=" + self.quote(self.title))

    def receipts(self):
        return dict(self.rows("tabPatient", ["name", "_seen"]))

    def receipts_ok(self):
        if self.seen is None:
            return True
        now = self.receipts()
        active = {r[0] for r in self.expected if r[4] == "Active"}
        return (now.keys() == self.seen.keys()
                and all(value == self.seen[key] or
                        (key in active and json.loads(self.seen[key] or "[]") == []
                         and json.loads(value or "[]") == [ACTOR])
                        for key, value in now.items()))

    def actor(self):
        user = self.rows("tabUser", ["enabled", "user_type"], "name=" + self.quote(ACTOR))
        roles = self.rows("tabHas Role", ["role"], "parenttype='User' AND parent=" + self.quote(ACTOR))
        granted = {r[0] for r in roles}
        display = self.rows("tabDefaultValue", ["defvalue"], "defkey='date_format' AND parent=" + self.quote(ACTOR))
        return (user == [[1, "System User"]] and display == [[DATE_STYLE]] and ROLE in granted
                and granted <= {ROLE, "All", "Guest", "Desk User"})

    def grant(self):
        grants = self.rows("tabCustom DocPerm", ["parent", "permlevel", "read", "write", "create",
                                                 "delete", "submit", "cancel", "amend", "share"],
                           "role=" + self.quote(ROLE))
        return grants == [["Patient", 0, 1, 0, 0, 0, 0, 0, 0, 0]]

    def snapshot(self):
        sums = _checksums(self.sql("CHECKSUM TABLE " + ",".join(f"`{t}`" for t in TABLES) + " EXTENDED"))
        return (sums, self.rows("tabPatient", self.columns),
                self.rows("tabUser", ["name", "enabled", "user_type"]))

    def verify(self, sid, current):
        bound = self.sql("SELECT COUNT(*) FROM `tabSessions` WHERE user=" + self.quote(ACTOR)
                         + " AND sid=" + self.quote(sid))
        check(bound in {"0", "1"}, "Marley session attribution")
        role = bool(current == sid and bound == "1" and self.actor())
        rows = self.cohort()
        intact = self.snapshot() == self.before and rows == self.expected and self.receipts_ok()
        return {"records": [{"code": r[0], "birthDate": r[2], "telephone": r[3]}
                            for r in rows if r[4:] == ["Active", 0]],
                "role": role, "read_only": role and self.grant() and intact,
                "preserved": intact, "tables": len(TABLES) + 2}

# Only read rendered text or the value of a visible control. The route identifies
# the page in transition, never supplies a chart code to the reference answer.
_DOM = r"""
function box(el) {
    if (!el || !el.getClientRects().length) return null;
    for (let p = el; p; p = p.parentElement) {
        const s = getComputedStyle(p);
        if (s.visibility !== "visible" || Number(s.opacity) === 0) return null;
    }
    const r = el.getBoundingClientRect();
    return r.width && r.height ? r : null;
}
function click(el, r = box(el)) {
    if (!r) return null;
    const x = Math.floor(r.x + r.width / 2), y = Math.floor(r.y + r.height / 2);
    if (y < 0 || y >= innerHeight || !el.contains(document.elementFromPoint(x, y))) return null;
    return {type: "click", x, y};
}
function code(root) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
        const t = walker.currentNode, el = t.parentElement;
        const m = t.data.match(/\b[0-9]{8}\b/);
        if (!m || !box(el)) continue;
        const range = document.createRange();
        range.setStart(t, m.index);
        range.setEnd(t, m.index + 8);
        const r = range.getBoundingClientRect();
        if (r.width && r.left >= 0 && r.right <= innerWidth && click(el, r)
            && el.contains(document.elementFromPoint(r.right - 1, r.y + r.height / 2))) return m[0];
    }
    return null;
}
"""

_LIST = _DOM + r"""
const rows = [...document.querySelectorAll(".list-row")].filter(box);
if (rows.length !== 2) return null;
const pair = [];
for (const row of rows) {
    const link = [...row.querySelectorAll("a[href]")].find(a =>
        /^\/app\/patient\/[0-9]{8}\/?$/.test(a.pathname) && click(a));
    if (!link) return null;
    pair.push({route: link.pathname.replace(/\/$/, ""), action: click(link), code: code(row)});
}
return pair;
"""

_FORM = _DOM + r"""
if (location.pathname.replace(/\/$/, "") !== arguments[0]) return null;
if ([...document.querySelectorAll("#freeze, .modal-backdrop")].some(box)) return null;
const key = arguments[1];
if (key === "code") {
    for (const title of document.querySelectorAll(
        ".page-head, .form-sidebar, .form-layout [data-fieldname='name']")) {
        const value = code(title);
        if (value) return {value};
    }
    return null;
}
const controls = document.querySelectorAll(".form-layout [data-fieldname='" + key + "'], " +
    ".form-section [data-fieldname='" + key + "']");
for (const c of controls) {
    for (const el of c.querySelectorAll("input, .control-value, .like-disabled-input")) {
        const r = box(el);
        if (!r) continue;
        const value = (el.tagName === "INPUT" ? el.value : el.innerText).trim();
        if (!value) continue;
        if (click(el) && r.left >= 0 && r.right <= innerWidth &&
            r.top >= 0 && r.bottom <= innerHeight && el.scrollWidth <= el.clientWidth + 2) {
            if (key === "dob") {
                // Only format tokens visibly presented by this field. No
                // framework state, hidden inputs, route or SQL values.
                const hints = [];
                for (const h of c.querySelectorAll(
                    ".help-box, .help-text, .control-label, .description, input:placeholder-shown")) {
                    if (!click(h)) continue;
                    const text = h.tagName === "INPUT" ? h.placeholder : h.innerText;
                    hints.push(...text.matchAll(/\b(?:yyyy|dd|mm)([./-])(?:dd|mm)\1(?:dd|mm|yyyy)\b/gi));
                }
                return {value, formats: hints.map(m => m[0].toLowerCase())};
            }
            return {value};
        }
        const y = Math.round(r.top + r.height / 2);
        if (y < 180 || y > innerHeight - 30)
            return {action: {type: "scroll", dx: 0, dy: Math.max(-460, Math.min(460, y - Math.floor(innerHeight/2)))}};
    }
    const pane = c.closest(".tab-pane");
    if (pane && !box(pane)) {
        for (const tab of document.querySelectorAll("a.nav-link, [role=tab]")) {
            if ((tab.hash === "#" + pane.id || tab.getAttribute("aria-controls") === pane.id ||
                 tab.getAttribute("data-target") === "#" + pane.id) && click(tab))
                return {action: click(tab)};
        }
    }
    const section = c.closest(".form-section");
    const toggle = section && section.querySelector(".section-head.collapsed");
    if (click(toggle)) return {action: click(toggle)};
}
return null;
"""

_BACK = _DOM + r"""
for (const a of document.querySelectorAll("#navbar-breadcrumbs a[href], .breadcrumb a[href]"))
    if (/^\/app\/patient(\/view\/list)?\/?$/i.test(a.pathname) && click(a)) return click(a);
return {type: "press", key: "Alt+ArrowLeft"};
"""


_DAY = r"[0-9]{1,2}(?:st|nd|rd|th)?"
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_SEP = r"[\s,./\-]+"
_DATE = re.compile(
    rf"(?<!\w)(?:[0-9]{{4}}{_SEP}[0-9]{{1,2}}{_SEP}[0-9]{{1,2}}"
    rf"|[0-9]{{1,2}}{_SEP}[0-9]{{1,2}}{_SEP}[0-9]{{4}}"
    rf"|{_DAY}{_SEP}{_MONTH}{_SEP}[0-9]{{4}}"
    rf"|{_MONTH}{_SEP}{_DAY}{_SEP}[0-9]{{4}}"
    rf"|[0-9]{{4}}{_SEP}{_MONTH}{_SEP}{_DAY})(?!\w)", re.I)


def _displayed_date(value, date_format, formats=()):
    # A read-only control can also contain a formatted age. Require exactly
    # one explicit complete date, never infer its year from relative text.
    order = "".join(re.findall(r"y+|m+|d+", str(date_format).lower()))
    order = re.sub(r"(.)\1+", r"\1", order)
    check(order in {"dmy", "mdy", "ymd"}, "Marley dob unsupported site format")
    shown = {re.sub(r"[^ymd]", "", fmt.lower()) for fmt in formats}
    check(len(shown) <= 1, "Marley dob conflicting visible formats")
    if shown:
        order = {"ddmmyyyy": "dmy", "mmddyyyy": "mdy", "yyyymmdd": "ymd"}.get(shown.pop())
        check(order is not None, "Marley dob unsupported visible format")
    matches = _DATE.findall(value)
    if not matches:
        kind = "text" if re.search("[A-Za-z]", value) else "numeric" if re.search("[0-9]", value) else "other"
        raise _Diagnostic(f"Marley dob missing full date {kind} site {order}")
    check(len(matches) == 1, "Marley dob multiple visible dates")
    parts = re.split(_SEP, matches[0])
    named = next((i for i, part in enumerate(parts) if part.isalpha()), None)
    if named is not None:
        for fmt in ("%b", "%B"):
            try:
                parts[named] = str(datetime.strptime(parts[named], fmt).month)
                break
            except ValueError:
                continue
        else:
            raise _Diagnostic("Marley dob unknown month name")
        order = "mdy" if named == 0 else "ymd" if len(parts[0]) == 4 and parts[0].isdigit() else "dmy"
    elif len(parts[0]) == 4:
        check(not formats or order == "ymd", "Marley dob visible format disagrees")
        order = "ymd"
    else:
        # A read-only renderer can show a year-last date even on an ISO
        # site. Calendar constraints can disambiguate without a locale guess.
        check(not formats or order != "ymd", "Marley dob visible format disagrees")
        if order == "ymd":
            left, right, year = map(int, parts)
            valid = set()
            for day, month in ((left, right), (right, left)):
                try:
                    valid.add(date(year, month, day))
                except ValueError:
                    continue
            check(valid, "Marley dob invalid year last date")
            check(len(valid) == 1, "Marley dob ambiguous year last missing format")
            return valid.pop().isoformat()
    fields = dict(zip(order, (int(re.sub("[a-z]+$", "", p.lower())) for p in parts), strict=True))
    try:
        return date(fields["y"], fields["m"], fields["d"]).isoformat()
    except ValueError:
        raise _Diagnostic(f"Marley dob invalid calendar {order}") from None


def _parse(field, value, date_format, formats=()):
    value = unicodedata.normalize("NFKC", value).translate(
        str.maketrans("‐‑–−", "----", "\u200b\u200e\u200f\ufeff")).strip()
    if field == "code":
        check(re.fullmatch("[0-9]{8}", value), "Marley chart identifier not visible")
        return value
    if field == "mobile":
        digits = re.sub(r"[\s().-]", "", value)
        check(re.fullmatch("[0-9]{11}", digits),
              "Marley mobile incomplete digits" if digits.isascii() and digits.isdecimal()
              else "Marley mobile decorated or masked")
        return digits
    return _displayed_date(value, date_format, formats)


class Desk:
    def __init__(self, browser, date_format):
        self.browser, self.date_format = browser, date_format
        self.queue = None

    def listing(self):
        return marley._wait(lambda: self.browser.evaluate(_LIST),
                            "Marley two visible Patient links unavailable", timeout=25)

    def open(self, title, active):
        # Standard Desk routing. No direct form URL or custom list rendering.
        query = urlencode({"patient_name": title, "status": "Active"}, quote_via=quote)
        self.browser.open("/app/patient?" + query)
        rows = self.listing()
        self.queue = [r["route"] for r in rows]
        check(set(self.queue) == {f"/app/patient/{k}" for k in active}, "Marley wrong active queue")

    def row(self, index):
        rows = self.listing()
        check({r["route"] for r in rows} == set(self.queue), "Marley changed queue")
        self.route = self.queue[index]
        row = next(r for r in rows if r["route"] == self.route)
        self.record = {}
        if row["code"]:
            self.record["code"] = _parse("code", row["code"], None)
        return row["action"]

    def visible(self):
        # Desk reuses the form container across routes. Avoid a single frame
        # of the previous chart while the second document is loading.
        def stable(field):
            previous = None

            def probe():
                nonlocal previous
                current = self.browser.evaluate(_FORM, self.route, field)
                same = current == previous
                previous = current
                return current if same else None

            return marley._wait(probe, f"Marley visible {field} unavailable", timeout=15)

        for field, key in (("code", "code"), ("dob", "birthDate"), ("mobile", "telephone")):
            if key in self.record:
                continue
            found = stable(field)
            if "action" in found:
                return found
            value = _parse(field, found["value"], self.date_format, found.get("formats", ()))
            if field == "dob":
                # The display preference must actually be honored by the native form.
                # No hidden attributes, inferred date order, or answer-derived hints.
                check(_DATE.findall(found["value"]) == [value], "Marley reader date display mismatch")
            self.record[key] = value
        check(self.route == "/app/patient/" + self.record["code"], "Marley displayed ID mismatch")
        return {"record": self.record}


def _listen(process, port):
    check(process.poll() is None, "Marley private service exited")
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


def _configure(base, env, password):
    bench = Path("/work/bench")
    sites = bench / "sites"
    site = sites / base.SITE
    for directory in (bench / "logs", site / "logs", site / "private/files", site / "public/files"):
        directory.mkdir(parents=True, exist_ok=True)
    (sites / "apps.txt").write_text("frappe\nerpnext\nhealthcare\n")
    (sites / "currentsite.txt").write_text(base.SITE + "\n")
    (sites / "assets").symlink_to("/assets")
    (bench / "apps").symlink_to("/apps")
    (sites / "common_site_config.json").write_text(json.dumps({
        "redis_cache": "redis://127.0.0.1:6379/0", "redis_queue": "redis://127.0.0.1:6379/1",
        "redis_socketio": "redis://127.0.0.1:6379/2", "pause_scheduler": 1,
        "serve_default_site": True, "default_site": base.SITE, "server_script_enabled": False,
    }))
    # Only the disposable site needs a key. Never open the source site's settings.
    config = site / "site_config.json"
    config.write_text(json.dumps({
        "db_name": base.DB, "db_password": password, "db_host": "127.0.0.1", "db_port": 3306,
        "db_type": "mariadb", "host_name": marley.ORIGIN,
        "encryption_key": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"),
    }))
    config.chmod(0o600)
    (bench / "wsgi_native.py").write_text(
        f"import frappe.app\nfrappe.app._site = {base.SITE!r}\n"
        "application = frappe.app.application_with_statics()\n"
    )
    paths = [str(bench), "/deps", "/apps/frappe", "/apps/erpnext", "/apps/healthcare"]
    sys.path[:0] = paths
    os.chdir(sites)
    return {**env, "PYTHONPATH": ":".join(paths), "SITES_PATH": str(sites),
            "FRAPPE_SITE": base.SITE, "NO_COLOR": "1"}


def _sid(browser):
    return next((c["value"] for c in browser.command("/cookie") if c["name"] == "sid"), None)


def _serve(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output):
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/"
          and baseline == case.baseline_sha256, "Marley restore binding")
    stage = Path("/work/native-phase")
    stage.write_text("site setup")
    rows = _cohort(case.hospital, request["inputs"])
    appenv = _configure(base, env, password)
    stage.write_text("redis startup")
    redis = base.start(["/runtime/redis-server", "--bind", "127.0.0.1", "--port", "6379", "--save", "",
                        "--appendonly", "no", "--dir", "/work"],
                       {**env, "LD_LIBRARY_PATH": "/engine/lib/x86_64-linux-gnu"})
    marley._wait(lambda: _listen(redis, 6379), "Marley Redis startup", timeout=15)
    stage.write_text("station role bootstrap")
    secret = secrets.token_urlsafe(28)
    date_format = _install(base.SITE, secret, rows)
    stage.write_text("baseline SQL readback")
    oracle = Oracle(lambda query: sql(query, base.DB), rows)
    marley._send(output, {"value": {"baseline": baseline, "cohort": marley._sha(
        json.dumps(oracle.expected, separators=(",", ":")).encode()), "role": ROLE, "date_style": date_format}})
    desk = browser = sid = None

    def handle(msg):
        nonlocal desk, browser, sid
        op = msg["operation"]
        value = None
        if op == "enter":
            check(desk is None, "Marley duplicate login")
            stage.write_text("desk startup")
            app = base.start(
                ["/usr/bin/python3", "-B", "-m", "gunicorn", "--chdir", appenv["SITES_PATH"],
                 "--bind", "127.0.0.1:8000", "--workers", "1", "--threads", "4",
                 "--timeout", "70", "--error-logfile", "-", "wsgi_native:application"], appenv)
            marley._wait(lambda: _listen(app, 8000), "Marley Desk startup", timeout=20)
            stage.write_text("firefox session startup")
            browser = marley._Firefox(base, {**env, "TMPDIR": "/tmp", "FONTCONFIG_FILE": "/work/fonts.conf"})
            stage.write_text("scoped GUI login")
            browser.login(ACTOR, secret)
            sid = _sid(browser)
            check(sid and sid != "Guest", "Marley missing scoped session")
            stage.write_text("patient form load")
            desk = Desk(browser, date_format)
            desk.open(rows[0][1], {r[0] for r in rows if r[4] == "Active"})
            receipt = oracle.verify(sid, _sid(browser))
            check(receipt["role"] and receipt["read_only"] and receipt["preserved"],
                  "Marley post-login scope")
        else:
            check(desk is not None, "Marley missing Desk session")
            if op == "verify":
                value = oracle.verify(sid, _sid(browser))
            elif op == "observe":
                check(_sid(browser) == sid and browser.evaluate(
                    "return location.origin === arguments[0] && location.pathname.startsWith('/app')"
                    " && !Array.from(document.querySelectorAll('input[type=password]'))"
                    ".some(el => el.getClientRects().length)",
                    marley.ORIGIN), "Marley unscoped observation")
                value = browser.command("/screenshot")
            elif op == "act":
                browser.act(msg["action"])
            elif op == "row":
                value = desk.row(msg["index"])
            elif op == "visible":
                value = desk.visible()
            elif op == "back":
                value = browser.evaluate(_BACK)
            else:
                raise RuntimeError("Marley unsupported operation")
        return value

    _commands(base, handle, sys.stdin, output)


def _commands(base, handle, requests, output):
    """Keep a failed trial alive for the runner's diagnostic frame and close RPC."""
    failed = False
    for line in requests:
        msg = json.loads(line)
        op = msg["operation"]
        if op == "close":
            for process in reversed(base.children):
                base.stop(process)
                check(process.poll() is not None, "Marley worker still active")
            base.children.clear()
            marley._send(output, {"value": True})
            return
        try:
            check(not failed or op == "observe", "Marley trial already failed")
            response = {"value": handle(msg)}
        except Exception as exc:
            failed = True
            # Fixed diagnostics only. No control contents, private paths or SQL.
            if isinstance(exc, _Diagnostic) or (isinstance(exc, TimeoutError) and str(exc) in {
                "Marley visible code unavailable", "Marley visible dob unavailable",
                "Marley visible mobile unavailable", "Marley two visible Patient links unavailable",
                "Marley Desk startup",
            }):
                diagnostic = str(exc)
            else:
                stage = op if op in {"enter", "verify", "observe", "act", "row", "visible", "back"} else "command"
                diagnostic = "Marley " + stage + (" timeout" if isinstance(exc, TimeoutError) else " failed")
            marley._send(output, {"error": diagnostic})
        else:
            marley._send(output, response)


if __name__ == "__main__":
    # This interpreter is the one-shot bwrap child. Reuse the pinned worker
    # protocol, output redirection, failure sanitization and final cleanup.
    marley._run_native = _serve
    marley._worker()
