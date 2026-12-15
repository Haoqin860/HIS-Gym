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
               "reportid", "reportcode", "reportno", "labno", "registrationnumber",
               "labnumber", "laboratorynumber", "laboratoryno", "reportnumber", "labreportid",
               "labreportno", "labreportnumber", "labreportcode"},
    "patient": {"patientid", "patientcode", "patientno", "patcode", "patid", "patientnumber"},
    "date": {"date", "labdate", "examdate", "datetime", "dateandtime", "laboratorydate"},
    "test": {"exam", "examname", "examination", "test", "testname", "examdescription"},
    "specimen": {"material", "sample", "specimen", "specimentype", "sampletype", "materialtype"},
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
        match = re.search(r"(?i)(?:^|[(|;])\s*(?:code|patient (?:id|code))\s*[:#]\s*"
                          r"([0-9]+)(?=\s*(?:$|[;)|]))", value)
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


_EXPLICIT = (_NAMES["report"] - {"id", "code"}) | _NAMES["patient"] | _NAMES["specimen"]
_INLINE = re.compile(
    r"(?:^|[;|(])\s*((?:lab(?:oratory)?(?:\s+report)?|report|patient|pat\.?)\s*(?:id|code|no\.?|number))"
    r"(?:\s*[:#]\s*|\s+)([0-9]+)(?=\s*(?:$|[;)|]))", re.I)


def _separate_labels(data, cells):
    # Check an immediate neighbour in both directions. Material selectors
    # can have a stacked label instead of a caption on the left.
    labels = [c for c in cells if c.kind == "label" and c.text and not re.search(r"[0-9]", c.text)]
    values = [c for c in cells if c.kind in {"field", "text", "selection", "label"}
              and c.text and _key(c.text) not in _EXPLICIT]

    def adjacent(label, value):
        beside = (0 <= value.x - label.x - label.width <= 24 and
                  abs(value.y + value.height / 2 - label.y - label.height / 2) <= 4)
        above = (value.kind == "selection"
                 and 0 <= value.y - label.y - label.height <= 16
                 and (abs(value.x - label.x) <= 6 or
                      abs(value.x + value.width / 2 - label.x - label.width / 2) <= 6))
        return beside or above

    for label in labels:
        if _key(label.text) not in _EXPLICIT:
            continue
        candidates = [v for v in values if adjacent(label, v)]
        if len(candidates) != 1:
            continue
        value = candidates[0]
        if sum(adjacent(l, value) for l in labels) != 1:
            continue
        if value.title and _key(value.title) != _key(label.text):
            continue
        if _key(label.text) in _NAMES["specimen"]:
            if value.kind != "selection" or not re.fullmatch(r"[A-Za-z][A-Za-z /-]*", value.text):
                continue
        elif not re.fullmatch("[0-9]+", value.text):
            continue
        _put(data, label.text, value.text)


def _caption(data, text):
    # The observer emits line breaks only for fully rendered simple markup.
    # Preserve delimiters between fields, including on a single-line label.
    for line in re.split(r"[\n|;]|\s*,\s*(?=[A-Za-z])|(?<=[0-9])\s+(?=(?:patient|lab|report)"
                         r"\s+(?:id|code|number|no\.?)\s*[:#])", text, flags=re.I):
        line = line.strip()
        matches = _INLINE.findall(line)
        if matches:
            for title, value in matches:
                _put(data, title, value)
        elif ":" in line:
            title, value = line.split(":", 1)
            if _key(title) not in {"id", "code"}:
                _put(data, title, value.strip())


def _selection_summary(current, before, selected):
    # Filters and static labels are not row observations. Require a changed
    # read-only summary with its own explicit report number. If that number
    # is absent from the row, require both identifiers in the same summary.
    kinds = {"label", "caption"}
    old = {c.text for c in before if c.window == "LabBrowser" and c.kind in kinds}
    fields = current.copy()
    for c in selected:
        if c.window != "LabBrowser" or c.kind not in kinds or c.text in old:
            continue
        summary = {}
        _caption(summary, c.text)
        if "report" not in summary or ("report" not in current and "patient" not in summary):
            continue
        _merge_summary(fields, summary)
    return fields


def _merge_summary(fields, summary):
    for key in ("report", "patient", "date", "test", "specimen", "result", "unit"):
        if key in summary:
            check(fields.get(key, summary[key]) == summary[key], "conflicting_visible_" + key)
            fields[key] = summary[key]


def merge_detail(fields, cells, window="LabEdit"):
    data = fields.copy()
    cells = [c for c in cells if c.window == window]
    _separate_labels(data, cells)
    for cell in cells:
        if cell.kind in {"field", "text", "selection", "cell"}:
            title, value = cell.title, cell.text
        elif cell.kind in {"label", "caption"}:
            _caption(data, cell.text)
            continue
        else:
            continue
        # A nested table can carry exam or patient IDs. Only an explicitly
        # labelled report key in a detail form can supply a missing lab ID.
        if _key(title) not in {"id", "code"}:
            _put(data, title, value.strip())
    return data


def _surface(cells, window):
    """Fixed diagnostic vocabulary for a bounded next calibration, never data."""
    shown = [c for c in cells if c.window in {"LabBrowser", window}]
    actions = {_key(c.text) for c in shown if c.kind == "action"}
    labels = {_key(c.text.split(":", 1)[0] if c.kind in {"label", "caption"} else c.title)
              for c in shown if c.kind in {"label", "caption", "field", "text", "cell", "selection"}}
    flags = (
        ("preview", actions & {"preview", "printpreview", "reportpreview"}),
        ("print", actions & {"print", "printreport", "printresults"}),
        ("link", actions & {"patient", "viewpatient", "patientdetails", "patientcard"}),
        ("report", labels & (_NAMES["report"] - {"id", "code"})),
        ("patient", labels & _NAMES["patient"]),
        ("sample", labels & _NAMES["specimen"]),
        ("combo", any(c.window == window and c.kind == "selection" for c in shown)),
        ("scroll", any(c.kind == "horizontal" for c in shown)),
        ("clip", any(c.kind == "clipped" for c in shown)),
        ("tip", any(c.kind == "tip" for c in shown)),
        ("htm", any(c.kind == "html" for c in shown)),
    )
    return "_".join(name for name, seen in flags if seen) or "none"


def _missing(task, row):
    keys = ["report", "patient", "date", "test"]
    if task == RESULT:
        keys += ["specimen", "result"]
        if not re.fullmatch(r"[0-9]+\.[0-9]{2}\s+\S+", row.get("result", "")):
            keys.append("unit")
    return [key for key in keys if not row.get(key)]


def _notice(controls, window):
    # Never include native text, window names or identifiers in public gates.
    text = " ".join(c.label.lower() for c in controls if c.window == window
                    and c.kind in {"window", "label"})
    for key, pattern in (
        ("access", r"permission|access denied|not authori[sz]ed|not allowed|privilege"),
        ("selection", r"\bselect\b|no selection|not selected"),
        ("locked", r"cannot (?:be )?(?:edit|modif)|already (?:done|completed)|read.only"),
        ("error", r"error|exception|failed"),
    ):
        if re.search(pattern, text):
            return key
    return "other"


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

    def _click_button(self, button, controls, cells=None):
        # Match a visible enabled button in both observers. Swing's cached
        # screen coordinates may be stale for both LabBrowser and its modal.
        windows = [c for c in controls if c.kind == "window" and c.window == button.window]
        check(len(windows) == 1 and windows[0].label, "button_window")
        w = windows[0]
        check(not any(c.kind == "password" or (c.kind == "window" and
                      c.window not in {"LabBrowser", "MainMenu", w.window}) for c in controls),
              "button_obstructed")
        cells = self._frame() if cells is None else cells
        matches = [c for c in cells if c.window == w.window and c.kind == "action"
                   and c.text == button.label]
        check(len(matches) == 1, "button_not_unique_visible")
        pos = matches[0]
        check(0 <= pos.x < pos.x + pos.width <= w.width and 0 <= pos.y < pos.y + pos.height <= w.height,
              "button_bounds")
        try:
            origin = self.xinput.window_origin(w.label)
        except EpisodeError:
            raise EpisodeError("lab_button_origin") from None
        return pos.click(origin)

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

    def _selected(self, original, pos):
        cells = self._frame()
        current = rows(cells)
        if not current:
            return None
        check([r for r, _ in current] == [r for r, _ in original], "list_changed")
        focus = current[pos][1]
        selected = {c.row for c in cells if c.window == "LabBrowser" and c.kind == "selected"
                    and c.table == focus.table}
        if not selected:
            return None
        check(selected == {focus.row}, "selection_changed")
        return cells

    def _hover(self, perform, current, original, pos, selected):
        """One recorded pointer move per candidate, at most two per row."""
        focus = original[pos][1]
        priority = ("patient", "patientname", "patientcode", "report", "labid", "exam", "test")
        targets = [c for c in selected if c.window == "LabBrowser" and c.kind == "selected"
                   and (c.table, c.row) == (focus.table, focus.row) and _key(c.title) in priority]
        targets.sort(key=lambda c: priority.index(_key(c.title)))
        for target in targets[:2]:
            if all(k in current for k in ("report", "patient")) or any(c.kind == "tip" for c in selected):
                break
            perform(dict(target.click(self._origin()), type="move"))

            def shown():
                frame = self._selected(original, pos)
                if not frame:
                    return None
                check(target in frame, "hover_shifted")
                tips = [c for c in frame if c.kind == "tip"]
                if not tips:
                    return None
                check(len(tips) == 1, "ambiguous_tip")
                tip = tips[0]
                check((tip.window, tip.row, tip.x, tip.y, tip.width, tip.height) ==
                      (target.window, target.row, target.x, target.y, target.width, target.height),
                      "tip_wrong_cell")
                return frame, tip.text

            found = self._wait(shown, "lab_hover", seconds=1.3, required=False)
            if found:
                selected, text = found
                summary = {}
                _caption(summary, text)
                _merge_summary(current, summary)
                break
            selected = self._selected(original, pos)
            check(selected and all(c in selected for c in targets[:2]), "hover_selection_lost")
        return selected

    def _detail(self, perform, current, selected):
        controls = self._view()
        buttons = [b for b in controls if b.window == "LabBrowser" and b.kind == "button"
                   and b.label in {"View", "Edit"}]
        buttons = [b for b in buttons if b.label == "View"] or buttons
        check(len(buttons) == 1, "detail_action_unavailable")
        button = buttons[0]
        perform(self._click_button(button, controls, selected))
        reason = "no_window"

        def dialog():
            nonlocal reason
            controls = self._view()
            check(not any(c.kind == "password" for c in controls), "detail_auth")
            other = [c for c in controls if c.kind == "window" and c.window not in {"MainMenu", "LabBrowser"}]
            if not other:
                if any(c.window == "LabBrowser" for c in controls):
                    reason = "browser_only"
                return None
            if len(other) != 1:
                reason = "multiple_windows"
                return None
            window = other[0].window
            cells = self._frame()
            if [c.window for c in cells if c.kind == "detail"] != [window]:
                reason = "notice_" + _notice(controls, window)
                return None
            if other[0].label == "New Patient Exams":
                raise EpisodeError("lab_detail_new_form")
            back = [c for c in controls if c.window == window and c.kind == "button"
                    and c.label in {"Close", "Cancel"}]
            if len(back) != 1:
                reason = "no_safe_return"
                return None
            fields = merge_detail(current, cells, window)
            missing = _missing(self.task, fields)
            if missing:
                reason = "form_missing_" + "_".join(missing) + "_ui_" + _surface(selected + cells, window)
                return None
            return fields, self._click_button(back[0], controls, cells)

        result = self._wait(dialog, "lab_detail", seconds=7, required=False)
        if not result:
            if not reason.startswith("form_missing_"):
                reason += "_missing_" + "_".join(_missing(self.task, current))
            raise EpisodeError("lab_detail_" + button.label.lower() + "_" + reason)
        fields, cancel = result
        perform(cancel)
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
            before = self._frame()
            fresh = rows(before)
            check(fresh and [x for x, _ in fresh] == [x for x, _ in original], "list_changed")
            perform(fresh[pos][1].click(self._origin()))
            check(self._browser(), "unexpected_selection_modal")
            selected = self._wait(lambda: self._selected(original, pos), "lab_selection",
                                  seconds=3, required=False)
            check(selected, "selection_missing")
            row = _selection_summary(row, before, selected)
            selected = self._hover(perform, row, original, pos, selected)
            if _missing(self.task, row):
                row = self._detail(perform, row, selected)
            visible.append(row)
        return visible_answer(self.task, self.query, visible)
