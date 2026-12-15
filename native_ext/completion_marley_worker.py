"""Matched reports on Marley, scored on the submitted day in the site's clock.

The lab role, read guards, state snapshots, audit of read receipts, form hit
testing, and sample identity checks are inherited from the Lab Test reader.
"""

import json
import re
import secrets
import sys
from pathlib import Path
from urllib.parse import urlencode

if __package__:
    from . import completion_events as events
    from . import lab_marley_worker as lab
else:
    import completion_events as events
    import lab_marley_worker as lab

shared, marley, check, _guard = lab.shared, lab.marley, lab.check, lab._guard
VERSION, TASKS = events.VERSION, events.TASKS
RESULT, LEDGER = TASKS
ROLE, MODELS, ALLOWED, RESTRICT = lab.ROLE, lab.MODELS, lab.ALLOWED, lab.RESTRICT


def _key(p, kind, index):
    return kind + events._token(p, kind, index, 7)


def parameters(task, profile):
    return dict(events.query(task, profile), department=_key(profile, "D", 0))


def _fixture(profile):
    # A draft has a result template and no result value. It does not have a
    # submission time. Submitted Date on a normal Lab Test is set by getdate().
    items = events.events(profile)
    units = {x["test"]: x["unit"] for x in items if x["unit"]}
    rows = []
    for i, item in enumerate(items):
        done = item["state"] == "done"
        rows.append(
            dict(
                report=item["report"],
                patient=item["patient"],
                test=item["test"],
                sample=_key(profile, "S", i),
                child=_key(profile, "N", i),
                specimen=item["specimen"].title(),
                unit=units[item["test"]],
                value=item["value"],
                status="Completed" if done else "Draft",
                state=int(done),
                date=item["analysis"],
                registered=item["requested"],
                submitted=item["completion"] + " 00:00:00" if done else None,
            )
        )
    return dict(profile=profile, department=_key(profile, "D", 0), display="Case Twin", rows=rows)


def _seed(frappe, cohort):
    lab._seed(frappe, cohort)
    for r in cohort["rows"]:
        if r["submitted"]:
            frappe.db.set_value(lab.LAB, r["report"], "submitted_date", r["submitted"], update_modified=False)


def _install(site, actor, password, cohort):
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
        check(frappe.is_setup_complete(), "lab_desk_setup")
        check(frappe.db.exists("Role", ROLE) and not frappe.db.exists("User", actor), "lab_role_setup")
        # Narrow existing direct grants without adding any read privilege.
        for table in ("DocPerm", "Custom DocPerm"):
            frappe.db.set_value(table, {"role": ROLE}, dict.fromkeys(RESTRICT, 0), update_modified=False)
        frappe.clear_cache()
        zone = frappe.db.get_single_value("System Settings", "time_zone")
        check(zone, "completion_site_zone")
        frappe.get_doc(
            time_zone=zone,
            doctype="User",
            email=actor,
            first_name="Synthetic Lab Reader",
            language="en",
            user_type="System User",
            send_welcome_email=0,
            enabled=1,
            roles=[{"role": ROLE}],
        ).insert()
        update_password(actor, password, logout_all_sessions=False)
        # Use an explicit, unambiguous user preference in this clone. Do
        # not infer an ambiguous 12/05 display from the expected report day.
        defaults.set_user_default("date_format", "yyyy-mm-dd", user=actor)
        check(
            defaults.get_defaults(user=actor).get("date_format") == "yyyy-mm-dd", "completion_iso_preference"
        )
        _guard("lab_seed_failed", _seed, frappe, cohort)
        frappe.db.commit()
        roles = set(frappe.get_roles(actor))
        check(ROLE in roles and roles <= ALLOWED, "lab_unexpected_role")
        for model in (*MODELS, "Patient"):
            if model in MODELS:
                check(frappe.has_permission(model, "read", user=actor), "lab_missing_read_grant")
            check(
                not any(frappe.has_permission(model, op, user=actor) for op in RESTRICT)
                and not frappe.get_meta(model).get_permlevel_access("write", user=actor),
                "lab_not_read_only",
            )
        check(frappe.db.get_value("User", actor, "time_zone") == zone, "completion_user_zone")
        return "yyyy-mm-dd"
    finally:
        frappe.destroy()


_PROJECTION = """
SELECT HEX(JSON_ARRAY(l.name, l.patient, l.template, l.result_date, l.date, l.status, l.docstatus,
    c.name, m.sample, n.name, n.result_value, u.lab_test_uom, p.patient_name,
        DATE_FORMAT(l.submitted_date, '%Y-%m-%d %H:%i:%s')))
FROM `tabLab Test` l
JOIN tabPatient p ON p.name=l.patient AND p.patient_name=l.patient_name AND p.status='Active'
JOIN `tabSample Collection` c ON c.name=l.sample AND c.patient=l.patient AND c.status='Collected'
JOIN `tabLab Test Sample` m ON m.name=c.sample
JOIN `tabNormal Test Result` n ON n.parent=l.name AND n.parenttype='Lab Test'
    AND n.parentfield='normal_test_items' AND n.idx=1 AND n.docstatus=l.docstatus AND n.template=l.template
JOIN `tabLab Test UOM` u ON u.name=n.lab_test_uom
JOIN `tabLab Test Template` t ON t.name=l.template AND t.disabled=0 AND t.sample=m.name
    AND t.lab_test_uom=u.name AND t.lab_test_name=n.lab_test_name AND t.lab_test_name=l.lab_test_name AND t.department=l.department
WHERE l.department={dept} AND COALESCE(MICROSECOND(l.submitted_date),0)=0 ORDER BY l.name"""
_FIELDS = (
    "report",
    "patient",
    "test",
    "date",
    "registered",
    "status",
    "state",
    "sample",
    "specimen",
    "child",
    "value",
    "unit",
    "display",
    "submitted",
)


def _witness(profile, rows):
    normalized = []
    for r in rows:
        done = r["status"] == "Completed"
        check(
            type(r["state"]) is int
            and r["state"] == int(done)
            and r["display"] == "Case Twin"
            and r["registered"] < r["date"],
            "completion_lifecycle",
        )
        if done:
            check(
                r["submitted"]
                and r["submitted"][10:] == " 00:00:00"
                and r["date"] <= r["submitted"][:10]
                and r["value"]
                and r["unit"],
                "completion_submitted",
            )
        else:
            check(r["status"] == "Draft" and r["submitted"] is r["value"] is None, "completion_draft")
        normalized.append(
            dict(
                report=r["report"],
                patient=r["patient"],
                test=r["test"],
                value=r["value"],
                unit=r["unit"] if done else None,
                specimen=r["specimen"].lower(),
                state="done" if done else "draft",
                requested=r["registered"],
                analysis=r["date"],
                completion=r["submitted"][:10] if done else None,
            )
        )
    return events.witness(profile, normalized)


class Oracle(lab.Oracle):
    def __init__(self, sql, actor, query, cohort):
        self.profile = cohort["profile"]
        super().__init__(sql, actor, query, cohort)
        self.events_sha256 = _witness(self.profile, self.original)

    def principal(self):
        return (
            super().principal()
            and self.rows(
                "tabDefaultValue", ["defvalue"], "defkey='date_format' AND parent=" + self.quote(self.actor)
            )
            == [["yyyy-mm-dd"]]
            and self.sql(
                "SELECT COUNT(*) FROM tabUser u JOIN tabSingles z ON z.doctype='System Settings' "
                "AND z.field='time_zone' AND z.value=u.time_zone WHERE u.name=" + self.quote(self.actor)
            )
            == "1"
        )

    def verify(self, sid, current):
        result = super().verify(sid, current)
        return dict(result, events_sha256=self.events_sha256)

    def project(self):
        rows = [
            dict(zip(_FIELDS, json.loads(bytes.fromhex(line)), strict=True))
            for line in self.sql(_PROJECTION.format(dept=self.dept)).splitlines()
        ]
        # Require that the UI department and the report prefix denote the
        # entire same set, including drafts. Catch duplicate or missing children.
        start = self.quote(self.query["prefix"] + "%")
        count = self.sql(
            "SELECT COUNT(*), COUNT(DISTINCT l.name) FROM `tabLab Test` l LEFT JOIN "
            "`tabNormal Test Result` n ON n.parent=l.name WHERE l.department="
            + self.dept
            + " OR l.name LIKE "
            + start
        )
        check(
            count == "6\t6" and len(rows) == 6 == len({r["report"] for r in rows}), "completion_cardinality"
        )
        return rows

    def answer(self, rows):
        _witness(self.profile, rows)
        totals = None
        if "day" in self.query:
            day = self.quote(self.query["day"])
            result = self.sql(
                "SELECT COUNT(*),COUNT(DISTINCT patient) FROM `tabLab Test` "
                "WHERE docstatus=1 AND status='Completed' AND department="
                + self.dept
                + " AND submitted_date>="
                + day
                + " AND submitted_date<DATE_ADD("
                + day
                + ", INTERVAL 1 DAY)"
            )
            totals = [int(v) for v in result.split("\t")]
        return lab._readback(
            [
                dict(r, date=r["submitted"][:10] if r["submitted"] else None, specimen=r["specimen"].lower())
                for r in rows
            ],
            self.query,
            totals,
        )


def _script(original, **replace):
    # Templates are pinned along with this adapter. Fail on upstream drift.
    for old, new in replace.items():
        check(old in original, "completion_script")
        original = original.replace(old, new)
    return original


_IDS = {"R[A-F0-9]{7}": "GL[A-F0-9]{8}", "P[A-F0-9]{7}": "PX[A-F0-9]{6}", "T[A-F0-9]{7}": "Assay [A-F0-9]{4}"}
_LIST = _script(
    lab._LIST,
    **_IDS,
    **{
        "rows.length !== 7": "rows.length !== 6",
        "result_date": "submitted_date",
        "resultDate": "completionDate",
    },
)
_FORM = _script(lab._FORM, **_IDS, result_date="submitted_date")
_BACK, _status = lab._BACK, lab._status


def _display(field, value, date_format):
    patterns = {"report": "GL[A-F0-9]{8}", "patient": "PX[A-F0-9]{6}", "test": "Assay [A-F0-9]{4}"}
    if field in patterns:
        check(re.fullmatch(patterns[field], value), "completion_visible_" + field)
        return value
    if field == "date":
        try:
            return shared._parse("dob", value, date_format)
        except shared._Diagnostic as exc:
            kind = next(
                (k for k in ("ambiguous", "multiple", "invalid", "missing", "unsupported") if k in str(exc)),
                "other",
            )
            raise shared._Diagnostic("completion_visible_date_" + kind) from None
    return lab._display(field, value, date_format)


class Desk(lab.Desk):
    def open(self):
        self.browser.open("/app/lab-test?" + urlencode({"department": self.query["department"]}))
        rows = self.stable("list", _LIST)
        self.routes = [r["route"] for r in rows]
        check(len(set(self.routes)) == 6, "lab_queue_cardinality")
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
                        record["specimen"] = (yield from self.specimen(sample, who)).lower()
                        yield {"record": record, "done": True}
                        return
                    yield {"record": record}
            yield {"action": self.stable("return", _BACK)}
        yield {"done": True}


def _serve(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output):
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(
        len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/" and baseline == case.baseline_sha256,
        "lab_restore_binding",
    )
    task, profile = request["task"], request["profile"]
    query = parameters(task, profile)
    check(case == marley._CONTACT_CASES[f"p{profile:02}-contact"], "lab_site_binding")
    cohort = _fixture(profile)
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
            browser.login(actor, secret)
            sid = shared._sid(browser)
            check(sid and sid != "Guest", "lab_login")
            desk = Desk(browser, query, date_format)
            desk.open()
            check(
                set(desk.routes) == {"/app/lab-test/" + r["report"] for r in cohort["rows"]},
                "lab_unexpected_queue",
            )
            receipt = oracle.verify(sid, shared._sid(browser))
            check(receipt["role"] and receipt["read_only"] and receipt["preserved"], "lab_post_login")
            return
        check(desk is not None, "lab_not_entered")
        if op == "verify":
            return oracle.verify(sid, shared._sid(browser))
        check(
            shared._sid(browser) == sid
            and browser.evaluate(
                "return location.origin === arguments[0] && location.pathname.startsWith('/app/')"
                " && !Array.from(document.querySelectorAll('input[type=password]'))"
                ".some(el => el.getClientRects().length)",
                marley.ORIGIN,
            ),
            "lab_unscoped_session",
        )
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
