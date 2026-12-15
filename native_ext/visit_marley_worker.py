"""Paired local-time Patient Encounter reads in the existing private Desk sandbox."""

import json
import re
import secrets
import sys
from collections import Counter
from pathlib import Path

if __package__:
    from . import clinic_marley_worker as clinic
    from . import visit_events as events
else:
    import clinic_marley_worker as clinic
    import visit_events as events

shared, marley, check, guard = clinic.shared, clinic.marley, clinic.check, clinic._guard
LINK, COUNTS = events.TASKS
ACTOR = "visit-reader@example.invalid"
DATE_STYLE = "yyyy-mm-dd"
check(events.TASKS == (clinic.LINK, clinic.COUNTS), "visit_task_binding")


def _fixture(profile):
    """Keep local wall time as separate Date and Time fields, including midnight."""
    plan = events.events(profile)
    check(len(plan) == 6 and len({r["name"] for r in plan}) == 1, "visit_fixture")
    birthdays = {r["patient"]: r["dob"] for r in plan}
    rows = []
    for r in plan:
        day, clock = r["stamp"].split(" ")
        check(type(r["completed"]) is bool and birthdays[r["patient"]] == r["dob"], "visit_fixture_type")
        rows.append(
            {
                "code": r["visit"],
                "patient": r["patient"],
                "day": day,
                "clock": clock,
                "department": r["department"],
                "doctor": "H" + marley._sha(r["department"].encode())[:9].upper(),
                "state": int(r["completed"]),
            }
        )
    check(
        len(birthdays) == len(set(birthdays.values())) == 2
        and len({r["doctor"] for r in rows}) == len({r["department"] for r in rows}) == 3
        and sum(r["state"] for r in rows) == 5,
        "visit_fixture_cardinality",
    )
    return {"rows": rows, "birthdays": birthdays, "display": plan[0]["name"]}


def _install(site, secret, task, cohort):
    # Existing Physician setup in the disposable clone only. No new grants.
    check(clinic.role_for(task) == "Physician", "visit_role")
    clinic._install(site, ACTOR, secret, task, cohort)
    import frappe
    from frappe import defaults

    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        defaults.set_user_default("date_format", DATE_STYLE, user=ACTOR)
        check(
            defaults.get_defaults(user=ACTOR).get("date_format") == DATE_STYLE, "visit_date_preference"
        )
        frappe.db.commit()
    finally:
        frappe.destroy()


def _observed(projection):
    """Only the SQL observer calls this on a newly read native projection."""
    result = []
    for row in projection["rows"]:
        check(type(row["state"]) is int and row["state"] in (0, 1), "visit_docstatus")
        result.append(
            {
                "visit": row["code"],
                "patient": row["patient"],
                "name": projection["display"],
                "dob": projection["birthdays"][row["patient"]],
                "department": row["department"],
                "stamp": row["day"] + " " + row["clock"],
                "completed": row["state"] == 1,
            }
        )
    return result


class Oracle(clinic.Oracle):
    """Bind every native event, including the draft and both adjacent-day controls."""

    def __init__(self, sql, task, profile, cohort):
        self.profile = profile
        super().__init__(sql, ACTOR, task, events.query(task, profile), 0, cohort)
        self.initial_witness = self.current_witness

    def principal(self):
        preference = self.rows(
            "tabDefaultValue", ["defvalue"], "defkey='date_format' AND parent=" + self.quote(self.actor)
        )
        return super().principal() and preference == [[DATE_STYLE]]

    def project(self):
        projection = super().project()
        if self.task == COUNTS:
            people = self.rows(
                "tabPatient",
                ["name", "dob", "status"],
                "patient_name=" + self.quote(projection["display"]),
            )
            births = {key: dob for key, dob, status in people if status == "Active"}
            check(
                len(people) == len(births) == len(set(births.values())) == 2
                and set(births) == {row["patient"] for row in projection["rows"]},
                "visit_patient_scope",
            )
            projection["birthdays"] = births
        # The inherited join binds the department title. Also bind its actual
        # foreign key, practitioner and native encounter date/time to each row.
        detail = self.rows(
            "tabPatient Encounter",
            [
                "name",
                "patient",
                "medical_department",
                "practitioner",
                "encounter_date",
                "encounter_time",
                "docstatus",
            ],
        )
        check(len(detail) == len(projection["rows"]) == 6, "visit_sql_coverage")
        for values, row in zip(detail, projection["rows"], strict=True):
            check(
                values[:5] == [row[k] for k in ("code", "patient", "department", "doctor", "day")]
                and values[6] == row["state"]
                and re.fullmatch(r"[0-9]{1,2}:[0-9]{2}:[0-9]{2}(?:\.0+)?", values[5])
                and clinic._clock(values[5]) == row["clock"],
                "visit_sql_detail",
            )
        self.current_witness = guard(
            "visit_event_drift", events.witness, self.profile, _observed(projection)
        )
        return projection

    def answer(self, projection):
        q = self.query
        where = (
            "docstatus=1 AND encounter_date=DATE("
            + self.quote(q["day"])
            + ") AND name LIKE "
            + self.quote(q["prefix"] + "%")
        )
        selected = self.rows("tabPatient Encounter", ["name", "patient", "medical_department"], where)
        check(
            selected
            == [
                [r["code"], r["patient"], r["department"]]
                for r in projection["rows"]
                if r["state"] == 1 and r["day"] == q["day"] and r["code"].startswith(q["prefix"])
            ]
            and len(selected) == 3,
            "visit_sql_eligible",
        )
        if self.task == LINK:
            visits = [(code, p) for code, p, _ in selected if code == q["target"]]
            masters = [key for key, dob in projection["birthdays"].items() if dob == q["dob"]]
            check(
                len(masters) == len(visits) == 1 and projection["display"] == q["display"],
                "visit_sql_identity",
            )
            code, patient = visits[0]
            return {
                "visit": code,
                "patient": patient,
                "master": masters[0],
                "same": patient == masters[0],
            }
        source = " FROM `tabPatient Encounter` WHERE " + where
        groups = {}
        for line in self.sql(
            "SELECT HEX(medical_department),COUNT(*),COUNT(DISTINCT name)"
            + source
            + " GROUP BY medical_department"
        ).splitlines():
            key, count, distinct = line.split("\t")
            check(
                re.fullmatch("[0-9A-Fa-f]{20}", key)
                and re.fullmatch("[1-9][0-9]*", count)
                and count == distinct,
                "visit_sql_group_shape",
            )
            name = bytes.fromhex(key).decode("ascii")
            check(name not in groups, "visit_sql_duplicate_group")
            groups[name] = int(count)
        count, people = self.sql("SELECT COUNT(DISTINCT name),COUNT(DISTINCT patient)" + source).split(
            "\t"
        )
        check(
            groups == Counter(d for _, _, d in selected)
            and len(groups) == 2
            and count == str(len(selected))
            and people == str(len({p for _, p, _ in selected}))
            and int(count) > int(people),
            "visit_sql_aggregate",
        )
        return {"date": q["day"], "by_department": groups, "total": int(count), "people": int(people)}

    def verify(self, sid, current):
        self.current_witness = None
        flags = super().verify(sid, current)
        check(self.current_witness == self.initial_witness, "visit_sql_witness")
        return {**flags, "events_sha256": self.current_witness}


def _renderer(script):
    """Keep clinic visibility, hit testing and routing guards with the paired identifier formats."""
    needs_display = script != clinic._LIST
    for old, new in (
        ("[EM][A-F0-9]{7}", "EV[A-F0-9]{8}"),
        ("P[A-F0-9]{7}", "PC[A-F0-9]{5}"),
        ("D[A-F0-9]{7}", "Unit [A-F0-9]{5}"),
        ("Case L[A-F0-9]{7}", "Case [A-Z][a-z]{4}"),
    ):
        check(old in script or (old.startswith("Case ") and not needs_display), "visit_renderer_binding")
        script = script.replace(old, new)
    return script


_LIST = _renderer(clinic._LIST)
_FORM = _renderer(clinic._FORM)
_MASTER_ROW = _renderer(clinic._MASTER_ROW)


def _key(kind, value):
    pattern = {
        "visit": "EV[A-F0-9]{8}",
        "patient": "PC[A-F0-9]{5}",
        "master": "PC[A-F0-9]{5}",
        "department": "Unit [A-F0-9]{5}",
    }[kind]
    check(re.fullmatch(pattern, value), "visit_visible_" + kind)
    return value


class Desk(clinic.Desk):
    """The operator receives no fixture rows. ID text must be on screen."""

    def stable(self, key, script, *args, size=None):
        if script == clinic._LIST:
            script = _LIST
        elif script == clinic._FORM:
            script = _FORM
        return super().stable(key, script, *args, size=size)

    def open(self, size):
        check(size == 6, "visit_queue_scope")
        super().open(size)
        rows = self.stable("initial_queue", _LIST, self.base, size=size)
        check(
            len(rows) == size
            and set(self.routes) == {row["route"] for row in rows}
            and all(
                r["action"]
                and r["action"]["type"] == "click"
                and (not r["visit"] or self.base + "/" + r["visit"] == r["route"])
                for r in rows
            ),
            "visit_queue_visibility",
        )

    def field(self, route, key):
        if key in ("link", "state", "display"):
            return (yield from super().field(route, key))
        field = {
            "day": "encounter_date",
            "patient": "patient",
            "department": "medical_department",
            "dob": "dob",
            "visit": None,
        }[key]
        for _ in range(10):
            result = self.stable(key, _FORM, route, key, field)
            if "action" in result:
                yield result
                continue
            raw = result["value"].strip()
            if key in ("day", "dob"):
                day = shared._parse("dob", raw, DATE_STYLE)
                check(shared._DATE.findall(raw) == [day], "visit_unconfirmed_date")
                return day
            return _key(key, raw)
        raise shared._Diagnostic("visit_scroll_" + key)

    def master_id(self, path):
        at_index = False
        for _ in range(8):
            found = (
                self.stable("master_row", _MASTER_ROW, path, False)
                if at_index
                else self.stable("master", _FORM, path, "master", None)
            )
            if not at_index and "index" in found:
                at_index = True
                yield {"action": found["index"]}
            elif "action" in found:
                yield {"action": found["action"]}
            else:
                check("value" in found, "visit_missing_master")
                code = _key("master", found["value"])
                check(path == "/app/patient/" + code, "visit_master_route")
                return code, at_index
        raise shared._Diagnostic("visit_master_scroll")

    def other_patient(self, path):
        for _ in range(8):
            row = self.stable("other_patient", _MASTER_ROW, path, True)
            if "action" in row:
                yield {"action": row["action"]}
                continue
            check(
                "follow" in row
                and (not row.get("value") or path == "/app/patient/" + _key("master", row["value"])),
                "visit_other_patient",
            )
            yield {"action": row["follow"]}
            return
        raise shared._Diagnostic("visit_other_scroll")

    def reference(self):
        q = self.query
        visits, links = {}, {}
        self.masters = {}
        self.visible = {}
        # Read all visible queue candidates. The draft may already be marked
        # in the list. When no indicator is there, open and check the form.
        for route in self.routes:
            row = yield from self.open_row(route)
            if row is None:
                rows = self.stable("draft", _LIST, self.base)
                listed = [r for r in rows if r["route"] == route]
                check(len(listed) == 1 and listed[0]["state"].lower() == "draft", "visit_draft")
                self.visible[route] = False
                continue
            state = row["state"] or (yield from self.field(route, "state"))
            check(state.lower() in {"submitted", "draft"}, "visit_status")
            completed = clinic._submitted(state)
            self.visible[route] = completed
            if completed and (yield from self.field(route, "day")) == q["day"]:
                code = (
                    _key("visit", row["visit"])
                    if row["visit"]
                    else (yield from self.field(route, "visit"))
                )
                check(
                    code.startswith(q["prefix"])
                    and self.base + "/" + code == route
                    and code not in visits,
                    "visit_code",
                )
                patient = yield from self.field(route, "patient")
                visits[code] = patient
                if self.task == COUNTS:
                    links[code] = yield from self.field(route, "department")
                else:
                    link = yield from self.field(route, "link")
                    check(link["route"] == "/app/patient/" + patient, "visit_link")
                    links[patient] = link["route"]
            yield self.breadcrumb(self.base)
        check(
            len(self.visible) == 6
            and sum(self.visible.values()) == 5
            and len(visits) == 3
            and len(set(visits.values())) == 2,
            "visit_candidate_coverage",
        )
        if self.task == COUNTS:
            yield {
                "record": {
                    "date": q["day"],
                    "total": len(visits),
                    "people": len(set(visits.values())),
                    "by_department": dict(Counter(links.values())),
                }
            }
            return
        check(q["target"] in visits and len(links) == 2, "visit_target")
        code = next(v for v in visits if v == q["target"])
        patient = visits[code]
        # Re-open the requested record by its displayed code and follow its
        # current, visible patient link. Never replay a stale click coordinate.
        route = self.base + "/" + code
        check((yield from self.open_row(route)) is not None, "visit_reopen")
        check((yield from self.field(route, "patient")) == patient, "visit_reopened_patient")
        link = yield from self.field(route, "link")
        check(link["route"] == links[patient], "visit_reopened_link")
        yield {"action": link["follow"]}
        at_index = False
        for i, expected in enumerate((patient, next(k for k in links if k != patient))):
            path = links[expected]
            if i:
                if not at_index:
                    yield self.breadcrumb("/app/patient")
                yield from self.other_patient(path)
            self.stable("patient_page", _FORM, path, "opened", None)
            check((yield from self.field(path, "display")) == q["display"], "visit_master_name")
            dob = yield from self.field(path, "dob")
            master, at_index = yield from self.master_id(path)
            check(master == expected and master not in self.masters, "visit_master_identity")
            self.masters[master] = dob
        matches = [k for k, dob in self.masters.items() if dob == q["dob"]]
        check(
            len(self.masters) == len(set(self.masters.values())) == 2 and len(matches) == 1,
            "visit_master_selection",
        )
        yield {
            "record": {
                "visit": code,
                "patient": patient,
                "master": matches[0],
                "same": patient == matches[0],
            }
        }


def _serve(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output, *, extension=None):
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(
        len(initial) == 806
        and sql("SELECT @@datadir") == "/work/data/"
        and baseline == case.baseline_sha256,
        "visit_restore_binding",
    )
    task, profile = request["task"], request["profile"]
    # A pinned optional module can add a read-only job to the same six-row
    # clinic. Module selection is internal to the sealed driver.
    contract = events if extension is None else extension.events
    query = contract.query(task, profile)
    check(case == marley._CONTACT_CASES[f"p{profile:02}-contact"], "visit_site_binding")
    cohort = _fixture(profile) if extension is None else extension.fixture(profile)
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
    actor = ACTOR
    secret = secrets.token_urlsafe(28)
    if extension is None:
        guard("visit_setup_failed", _install, base.SITE, secret, task, cohort)
    else:
        guard("visit_extension_setup", extension.install, base.SITE, secret, task, cohort, profile)
    stage.write_text("baseline SQL readback")
    oracle = guard("visit_sql_setup", Oracle if extension is None else extension.Oracle,
                   lambda stmt: sql(stmt, base.DB), task, profile, cohort)
    binding = marley._sha(json.dumps(oracle.original, sort_keys=True, separators=(",", ":")).encode())
    marley._send(
        output,
        {
            "value": {
                "baseline": baseline,
                "role": clinic.role_for(task if extension is None else COUNTS),
                "cohort": binding,
                "events_sha256": oracle.initial_witness,
                "date_format": DATE_STYLE,
            }
        },
    )
    browser = desk = sid = None

    def handle(msg):
        nonlocal browser, desk, sid
        op = msg["operation"]
        if op == "enter":
            check(browser is None, "visit_duplicate_login")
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
            browser = marley._Firefox(
                base, {**env, "TMPDIR": "/tmp", "FONTCONFIG_FILE": "/work/fonts.conf"}
            )
            stage.write_text("scoped GUI login")
            browser.login(actor, secret)
            sid = shared._sid(browser)
            check(sid and sid != "Guest", "visit_login")
            ui = Desk if extension is None else extension.Desk
            desk = ui(browser, task, query, DATE_STYLE, 0)
            desk.open(len(cohort["rows"]))
            check(
                set(desk.routes) == {desk.base + "/" + r["code"] for r in cohort["rows"]},
                "visit_unexpected_queue",
            )
            receipt = oracle.verify(sid, shared._sid(browser))
            check(
                receipt["role"] and receipt["read_only"] and receipt["preserved"],
                "visit_post_login",
            )
            return
        check(desk is not None, "visit_not_entered")
        if op == "verify":
            return guard("visit_sql_verify", oracle.verify, sid, shared._sid(browser))
        check(
            shared._sid(browser) == sid
            and browser.evaluate(
                "return location.origin === arguments[0] && location.pathname.startsWith('/app/')"
                " && !Array.from(document.querySelectorAll('input[type=password]'))"
                ".some(el => el.getClientRects().length)",
                marley.ORIGIN,
            ),
            "visit_unscoped_session",
        )
        if op == "observe":
            return browser.command("/screenshot")
        if op == "act":
            return browser.act(msg["action"])
        if op == "next":
            result = guard("visit_navigation_failed", next, desk.steps)
            if "record" in result and extension is None:
                # Compare only after the GUI handoff. No SQL record is given to Desk.
                check(
                    desk.visible
                    == {desk.base + "/" + r["code"]: r["state"] == 1 for r in oracle.original["rows"]},
                    "visit_visible_states",
                )
                if task == LINK:
                    check(desk.masters == oracle.original["birthdays"], "visit_visible_birthdays")
            return result
        raise shared._Diagnostic("visit_unknown_command")

    shared._commands(base, handle, sys.stdin, output)


def _entry(*args):
    try:
        _serve(*args)
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    marley._run_native = _entry
    marley._worker()
