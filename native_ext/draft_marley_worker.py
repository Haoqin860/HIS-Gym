"""Read Desk text via visible widgets. Bind the complete queue separately with SQL."""

from __future__ import annotations

import re
import sys

if __package__:
    from . import draft_events as events
    from . import visit_marley_worker as visit
else:
    import draft_events as events
    import visit_marley_worker as visit

check, clinic, shared = visit.check, visit.clinic, visit.shared


def fixture(profile):
    cohort = visit._fixture(profile)
    stamps = {r["visit"]: r["stamp"] for r in events.events(profile)}
    for row in cohort["rows"]:
        row["day"], row["clock"] = stamps[row["code"]].split(" ")
    return cohort


def install(site, secret, task, cohort, profile):
    check(task == events.DRAFT and fixture(profile) == cohort, "draft_cohort")
    visit._install(site, secret, visit.COUNTS, cohort)
    import frappe

    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        # Only the six newly seeded documents are updated before handoff.
        # No write permissions are added to the restricted doctor account.
        for r in events.events(profile):
            text = "\n".join(
                h + ": " + r["text"][k] for h, k in zip(events.HEADINGS, events.PARTS, strict=True)
            )
            frappe.db.sql(
                """UPDATE `tabPatient Encounter` SET encounter_comment=%s,modified=%s
                               WHERE name=%s AND patient=%s AND docstatus=%s""",
                (text, r["edited"] + ":00", r["visit"], r["patient"], int(r["completed"])),
            )
        frappe.db.commit()
    finally:
        frappe.destroy()


def _note(text):
    check(type(text) is str, "draft_text")
    parts = text.splitlines()
    check(len(parts) == 4, "draft_sections")
    result = {}
    for line, heading, key in zip(parts, events.HEADINGS, events.PARTS, strict=True):
        check(line.startswith(heading + ": ") and line[len(heading) + 2 :].strip(), "draft_header")
        result[key] = line[len(heading) + 2 :]
    return result


def _visible_clock(raw):
    m = re.fullmatch(r"(\d{1,2}):([0-5]\d)(?::00)?\s*(AM|PM)?", raw.strip(), re.I)
    check(m, "draft_time")
    hour = int(m[1])
    if m[3]:
        check(1 <= hour <= 12, "draft_period")
        hour = hour % 12 + 12 * (m[3].upper() == "PM")
    check(0 <= hour < 24, "draft_hour")
    return f"{hour:02}:{m[2]}"


def _witness(profile, projection, details):
    expected = visit._observed(projection)
    check(len(details) == len(expected) == 6, "draft_all_encounters")
    for row, d in zip(expected, details, strict=True):
        code, patient, doctor, dept, day, tm, state, body, modified = d
        check(
            code == row["visit"]
            and patient == row["patient"]
            and dept == row["department"]
            and doctor == next(e["doctor"] for e in projection["rows"] if e["code"] == code)
            and day + " " + clinic._clock(tm) == row["stamp"]
            and type(state) is int
            and state == int(row["completed"]),
            "draft_native_relation",
        )
        check(re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:00(?:\.0+)?", modified), "draft_edit_time")
        row["edited"] = modified[:16]
        row["text"] = _note(body)
    return events.witness(profile, expected)


class Oracle(visit.Oracle):
    def __init__(self, sql, task, profile, cohort):
        self.profile = profile
        clinic.Oracle.__init__(self, sql, visit.ACTOR, visit.COUNTS, events.query(task, profile), 0, cohort)
        self.initial_witness = self.current_witness

    def project(self):
        native = clinic.Oracle.project(self)
        people = self.rows(
            "tabPatient", ["name", "dob", "status"], "patient_name=" + self.quote(native["display"])
        )
        native["birthdays"] = {code: dob for code, dob, status in people if status == "Active"}
        check(len(people) == len(native["birthdays"]) == 2, "draft_namesakes")
        details = self.rows(
            "tabPatient Encounter",
            [
                "name",
                "patient",
                "practitioner",
                "medical_department",
                "encounter_date",
                "encounter_time",
                "docstatus",
                "encounter_comment",
                "modified",
            ],
        )
        self.current_witness = _witness(self.profile, native, details)
        return native

    def answer(self, projection):
        # Independent target selection and section splitting. No generated
        # section text enters this lookup or the navigation process.
        result = self.rows(
            "tabPatient Encounter",
            ["name", "patient", "encounter_date", "encounter_time", "encounter_comment"],
            "docstatus=0 AND name=" + self.quote(self.query["target"]),
        )
        check(len(result) == 1, "draft_not_unique")
        key, patient, day, tm, body = result[0]
        lines = body.split("\n")
        check(
            len(lines) == 4 and [line.partition(": ")[0] for line in lines] == list(events.HEADINGS),
            "draft_sections_oracle",
        )
        return dict(
            visit=key,
            patient=patient,
            started=day + " " + clinic._clock(tm)[:5],
            status="draft",
            plan_proves_execution=False,
            **{k: line.partition(": ")[2] for k, line in zip(events.PARTS, lines, strict=True)},
        )


_DRAFT_FORM = visit._FORM.replace(
    'const selector = "input, .control-value, .like-disabled-input, .static-area";',
    'const selector = "input, textarea, .control-value, .like-disabled-input, .static-area, .ql-editor";',
).replace(
    'const text = (el.tagName === "INPUT" ? el.value : el.innerText).trim();',
    """if (el.scrollHeight>el.clientHeight+2 || el.querySelector("textarea, input, .ql-editor")) continue;
    const text=(el.matches("input,textarea") ? el.value : el.innerText).trim();""",
)
check(
    "el.scrollHeight>el.clientHeight+2" in _DRAFT_FORM and "textarea, .control-value" in _DRAFT_FORM,
    "draft_visible_text_guard",
)


class Desk(visit.Desk):
    def __init__(self, browser, task, query, fmt, offset):
        check(task == events.DRAFT, "draft_gui_scope")
        # Keep the six-row mixed-status index. No chart is preselected.
        super().__init__(browser, visit.COUNTS, query, fmt, offset)

    def _read_field(self, route, field):
        for _ in range(10):
            observed = self.stable("draft_" + field, _DRAFT_FORM, route, field, field)
            if "action" in observed:
                yield observed
                continue
            check(observed.get("value"), "draft_no_" + field)
            return observed["value"]
        raise shared._Diagnostic("draft_scroll_" + field)

    def reference(self):
        # Prefer a displayed visit code. When hidden, inspect the visible
        # draft row, and require the exact visit code in the opened form.
        rows = self.stable("draft_list", visit._LIST, self.base, size=6)
        check(len(rows) == 6 and {r["route"] for r in rows} == set(self.routes), "draft_queue")
        target = self.query["target"]
        found = [r for r in rows if r["visit"] == target]
        if not found:
            found = [r for r in rows if (r["state"] or "").lower() == "draft"]
        check(len(found) == 1 and found[0]["action"], "draft_visible_pick")
        item = found[0]
        yield {"action": item["action"]}
        route = item["route"]
        self.stable("opened", visit._FORM, route, "opened", None)
        code = (
            visit._key("visit", item["visit"]) if item["visit"] else (yield from self.field(route, "visit"))
        )
        check(code == target and route == self.base + "/" + code, "draft_wrong_document")
        state = item["state"] or (yield from self.field(route, "state"))
        check(state.lower() == "draft", "draft_status")
        patient = yield from self.field(route, "patient")
        day = yield from self.field(route, "day")
        clock = _visible_clock((yield from self._read_field(route, "encounter_time")))
        text = _note((yield from self._read_field(route, "encounter_comment")))
        yield {
            "record": dict(
                visit=code,
                patient=patient,
                started=day + " " + clock,
                status="draft",
                plan_proves_execution=False,
                **text,
            )
        }


def _entry(*args):
    try:
        visit._serve(*args, extension=sys.modules[__name__])
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    visit.marley._run_native = _entry
    visit.marley._worker()
