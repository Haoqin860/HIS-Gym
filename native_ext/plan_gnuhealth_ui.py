"""Sao reference using visible forms, related PUID dialogs and ordinary key presses."""

import re
import time
from datetime import datetime

from pilot.runner import EpisodeError


def wait(fn, code, seconds=6):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := fn():
            return value
        time.sleep(0.12)
    raise EpisodeError("gnu_plan_" + code)


def timestamp(text, locale):
    for layout in dict.fromkeys((locale, "%Y-%m-%d")):
        for clock in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
            try:
                return datetime.strptime(text, layout + " " + clock).isoformat(" ")
            except ValueError:
                pass
    raise EpisodeError("gnu_plan_time_format")


def summarize(records, q):
    if (
        len(records) != 3
        or len({r["plan"] for r in records}) != 3
        or len({r["patient"] for r in records}) != 2
    ):
        raise EpisodeError("gnu_plan_identity_set")
    own = [
        r
        for r in records
        if r["patient"] == q["patient"] and r["linked"] is False and not r["prn"] and not r["discontinued"]
    ]
    current = [r for r in own if r["active"] and not r["completed"]]
    closed = [r for r in own if not r["active"] and r["completed"]]
    if len(current) != 1 or len(closed) != 1 or closed[0]["end"] >= current[0]["start"]:
        raise EpisodeError("gnu_plan_active_scope")
    return dict(
        answer={
            k: current[0][k] for k in ("patient", "plan", "medicine", "start", "end", "frequency", "unit")
        },
        closed={k: closed[0][k] for k in ("start", "end")},
    )


class Desk:
    def __init__(self, gui, series, locale, expected):
        self.gui, self.series, self.locale, self.expected = gui, series, locale, expected

    def probe(self, mode):
        return self.gui.script(_VIEW, mode, self.series)

    def key(self, mode):
        return wait(lambda: self.probe(mode), mode)

    def open_list(self):
        send = self.gui.act
        send(self.gui.click_on("#global-search-entry"))
        send(dict(type="press", key="Control+a"))
        send(dict(type="type", text="Patient medications"))
        send(self.key("menu"))
        time.sleep(0.4)
        send(self.key("search"))
        send(dict(type="press", key="Control+a"))
        send(dict(type="type", text=f'Patient: "Synthetic Pair {self.series}"'))
        send(dict(type="press", key="Enter"))
        self.key("rows")

    def patient(self, perform):
        step = self.key("patient")
        perform(step["action"])
        if step.get("focus"):
            perform(dict(type="press", key="F2"))
        wait(lambda: self.probe("modal"), "patient_window")
        time.sleep(0.45)
        for i in range(5):
            record = self.probe("master")
            if not record:
                raise EpisodeError("gnu_plan_window")
            if record.get("key"):
                ident = record["key"]
                break
            if record.get("main") and not i:
                perform(record["main"])
            elif record.get("scroll"):
                perform(record["scroll"])
            else:
                raise EpisodeError("gnu_plan_no_puid")
            time.sleep(0.25)
        else:
            raise EpisodeError("gnu_plan_puid_scroll")
        for _ in range(3):
            if self.probe("focused"):
                break
            perform(dict(type="press", key="Tab"))
            time.sleep(0.18)
        if not self.probe("focused"):
            raise EpisodeError("gnu_plan_no_focus")
        perform(dict(type="press", key="Escape"))
        wait(lambda: not self.probe("modal"), "dismiss")
        time.sleep(0.35)
        return ident

    def read(self, perform, q):
        first = self.key("rows")
        if not first["selected"]:
            perform(first["point"])
            time.sleep(0.25)
        if not self.probe("form"):
            current = self.key("rows")
            if not current["selected"]:
                raise EpisodeError("gnu_plan_selection")
            if action := self.probe("switch"):
                perform(action)
            else:
                point = current["point"]
                perform(point)
                if not self.probe("form"):
                    refreshed = self.probe("rows")
                    if not refreshed or refreshed["point"] != point:
                        raise EpisodeError("gnu_plan_moved")
                    perform(point)
            wait(lambda: self.probe("form"), "open_course")
        records = []
        for i in range(self.expected):
            if i:
                perform(self.key("next"))
                time.sleep(0.45)
            if self.probe("general"):
                perform(self.key("general"))
            old = {r["plan"] for r in records}
            raw = wait(lambda: x if (x := self.probe("record")) and x["plan"] not in old else None, "note")
            for k in ("medicine", "start", "end", "active", "completed", "discontinued", "linked"):
                if raw.get(k) is None:
                    raise EpisodeError("gnu_plan_missing_" + k)
            raw["start"], raw["end"] = [timestamp(raw[k], self.locale) for k in ("start", "end")]
            raw["patient"] = self.patient(perform)
            if self.key("record")["plan"] != raw["plan"]:
                raise EpisodeError("gnu_plan_return")
            perform(self.key("extra"))
            dose = self.key("specific")
            for k in ("frequency", "unit", "prn"):
                if dose.get(k) is None:
                    raise EpisodeError("gnu_plan_missing_" + k)
            if not re.fullmatch(r"[1-9][0-9]{0,3}", dose["frequency"]):
                raise EpisodeError("gnu_plan_frequency_format")
            dose["frequency"] = int(dose["frequency"])
            perform(self.key("general"))
            if self.key("record")["plan"] != raw["plan"]:
                raise EpisodeError("gnu_plan_navigation")
            records.append(raw | dose)
        return summarize(records, q)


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
    if(el.tagName==="INPUT"||el.tagName==="TEXTAREA") return el.value.trim();
    return el.innerText.trim();
}
if(mode==="login") return all(".login-dialog,.ask-dialog,input[type=password]").some(target);
const modals=all(".modal.in,.modal.show").filter(m=>m.getClientRects().length&&+getComputedStyle(m).opacity>0);
if(mode==="modal") return !!modals.length;
function tab(root,name){
 const links=all("a[role=tab]",root).filter(e=>target(e)&&read(e).trim()===name&&!e.closest("li.active"));
 return links.length===1?target(links[0]):null;
}
if(mode==="master"||mode==="focused"){
 const dialog=modals[0];
 if(modals.length!==1||!dialog.matches(".window-form"))return null;
 if(mode==="focused")return dialog.contains(document.activeElement);
 const hits=all("input:not([type=hidden])",dialog).map(read).filter(t=>t===series+"-P1"||t===series+"-P2");
 const body=all(".modal-body,.panel-body,.modal-dialog",dialog).filter(boxed)
    .find(e=>e.scrollHeight>e.clientHeight+8);
 return {key:hits.length===1?hits[0]:null,main:tab(dialog,"Main"),
   scroll:body?{type:"scroll",dx:0,dy:260}:null};
}
function boxed(e){return e.getClientRects().length>0;}
if(modals.length)return null;
if(mode==="menu"){
 const results=all(".global-search-text").filter(e=>target(e)&&
   /^patient medications?$/i.test(e.innerText.trim().split("/").pop().replace(/\s*\[readonly\]$/i,"").trim()));
 return results.length===1?target(results[0]):null;
}
const root=document.querySelector("#tabs");
if(!root)return null;
if(mode==="search")return target(all(".filter-box input[placeholder=Search]",root).find(target));
if(mode==="switch"||mode==="next"){
 const regex=mode==="switch"?/^switch(?: view)?(?:$|\s*\()/i:/^next(?: record)?(?:$|\s*\()/i;
 return target(all("button,a,[role=button]",root).find(e=>target(e)&&
   [e.title,e.innerText,e.getAttribute("data-original-title"),e.getAttribute("aria-label")]
        .some(t=>regex.test((t||"").trim()))));
}
if(mode==="rows"){
 const lists=all("tbody",root).filter(b=>b.rows.length===3&&[...b.rows].every(r=>
     all("td",r).some(e=>read(e)==="Synthetic Pair "+series)));
 if(lists.length!==1)return null;
 const rows=[...lists[0].rows];
 const chosen=rows.map(r=>all("td.selection-state input",r).find(target)?.checked??
    r.matches(".active,.selected,.info,[aria-selected=true]"));
 const date=all("td[data-title]",rows[0]).find(e=>target(e)&&/^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}$/.test(read(e)));
 const point=target(date||all("td",rows[0]).find(e=>read(e)==="Synthetic Pair "+series));
 return point?{point,selected:chosen[0]&&!chosen.slice(1).some(Boolean)}:null;
}
if(mode==="form")return all("a[role=tab]",root).some(e=>target(e)&&/^Extra Info$/i.test(e.innerText.trim()));
if(mode==="general"||mode==="extra")return tab(root,mode==="extra"?"Extra Info":"General Info");
const controls=all("input:not([type=hidden]),select,textarea",root).filter(e=>
   !e.closest(".treeview,.filter-box,.dropdown-menu")&&visible(e));
const trim=s=>s.trim().toLowerCase().replace(/:$/,"").trim();
function field(name,type){
 const labels=all("label",root).filter(e=>trim(read(e))===name);
 const fields=controls.filter(e=>(!type||e.matches(type))&&labels.some(l=>{
    if(l.id&&e.getAttribute("aria-labelledby")===l.id||l.htmlFor&&l.htmlFor===e.id)return true;
    const a=l.getBoundingClientRect(),b=e.getBoundingClientRect();
    return a.right<=b.left&&b.left-a.right<72&&Math.abs((a.top+a.bottom)-(b.top+b.bottom))<32;
 }));
 return fields.length===1?fields[0]:null;
}
function value(e){return e&&read(e)||null;}
function tick(label){const el=field(label,"input[type=checkbox]");return el?el.checked:null;}
if(mode==="patient"){
 const el=field("patient",".form-many2one input");
 if(!el||!read(el).includes("Synthetic Pair "+series))return null;
 const icons=all(".icon-primary img",el.closest(".input-group")||el).filter(e=>target(e)&&
   [e.title,e.alt,e.getAttribute("data-original-title")].some(t=>/^open(?: the record)?$/i.test((t||"").trim())));
 if(icons.length===1)return {action:target(icons[0])};
 return target(el)?{action:target(el),focus:true}:null;
}
if(mode==="record"){
 const notes=controls.filter(e=>e.matches("textarea,input")&&
   new RegExp("^"+series+"-M[0-2]$").test(read(e)));
 const order=field("prescription",".form-many2one input");
 if(notes.length!==1)return null;
 return {plan:read(notes[0]),medicine:value(field("medicament",".form-many2one input")),
     start:value(field("start","input")),end:value(field("end","input")),
     active:tick("active"),completed:tick("course completed"),discontinued:tick("discontinued"),
     linked:order?read(order)!=="":null};
}
if(mode==="specific"){
 if(!tab(root,"General Info"))return null;
 const units=controls.filter(e=>e.matches("select")&&/^(seconds|minutes|hours|days|weeks)$/.test(read(e)));
 return {prn:tick("prn"),frequency:value(field("frequency","input:not(.form-many2one input)")),
     unit:units.length===1?read(units[0]):null};
}
return null;
"""
