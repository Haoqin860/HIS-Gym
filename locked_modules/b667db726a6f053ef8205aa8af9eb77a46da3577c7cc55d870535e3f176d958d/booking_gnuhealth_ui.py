"""Sao navigator for a mixed appointment list. No chart data outside the rendered view."""

import re
import time
from datetime import datetime

from pilot.runner import EpisodeError

from . import booking_observation as observation
from .ward_gnuhealth_ui import _wait


def _date(text, locale):
    if re.fullmatch(r"\d{4}[-/.]\d\d[-/.]\d\d", text):
        locale = text[4].join(("%Y", "%m", "%d"))
    try:
        return datetime.strptime(text, locale).date().isoformat()
    except (ValueError, TypeError):
        return None


def _fields(display, locale, prefix):
    row = {}

    def take(k, v):
        if k in row and row[k] != v:
            raise EpisodeError("booking_conflict_" + k)
        row[k] = v

    for label, text in display:
        text = " ".join(text.split())
        for pattern, k in (
            (r"A[A-F0-9]{8}", "booking"),
            (r"DR[A-F0-9]{6}", "doctor"),
            (r"PT[A-F0-9]{6}", "patient"),
        ):
            if re.fullmatch(pattern, text) and (k != "booking" or text.startswith(prefix)):
                take(k, text)
        if text.lower() in ("confirmed", "cancelled by health center", "cancelled by patient"):
            take("status", text)
        stamp = re.fullmatch(
            r"(?:(\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4})\s*)?(?:(\d\d?:\d\d(?::\d\d)?)(?:\s*([AP]M))?)?", text, re.I
        )
        if not stamp:
            continue
        if stamp[1] and (day := _date(stamp[1], locale)):
            take("day", day)
        if stamp[2]:
            clock = stamp[2] + (" " + stamp[3] if stamp[3] else "")
            fmt = (
                ("%I" if stamp[3] else "%H")
                + ":%M"
                + (":%S" if stamp[2].count(":") == 2 else "")
                + (" %p" if stamp[3] else "")
            )
            try:
                t = datetime.strptime(clock, fmt)
            except ValueError:
                continue
            if t.second:
                raise EpisodeError("booking_visible_seconds")
            take("start", t.strftime("%H:%M"))
    return row


class Desk:
    def __init__(self, gui, series, locale, expected):
        self.gui, self.series, self.locale, self.expected = gui, series, locale, expected

    def probe(self, mode):
        return self.gui.script(_VIEW, mode, self.expected)

    def _queue(self):
        return _wait(lambda: self.probe("rows"), "booking_list_count", 9)

    def open_list(self):
        send = self.gui.act
        send(self.gui.click_on("#global-search-entry"))
        send({"type": "press", "key": "Control+a"})
        send({"type": "type", "text": "Appointments"})
        send(_wait(lambda: self.probe("menu"), "booking_menu"))
        _wait(lambda: self.probe("search"), "booking_search")
        time.sleep(0.4)
        if all_control := self.probe("all"):
            send(all_control)
            time.sleep(0.35)
        send(_wait(lambda: self.probe("search"), "booking_search"))
        send({"type": "press", "key": "Control+a"})
        send({"type": "type", "text": self.series})
        send({"type": "press", "key": "Enter"})
        self._queue()

    def _form(self, seen):
        previous = None
        reason = "open"

        def current():
            nonlocal previous, reason
            view = self.probe("form")
            if not view:
                return None
            row = _fields(view, self.locale, self.series)
            missing = [k for k in ("booking", "patient", "doctor", "day", "start", "status") if k not in row]
            if missing:
                reason = "missing_" + "_".join(missing)
                return None
            if row["booking"] in seen:
                reason = "repeat"
                return None
            stable = previous == row
            previous = row
            return row if stable else None

        try:
            return _wait(current, "booking_form_wait", 6)
        except EpisodeError as exc:
            if str(exc) != "booking_form_wait":
                raise
            raise EpisodeError("booking_form_" + reason) from None

    def read(self, perform, q):
        rows = self._queue()
        if not rows[0]["selected"]:
            perform(rows[0]["action"])
        _wait(
            lambda: [i for i, r in enumerate(self.probe("rows") or []) if r["selected"]] == [0],
            "booking_first_selection",
        )
        perform(_wait(lambda: self.probe("switch"), "booking_switch"))
        observed = []
        seen = set()
        for i in range(self.expected):
            if i:
                perform(_wait(lambda: self.probe("next"), "booking_next"))
            row = self._form(seen)
            seen.add(row["booking"])
            observed.append(observation.display_row(**row))
        return observation.answer(q, observed)


_VIEW = r"""
const [mode,size]=arguments;
const all=(s,r=document)=>Array.from(r.querySelectorAll(s));
function target(el) {
    if(!el || el.disabled || el.closest(".disabled,[aria-disabled=true]")) return null;
    const r=el.getBoundingClientRect();
    if(!r.width||!r.height||r.top<0||r.left<0||r.right>innerWidth||r.bottom>innerHeight) return null;
    for(let n=el;n;n=n.parentElement){
        const s=getComputedStyle(n);
        if(s.visibility!=="visible" || s.display==="none" || +s.opacity===0) return null;
    }
    const x=Math.floor(r.left+r.width/2),y=Math.floor(r.top+r.height/2);
    return el.contains(document.elementFromPoint(x,y))?{type:"click",x,y}:null;
}
function read(el){
    if(!el || !el.getClientRects().length) return "";
    const r=el.getBoundingClientRect();
    if(!r.width||!r.height||r.top<0||r.left<0||r.right>innerWidth||r.bottom>innerHeight ||
        (el.clientWidth && el.scrollWidth>el.clientWidth+2)) return "";
    for(let n=el;n;n=n.parentElement){
        const s=getComputedStyle(n);
        if(s.visibility!=="visible" || s.display==="none" || +s.opacity===0) return "";
    }
    let surface=el;
    while(surface && getComputedStyle(surface).pointerEvents==="none") surface=surface.parentElement;
    if(!surface || ![.08,.5,.92].every(f=>{
        const hit=document.elementFromPoint(r.left+r.width*f,r.top+r.height/2);
        return hit && (el.contains(hit)||hit===surface);
    })) return "";
    if(el.tagName==="SELECT") return el.selectedOptions[0]?.text.trim()||"";
    if(el.tagName==="INPUT") return el.value.trim();
    return el.innerText.trim();
}
if(mode==="login") return all(".login-dialog,.ask-dialog,input[type=password]").some(target);
if(all(".modal.in,.modal.show,.modal-backdrop").some(target)) return null;
if(mode==="menu"){
    const items=all(".global-search-text").filter(e=>target(e) && /^(?:Health\s*\/\s*)?Appointments(?:\s*\[readonly\])?$/i.test(e.innerText.trim()));
    return items.length===1?target(items[0]):null;
}
const root=document.querySelector("#tabs");
if(!root) return null;
const filter=all(".filter-box input[placeholder=Search]",root).find(target);
if(mode==="search") return target(filter);
if(mode==="all") return target(all(".tab-domain a",root).find(e=>target(e) && /^all\b/i.test(e.innerText.trim())));
if(mode==="switch"||mode==="next"){
    const pattern=mode==="switch"?/^switch(?: view)?$/i:/^next(?: record)?$/i;
    return target(all("button,a,[role=button]",root).find(e=>target(e) &&
        [e.title,e.innerText,e.getAttribute("data-original-title"),e.getAttribute("aria-label")]
            .some(s=>pattern.test((s||"").trim()))));
}
if(mode==="rows"){
    if(!filter) return null;
    for(const body of all("tbody",root)){
        if(body.rows.length!==size) continue;
        const rows=[];
        for(const tr of body.rows){
            const cell=all("td[data-title]",tr).find(e=>target(e) &&
                /^(PT|DR)[A-F0-9]{6}$/.test(read(e)));
            if(!cell) break;
            const input=all("td.selection-state input",tr).find(target);
            rows.push({selected:input?input.checked:tr.matches(".active,.selected,.info,[aria-selected=true]"),action:target(cell)});
        }
        if(rows.length===size) return rows;
    }
    return null;
}
if(mode==="form"&&!filter){
    const pairs=[];
    for(const e of all("input:not([type=hidden]):not([type=password]),select,.form-control-static,.widget>span,output",root)){
        if(e.closest(".treeview,.filter-box,.dropdown-menu,td[data-title],.toolbar,.navbar") ||
           e.matches("[type=radio],[type=checkbox],[type=button]")) continue;
        const v=read(e);
        if(v && v.length<65) pairs.push(["",v]);
    }
    return pairs;
}
return null;
"""
