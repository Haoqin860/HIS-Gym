"""Scripted control using the admission grid and rendered Examination fields only."""

import base64
import binascii
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from pilot.runner import EpisodeError

from .measurement_openhospital_data import check
from .ward_openhospital_ui import BROWSER, _browser_rows, _button_key

DIALOG = "PatientExaminationEdit"
LABELS = dict(
    height={"height", "cm", "heightcm"},
    weight={"weight", "kg", "weightkg"},
    # The same unit can appear beside respiratory rate. Only a named
    # heart-rate row can authorize toggling or editing the pulse.
    hr={"heartrate", "hr", "heartratebpm", "pulse", "heartbeat", "heartfrequency", "pulserate"},
    temp={"temperature", "temp", "°c", "temperature°c", "bodytemperature"},
)
DATES = ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d")


@dataclass(frozen=True)
class Widget:
    kind: str
    x: int
    y: int
    enabled: bool
    selected: bool
    value: str

    @property
    def key(self):
        return re.sub("[^a-z°]", "", self.value.lower())


def decode(packet):
    result = []
    try:
        for line in packet.splitlines():
            k, x, y, active, ticked, v = line.split(" ")
            check(
                k in ("field", "box", "label", "button", "area")
                and active in "01"
                and len(active) == 1
                and ticked in ("0", "1")
                and (k == "box" or ticked == "0")
                and 0 < int(x) < 4096
                and 0 < int(y) < 4096,
                "packet",
            )
            value = "" if v == "-" else base64.b64decode(v, validate=True).decode("utf-8")
            result.append(Widget(k, int(x), int(y), active == "1", ticked == "1", value))
    except (ValueError, UnicodeError, binascii.Error):
        raise EpisodeError("measurement_packet") from None
    return result


def date_style(text):
    for fmt in DATES:
        try:
            datetime.strptime(text, fmt)
            return fmt
        except ValueError:
            continue
    return None


def one(items, gate):
    check(len(items) == 1, gate + ("_absent" if not items else "_ambiguous"))
    return items[0]


def field(frame, name):
    enabled = [c for c in frame if c.enabled]
    if name in ("day", "time"):
        return one(
            [
                c
                for c in enabled
                if c.kind == "field"
                and (date_style(c.value) if name == "day" else re.fullmatch("[0-9]{1,2}:[0-9]{2}", c.value))
            ],
            name,
        )
    if name == "note":
        return one([c for c in enabled if c.kind == "area"], name)
    if name == "save":
        return one([c for c in enabled if c.kind == "button" and c.key == "save"], name)
    key = name.removesuffix("_switch")
    labels = [c for c in frame if c.kind == "label" and c.key in LABELS[key]]
    check(labels, name + "_label")
    switch = name.endswith("_switch")
    return one(
        [
            c
            for c in enabled
            if c.kind == ("box" if switch else "field")
            and any(abs(l.y - c.y) <= 8 and (l.x > c.x if switch else l.x < c.x) for l in labels)
        ],
        name,
    )


def displayed(frame, name, value):
    c = field(frame, name)
    if name == "day":
        return datetime.strptime(c.value, date_style(c.value)).date() == value.date()
    if name == "time":
        return datetime.strptime(c.value, "%H:%M").time() == value.time()
    if name == "note":
        return c.value == value
    try:
        return Decimal(c.value.replace(",", ".")) == value
    except InvalidOperation:
        return False


def validate(frame, query, instant):
    boxes = [c for c in frame if c.kind == "box"]
    check(len(boxes) == 10, "toggle_count")
    expected = {field(frame, key + "_switch") for key in ("hr", "temp")}
    check(len(expected) == 2 and {c for c in boxes if c.selected} == expected, "toggle_set")
    for k, v in (
        ("day", instant),
        ("time", instant),
        ("note", query["note"]),
        *[(k, query["values"][k]) for k in LABELS],
    ):
        check(displayed(frame, k, v), "confirm_" + k)
    return field(frame, "save")


class Visible:
    def _panel(self):
        request = self.session / "measurement.request"
        reply = self.session / "measurement.response"
        try:
            reply.unlink(missing_ok=True)
            request.touch(mode=0o600)
            deadline = time.monotonic() + 3
            while not reply.is_file():
                check(time.monotonic() < deadline, "panel_timeout")
                time.sleep(0.04)
            result = decode(reply.read_text(encoding="ascii"))
            reply.unlink()
            return result
        except (OSError, UnicodeError):
            raise EpisodeError("measurement_panel_io") from None

    def _editor(self):
        def shown():
            screen = self._window({DIALOG})
            if screen:
                frame = self._panel()
                if frame:
                    return screen[0], frame

        result = self._wait(shown, "measurement_open", seconds=4, required=False)
        if not result:
            controls = self._view()
            window = {c.window for c in controls if c.kind == "window"}
            kind = (
                "modal"
                if window - {BROWSER, DIALOG, "MainMenu"}
                else ("inactive" if DIALOG in window else "list")
            )
            raise EpisodeError("measurement_open_" + kind)
        return result

    def _tap(self, perform, window, item):
        check(item.enabled, "disabled")
        x, y = self.xinput.window_origin(window.label)
        perform({"type": "click", "x": x + item.x, "y": y + item.y})

    def _replace_entry(self, perform, name, value):
        window, frame = self._editor()
        control = field(frame, name)
        if displayed(frame, name, value):
            return
        if name == "day":
            text = value.strftime(date_style(control.value))
        elif name == "time":
            text = value.strftime("%H:%M")
        else:
            text = str(value)
        if name == "day":
            # This is the first field after opening the modal. Let the date
            # picker finish painting before selecting its current contents.
            time.sleep(0.35)
            window, live = self._editor()
            check(field(live, "day") == control, "day_changed_on_open")
        for attempt in range(2):
            self._tap(perform, window, control)
            perform({"type": "press", "key": "Ctrl+a"})
            # XInput sends a whole string as back-to-back key events. Keep
            # each calendar character in a separate audited GUI action so
            # that Swing's date filter can process its events between keys.
            for part in text if name == "day" else (text,):
                perform({"type": "type", "text": part})
            if name == "note":
                # Tab would insert a character into this multiline editor.
                self._tap(perform, window, field(frame, "day"))
            else:
                # Return the caret to the left margin before focus leaves the editor.
                perform({"type": "press", "key": "Home"})
                if name == "day":
                    pending = self._read_entry(control, name, value, before_tab=True)
                    if pending is not None:
                        window, control = self._blank_date(frame, *pending, attempt)
                        continue
                perform({"type": "press", "key": "Tab"})
            pending = self._read_entry(control, name, value)
            if pending is None:
                return
            window, control = self._blank_date(frame, *pending, attempt)
        raise EpisodeError("measurement_readback_day_empty")

    @staticmethod
    def _blank_date(initial, window, now, item, attempt):
        # Re-enter at most once and only in the original, still empty date
        # box with its adjacent time control unchanged. Never save here.
        check(attempt == 0, "readback_day_empty")
        original = field(initial, "day")
        check(
            item.enabled
            and item.kind == "field"
            and item.value == ""
            and (item.x, item.y) == (original.x, original.y)
            and not any(c.kind == "field" and date_style(c.value) for c in now)
            and field(now, "time") == field(initial, "time"),
            "day_blank_context",
        )
        return window, item

    def _read_entry(self, control, name, value, *, before_tab=False):
        stable = 0
        gate = "missing"
        empty = []
        for _ in range(8):
            window, now = self._editor()
            peers = [
                v
                for v in now
                if v.kind == control.kind and abs(v.y - control.y) < 6 and abs(v.x - control.x) < 8
            ]
            if len(peers) != 1:
                gate = "missing" if not peers else "several"
            elif not peers[0].enabled:
                gate = "disabled"
            elif not peers[0].value:
                gate = "empty"
            elif name == "day" and not date_style(peers[0].value):
                # Classify the visible input without saving any field value.
                width = len(peers[0].value)
                gate = "format_short" if width < 10 else "format_long" if width > 10 else "format"
            elif name == "time" and not re.fullmatch("[0-9]{1,2}:[0-9]{2}", peers[0].value):
                gate = "format"
            elif displayed(now, name, value):
                stable += 1
                if stable == 2:
                    return
                gate = "unstable"
                continue
            else:
                gate = "old" if peers[0].value == control.value else "other"
            if name == "day" and gate == "empty":
                empty.append(peers[0])
            stable = 0
        # Every observation must show the very same, fully visible blank.
        if len(empty) == 8 and len(set(empty)) == 1:
            return window, now, empty[0]
        phase = "preblur" if before_tab else "readback"
        raise EpisodeError("measurement_" + phase + "_" + name + "_" + gate)

    def reference(self, perform, negative):
        screen = self._window({BROWSER})
        check(self._ready and screen, "reference_start")
        rows = _browser_rows(self._frame(), require_scope=self._scope_required)
        q = self.query
        check(len(rows) == len({r["patient"] for r, _ in rows}) == self._people, "visible_people")
        target = one([a for r, a in rows if r["patient"] == q["patient"]], "patient")
        perform(self._click(screen[0], target))
        current = self._window({BROWSER})
        check(current, "selected")
        button = one(
            [
                c
                for c in current[1]
                if c.window == BROWSER
                and c.kind == "button"
                and _button_key(c) in ("examination", "examinations", "examine", "patientexamination")
            ],
            "examination",
        )
        perform(self._click(current[0], button))
        instant = datetime.fromisoformat(q["clock"]) + timedelta(hours=int(negative))
        self._replace_entry(perform, "day", instant)
        self._replace_entry(perform, "time", instant)
        for k in LABELS:
            if k in ("hr", "temp"):
                window, frame = self._editor()
                toggle = field(frame, k + "_switch")
                check(not toggle.selected, "initial_" + k)
                self._tap(perform, window, toggle)
            self._replace_entry(perform, k, q["values"][k])
        self._replace_entry(perform, "note", q["note"])
        window, frame = self._editor()
        save = validate(frame, q, instant)
        self._tap(perform, window, save)
        time.sleep(0.6)
        check(self._window({DIALOG}), "save_dialog")
        return True
