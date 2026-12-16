"""Scripted control, using only visible Sao widgets and input events."""

import re
from datetime import datetime

from pilot.runner import EpisodeError

from . import booking_gnuhealth_ui as booking
from . import cancellation_gnuhealth_ui as existing
from . import reschedule_gnuhealth_ui as retime
from .ward_gnuhealth_ui import _wait

_FORM = (
    booking._VIEW.split('if(mode==="rows"){')[0]
    + r"""
const field=arguments[2], wanted=arguments[3];
if(mode==="create"){
    if(!filter) return null;
    return all("button,a,[role=button]",root).filter(e=>
        [e.title,e.innerText,e.getAttribute("aria-label"),e.getAttribute("data-original-title")]
          .some(t=>/^(?:new|new record|create a new record)$/i.test((t||"").trim())))
        .map(target).find(Boolean)||null;
}
if(filter) return null;
const inputs=name=>all("input,select",root).filter(e=>e.name===name&&!e.closest(".treeview,.filter-box"));
if(mode==="entry"){
    const items=inputs(field).filter(e=>target(e)&&!e.readOnly);
    return items.length===1?target(items[0]):null;
}
if(mode==="match"){
    const items=inputs(field).filter(target);
    if(items.length!==1)return null;
    const dropdown=items[0].closest(".dropdown");
    if(!dropdown)return null;
    const matches=all(".dropdown-menu li:not(.action) a",dropdown).filter(e=>
        target(e)&&read(e).split(/[^A-Za-z0-9]+/).includes(wanted));
    return matches.length===1?target(matches[0]):null;
}
if(mode==="read"){
    const vals=inputs(field).map(read).filter(Boolean);
    return vals.length===1?vals[0]:null;
}
return null;
"""
)


def clock_value(value, locale, example):
    day = datetime.fromisoformat(value)
    match = re.fullmatch(
        r"(\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4})(\s+)\d\d?:\d\d(:\d\d)?(?:\s*([AP]M))?", example, re.I
    )
    if not match:
        raise EpisodeError("reserve_clock_format")
    if re.fullmatch(r"\d{4}[-/.]\d\d[-/.]\d\d", match[1]):
        locale = match[1][4].join(("%Y", "%m", "%d"))
    fmt = ("%I" if match[4] else "%H") + ":%M" + (":%S" if match[3] else "") + (" %p" if match[4] else "")
    return day.strftime(locale + match[2] + fmt)


class Desk(retime.Desk):
    def widget(self, mode, field="", wanted=""):
        return self.gui.script(_FORM, mode, self.expected, field, wanted)

    def _clock_ok(self, field, value):
        item = self.clock(field)
        if not item:
            return False
        row = booking._fields([("", item["text"])], self.locale, self.series)
        return row.get("day") == value[:10] and row.get("start") == value[11:16]

    def _check(self, q):
        for field, label in (
            ("appointment_type", "Outpatient"),
            ("visit_type", "New health condition"),
            ("urgency", "Normal"),
            ("state", "Confirmed"),
        ):
            _wait(lambda: self.widget("read", field) == label, "reserve_default_" + field, 4)
        for field, value in (("patient", q["patient"]), ("healthprof", q["doctor"])):
            _wait(
                lambda: value in re.split("[^A-Za-z0-9]+", self.widget("read", field) or ""),
                "reserve_visible_" + field,
                4,
            )
        for field in ("start", "end"):
            _wait(lambda: self._clock_ok(field, q[field]), "reserve_visible_" + field, 5)
        return True

    def reserve(self, perform, q, negative):
        self._queue()
        perform(_wait(lambda: self.widget("create"), "reserve_new"))
        for field, value in (("patient", q["patient"]), ("healthprof", q["doctor"])):
            perform(_wait(lambda: self.widget("entry", field), "reserve_field_" + field))
            perform({"type": "press", "key": "Ctrl+a"})
            perform({"type": "type", "text": value})
            perform(_wait(lambda: self.widget("match", field, value), "reserve_option_" + field, 6))
            _wait(
                lambda: value in re.split("[^A-Za-z0-9]+", self.widget("read", field) or ""),
                "reserve_link_" + field,
                4,
            )
        example = _wait(lambda: self.clock("start"), "reserve_original_clock", 5)["text"]
        for field, control in (("end", "appointment_date_end"), ("start", "appointment_date")):
            value = clock_value(q[field], self.locale, example)
            perform(_wait(lambda: self.widget("entry", control), "reserve_clock_" + field, 6))
            perform({"type": "press", "key": "Ctrl+a"})
            perform({"type": "type", "text": value})
            perform({"type": "press", "key": "Tab"})
            _wait(lambda: self._clock_ok(field, q[field]), "reserve_confirm_" + field, 6)
        self._check(q)
        save = _wait(lambda: self.gui.script(existing._ACTION, "save"), "reserve_save", 6)
        if negative:
            return True
        perform(save)
        _wait(
            lambda: self.widget("read", "name") and not self.gui.script(existing._ACTION, "save"),
            "reserve_persist",
            9,
        )
        return self._check(q)
