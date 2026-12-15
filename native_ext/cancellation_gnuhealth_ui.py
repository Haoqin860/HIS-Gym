"""A visible original-order gate and native Save control for Sao."""

from __future__ import annotations

from pilot.runner import EpisodeError

from . import booking_gnuhealth_ui as booking
from .ward_gnuhealth_ui import _wait

# Reuse the same clipping, visibility, active tab and modal protections as
# queue review. Never fetch values from an unfocused record or a hidden option.
_ACTION = (
    booking._VIEW.split('if(mode==="rows"){')[0]
    + r"""
if (filter) return null;
if (mode==="selector") {
    const states=all("select",root).filter(e=>target(e)&&read(e)==="Confirmed");
    return states.length===1 ? target(states[0]) : null;
}
const saves=all("button,a,[role=button]",root).filter(e=>
    [e.title,e.innerText,e.getAttribute("data-original-title"),e.getAttribute("aria-label")]
    .some(s=>/^save(?: record)?$/i.test((s||"").trim())));
return saves.map(e=>target(e)).find(Boolean) || null;
"""
)


def matches(row, q, state):
    return row == dict(
        booking=q["booking"],
        patient=q["patient"],
        doctor=q["doctor"],
        day=q["start"][:10],
        start=q["start"][11:16],
        status=state,
    )


class Desk(booking.Desk):
    def matches(self, q, state):
        view = self.probe("form")
        if not view:
            return False
        try:
            return matches(booking._fields(view, self.locale, self.series), q, state)
        except EpisodeError:
            return False

    def cancel(self, perform, q, negative):
        rows = self._queue()
        if not rows[0]["selected"]:
            perform(rows[0]["action"])
        _wait(
            lambda: [i for i, r in enumerate(self.probe("rows") or []) if r["selected"]] == [0],
            "cancel_first",
            7,
        )
        perform(_wait(lambda: self.probe("switch"), "cancel_switch"))
        seen = set()
        for i in range(self.expected):
            if i:
                perform(_wait(lambda: self.probe("next"), "cancel_next"))
            row = self._form(seen)
            if row["booking"] == q["booking"]:
                if not matches(row, q, "Confirmed"):
                    raise EpisodeError("cancel_different_booking")
                break
            seen.add(row["booking"])
        else:
            raise EpisodeError("cancel_not_found")
        if negative:
            return True
        perform(_wait(lambda: self.gui.script(_ACTION, "selector"), "cancel_selector", 5))
        # The native unsorted list has Checked in and Done between Confirmed
        # and Cancelled by patient. No Save until the label is verified.
        for _ in range(3):
            perform(dict(type="press", key="ArrowDown"))
        perform(dict(type="press", key="Enter"))
        perform(dict(type="press", key="Tab"))
        _wait(lambda: self.matches(q, "Cancelled by patient"), "cancel_selection", 5)
        perform(_wait(lambda: self.gui.script(_ACTION, "save"), "cancel_save", 5))
        _wait(
            lambda: self.matches(q, "Cancelled by patient") and not self.gui.script(_ACTION, "save"),
            "cancel_persist",
            8,
        )
        return True
