"""Read the native Admission/Patient screen. No SQL, cohort or API access."""

from __future__ import annotations

import base64
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from pilot.runner import EpisodeError

from .ward_openhospital_data import ADMISSIONS, ROSTER, check

BROWSER = "AdmittedPatientBrowser"
HISTORY = {
    "AdmissionBrowser",
    "AdmissionsBrowser",
    "AdmissionHistory",
    "AdmissionList",
    "AdmissionHistoryBrowser",
    "PatientHistory",
    "PatientAdmissionHistory",
    "PatientAdmissions",
}
_MARKERS = {
    "tab": {"history", "active", "disabled", "other"},
    "layout": {"horizontal", "vertical", "clip"},
    "disabled": {"history"},
    "panel": {"text", "rich", "list", "combo", "history"},
}
_HISTORY_BUTTONS = {
    "history",
    "admissionhistory",
    "admissionshistory",
    "admissions",
    "patienthistory",
    "patientadmissionhistory",
    "admissionlist",
    "listofadmissions",
    "pastadmissions",
    "previousadmissions",
    "viewadmissions",
    "viewhistory",
    "showhistory",
    "showadmissions",
    "viewadmissionhistory",
    "showadmissionhistory",
    "hospitalizations",
    "hospitalizationhistory",
}


@dataclass(frozen=True)
class Cell:
    window: str
    table: int
    row: int
    title: str
    value: str
    x: int
    y: int


def decode(packet):
    def word(token):
        return base64.b64decode(token, validate=True).decode("utf-8").strip()

    try:
        result = []
        for line in packet.splitlines():
            w, t, r, title, value, x, y = line.split("\t")
            cell = Cell(w, int(t), int(r), word(title), word(value), int(x), int(y))
            check(
                w in HISTORY | {BROWSER}
                and (cell.table > 0 or (cell.table == 0 and cell.value in _MARKERS.get(cell.title, ())))
                and min(cell.row, cell.x, cell.y) >= 0,
                "frame_bounds",
            )
            result.append(cell)
        return result
    except (TypeError, ValueError):
        raise EpisodeError("ward_oh_frame_packet") from None


_HEADERS = {
    "scope": {"scope"},
    "patient": {"patientcode", "patientid", "patientno", "patcode", "patid", "patientnumber"},
    "stay": {
        "admissionid",
        "admissionnumber",
        "admissionno",
        "admissioncode",
        "admno",
        "admid",
        "admcode",
        "admnumber",
        "inpatientno",
        "inpatientnumber",
        "ipno",
        "progressivenumber",
        "yearlyprogressive",
        "yprog",
        "yprogressive",
        "yearprogressive",
        "yearlyprog",
        "admissionnr",
        "admnr",
        "inpatientid",
        "ipnumber",
        "hospitalizationnumber",
        "registrationnumber",
    },
    "ward": {"ward", "wardcode", "wardname", "wardid", "currentward"},
    "admit": {"admissiondate", "admdate", "dateofadmission", "dateadm", "dateadmitted", "admittedon"},
    "discharge": {"dischargedate", "disdate", "dateofdischarge", "datedis", "datedischarged", "dischargedon"},
    "active": {"status", "admissionstatus", "admitted", "inpatient"},
}


def _field(label, detail):
    if label.startswith("history:"):
        if not detail:
            return None
        label = label.removeprefix("history:")
    key = re.sub("[^a-z]", "", label.lower().replace("n°", "no"))
    if detail and key == "admissionward":
        return "ward"
    if key in ("id", "code"):
        return "stay" if detail else "patient"
    if detail and key in ("no", "number"):
        return "stay"
    return next((k for k, names in _HEADERS.items() if key in names), None)


def table(cells, window, *, detail=False):
    grouped = {}
    for cell in cells:
        if (
            cell.window != window
            or not cell.table
            or cell.title == "selected"
            or not detail
            and cell.title.startswith("history:")
        ):
            continue
        rows = grouped.setdefault(cell.table, {})
        record, _ = rows.setdefault(cell.row, ({}, cell))
        key = _field(cell.title, detail)
        if key:
            check(key not in record or record[key] == cell.value, "conflicting_columns")
            record[key] = cell.value
            if key == "patient":
                rows[cell.row] = record, cell
    required = "stay" if detail else "patient"
    viable = [rows for rows in grouped.values() if any(required in r for r, _ in rows.values())]
    if not detail and len(viable) > 1:
        # An embedded history grid may also have a Code column. Keep the
        # patient list separate, even when both tables have numeric IDs.
        scoped = [rows for rows in viable if any("scope" in r for r, _ in rows.values())]
        if len(scoped) == 1:
            viable = scoped
    check(len(viable) == 1, "history_columns" if detail else "patient_columns")
    rows = viable[0]
    check(set(rows) == set(range(len(rows))), "partial_table")
    return [rows[i] for i in range(len(rows))]


def _number(code, kind):
    check(code and re.fullmatch("[0-9]+", code), "visible_" + kind)
    return code


def _day(value):
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        for clock in ("", " %H:%M", " %H:%M:%S"):
            try:
                return datetime.strptime(value, fmt + clock).date().isoformat()
            except ValueError:
                pass
    raise EpisodeError("ward_oh_visible_date")


def _in_hospital(record, day):
    # No future appointments or estimated discharges are seeded. The frozen
    # snapshot is authoritative even where a renderer omits time of day.
    evidence = []
    if "active" in record:
        status = record["active"].lower()
        check(
            status in {"admitted", "inpatient", "yes", "true", "1", "discharged", "no", "false", "0"},
            "visible_status",
        )
        evidence.append(status in {"admitted", "inpatient", "yes", "true", "1"})
    if "discharge" in record:
        stamp = record["discharge"]
        if stamp:
            check(_day(stamp) <= day, "future_discharge")
        evidence.append(not stamp)
    check(evidence and len(set(evidence)) == 1, "visible_discharge")
    return evidence[0]


def visible_answer(task, query, records):
    check(task in (ROSTER, ADMISSIONS) and records, "empty_history")
    seen, selected = set(), []
    for row in records:
        stay, patient = _number(row.get("stay"), "stay"), _number(row.get("patient"), "patient")
        check(stay not in seen, "duplicate_stay")
        seen.add(stay)
        ward = row.get("ward")
        check(ward and re.fullmatch("[A-Za-z0-9_-]+", ward), "visible_ward")
        if task == ROSTER:
            if _in_hospital(row, query["asof"][:10]) and ward == query["ward"]:
                selected.append({"stay": stay, "patient": patient})
        else:
            check(row.get("admit"), "visible_arrival")
            if query["start"][:10] <= _day(row["admit"]) < query["end"][:10]:
                selected.append((patient, ward))
    if task == ROSTER:
        check(len(selected) == len({e["patient"] for e in selected}) >= 2, "visible_roster")
        return dict(**query, entries=sorted(selected, key=lambda r: r["stay"]))
    counts = Counter(w for _, w in selected)
    check(len(counts) >= 2 and len({p for p, _ in selected}) < len(selected), "visible_readmission")
    return dict(**query, total=len(selected), by_ward=dict(counts))


def _browser_rows(frame, *, require_scope=False):
    # A cold chart can be visible in an unfiltered browser. Only follow
    # fully rendered matches of the common synthetic surname in that case.
    rows = table(frame, BROWSER)
    if require_scope or any("scope" in record for record, _ in rows):
        rows = [(record, anchor) for record, anchor in rows if record.get("scope") == "match"]
    return rows


def _search_field(controls):
    """Resolve one editable field, tolerating nested borders and labelled layouts."""
    controls = [c for c in controls if c.window == BROWSER]
    fields = [c for c in controls if c.kind == "field"]
    captions = [
        c
        for c in controls
        if c.kind in {"border", "label"}
        and re.sub("[^a-z]", "", c.label.lower())
        in {
            "searchkey",
            "search",
            "patientsearch",
            "searchpatient",
            "searchbyname",
            "searchstring",
            "searchcriteria",
            "filter",
            "filterpatients",
        }
    ]

    def labels(c, field):
        if c.kind == "border":
            return (
                c.x <= field.x + field.width // 2 < c.x + c.width
                and c.y <= field.y + field.height // 2 < c.y + c.height
            )
        same_line = abs(c.y + c.height / 2 - field.y - field.height / 2) <= 9
        return same_line and 0 <= field.x - (c.x + c.width) <= 36

    matches = [f for f in fields if any(labels(c, f) for c in captions)]
    if len(matches) == 1:
        return matches[0]
    # Some native layouts expose a single untitled filter above the patient list.
    # Require a visible table below it; never guess among unrelated fields.
    codes = [c for c in controls if c.kind == "code"]
    if (
        not captions
        and len(fields) == 1
        and codes
        and fields[0].y + fields[0].height <= min(c.y for c in codes)
    ):
        return fields[0]
    return None


def _button_key(c):
    return re.sub("[^a-z]", "", c.label.lower())


def _surface(frame, controls):
    """Bounded categories only. Never include arbitrary captions or cell contents."""
    cells = [c for c in frame if c.window == BROWSER]
    buttons = {_button_key(c) for c in controls if c.window == BROWSER and c.kind == "button"}
    keys = {_field(c.title, False) for c in cells if c.table}
    flags = [
        ("stay", "stay" in keys),
        ("ward", "ward" in keys),
        ("date", "admit" in keys),
        ("state", keys & {"active", "discharge"}),
        ("extra", len({c.table for c in cells if c.table}) > 1),
        ("sel", any(c.title == "selected" for c in cells)),
        ("tab", any(c.title == "tab" for c in cells)),
        ("off", any(c.title == "disabled" or c.value == "disabled" and c.title == "tab" for c in cells)),
        ("scroll", any(c.title == "layout" and c.value == "horizontal" for c in cells)),
        ("clip", any(c.title == "layout" and c.value == "clip" for c in cells)),
        ("view", buttons & {"view", "details", "show", "patientdetails", "viewpatient"}),
        ("adm", buttons & {"adm", "admit", "admission", "admissiondischarge"}),
        ("chart", buttons & {"chart", "patientchart", "patientcard", "medicalrecord"}),
        ("other", buttons - {"close", "cancel", "exit", "search", "reset", "refresh", "help"}),
    ]
    # Distinguish a populated Ward cell from the mere presence of a header.
    selected = {(c.table, c.row) for c in cells if c.title == "selected" and c.value == "highlight"}
    wards = [c for c in cells if (c.table, c.row) in selected and _field(c.title, False) == "ward"]
    if len(wards) == 1:
        flags.append(("filled" if wards[0].value else "empty", True))
    panels = {c.value for c in cells if c.table == 0 and c.title == "panel"}
    flags.extend((k, k in panels) for k in ("text", "rich", "list", "combo", "history"))
    flags.extend(
        [
            ("events", any(c.title.startswith("history:") for c in cells)),
            ("data", buttons & {"patientdata", "details", "patientinformation", "patientinfo", "info"}),
            ("find", buttons & {"searchpatient", "find", "findpatient", "browse", "list"}),
            ("timeline", buttons & {"patientdashboard", "dashboard", "insights", "timeline", "patientvisits"}),
            ("roster", buttons & {"admittedpatients", "admissionlist", "currentadmissions", "listpatients"}),
            ("filter", buttons & {"all", "allpatients", "showall", "admitted", "onlyadmitted", "inpatients"}),
            ("card", buttons & {"card", "patient", "patientdata", "medicalhistory", "clinicalhistory"}),
            ("print", buttons & {"print", "printcard", "report", "reports", "printpatientcard"}),
        ]
    )
    result = "_".join(flag for flag, yes in flags if yes) or "none"
    return result[:108].rstrip("_")


def _selected_ward(frame, patient, anchor):
    """Only a fully displayed, nonempty ward on the highlighted patient row."""
    if anchor is None:
        return None
    master = [c for c in frame if c.window == BROWSER and c.table == anchor.table]
    selected = {c.row for c in master if c.title == "selected" and c.value == "highlight"}
    if selected != {anchor.row}:
        return None
    row = [c for c in master if c.row == anchor.row]
    if {c.value for c in row if _field(c.title, False) == "patient"} != {patient}:
        return None
    wards = [c for c in row if _field(c.title, False) == "ward"]
    if len(wards) != 1 or not re.fullmatch("[A-Za-z0-9_-]+", wards[0].value):
        return None
    if wards[0].value.lower() in {"none", "unknown", "null", "na", "n-a", "discharged", "-"}:
        return None
    return wards[0]


def _embedded(frame, patient, anchor, task, *, asof=None):
    """Accept only a separate admission grid visibly linked to this selection."""
    if anchor is None:
        return None
    cells = [c for c in frame if c.window == BROWSER and c.table]
    selected = {
        c.row for c in cells if c.table == anchor.table and c.title == "selected" and c.value == "highlight"
    }
    current = {
        c.value
        for c in cells
        if c.table == anchor.table and c.row == anchor.row and _field(c.title, False) == "patient"
    }
    if current != {patient} or selected and selected != {anchor.row}:
        return None
    current_ward = _selected_ward(frame, patient, anchor) if task == ROSTER else None
    grids = {}
    for c in cells:
        if c.table != anchor.table and c.title != "selected":
            grids.setdefault(c.table, []).append(c)
    candidates = []
    for grid in grids.values():
        keys = {_field(c.title, True) for c in grid}
        required = {"admit"} if task == ADMISSIONS else {"discharge", "active"}
        if "stay" not in keys or not required & keys or ("ward" not in keys and not current_ward):
            continue
        # Only use an explicitly labelled admission ward for incidence.
        # It is not evidence of current occupancy after a ward change.
        if task == ROSTER:
            grid = [
                c
                for c in grid
                if re.sub("[^a-z]", "", c.title.lower().removeprefix("history:")) != "admissionward"
            ]
        rows = [r for r, _ in table(grid, BROWSER, detail=True)]
        if not all(
            r.get("patient") == patient or ("patient" not in r and selected == {anchor.row}) for r in rows
        ):
            continue
        explicit_stay = any(_field(c.title.removeprefix("history:"), False) == "stay" for c in grid)
        if current_ward and asof and explicit_stay:
            # A chart-level ward only belongs to the unique explicitly active
            # stay. Closed stays and admission counts require their own ward.
            active = [r for r in rows if r.get("active") and _in_hospital(r, asof[:10])]
            check(len(active) <= 1, "multiple_current")
            if active:
                check(
                    not active[0].get("ward") or active[0]["ward"] == current_ward.value,
                    "current_ward_conflict",
                )
                active[0]["ward"] = current_ward.value
        if all(r.get("stay") and r.get("ward") and r.keys() & required for r in rows):
            candidates.append([dict(r, patient=patient) for r in rows])
    check(len(candidates) <= 1, "ambiguous_grid")
    return candidates[0] if candidates else None


class Visible:
    def _frame(self):
        request, reply = self.session / "ward.request", self.session / "ward.response"
        try:
            reply.unlink(missing_ok=True)
            request.touch(mode=0o600)
            deadline = time.monotonic() + 3
            while not reply.is_file():
                if time.monotonic() > deadline:
                    raise EpisodeError("ward_oh_observer_timeout")
                time.sleep(0.04)
            packet = reply.read_text(encoding="ascii")
            reply.unlink()
            return decode(packet)
        except (OSError, UnicodeError):
            raise EpisodeError("ward_oh_observer_io") from None

    def _window(self, allowed):
        controls = self._view()
        windows = [c for c in controls if c.kind == "window" and c.window != "MainMenu"]
        targets = [c for c in windows if c.window in allowed]
        if (
            len(targets) == 1
            and targets[0].label
            and all(w.window in allowed | {BROWSER} for w in windows)
            and not any(c.kind == "password" for c in controls)
        ):
            return targets[0], controls
        return None

    def _click(self, window, item):
        x, y = self.xinput.window_origin(window.label)
        if isinstance(item, Cell):
            return {"type": "click", "x": x + item.x, "y": y + item.y}
        click = item.click()
        click["x"] += x - window.x
        click["y"] += y - window.y
        return click

    def _enter_list(self):
        self.act(self._button("Admission/Patient", "MainMenu").click())
        previous = None
        gate = "browser"

        def ready(*, searched):
            nonlocal previous, gate
            screen = self._window({BROWSER})
            if not screen:
                gate, previous = "browser", None
                return None
            window, controls = screen
            frame = self._frame()
            gate = "no_rendered_table" if not frame else "no_patient_column"
            rows = []
            if any(c.window == BROWSER and _field(c.title, False) == "patient" for c in frame):
                rows = _browser_rows(frame, require_scope=not searched)
                gate = "incomplete_search" if searched else "no_search_field"
            codes = [r.get("patient", "") for r, _ in rows]
            if len(set(codes)) == self._people and all(re.fullmatch("[0-9]+", v) for v in codes):
                candidate = ("list", rows)
            elif not searched and (field := _search_field(controls)) is not None:
                try:
                    candidate = ("search", self._click(window, field))
                except EpisodeError:
                    gate, previous = "search_origin", None
                    return None
            else:
                if not searched and sum(c.window == BROWSER and c.kind == "field" for c in controls) > 1:
                    gate = "ambiguous_search"
                previous = None
                return None
            if candidate == previous:
                return candidate
            gate, previous = "browser_layout", candidate
            return None

        # Swing may present the window before either the filter or table has
        # settled. Do not act on a transient position or partial population.
        target = self._wait(lambda: ready(searched=False), "ward_browser", seconds=10, required=False)
        check(target, gate)
        if target[0] == "search":
            self.act(target[1])
            self.act({"type": "press", "key": "Ctrl+a"})
            self.act({"type": "type", "text": "Censustest"})
            complete = self._wait(lambda: ready(searched=True), "ward_rows", seconds=8, required=False)
            check(complete, gate)
        self._scope_required = target[0] == "list"
        check(self._window({BROWSER}), "unexpected_modal")

    def _history(self, perform, patient, anchor=None):
        previous = None
        gate = "selection"

        def locate(*, opened):
            nonlocal previous, gate
            if opened and (modal := self._window(HISTORY)):
                dialog, controls = modal
                frame = self._frame()
                if not any(c.window == dialog.window and _field(c.title, True) == "stay" for c in frame):
                    gate, previous = "history_columns", None
                    return None
                return ("dialog", (dialog, controls, frame))
            screen = self._window({BROWSER})
            if not screen:
                gate, previous = "history_window" if opened else "selection", None
                return None
            window, controls = screen
            frame = self._frame()
            inline = _embedded(frame, patient, anchor, self.task, asof=self.query.get("asof"))
            if inline:
                current = ("inline", inline)
            else:
                buttons = [
                    b
                    for b in controls
                    if b.window == BROWSER and b.kind == "button" and _button_key(b) in _HISTORY_BUTTONS
                ]
                tabs = [
                    c
                    for c in frame
                    if c.window == BROWSER and c.table == 0 and c.title == "tab" and c.value == "history"
                ]
                choices = buttons + tabs
                # Try focusing the visible Ward cell once if no explicit
                # history action is available. Never invoke Admit,
                # Discharge, Edit, Transfer, generic buttons or another login.
                if (
                    not opened
                    and not choices
                    and not any(
                        c.title == "disabled" or (c.title == "tab" and c.value == "disabled") for c in frame
                    )
                ):
                    ward = _selected_ward(frame, patient, anchor)
                    if ward and (ward.x, ward.y) != (anchor.x, anchor.y):
                        choices = [ward]
                if opened or len(choices) != 1:
                    reason = "pending" if opened else "ambiguous" if choices else "missing"
                    gate, previous = "history_" + reason + "_" + _surface(frame, controls), None
                    return None
                current = ("action", self._click(window, choices[0]))
            if previous == current:
                return current
            gate, previous = "history_layout", current
            return None

        route = self._wait(lambda: locate(opened=False), "ward_path", seconds=4, required=False)
        check(route, gate)
        if route[0] == "action":
            perform(route[1])
            route = self._wait(lambda: locate(opened=True), "ward_history", seconds=6, required=False)
            check(route, gate)
        if route[0] == "inline":
            return route[1]
        window, controls, frame = route[1]
        history = []
        for row, _ in table(frame, window.window, detail=True):
            check(row.get("patient", patient) == patient, "history_patient")
            history.append(dict(row, patient=patient))
        back = [
            c
            for c in controls
            if c.window == window.window and c.kind == "button" and c.label in {"Close", "Cancel"}
        ]
        check(len(back) == 1, "history_exit")
        perform(self._click(window, back[0]))
        check(self._wait(lambda: self._window({BROWSER}), "ward_return", seconds=6, required=False), "return")
        return history

    def reference(self, perform):
        check(self._ready and self._window({BROWSER}), "reference_start")
        scoped = getattr(self, "_scope_required", False)
        original = [r for r, _ in _browser_rows(self._frame(), require_scope=scoped)]
        patients = [_number(r.get("patient"), "patient") for r in original]
        check(len(set(patients)) == self._people, "partial_population")
        direct = all(r.get("stay") and r.get("ward") for r in original)
        if self.task == ADMISSIONS:
            direct = direct and all(r.get("admit") for r in original) and len(set(patients)) < len(patients)
        else:
            direct = direct and all(r.keys() & {"active", "discharge"} for r in original)
        check(direct or len(set(patients)) == len(patients), "ambiguous_history")
        records = []
        for i, patient in enumerate(patients):
            screen = self._window({BROWSER})
            check(screen, "browser_lost")
            current = _browser_rows(self._frame(), require_scope=scoped)
            check([r for r, _ in current] == original, "unstable_list")
            perform(self._click(screen[0], current[i][1]))
            check(self._window({BROWSER}), "unexpected_modal")
            if direct:
                records.append(original[i])
            else:
                records.extend(self._history(perform, patient, current[i][1]))
        if not direct or self.task == ADMISSIONS:
            check(len(records) == self._stays, "partial_history")
        return visible_answer(self.task, self.query, records)
