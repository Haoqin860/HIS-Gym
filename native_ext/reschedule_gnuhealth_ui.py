"""Use only visible start/end fields on the original, fully identified booking."""

from __future__ import annotations

import re
from datetime import datetime

from pilot.runner import EpisodeError

from . import booking_gnuhealth_ui as booking
from . import cancellation_gnuhealth_ui as original
from .ward_gnuhealth_ui import _wait

# The general form reader must never conflate the two clocks.
_FORM = booking._VIEW.replace(
    'if(e.closest(".treeview,',
    'if(e.matches("input[name=appointment_date],input[name=appointment_date_end]"))continue;\n'
    '        if(e.closest(".treeview,',
)
_CLOCK = original._DATE.replace(
    "return {text:e.value.trim()};",
    'return {text:e.value.trim(),action:{type:"click",x:Math.ceil(start)+2,y:Math.floor(r.top+r.height/2)}};',
)
_END = _CLOCK.replace("[name=appointment_date]", "[name=appointment_date_end]")
assert _FORM != booking._VIEW and _CLOCK != original._DATE and _END != _CLOCK


def replace_clock(text, locale, old, new):
    # Preserve the displayed date, separator and 12/24 h convention.
    row = booking._fields([("", text)], locale, "A")
    if row.get("day") != old[:10] or row.get("start") != old[11:16] or old[:10] != new[:10]:
        raise EpisodeError("retime_prior")
    match = re.fullmatch(
        r"(\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}\s+)(\d\d?:\d\d)(:\d\d)?(?:\s*([AP]M))?", text, re.I
    )
    if not match:
        raise EpisodeError("retime_format")
    fmt = ("%I" if match[4] else "%H") + ":%M" + (":%S" if match[3] else "") + (" %p" if match[4] else "")
    return match[1] + datetime.fromisoformat(new).strftime(fmt)


class Desk(original.Desk):
    def clock(self, field):
        item = self.gui.script(_END if field == "end" else _CLOCK, "date")
        return item if item and "action" in item else None

    def probe(self, mode):
        if mode != "form":
            return super().probe(mode)
        view = self.gui.script(_FORM, "form", self.expected)
        if view:
            start = self.clock("start")
            if start:
                view.append(["Start", start["text"]])
        return view

    def interval(self, q, start, end):
        if not self.matches(dict(q, start=start), "Confirmed"):
            return False
        last = self.clock("end")
        if not last:
            return False
        fields = booking._fields([("", last["text"])], self.locale, self.series)
        return fields.get("day") == end[:10] and fields.get("start") == end[11:16]

    def retime(self, perform, q, negative):
        # The inherited negative path ends after identifying the booking,
        # immediately before the state selector. It never touches that field.
        if not super().cancel(perform, q, True):
            raise EpisodeError("retime_original")
        _wait(lambda: self.interval(q, q["start"], q["end"]), "retime_pair", 6)
        if negative:
            return True
        # Move the end first so intermediate input does not reverse the interval.
        for field in ("end", "start"):
            current = _wait(lambda: self.clock(field), "retime_" + field, 5)
            value = replace_clock(current["text"], self.locale, q[field], q["new_" + field])
            perform(current["action"])
            perform({"type": "press", "key": "Ctrl+a"})
            perform({"type": "type", "text": value})
            perform({"type": "press", "key": "Tab"})
            expected = q["start"] if field == "end" else q["new_start"]
            _wait(lambda: self.interval(q, expected, q["new_end"]), "retime_confirm_" + field, 6)
        perform(_wait(lambda: self.gui.script(original._ACTION, "save"), "retime_save", 6))
        _wait(
            lambda: (
                self.interval(q, q["new_start"], q["new_end"])
                and not self.gui.script(original._ACTION, "save")
            ),
            "retime_persist",
            8,
        )
        return True
