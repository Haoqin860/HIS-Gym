"""Follow the source request and report through the two native lab worklists."""

import re
import time
from datetime import datetime

from pilot.runner import EpisodeError

from . import lab_gnuhealth_ui as lab

_PANEL = r"""
const mode=arguments[0],root=document.querySelector("#tabs");
if(!root||[...document.querySelectorAll(".modal.in,.modal.show,.modal-backdrop")].some(e=>e.getClientRects().length))return null;
const all=(s,p=root)=>[...p.querySelectorAll(s)];
function target(e){
 if(!e)return null;
 const b=e.getBoundingClientRect();
 if(!b.width||!b.height||b.top<0||b.left<0||b.right>innerWidth||b.bottom>innerHeight)return null;
 for(let o=e;o;o=o.parentElement){
    const s=getComputedStyle(o);
    if(s.display==="none"||s.visibility!=="visible"||!+s.opacity)return null;
 }
 let x=Math.floor(b.left+b.width/2),y=Math.floor(b.top+b.height/2);
 return e.contains(document.elementFromPoint(x,y))?{type:"click",x,y}:null;
}
const readable=e=>{
 if(!target(e)||e.scrollLeft||e.scrollTop||(e.clientWidth&&e.scrollWidth>e.clientWidth+2)||
        (e.clientHeight&&e.scrollHeight>e.clientHeight+2))return "";
 const text=e.innerText.trim();
 if(all("*",e).some(s=>s.getClientRects().length&&s.innerText?.trim()===text&&s.clientWidth&&s.scrollWidth>s.clientWidth+2))return "";
 const b=e.getBoundingClientRect();
 return [.1,.5,.9].every(f=>e.contains(document.elementFromPoint(b.left+b.width*f,b.top+b.height/2)))?text:"";
};
if(mode==="menu"){
 const choices=all(".global-search-text",document).filter(e=>target(e)&&
       /\blab(?:oratory)? (?:test )?requests?\s*$/i.test(e.innerText.trim()));
 return choices.length===1?target(choices[0]):null;
}
const bar=all(".navbar-header a.navbar-brand.dropdown-toggle").find(e=>target(e)&&
      /\blab(?:oratory)? (?:test )?requests?\s*(?:\[readonly\])?$/i.test(e.innerText.trim()));
if(!bar)return null;
const filter=all(".filter-box input[placeholder=Search]").find(e=>target(e)&&!e.disabled);
if(mode==="search")return target(filter);
if(!filter)return null;
const items=[];
for(const tr of all("tbody tr")){
 const cells=all("td[data-title]",tr);
 const get=pat=>readable(cells.find(v=>pat.test(v.getAttribute("data-title").trim().replace(/:$/,"").trim())));
 const q=get(/^order$/i), state=get(/^state$/i),patient=get(/^source name$/i),test=get(/^test type$/i);
 if(/^[0-9]{3}[ ,]?[0-9]{3}$/.test(q)&&/^Tested$/i.test(state)&&
     patient==="Case Twin" && /^Assay [A-F0-9]{4}$/.test(test)){
    items.push({request:q.replace(/[ ,]/g,""),state,test});
 }
}
return items.length&&items.length<=6?items:null;
"""


def finished(value, locale):
    for fmt in (locale, "%Y-%m-%d"):
        for clock in ("%H:%M:%S", "%I:%M:%S %p"):
            try:
                return datetime.strptime(value, fmt + " " + clock).isoformat(" ")
            except ValueError:
                pass
    return None


def inspect(display, fields, locale):
    def note(k, v):
        if fields.setdefault(k, v) != v:
            raise EpisodeError("lab_origin_inconsistent_" + k)

    for label, text in display:
        title = label.strip().rstrip(":").strip().casefold()
        raw = " ".join(text.split())
        if title == "order" and re.fullmatch(r"\d{3}[, ]?\d{3}", raw):
            note("request", re.sub("[, ]", "", raw))
        if title.startswith("finished on"):
            stamp = finished(raw, locale)
            if stamp:
                note("finished_at", stamp)
        if raw.lower() == "done":
            note("state", "Done")
        if re.fullmatch(r"Assay [A-F0-9]{4}", raw):
            note("test", raw)
        if re.fullmatch(
            r"(?:AX|BY) [0-9]+\.[0-9]{2} AU/(?:mL|L) \| (?:AX|BY) [0-9]+\.[0-9]{2} AU/(?:mL|L)", raw
        ):
            note("results", [item.split() for item in raw.split(" | ")])


class Desk(lab.Desk):
    def __init__(self, gui, series, locale, *, expected):
        if expected != 6:
            raise EpisodeError("lab_origin_cohort")
        super().__init__(gui, series, locale)

    def original(self, mode):
        return self.gui.script(_PANEL, mode)

    def order_ids(self):
        items = self.original("rows")
        return sorted({row["request"] for row in items}) if items else None

    def read(self, perform, target):
        self.widened = False
        self.events = {}
        row = dict(report=target)
        queue = lab._wait(lambda: self.probe("rows"), "lab_origin_rows")
        selected = [x for x in queue if x["report"] == target]
        if len(queue) != 6 or len(selected) != 1:
            raise EpisodeError("lab_origin_unique")
        item = selected[0]
        inspect(item["display"], row, self.locale)
        perform(item["click"])
        lab._wait(
            lambda: [x["report"] for x in self.probe("rows") or [] if x["selected"]] == [target],
            "lab_origin_select",
            4,
        )
        self._switch(perform)
        lab._wait(lambda: self.probe("opened"), "lab_origin_form")
        tried = set()
        for turn in range(25):
            time.sleep(0.4)
            view = self._view("form")
            if not view or (view["reports"] and view["reports"] != [target]):
                raise EpisodeError("lab_origin_drift")
            inspect(view["display"], row, self.locale)
            names = ("patient", "test", "request", "state", "results", "finished_at")
            missing = [name for name in names if name not in row]
            if not missing:
                break
            if turn < 2:
                continue
            if "patient" in missing and (view.get("link") or view.get("focus")):
                self._linked_key(perform, row, view)
                continue
            if not self._advance(perform, view, tried, 9):
                break
        if missing:
            raise EpisodeError("lab_origin_missing_" + "_".join(missing))
        perform(self.gui.click_on("#global-search-entry"))
        perform(dict(type="press", key="Control+a"))
        perform(dict(type="type", text="Lab Test Requests"))
        perform(lab._wait(lambda: self.original("menu"), "lab_origin_menu"))
        perform(lab._wait(lambda: self.original("search"), "lab_origin_search"))
        perform(dict(type="press", key="Control+a"))
        perform(dict(type="type", text="Order: " + row["request"]))
        perform(dict(type="press", key="Enter"))

        def match():
            rows = self.original("rows")
            if (
                rows
                and len(rows) == 1
                and rows[0]["request"] == row["request"]
                and rows[0]["test"] == row["test"]
            ):
                return rows[0]

        order = lab._wait(match, "lab_origin_order", 8)
        row["request_state"] = order["state"]
        del row["test"]
        return row
