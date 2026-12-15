"""Trusted reference. Only rendered Swing fields and ordinary X11 actions enter here."""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import re
import time

from pilot.runner import EpisodeError

from .lab_openhospital_data import RESULT, check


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

    def click(self, origin):
        return {"type": "click", "x": origin[0] + self.x + self.width // 2,
                "y": origin[1] + self.y + self.height // 2}


def decode(payload):
    def word(arg):
        return base64.b64decode(arg, validate=True).decode("utf-8").strip()

    try:
        cells = []
        for line in payload.splitlines():
            w, k, t, i, name, value, x, y, width, height = line.split("\t")
            cells.append(Cell(w, k, int(t), int(i), word(name), word(value),
                              int(x), int(y), int(width), int(height)))
        return cells
    except (TypeError, ValueError):
        raise EpisodeError("lab_observer_packet") from None


_NAMES = {
    "report": {"id", "code", "labid", "labcode", "laboratorycode", "laboratoryid",
               "reportid", "reportcode", "reportno", "labno", "registrationnumber"},
    "patient": {"patientid", "patientcode", "patientno", "patcode", "patid"},
    "date": {"date", "labdate", "examdate", "datetime", "dateandtime", "laboratorydate"},
    "test": {"exam", "examname", "examination", "test", "testname", "examdescription"},
    "specimen": {"material", "sample", "specimen"},
    "result": {"result", "results", "value", "examresult"},
    "unit": {"unit", "units", "uom"},
    "status": {"status", "state"},
    "active": {"active", "enabled"},
}


def _key(text):
    return re.sub("[^a-z]", "", text.lower())


def _put(record, name, value):
    if not value:
        return
    key = _key(name)
    if key in {"patient", "patientname"}:
        # No inference from names or table ordering. Only an explicit native code.
        match = re.search(r"(?i)\b(?:code|patient id)\s*[:#]\s*([0-9]+)\b", value)
        if not match:
            return
        key, value = "patientcode", match[1]
    canonical = next((keyname for keyname, options in _NAMES.items() if key in options), None)
    if not canonical:
        return
    if canonical in {"report", "patient"}:
        check(re.fullmatch("[0-9]+", value), "visible_identifier")
    elif canonical == "date":
        value = local_day(value)
    elif canonical in {"specimen", "status", "active"}:
        value = value.lower()
    check(record.get(canonical, value) == value, "conflicting_visible_" + canonical)
    record[canonical] = value


def local_day(text):
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        for suffix in ("", " %H:%M", " %H:%M:%S"):
            try:
                return datetime.strptime(text, fmt + suffix).date().isoformat()
            except ValueError:
                pass
    raise EpisodeError("lab_visible_date_format")


def rows(cells):
    tables = {}
    for cell in cells:
        if cell.kind != "cell" or cell.window != "LabBrowser":
            continue
        groups = tables.setdefault(cell.table, {})
        fields, anchor = groups.setdefault(cell.row, ({}, cell))
        _put(fields, cell.title, cell.text)
    viable = [t for t in tables.values() if any(
        fields.keys() & {"date", "test", "report", "result"} for fields, _ in t.values())]
    check(len(viable) <= 1, "ambiguous_table")
    return list(viable[0].values()) if viable else []


def merge_detail(fields, cells):
    data = fields.copy()
    for cell in cells:
        if cell.window != "LabEdit":
            continue
        if cell.kind in {"field", "text", "selection"}:
            _put(data, cell.title, cell.text)
        elif cell.kind == "label" and ":" in cell.text:
            title, value = cell.text.split(":", 1)
            _put(data, title, value.strip())
    return data


def eligible(record):
    if record.get("active") in {"no", "false", "0"}:
        return False
    if record.get("status") in {"pending", "new", "open", "cancelled", "canceled", "inactive", "draft"}:
        return False
    if "status" in record:
        check(record["status"] in {"done", "completed"}, "unknown_visible_status")
    if "active" in record:
        check(record["active"] in {"yes", "true", "1"}, "unknown_visible_active")
    # The clone contains only completed outpatient tests. A native list that
    # doesn't expose active state must itself suppress the disabled row.
    return True


def visible_answer(task, query, visible):
    valid = [r for r in visible if eligible(r)]
    for key in ("report", "date", "patient", "test"):
        check(valid and all(r.get(key) for r in valid), "missing_visible_" + key)
    check(len({r["report"] for r in valid}) == len(valid), "duplicate_visible_report")
    if task == RESULT:
        targets = [r for r in valid if r["report"] == query["target"]]
        check(len(targets) == 1, "target_not_visible")
        r = targets[0]
        check(r.get("specimen"), "missing_visible_specimen")
        check(r.get("result"), "missing_visible_result")
        match = re.fullmatch(r"([0-9]+\.[0-9]{2})(?:\s+([^\s]+))?", r["result"])
        check(match, "visible_precision")
        unit = match[2] or r.get("unit")
        check(unit and r.get("unit", unit) == unit, "missing_visible_unit")
        return {**{k: r[k] for k in ("report", "date", "patient", "test", "specimen")},
                "value": match[1], "unit": unit}
    picked = [{k: row[k] for k in ("report", "patient", "test")} for row in valid
              if row["date"] == query["day"]]
    check(picked, "day_not_visible")
    return dict(date=query["day"], records=sorted(picked, key=lambda r: r["report"]),
                total=len(picked), people=len({r["patient"] for r in picked}))


class Visible:
    def _frame(self):
        request, reply = self.session / "lab.request", self.session / "lab.response"
        reply.unlink(missing_ok=True)
        request.touch(mode=0o600)
        limit = time.monotonic() + 3
        while not reply.is_file():
            if time.monotonic() > limit:
                raise EpisodeError("lab_observer_timeout")
            time.sleep(0.04)
        try:
            return decode(reply.read_text(encoding="ascii"))
        finally:
            reply.unlink(missing_ok=True)

    def _origin(self):
        try:
            return self.xinput.window_origin("Laboratory Browser")
        except EpisodeError:
            raise EpisodeError("lab_browser_origin") from None

    def _click_button(self, button, controls):
        # The generic agent returns screen coordinates. In modal windows AWT
        # may cache a stale top-left corner, so rebase on the actual X11 peer.
        windows = [c for c in controls if c.kind == "window" and c.window == button.window]
        check(len(windows) == 1 and windows[0].label, "button_window")
        w = windows[0]
        try:
            x, y = self.xinput.window_origin(w.label)
        except EpisodeError:
            raise EpisodeError("lab_button_origin") from None
        action = button.click()
        action["x"] += x - w.x
        action["y"] += y - w.y
        return action

    def _browser(self):
        controls = self._view()
        windows = [c.window for c in controls if c.kind == "window"]
        return (windows.count("LabBrowser") == 1 and set(windows) <= {"MainMenu", "LabBrowser"}
                and not any(c.kind == "password" for c in controls))

    def _list(self):
        data = rows(self._frame())
        return data if len(data) >= 2 else None

    def _range(self):
        # If the native default day excludes the cohort, open a wider interval.
        # Dates here are setup scope, never retrieved record values.
        fields = [cell for cell in self._frame() if cell.window == "LabBrowser" and cell.kind == "field"]
        a = [c for c in fields if _key(c.title) in {"from", "fromdate", "datefrom", "startdate"}]
        b = [c for c in fields if _key(c.title) in {"to", "todate", "dateto", "enddate"}]
        if not (len(a) == len(b) == 1):
            present = [c for c in fields if re.fullmatch(r"\d{2}/\d{2}/\d{4}", c.text)]
            check(len(present) == 2, "date_range_unavailable")
            a, b = [[c] for c in sorted(present, key=lambda c: (c.y, c.x))]
        day = date.fromisoformat(self.query["day"])
        for field, delta in ((a[0], -2), (b[0], 2)):
            self.act(field.click(self._origin()))
            self.act({"type": "press", "key": "Ctrl+a"})
            self.act({"type": "type", "text": (day + timedelta(days=delta)).strftime("%d/%m/%Y")})
            self.act({"type": "press", "key": "Tab"})
        controls = self._view()
        buttons = [b for b in controls if b.window == "LabBrowser" and b.kind == "button"
                   and b.label.lower() in {"search", "find", "filter", "refresh", "apply"}]
        if len(buttons) == 1:
            self.act(self._click_button(buttons[0], controls))

    def _enter_list(self):
        self.act(self._button("Laboratory", "MainMenu").click())
        check(self._wait(self._browser, "lab_browser", seconds=12, required=False), "browser_not_open")
        if not self._wait(self._list, "lab_rows", seconds=3, required=False):
            self._range()
        check(self._wait(self._list, "lab_rows", seconds=7, required=False), "no_visible_reports")
        check(self._browser(), "unexpected_modal")

    def _detail(self, perform, current):
        controls = self._view()
        buttons = [b for b in controls if b.window == "LabBrowser" and b.kind == "button"
                   and b.label in {"View", "Edit"}]
        if not buttons:
            return current
        button = next((b for b in buttons if b.label == "View"), buttons[0])
        perform(self._click_button(button, controls))
        def dialog():
            controls = self._view()
            if any(c.kind == "window" and c.window not in {"MainMenu", "LabBrowser", "LabEdit"}
                   for c in controls):
                return None
            found = [c for c in controls if c.kind == "window" and c.window == "LabEdit"]
            return found[0] if len(found) == 1 else None
        check(self._wait(dialog, "lab_detail", seconds=7, required=False), "detail_not_open")
        fields = merge_detail(current, self._frame())
        controls = self._view()
        back = [c for c in controls if c.window == "LabEdit" and c.kind == "button"
                and c.label in {"Close", "Cancel"}]
        check(len(back) == 1, "detail_cancel_unavailable")
        perform(self._click_button(back[0], controls))
        check(self._wait(self._browser, "lab_list", seconds=8, required=False), "return_failed")
        return fields

    def reference(self, perform):
        check(self._ready and self._browser(), "reference_start")
        original = self._list()
        check(original, "no_visible_reports")
        visible = []
        for pos, (row, _) in enumerate(original):
            if not eligible(row):
                continue
            target = self.query["target"]
            if target and row.get("report") and row["report"] != target:
                continue
            if not target and row.get("date") and row["date"] != self.query["day"]:
                continue
            fresh = self._list()
            check(fresh and [x for x, _ in fresh] == [x for x, _ in original], "list_changed")
            perform(fresh[pos][1].click(self._origin()))
            check(self._browser(), "unexpected_selection_modal")
            required = {"report", "date", "patient", "test"}
            if target:
                required |= {"specimen", "result"}
            if not required <= row.keys() or (target and "unit" not in row
                                              and not re.search(r"\s+\S+$", row["result"])):
                row = self._detail(perform, row)
            visible.append(row)
        return visible_answer(self.task, self.query, visible)
