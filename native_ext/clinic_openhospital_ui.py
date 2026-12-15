"""Trusted reference. Only rendered Swing fields and ordinary X11 actions enter here."""

from __future__ import annotations

import base64
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from pilot import openhospital_identity as identity
from pilot.runner import EpisodeError

from .clinic_openhospital_data import COUNTS, LINK, check


@dataclass(frozen=True)
class Cell:
    window: str
    kind: str
    table: int
    row: int
    title: str
    text: str
    x: int
    y: int
    width: int
    height: int


def decode(payload):
    def word(arg):
        return base64.b64decode(arg, validate=True).decode("utf-8").strip()

    try:
        cells = []
        for line in payload.splitlines():
            w, k, t, i, name, value, x, y, width, height = line.split("\t")
            item = Cell(
                w, k, int(t), int(i), word(name), word(value), int(x), int(y), int(width), int(height)
            )
            check(
                k in {"cell", "text", "field", "selection", "label", "scroll"}
                and min(item.width, item.height) > 0
                and min(item.table, item.row, item.x, item.y) >= 0,
                "observer_geometry",
            )
            cells.append(item)
        return cells
    except (TypeError, ValueError):
        raise EpisodeError("opd_observer_packet") from None


def _key(text):
    return re.sub("[^a-z]", "", text.lower())


def local_day(text):
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        for suffix in ("", " %H:%M", " %H:%M:%S"):
            try:
                return datetime.strptime(text, fmt + suffix).date().isoformat()
            except ValueError:
                pass
    raise EpisodeError("opd_visible_date_format")


_BROWSER = {"OpdBrowser", "OPDBrowser"}
_EDIT = {"OpdEdit", "OPDEdit", "OpdEditExtended", "OpdEditPat"}
_MAIN = "MainMenu"


def opd_button(controls):
    choices = [
        c
        for c in controls
        if c.window == _MAIN
        and c.kind == "button"
        and _key(c.label) in {"opd", "outpatient", "outpatients", "outpatientdepartment"}
    ]
    return choices[0] if len(choices) == 1 else None


def _put(record, title, value, master):
    if not value:
        return
    key = _key(title)
    if key in {"id", "code"}:
        key = "patientcode" if master else "opdid"
    if key in {"opdid", "opdcode", "visitid", "visitcode", "encounterid", "encountercode"}:
        field = "visit"
    elif key in {"patientid", "patientcode", "patientno", "patid", "patcode"}:
        field = "master" if master else "patient"
    elif key in {"patient", "patientname", "name", "fullname"}:
        code = re.search(r"(?i)\b(?:code|patient id)\s*[:#]\s*([0-9]+)\b", value)
        if code:
            _put(record, "Patient Code", code[1], master)
            value = (value[: code.start()] + value[code.end() :]).strip(" ()")
        if not value:
            return
        field = "name"
    elif key in {"firstname", "surname", "secondname"}:
        field = "first" if key == "firstname" else "last"
    elif key in {"date", "opddate", "visitdate", "datetime", "dateandtime", "opddatetime"} and not master:
        field, value = "date", local_day(value)
    elif key in {"birthdate", "dob", "dateofbirth"} and master:
        field, value = "dob", local_day(value)
    elif key in {"ward", "wardname", "department", "departmentname", "clinic", "specialty"}:
        field = "department"
    elif key in {"active", "enabled"}:
        check(value.lower() in {"1", "yes", "true", "0", "no", "false"}, "active_flag")
        field, value = "active", value.lower() in {"1", "yes", "true"}
    else:
        # In particular, never interpret the displayed annual sequence as the visit ID.
        return
    if field in {"visit", "patient", "master"}:
        check(re.fullmatch("[0-9]+", value), "identifier")
    check(record.get(field, value) == value, "conflict_" + field)
    record[field] = value


def rows(cells, window):
    master = window == identity.VIEW
    tables = {}
    for c in cells:
        if c.window != window or c.kind != "cell":
            continue
        fields, _ = tables.setdefault(c.table, {}).setdefault(c.row, ({}, c))
        _put(fields, c.title, c.text, master)
        if fields.get("first") and fields.get("last"):
            _put(fields, "Name", fields["first"] + " " + fields["last"], master)
    keys = {"master", "name"} if master else {"visit", "date", "patient", "department"}
    viable = [t for t, rs in tables.items() if any(fields.keys() & keys for fields, _ in rs.values())]
    check(len(viable) < 2, "ambiguous_roster")
    if not viable:
        return []
    check(
        not any(c.window == window and c.kind == "scroll" and c.table == viable[0] for c in cells),
        "partial_roster",
    )
    selected = tables[viable[0]]
    if not master:
        check(set(selected) == set(range(len(selected))), "partial_roster")
    return [selected[i] for i in sorted(selected)]


def eligible(task, query, visible):
    records = []
    for row in visible:
        if not row.get("active", True):
            continue
        check(row.get("date"), "missing_date")
        if row["date"] != query["day"]:
            continue
        check(row.get("visit"), "missing_visit")
        if task == LINK and row["visit"] != query["target"]:
            continue
        check(row.get("patient"), "missing_patient")
        if task == COUNTS:
            check(row.get("department"), "missing_department")
        records.append(row)
    check(records, "day_or_target_unseen")
    check(len(records) == len({r["visit"] for r in records}), "duplicate_visit")
    return records


def namesakes(visit, masters):
    active = [r for r in masters if r.get("active", True)]
    linked = [r for r in active if r.get("master") == visit["patient"]]
    check(len(linked) == 1 and linked[0].get("name"), "linked_chart")
    pair = [r for r in active if r.get("name") == linked[0]["name"]]
    check(
        len(pair) == 2 and all(r.get("master") for r in pair) and len({r["master"] for r in pair}) == 2,
        "namesake_pair",
    )
    return pair


def visible_answer(task, query, visible, masters=()):
    selected = eligible(task, query, visible)
    if task == COUNTS:
        return {
            "date": query["day"],
            "by_department": dict(Counter(r["department"] for r in selected)),
            "total": len(selected),
            "people": len({r["patient"] for r in selected}),
        }
    visit = selected[0]
    pair = namesakes(visit, masters)
    matching = [r["master"] for r in pair if r.get("dob") == query["dob"]]
    check(len(matching) == 1 and all(r.get("dob") for r in pair), "master_birthdate")
    return {
        "visit": visit["visit"],
        "patient": visit["patient"],
        "master": matching[0],
        "same": visit["patient"] == matching[0],
    }


class Visible:
    def _frame(self):
        request, reply = self.session / "opd.request", self.session / "opd.response"
        reply.unlink(missing_ok=True)
        request.touch(mode=0o600)
        limit = time.monotonic() + 3
        while not reply.is_file():
            if time.monotonic() > limit:
                raise EpisodeError("opd_observer_timeout")
            time.sleep(0.04)
        try:
            return decode(reply.read_text(encoding="ascii"))
        finally:
            reply.unlink(missing_ok=True)

    def _window(self, allowed, background):
        controls = self._view()
        windows = [c.window for c in controls if c.kind == "window"]
        found = [w for w in windows if w in allowed]
        if (
            len(found) == 1
            and set(windows) <= allowed | background
            and not any(c.kind == "password" for c in controls)
        ):
            return found[0]
        return None

    def _main(self):
        check(self._window({_MAIN}, set()), "main_window")
        controls = self._view()
        charts = [c for c in controls if c.kind == "button" and c.label == "Admission/Patient"]
        check(opd_button(controls) and len(charts) == int(self.task == LINK), "menu_scope")

    def _await(self, condition, gate):
        value = self._wait(condition, "opd_" + gate, seconds=8, required=False)
        check(value, gate)
        return value

    def _click(self, perform, control, controls=None):
        if controls is None:
            controls = self._view()
        matches = [c for c in controls if c.window == control.window and c.kind == "window"]
        check(len(matches) == 1 and matches[0].label, "window_title")
        w = matches[0]
        try:
            origin = self.xinput.window_origin(w.label)
        except EpisodeError:
            raise EpisodeError("opd_window_origin") from None
        # Cells are window relative. The original geometry probe also uses
        # relative coordinates specifically for the PatientInsert dialog.
        relative = isinstance(control, Cell) or control.window == "PatientInsert"
        dx, dy = (0, 0) if relative else (w.x, w.y)
        x, y = control.x + control.width // 2 - dx, control.y + control.height // 2 - dy
        check(0 <= x < w.width and 0 <= y < w.height, "control_bounds")
        perform({"type": "click", "x": origin[0] + x, "y": origin[1] + y})

    def _press(self, perform, window, choices, gate):
        controls = self._view()
        for label in choices:
            found = [
                c for c in controls if c.window == window and c.kind == "button" and c.label.lower() == label
            ]
            if found:
                check(len(found) == 1, gate)
                self._click(perform, found[0], controls)
                return
        raise EpisodeError("opd_" + gate)

    def _search(self, perform, window):
        fields = [c for c in self._frame() if c.window == window and c.kind == "field"]
        start = [c for c in fields if _key(c.title) in {"from", "fromdate", "datefrom", "startdate"}]
        end = [c for c in fields if _key(c.title) in {"to", "todate", "dateto", "enddate"}]
        if len(start) == len(end) == 1:
            dates = [start[0], end[0]]
        else:
            dates = sorted(
                (c for c in fields if re.fullmatch(r"\d{2}/\d{2}/\d{4}", c.text)), key=lambda c: (c.y, c.x)
            )
            check(len(dates) == 2, "date_filters")
        for item, offset in zip(dates, (-1, 1)):
            d = date.fromisoformat(self.query["day"]) + timedelta(days=offset)
            self._click(perform, item)
            perform({"type": "press", "key": "Ctrl+a"})
            perform({"type": "type", "text": d.strftime("%d/%m/%Y")})
            perform({"type": "press", "key": "Tab"})
        self._press(perform, window, ("search", "find", "filter", "refresh", "apply"), "search")

    def _detail(self, perform, browser, row):
        master = browser == identity.VIEW
        dialogs = {"PatientInsert"} if master else _EDIT
        self._press(perform, browser, ("view", "edit"), "detail_button")
        dialog = self._await(lambda: self._window(dialogs, {browser, _MAIN}), "detail_dialog")
        result = row.copy()
        for c in self._frame():
            if c.window != dialog:
                continue
            if c.kind in {"field", "text", "selection"}:
                _put(result, c.title, c.text, master)
            elif c.kind == "label" and ":" in c.text:
                title, value = c.text.split(":", 1)
                _put(result, title, value.strip(), master)
        self._press(perform, dialog, ("cancel", "close"), "cancel")
        self._await(lambda: self._window({browser}, {_MAIN}), "return_to_list")
        return result

    def _read_visits(self, perform, browser):
        current = rows(self._frame(), browser)
        if not current or (
            all(r.get("date") for r, _ in current)
            and not any(r["date"] == self.query["day"] for r, _ in current)
        ):
            self._search(perform, browser)
            current = self._await(lambda: rows(self._frame(), browser), "empty_list")
        visible = []
        for index, (row, _) in enumerate(current):
            if not row.get("active", True) or row.get("date", self.query["day"]) != self.query["day"]:
                continue
            if self.task == LINK and row.get("visit", self.query["target"]) != self.query["target"]:
                continue
            fresh = rows(self._frame(), browser)
            check([r for r, _ in fresh] == [r for r, _ in current], "roster_changed")
            self._click(perform, fresh[index][1])
            check(self._window({browser}, {_MAIN}), "unexpected_modal")
            needed = {"visit", "date", "patient"}
            if self.task == COUNTS:
                needed.add("department")
            if not needed <= row.keys():
                row = self._detail(perform, browser, row)
            visible.append(row)
        return visible

    def _read_charts(self, perform, browser, visit):
        self._press(perform, browser, ("close", "exit"), "close_browser")
        self._await(lambda: self._window({_MAIN}, set()), "return_main")
        self._press(perform, _MAIN, ("admission/patient",), "patient_menu")
        self._await(lambda: self._window({identity.VIEW}, {_MAIN}), "master_list")
        roster = self._await(lambda: rows(self._frame(), identity.VIEW), "empty_charts")
        pair = namesakes(visit, [r for r, _ in roster])
        charts = []
        for record in pair:
            fresh = rows(self._frame(), identity.VIEW)
            candidates = [c for r, c in fresh if r == record]
            check(len(candidates) == 1, "chart_changed")
            self._click(perform, candidates[0])
            check(self._window({identity.VIEW}, {_MAIN}), "chart_modal")
            if not record.get("dob"):
                record = self._detail(perform, identity.VIEW, record)
            charts.append(record)
        return charts

    def reference(self, perform):
        check(self._ready, "not_ready")
        self._main()
        controls = self._view()
        button = opd_button(controls)
        check(button, "opd_menu")
        self._click(perform, button, controls)
        browser = self._await(lambda: self._window(_BROWSER, {_MAIN}), "browser")
        visits = self._read_visits(perform, browser)
        charts = []
        if self.task == LINK:
            visit = eligible(self.task, self.query, visits)[0]
            charts = self._read_charts(perform, browser, visit)
        return visible_answer(self.task, self.query, visits, charts)
