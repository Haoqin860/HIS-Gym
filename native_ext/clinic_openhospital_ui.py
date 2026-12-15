"""Trusted reference. Only rendered Swing fields and ordinary X11 actions enter here."""

from __future__ import annotations

import base64
import re
import time
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, replace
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
                k
                in {
                    "cell",
                    "text",
                    "field",
                    "selection",
                    "label",
                    "scroll",
                    "blocked",
                    "opdpeer",
                    "agecaption",
                    "dobcaption",
                    "datecandidate",
                    "filter",
                    "focused",
                }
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
_EDIT = {
    "OpdEdit",
    "OPDEdit",
    "OpdEditExtended",
    "OpdEditPat",
    "OpdEditPatExtended",
    "OpdView",
    "OPDView",
    "OpdEditPatient",
}
_MAIN = "MainMenu"


def _master_fields(cells):
    """Pair only a complete displayed date with an explicit birth caption.

    PatientInsert can place the two widgets in separate Swing containers.
    The original GUI contact reader uses the same nine-pixel row tolerance.
    Age, an isolated date, or multiple adjacent dates cannot establish DOB.
    """
    fields = [c for c in cells if c.kind in {"field", "text", "selection"} and c.text]
    if any(_key(c.title) in {"birthdate", "dateofbirth", "dob"} for c in fields):
        return fields, None
    captions = [c for c in cells if c.kind == "dobcaption"]
    dates = [c for c in cells if c.kind == "datecandidate" and c.text]
    if not captions:
        if dates:
            return [], "master_dob_unlabelled"
        if any(c.kind == "agecaption" for c in cells):
            return [], "master_age_only"
        return [], "master_dob_unseen" if cells else "master_no_visible_controls"
    if len(captions) != 1:
        return [], "master_dob_ambiguous"
    caption = captions[0]
    matches = [
        d
        for d in dates
        if -4 <= d.x - (caption.x + caption.width) <= 64
        and abs(d.y + d.height / 2 - caption.y - caption.height / 2) <= 9
    ]
    if len(matches) != 1:
        return [], "master_dob_ambiguous" if matches else "master_dob_no_value"
    return [*fields, replace(matches[0], kind="text", title="Birth Date")], None


def _extended_profile(payload):
    """Read only the two required values from the pinned visible-profile agent."""
    fields, seen = {}, set()
    try:
        for line in payload.splitlines():
            key, encoded = line.split("\t", 1)
            check(key in identity.PROFILE_FIELDS and key not in seen, "extended_profile_schema")
            seen.add(key)
            if key in {"code", "birthDate"}:
                fields[key] = base64.b64decode(encoded, validate=True).decode("ascii").strip()
    except (TypeError, ValueError):
        raise EpisodeError("opd_extended_profile_packet") from None
    if not fields.get("code") or not fields.get("birthDate"):
        return None
    check(re.fullmatch("[0-9]+", fields["code"]), "extended_profile_code")
    check(re.fullmatch(r"\d{2}/\d{2}/\d{4}", fields["birthDate"]), "extended_profile_dob")
    return {"master": fields["code"], "dob": local_day(fields["birthDate"])}


def _dialog_gate(controls, browser):
    """Convert only visible window categories to constant diagnostics."""
    windows = [c.window for c in controls if c.kind == "window" and c.window not in {browser, _MAIN}]
    if any(c.kind == "password" for c in controls):
        return "visit_login"
    if not windows:
        return "visit_browser_only"
    if len(windows) > 1:
        return "visit_multiple_dialogs"
    if windows[0] in {"JDialog", "Dialog", "JOptionPane"}:
        labels = [c.label.casefold() for c in controls if c.window == windows[0] and c.kind == "label"]
        for marker, category in (
            ("not authorized", "denied"),
            ("access denied", "denied"),
            ("permission", "denied"),
            ("select a row", "selection"),
            ("select a visit", "selection"),
            ("no selection", "selection"),
            ("locked", "locked"),
            ("inactive", "inactive"),
        ):
            if any(marker in text for text in labels):
                return "visit_notice_" + category
        return "visit_notice"
    if windows[0].lower().startswith("opd"):
        return "visit_unknown_opd_dialog"
    return "visit_other_dialog"


def _filter_option(cells, browser):
    options = [
        c
        for c in cells
        if c.window == browser
        and c.kind == "filter"
        and re.fullmatch(
            r"(?:active only|only active|show active only|include inactive|include disabled)"
            r"(?: visits| records)?",
            c.title.lower(),
        )
    ]
    if not options:
        return None
    check(len(options) == 1 and options[0].text in {"true", "false"}, "active_filter_ambiguous")
    return options[0]


def _active_only(cells, browser):
    control = _filter_option(cells, browser)
    if not control:
        return False
    return (control.text == "true") != control.title.lower().startswith("include")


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
    key = _key(title)
    status = re.fullmatch("(?:opd|visit)?(active|enabled|inactive|disabled|status)", key)
    if status and not master:
        state = value.casefold()
        if status[1] == "status":
            check(state in {"active", "enabled", "inactive", "disabled"}, "unknown_visit_status")
            flag = state in {"active", "enabled"}
        else:
            check(state in {"1", "yes", "true", "0", "no", "false"}, "active_flag")
            flag = (state in {"1", "yes", "true"}) != (status[1] in {"inactive", "disabled"})
        check(record.get("active", flag) == flag, "conflict_active")
        record["active"] = flag
        return
    if not value:
        return
    if key in {"id", "code"}:
        key = "patientcode" if master else "opdid"
    if key in {"opdid", "opdcode", "visitid", "visitcode", "encounterid", "encountercode"}:
        field = "visit"
    elif key in {"patientid", "patientcode", "patientno", "patientnumber", "patid", "patcode"}:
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
        check(c.window != window or c.kind != "blocked", "status_clipped")
        if c.window != window or c.kind != "cell":
            continue
        group = tables.setdefault(c.table, {})
        fields, anchor = group.setdefault(c.row, ({}, None))
        _put(fields, c.title, c.text, master)
        # Do not click a checkbox or status cell merely to select a record.
        if (
            c.text
            and not re.fullmatch("(?:opd|visit)?(active|enabled|inactive|disabled|status)", _key(c.title))
            and (
                anchor is None
                or _key(c.title) in {"id", "code", "patientcode", "patientid", "opdid", "visitid"}
            )
        ):
            group[c.row] = fields, c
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
    check(all(anchor for _, anchor in selected.values()), "unselectable_row")
    if not master:
        check(set(selected) == set(range(len(selected))), "partial_roster")
    return [selected[i] for i in sorted(selected)]


def eligible(task, query, visible):
    records = []
    for row in visible:
        if row.get("active") is False:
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
            check(row.get("active") is True, "visit_status_unseen")
        records.append(row)
    check(records, "target_unseen" if task == LINK else "day_unseen")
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
    def _extended_frame(self):
        check(self.task == LINK, "extended_profile_scope")
        request = self.session / "swing.profile.request"
        reply = self.session / "swing.profile"
        try:
            reply.unlink(missing_ok=True)
            request.touch(mode=0o600)
            until = time.monotonic() + 2
            while not reply.is_file():
                if time.monotonic() >= until:
                    return None
                time.sleep(0.04)
            return _extended_profile(reply.read_text(encoding="ascii"))
        except (OSError, UnicodeError):
            raise EpisodeError("opd_extended_profile_io") from None
        finally:
            reply.unlink(missing_ok=True)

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

    def _position(self, control, controls):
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
        relative = isinstance(control, Cell) or control.window in {"PatientInsert", identity.EDITOR}
        dx, dy = (0, 0) if relative else (w.x, w.y)
        x, y = control.x + control.width // 2 - dx, control.y + control.height // 2 - dy
        check(0 <= x < w.width and 0 <= y < w.height, "control_bounds")
        return {"type": "click", "x": origin[0] + x, "y": origin[1] + y}

    def _click(self, perform, control, controls=None):
        perform(self._position(control, controls))

    def _press(self, perform, window, choices, gate):
        controls = self._view()
        for label in choices:
            found = [
                c for c in controls if c.window == window and c.kind == "button" and c.label.lower() == label
            ]
            if found:
                check(len(found) == 1, gate)
                if window in _BROWSER and label in {"view", "edit"}:
                    # Let Swing handle pointer entry before pressing, and
                    # re-resolve against the current native X11 origin.
                    action = self._position(found[0], controls)
                    perform({**action, "type": "move"})
                    controls = self._view()
                    check(
                        found[0] in controls
                        and self._position(found[0], controls) == action
                        and all(c.window in {window, _MAIN} for c in controls if c.kind == "window"),
                        "visit_button_moved",
                    )
                    perform(action)
                    return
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

    def _visit_dialog(self, browser, perform=None, row=None):
        # Some builds give the OPD detail dialog a different class name.
        # Accept a variant only if the active peer is in the native OPD GUI
        # package and an actual Cancel/Close action is visible in that peer.
        def opened():
            known = self._window(_EDIT, {browser, _MAIN})
            if known:
                return known
            controls = self._view()
            extra = [c.window for c in controls if c.kind == "window" and c.window not in {browser, _MAIN}]
            if len(extra) != 1 or any(c.kind == "password" for c in controls):
                return None
            window = extra[0]
            if not re.fullmatch(r"(?i)opd(?:edit|view|detail)[a-z]*", window):
                return None
            if not any(
                c.window == window and c.kind == "button" and c.label.lower() in {"cancel", "close"}
                for c in controls
            ):
                return None
            if any(c.kind == "opdpeer" and c.window == window for c in self._frame()):
                return window
            return None

        result = self._wait(opened, "opd_visit_dialog", seconds=12, required=False)
        if (
            not result
            and self.task == COUNTS
            and perform is not None
            and row
            and row.get("visit")
            and self._window({browser}, {_MAIN}) == browser
        ):
            # A lost mouse release can leave the enabled detail button focused.
            # Retry only the visibly focused View/Edit button once. No Enter,
            # no generic confirmation, no fallback to a different permission.
            frame = self._frame()
            focus = [
                c
                for c in frame
                if c.window == browser and c.kind == "focused" and c.title.lower() in {"view", "edit"}
            ]
            if len(focus) == 1:
                available = [r for r, _ in rows(frame, browser) if r.get("visit") == row["visit"]]
                check(available == [row], "visit_retry_row_changed")
                controls = self._view()
                buttons = [
                    c
                    for c in controls
                    if c.window == browser and c.kind == "button" and c.label.lower() in {"view", "edit"}
                ]
                check(
                    len(buttons) == 1
                    and buttons[0].label == focus[0].title
                    and self._position(buttons[0], controls) == self._position(focus[0], controls)
                    and self._window({browser}, {_MAIN}) == browser,
                    "visit_retry_focus",
                )
                perform({"type": "press", "key": "Space"})
                result = self._wait(opened, "opd_visit_retry", seconds=8, required=False)
                if not result:
                    reason = _dialog_gate(self._view(), browser)
                    if reason == "visit_browser_only":
                        missing = [
                            field for field in ("visit", "date", "patient", "department", "active")
                            if field not in row
                        ]
                        reason += "_" + ("_".join(missing) if missing else "full")
                        reason += "_view" if focus[0].title.lower() == "view" else "_edit"
                    raise EpisodeError("opd_retry_" + reason)
        if not result:
            raise EpisodeError("opd_" + _dialog_gate(self._view(), browser))
        return result

    def _detail(self, perform, browser, row):
        master = browser == identity.VIEW
        section = "master" if master else "visit"
        self._press(perform, browser, ("view", "edit"), section + "_detail_button")
        dialog = (
            self._await(lambda: self._window({identity.EDITOR}, {browser, _MAIN}), "master_extended_dialog")
            if master
            else self._visit_dialog(browser, perform, row)
        )

        # The native peer may show before its controls finish laying out.
        def populated():
            fields = [c for c in self._frame() if c.window == dialog]
            return [c for c in fields if c.text]

        result = row.copy()
        try:
            if master:
                check(dialog == identity.EDITOR and self.task == LINK, "extended_profile_scope")
                profile = self._await(self._extended_frame, "master_extended_fields")
                check(profile["master"] == row.get("master"), "conflict_master")
                check(row.get("dob", profile["dob"]) == profile["dob"], "conflict_dob")
                return {**row, **profile}
            frame = self._wait(populated, "opd_detail_fields", seconds=8, required=False)
            if not frame:
                raise EpisodeError("opd_visit_detail_empty")
            for c in frame:
                if c.kind in {"field", "text", "selection"}:
                    _put(result, c.title, c.text, master)
                elif c.kind == "label" and ":" in c.text:
                    title, value = c.text.split(":", 1)
                    _put(result, title, value.strip(), master)
        finally:
            # Cancel even when a value was clipped or disagreed with the list.
            # Never send an action behind an unexpected modal.
            if self._window({dialog}, {browser, _MAIN}) == dialog:
                self._press(perform, dialog, ("cancel", "close"), section + "_cancel")
                self._await(lambda: self._window({browser}, {_MAIN}), section + "_return_to_list")
            else:
                raise EpisodeError("opd_" + section + "_dialog_changed")
        return result

    def _active_filter(self, perform, browser, frame):
        """Use an explicit OPD list filter if rendered; never toggle a row field."""
        control = _filter_option(frame, browser)
        if not control or _active_only(frame, browser):
            return frame
        self._click(perform, control)

        def confirmed():
            fresh = self._frame()
            option = _filter_option(fresh, browser)
            if option and option.title == control.title and _active_only(fresh, browser):
                return fresh
            return None

        return self._await(confirmed, "active_filter_unconfirmed")

    def _read_visits(self, perform, browser):
        self._used_range = False
        self._used_detail = False
        initial = self._frame()
        if self.task == COUNTS:
            initial = self._active_filter(perform, browser, initial)
        current = rows(initial, browser)
        if not current or (
            all(r.get("date") for r, _ in current)
            and not any(r["date"] == self.query["day"] for r, _ in current)
        ):
            self._used_range = True
            self._search(perform, browser)

            def ranged():
                refreshed = rows(self._frame(), browser)
                if any(v.get("date", self.query["day"]) == self.query["day"] for v, _ in refreshed):
                    return refreshed
                return None

            current = self._await(ranged, "empty_list")
        visible = []
        for index, (row, _) in enumerate(current):
            if row.get("active") is False or row.get("date", self.query["day"]) != self.query["day"]:
                continue
            if self.task == LINK and row.get("visit", self.query["target"]) != self.query["target"]:
                continue

            def refreshed():
                frame = self._frame()
                fresh = rows(frame, browser)
                return (frame, fresh) if fresh else None

            frame, fresh = self._await(refreshed, "visit_refresh")
            check([r for r, _ in fresh] == [r for r, _ in current], "roster_changed")
            self._click(perform, fresh[index][1])
            check(self._window({browser}, {_MAIN}), "unexpected_modal")
            needed = {"visit", "date", "patient"}
            if self.task == COUNTS:
                needed.add("department")
                if "active" not in row and _active_only(frame, browser):
                    row = {**row, "active": True}
            # Only a visible status or the native list's own filtering can
            # exclude a visit. Never use sequence, code, time, or SQL for this.
            inspect_status = (
                self.task == COUNTS
                and "active" not in row
                and not _active_only(frame, browser)
                and any(
                    c.window == browser and c.kind == "button" and c.label.lower() in {"view", "edit"}
                    for c in self._view()
                )
            )
            if not needed <= row.keys() or inspect_status:
                self._used_detail = True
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
        wanted = {r["master"]: r for r in pair}
        for record in pair:
            # Cancel may leave only the selected chart in the browser. Bind
            # every action to the original pair, never an old row position.
            def locate(expected=record):
                fresh = rows(self._frame(), identity.VIEW)
                for current, _ in fresh:
                    before = wanted.get(current.get("master"))
                    if before:
                        check(
                            all(current[k] == before[k] for k in current.keys() & before.keys()),
                            "chart_conflict",
                        )
                candidates = [c for r, c in fresh if r == expected]
                check(len(candidates) <= 1, "chart_duplicate")
                if not candidates or any(sum(old == r for r, _ in fresh) != 1 for old in pair):
                    return None
                check(
                    all(
                        not r.get("active", True)
                        or r.get("name") != expected["name"]
                        or r.get("master") in wanted
                        for r, _ in fresh
                    ),
                    "chart_extra_namesake",
                )
                return candidates[0]

            target = self._wait(locate, "opd_chart_redraw", seconds=4, required=False)
            if not target and charts:
                check(self._window({identity.VIEW}, {_MAIN}), "chart_reopen_modal")
                self._press(perform, identity.VIEW, ("close", "exit"), "chart_reopen_close")
                self._await(lambda: self._window({_MAIN}, set()), "chart_reopen_main")
                self._press(perform, _MAIN, ("admission/patient",), "chart_reopen_menu")
                self._await(lambda: self._window({identity.VIEW}, {_MAIN}), "chart_reopen_list")
                target = self._await(locate, "chart_pair_after_reopen")
            check(target, "chart_pair_initial")
            self._click(perform, target)
            check(self._window({identity.VIEW}, {_MAIN}), "chart_modal")
            charts.append(self._detail(perform, identity.VIEW, record))
        return charts

    def _visit_path(self):
        return ("range" if self._used_range else "default") + ("_detail" if self._used_detail else "_list")

    def reference(self, perform):
        check(self._ready, "not_ready")
        self._reference_projection = None
        self._main()
        controls = self._view()
        button = opd_button(controls)
        check(button, "opd_menu")
        self._click(perform, button, controls)
        browser = self._await(lambda: self._window(_BROWSER, {_MAIN}), "browser")
        visits = self._read_visits(perform, browser)
        charts = []
        if self.task == LINK:
            try:
                visit = eligible(self.task, self.query, visits)[0]
            except EpisodeError as exc:
                if str(exc) == "opd_target_unseen":
                    raise EpisodeError("opd_target_unseen_" + self._visit_path()) from None
                raise
            charts = self._read_charts(perform, browser, visit)
        answer = visible_answer(self.task, self.query, visits, charts)
        # Only the post-rollout verifier consumes this private copy. No action
        # selection or observation has access to its SQL comparison.
        self._reference_projection = deepcopy(answer)
        self._status_visible = all("active" in r for r in visits)
        return answer
