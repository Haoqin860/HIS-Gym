"""Read the Patient list and each visible View Logs dialog in Sao."""

import re
import time

from pilot.runner import EpisodeError

from .clinic_gnuhealth_ui import _date, wait


class Desk:
    def __init__(self, gui, query, locale, count):
        self.gui, self.q, self.locale, self.count = gui, query, locale, count

    def probe(self, mode):
        return self.gui.script(_VIEW, mode, self.count, self.q["name"])

    def fetch(self, mode):
        return wait(lambda: self.probe(mode), "registration_" + mode, 9)

    def open_list(self):
        act = self.gui.act
        act(self.gui.click_on("#global-search-entry"))
        act({"type": "press", "key": "Control+a"})
        act({"type": "type", "text": "Patients"})
        act(self.fetch("menu"))
        self.fetch("search")
        time.sleep(0.4)
        act(self.fetch("search"))
        act({"type": "press", "key": "Control+a"})
        act({"type": "type", "text": self.q["name"]})
        act({"type": "press", "key": "Enter"})
        self.fetch("rows")

    def _log(self):
        # The form first displays a skeleton. Its footer moves when
        # the asynchronous log table finishes loading.
        prior = None
        repeats = 0

        def stable():
            nonlocal prior, repeats
            info = self.probe("opened")
            repeats = repeats + 1 if info and info == prior else 0
            prior = info
            return info if repeats >= 3 else None

        return wait(stable, "registration_log", 9)

    def _resume(self, perform, info):
        perform(info["close"])
        time.sleep(0.5)
        same = self.probe("opened")
        if same and same["stamp"] == info["stamp"]:
            if not same["focused"] and same.get("focus"):
                perform(same["focus"])
                time.sleep(0.2)
                same = self.probe("opened")
            if same and same["focused"] and same["stamp"] == info["stamp"]:
                perform({"type": "press", "key": "Escape"})
        try:
            self.fetch("rows")
        except EpisodeError:
            state = self.probe("diagnostic") or {}
            flags = "_".join(
                k
                for k in ("log", "other", "filter", "queue", "selected", "tree", "open", "overlay")
                if state.get(k) is True
            )
            raise EpisodeError("registration_return_" + (flags or "unknown")) from None

    def read(self, perform):
        rows = []
        patients = [r["patient"] for r in self.fetch("rows")]
        if len(set(patients)) != len(patients):
            raise EpisodeError("registration_duplicate")
        for patient in patients:
            current = next(r for r in self.fetch("rows") if r["patient"] == patient)
            if not current["selected"]:
                perform(current["action"])
            wait(
                lambda: [r["patient"] for r in self.probe("rows") or [] if r["selected"]] == [patient],
                "registration_selection",
            )
            perform(self.fetch("actions"))
            perform(self.fetch("logs"))
            info = self._log()
            stamp = info["stamp"]
            day = _date(stamp, self.locale)
            if not day or not re.search(r"\s\d{1,2}:\d\d:\d\d$", stamp):
                raise EpisodeError("registration_date")
            rows.append(dict(patient=patient, gender=current["gender"], day=day))
            self._resume(perform, info)
        return dict(start=self.q["start"], through=self.q["through"], rows=rows)


_VIEW = r"""
const [mode,size,name]=arguments;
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
if(mode==="diagnostic"){
    const modals=all(".modal.in,.modal.show").filter(e=>e.getClientRects().length);
    return {log:modals.some(e=>/Logs\s*\(/i.test(e.innerText)),
            other:modals.some(e=>!/Logs\s*\(/i.test(e.innerText)),
            filter:!!all(".filter-box input[placeholder=Search]").find(target),
            queue:all("#tabs tbody").some(e=>e.rows.length===size),
            tree:!!all("#tabs .treeview").find(e=>e.getClientRects().length),
            selected:!!all("#tabs tr.selected,#tabs tr.active").find(target),
            open:!!all("#tabs .dropdown.open").find(target),
            overlay:!!all(".modal-backdrop").find(target)};
}
if(mode==="opened"){
    const m=all(".modal.in,.modal.show").find(e=>/Logs\s*\(/i.test(e.innerText)&&target(e));
    if(!m)return null;
    const cells=all("td",m);
    const named=label=>{
        const cell=cells.find(e=>read(e).replace(/:$/,"").trim().toLowerCase()===label);
        return read(cell?.nextElementSibling?.querySelector("input[readonly]"));
    };
    const stamp=named("created at");
    if(!stamp||named("model")!=="gnuhealth.patient") return null;
    const close=all(".modal-footer button",m).find(e=>target(e)&&/^(cancel|close)$/i.test(e.innerText.trim()))
               || all(".modal-header button.close",m).find(target);
    const focus=all("input[readonly]",m).find(e=>target(e)&&read(e)===stamp);
    if(close)return {stamp,close:target(close),focus:target(focus),focused:m.contains(document.activeElement)};
    return null;
}
if(all(".modal.in,.modal.show,.modal-backdrop").some(target)) return null;
if(mode==="menu"){
    const matches=all(".global-search-text").filter(e=>target(e) &&
        /^(?:Health\s*\/\s*)?Patients(?:\s*\[readonly\])?$/i.test(e.innerText.trim()));
    return matches.length===1?target(matches[0]):null;
}
const root=document.querySelector("#tabs");
if(!root) return null;
const filter=all(".filter-box input[placeholder=Search]",root).find(target);
if(mode==="search") return target(filter);
if(mode==="actions")return target(all(".toolbar .navbar-brand.dropdown-toggle",root).find(target));
if(mode==="logs") return target(all(".toolbar .dropdown-menu a",root).find(e=>
    target(e)&&/^view logs\b/i.test(e.innerText.trim())));
if(mode==="rows"&&filter){
    for(const body of all("tbody",root)){
        if(body.rows.length!==size)continue;
        const rows=[];
        for(const tr of body.rows){
            const cells=all("td[data-title]",tr);
            const values=cells.map(read);
            const code=cells.find(e=>/^RG[A-F0-9]{7}$/.test(read(e)));
            const gender=values.find(v=>/^(?:female|male|m|f)$/i.test(v));
            if(!gender||!target(code)||!values.some(v=>v.includes(name)))break;
            rows.push({patient:read(code),gender:gender[0].toUpperCase(),
                selected:tr.matches(".active,.selected,.info,[aria-selected=true]"), action:target(code)});
        }
        if(rows.length===size) return rows;
    }
}
return null;
"""
