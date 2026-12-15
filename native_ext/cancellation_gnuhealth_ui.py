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
if(mode==="state"){
    const labels={"Confirmed":"confirmed","Checked in":"checkin","Cancelled by patient":"patient",
        "Cancelled by Health Center":"center","Done":"done","No show":"noshow","Free":"free"};
    const fields=all('select[name="state"],.selection select',root).filter(e=>target(e)&&labels[read(e)]);
    if(fields.length!==1)return {state:"unreadable",focused:false};
    return {state:labels[read(fields[0])],focused:document.activeElement===fields[0]};
}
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


# Sao's editable datetime places a calendar button over the padded end of
# a text input. Check the painted text itself and reject any covered glyph.
_DATE = (
    booking._VIEW.split('if(mode==="rows"){')[0]
    + r"""
if(filter)return null;
const items=all('input[type=text][name=appointment_date]',root).filter(e=>target(e));
if(items.length!==1)return {failure:"field"};
const e=items[0], r=e.getBoundingClientRect(), s=getComputedStyle(e);
if(e.scrollLeft || e.scrollWidth>e.clientWidth+2 || s.direction!=="ltr" ||
   !["start","left"].includes(s.textAlign) || parseFloat(s.textIndent)!==0 ||
   !e.value || e.value.length>35 || !/^[\d. /:APMapm-]+$/.test(e.value))return {failure:"layout"};
const ctx=document.createElement("canvas").getContext("2d");
ctx.font=s.fontStyle+" "+s.fontWeight+" "+s.fontSize+" "+s.fontFamily;
const spacing=parseFloat(s.letterSpacing)||0;
const start=r.left+parseFloat(s.borderLeftWidth)+parseFloat(s.paddingLeft);
const end=start+Math.ceil(ctx.measureText(e.value).width+Math.max(0,spacing)*e.value.length);
if(end>=r.right-parseFloat(s.borderRightWidth))return {failure:"length"};
for(let x=Math.ceil(start);x<end;x++){
    for(const m of [-0.3,0,0.3]){
        if(document.elementFromPoint(x,r.top+r.height/2+m*parseFloat(s.fontSize))!==e)
            return {failure:"covered"};
    }
}
return {text:e.value.trim()};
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
    def probe(self, mode):
        view = super().probe(mode)
        if mode == "form" and view:
            current = self.gui.script(_DATE, "date")
            if current and current.get("text"):
                view.append(["Appointment", current["text"]])
        return view

    def _form(self, seen):
        try:
            return super()._form(seen)
        except EpisodeError as exc:
            if str(exc) == "booking_form_missing_day_start":
                display = self.gui.script(_DATE, "date") or {}
                gate = display.get("failure")
                if gate not in {"field", "layout", "length", "covered"}:
                    gate = "format"
                raise EpisodeError("cancel_clock_" + gate) from None
            raise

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
        # Leave the popup first. Refocus the closed select via the normal
        # keyboard order. Type-ahead on its first two letters distinguishes
        # cancellation from the preceding "Checked in" and "Done" states.
        for key in ("Escape", "Tab", "Shift+Tab"):
            perform(dict(type="press", key=key))
        current = self.gui.script(_ACTION, "state")
        if current != {"state": "confirmed", "focused": True}:
            raise EpisodeError("cancel_field_focus")
        for key in ("c", "a"):
            perform(dict(type="press", key=key))
        current = self.gui.script(_ACTION, "state") or {}
        if current.get("state") != "patient":
            token = current.get("state", "missing")
            if token not in ("confirmed", "checkin", "center", "done", "free", "noshow", "unreadable"):
                token = "missing"
            raise EpisodeError("cancel_typeahead_" + token)
        perform(dict(type="press", key="Tab"))
        _wait(lambda: self.matches(q, "Cancelled by patient"), "cancel_selection", 5)
        perform(_wait(lambda: self.gui.script(_ACTION, "save"), "cancel_save", 5))
        _wait(
            lambda: self.matches(q, "Cancelled by patient") and not self.gui.script(_ACTION, "save"),
            "cancel_persist",
            8,
        )
        return True
