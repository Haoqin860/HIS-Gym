"""Read the visible Sao template and unit lists using the episode's GUI actions."""

import re
import time

from pilot.runner import EpisodeError

from .ward_gnuhealth_ui import _wait

_TEST = r"DX[0-9A-F]{2}-[0-9A-F]{5}"
_UNIT = r"DX[0-9A-F]{2}-[A-Za-z]+"


def _single(values, pattern, gate):
    found = {v for v in values if re.fullmatch(pattern, v)}
    if len(found) != 1:
        raise EpisodeError("dictionary_visible_" + gate)
    return found.pop()


def _decode(view, entry, code, kind):
    row = dict(entry=entry, code=code)
    values = view["values"]
    if _single(values, _TEST, "entry") != entry or _single(values, r"C[0-9A-F]{5}", "code") != code:
        raise EpisodeError("dictionary_visible_key")
    if kind == "directory":
        row.update(
            group=_single(values, r"Others", "category"),
            format=_single(values, r"Table with [a-z,_ ]+columns", "style"),
        )
        if len(view["active"]) != 1 or type(view["active"][0]) is not bool:
            raise EpisodeError("dictionary_visible_enabled")
        row["enabled"] = view["active"][0]
        return row
    fields = [x for x in view["fields"] if x.get("code") == code + "-R" and x.get("analyte") == "Result"]
    if len(fields) != 1:
        raise EpisodeError("dictionary_visible_analyte")
    field = fields[0]
    if kind == "units":
        row["label"] = _single([field.get("units", "")], _UNIT, "unit")
    elif kind == "rules":
        if "reference" not in field:
            raise EpisodeError("dictionary_visible_reference")
        text = field["reference"]
        if text and not re.fullmatch(r"QC \d+\.\d+ to \d+\.\d+", text):
            raise EpisodeError("dictionary_visible_text")
        row.update(field=field["analyte"].lower(), reference=text or None)
    else:
        raise EpisodeError("dictionary_view_kind")
    return row


class Desk:
    def __init__(self, gui, series, locale, expected):
        self.gui, self.series, self.expected = gui, series, expected

    def probe(self, mode):
        return self.gui.script(_VIEW, mode, self.series)

    def _wait(self, mode):
        return _wait(lambda: self.probe(mode), "dictionary_" + mode)

    def _enter(self, send, unit=False):
        send(self.gui.click_on("#global-search-entry"))
        send({"type": "press", "key": "Control+a"})
        send({"type": "type", "text": "Lab Test Units" if unit else "Lab Test Types"})
        send(self._wait("units_menu" if unit else "menu"))
        self._wait("search")
        time.sleep(0.55)
        send(self._wait("search"))
        send({"type": "press", "key": "Control+a"})
        send({"type": "type", "text": self.series})
        send({"type": "press", "key": "Enter"})

    def open_list(self):
        self._enter(self.gui.act)
        self._rows(self.expected - 1)

    def _rows(self, n, unit=False):
        def check():
            rows = self.probe("units" if unit else "rows")
            if rows and len(rows) == len({x["entry"] for x in rows}) == len({x["code"] for x in rows}) == n:
                return rows

        return _wait(check, "dictionary_units_list" if unit else "dictionary_list_" + str(n))

    def _form(self, entry, code, kind):
        previous = None
        reason = "dictionary_form"

        def inspect():
            nonlocal previous, reason
            view = self.probe("form")
            if not view:
                return None
            try:
                row = _decode(view, entry, code, kind)
            except EpisodeError as exc:
                reason = str(exc)
                previous = None
                return None
            stable = row == previous
            previous = row
            return row if stable else None

        try:
            return _wait(inspect, "dictionary_form_wait", 6)
        except EpisodeError as exc:
            if str(exc) != "dictionary_form_wait":
                raise
            raise EpisodeError(reason) from None

    def _collect(self, perform, rows, targets, kind):
        items = []
        for entry in targets:
            queue = self._rows(len(rows))
            current = next((x for x in queue if x["entry"] == entry), None)
            if not current:
                raise EpisodeError("dictionary_entry_absent")
            if not current["selected"]:
                perform(current["action"])
            _wait(
                lambda: [x["entry"] for x in (self.probe("rows") or []) if x["selected"]] == [entry],
                "dictionary_selection",
            )
            perform(self._wait("switch"))
            items.append(self._form(entry, current["code"], kind))
            perform(self._wait("switch"))
            self._rows(len(rows))
        return items

    def read(self, perform, q):
        active = self._rows(self.expected - 1)
        labels = {x["entry"] for x in active}
        kind = q["kind"]
        items = self._collect(perform, active, [e for e in q["entries"] if e in labels], kind)
        rest = [e for e in q["entries"] if e not in labels]
        if rest:
            perform(self._wait("inactive"))
            archived = self._rows(1)
            items.extend(self._collect(perform, archived, rest, kind))
        if kind == "units":
            self._enter(perform, unit=True)
            units = {r["entry"]: r["code"] for r in self._rows(3, unit=True)}
            for item in items:
                if item["label"] not in units:
                    raise EpisodeError("dictionary_unit_unknown")
                item["unit"] = units[item["label"]]
        return {"items": items}


_VIEW = r"""
const [mode,series]=arguments;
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
function visible(el){
    if(!el || !el.getClientRects().length) return false;
    const r=el.getBoundingClientRect();
    if(!r.width||!r.height||r.top<0||r.left<0||r.right>innerWidth||r.bottom>innerHeight ||
        (el.clientWidth && el.scrollWidth>el.clientWidth+2)) return false;
    for(let n=el;n;n=n.parentElement){
        const s=getComputedStyle(n);
        if(s.visibility!=="visible" || s.display==="none" || +s.opacity===0) return false;
    }
    let surface=el;
    while(surface && getComputedStyle(surface).pointerEvents==="none") surface=surface.parentElement;
    if(!surface || ![.08,.5,.92].every(f=>{
        const hit=document.elementFromPoint(r.left+r.width*f,r.top+r.height/2);
        return hit && (el.contains(hit)||hit===surface);
    })) return false;
    return true;
}
function read(el){
    if(!visible(el)) return "";
    if(el.tagName==="SELECT") return el.selectedOptions[0]?.text.trim()||"";
    if(el.tagName==="INPUT") return el.value.trim();
    return el.innerText.trim();
}
if(mode==="login") return all(".login-dialog,.ask-dialog,input[type=password]").some(target);
if(all(".modal.in,.modal.show,.modal-backdrop").some(target)) return null;
if(mode==="menu"||mode==="units_menu"){
    const wanted=mode==="menu"?/(?:^|\/\s*)Lab Test Types(?:\s*\[readonly\])?$/i:
        /(?:^|\/\s*)Lab Test Units(?:\s*\[readonly\])?$/i;
    const choices=all(".global-search-text").filter(el=>target(el)&&wanted.test(el.innerText.trim()));
    return choices.length===1?target(choices[0]):null;
}
const root=document.querySelector("#tabs");
if(!root) return null;
const filter=all(".filter-box input[placeholder=Search]",root).find(target);
if(mode==="search") return target(filter);
if(mode==="inactive"||mode==="switch"){
    const pattern=mode==="switch"?/^switch(?: view)?$/i:/^show inactive records$/i;
    return target(all("button,a,[role=button]",root).find(e=>target(e) &&
        [e.title,e.innerText,e.getAttribute("data-original-title"),e.getAttribute("aria-label")]
            .some(s=>pattern.test((s||"").trim()))));
}
function rowFields(tr){
    const fields={};
    for(const td of all("td[data-title]",tr)){
        const label=td.dataset.title.replace(/[:\s]+$/,"").trim().toLowerCase();
        const spans=all("span,div",td).filter(e=>e.innerText.trim()&&!e.children.length);
        if(!visible(td)||spans.some(e=>!visible(e))) continue;
        fields[label]=read(td);
    }
    return fields;
}
if(mode==="rows"||mode==="units"){
    if(!filter) return null;
    const units=mode==="units";
    const entry=units?/^DX[0-9A-F]{2}-[A-Za-z]+$/:/^DX[0-9A-F]{2}-[A-F0-9]{5}$/;
    const code=units?/^U[A-F0-9]{5}$/:/^C[A-F0-9]{5}$/;
    for(const body of all("tbody",root)){
        const rows=[];
        for(const tr of body.rows){
            const cells=all("td[data-title]",tr);
            const name=cells.find(e=>target(e)&&read(e).startsWith(series+"-")&&entry.test(read(e)));
            const key=cells.find(e=>code.test(read(e)));
            if(!name || !key) break;
            const input=all("td.selection-state input",tr).find(target);
            rows.push({entry:read(name),code:read(key),
                selected:input?input.checked:tr.matches(".active,.selected,.info,[aria-selected=true]"),action:target(name)});
        }
        if(rows.length && rows.length===body.rows.length) return rows;
    }
    return null;
}
if(mode==="form"&&!filter){
    const values=[],active=[];
    for(const e of all("input:not([type=hidden]):not([type=password]),select,.form-control-static,.widget>span,output",root)){
        if(e.closest(".treeview,.filter-box,.dropdown-menu,td[data-title],.toolbar,.navbar")||
            e.matches("[type=radio],[type=button]")) continue;
        if(e.type==="checkbox"){
            if(visible(e)) active.push(e.checked);
        }else{
            const s=read(e);
            if(s && s.length<90) values.push(s);
        }
    }
    return {values,active,fields:all("tbody tr",root).map(rowFields)};
}
return null;
"""
