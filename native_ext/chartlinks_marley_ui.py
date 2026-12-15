"""Check a chart, transfer history and linked encounter through visible Desk controls."""

import re
from datetime import datetime

if __package__:
    from . import ward_marley_worker as ward
else:
    import ward_marley_worker as ward

shared, check = ward.shared, ward.check
ROOT = "/app/patient"
_VIEW = (
    ward._DOM.split("const stay = ")[0].replace(
        "[r.left+1,r.right-1]", "[Math.ceil(r.left+1),Math.floor(r.right-1)]"
    )
    + r"""
const [phase,expected,key]=arguments;
const all=(s,r=document)=>[...r.querySelectorAll(s)];
const text=e=>(e.innerText||"").trim().replace(/\s+/g," ");
const path=decodeURIComponent(location.pathname).replace(/\/$/,"");
// The root scrollport clips at the viewport, already checked below.
// Its document-space rectangle moves with scrolling. Body overflow
// propagates to that same viewport when root overflow is visible.
function viewportClip(a){
 if(a===document.documentElement||a===document.scrollingElement)return true;
 if(a!==document.body)return false;
 const html=getComputedStyle(document.documentElement);
 return html.overflowX==="visible"&&html.overflowY==="visible"
}
function rendered(element, r){
 const css=getComputedStyle(element);
 if(!box(element)||!r||css.fontSize==="0px"||!r.width||!r.height||
    r.left<0||r.right>innerWidth||r.top<0||r.bottom>innerHeight)return false;
 for(let a=element.parentElement;a;a=a.parentElement){
   if(viewportClip(a))continue;
   const style=getComputedStyle(a), bounds=a.getBoundingClientRect();
   if(style.overflowX!=="visible"&&(r.left<bounds.left-1||r.right>bounds.right+1))return false;
   if(style.overflowY!=="visible"&&(r.top<bounds.top-1||r.bottom>bounds.bottom+1))return false;
 }
 return [r.left+1,r.left+r.width/2,r.right-1].every(x=>{
    const h=document.elementFromPoint(x,r.top+r.height/2);
    return !!h&&(element.contains(h)||(css.pointerEvents==="none"&&h.contains(element)));
 });
}
// A Frappe disabled Link may paint short text in a wide, partly occluded
// box. Check the glyph range itself, independently of the padded border.
function rangeReason(element,r){
 if(!r||!box(element)||!r.height||!r.width||r.left<0||r.right>innerWidth||
    r.top<0||r.bottom>innerHeight)return "offscreen";
 const css=getComputedStyle(element);
 if(css.fontSize==="0px"||/rgba\(.*,\s*0\)$/.test(css.color)||css.visibility!=="visible")return "style";
 for(let a=element;a;a=a.parentElement){
    if(viewportClip(a))continue;
    const style=getComputedStyle(a),b=a.getBoundingClientRect();
    const edges=[["left",b.left-r.left,style.overflowX],["right",r.right-b.right,style.overflowX],
                 ["top", b.top-r.top,style.overflowY],["bottom", r.bottom-b.bottom,style.overflowY]];
    for(const [side,distance,overflow] of edges){
       if(overflow==="visible"||distance<=.5)continue;
       const scope=a===element?"own":a.closest(".frappe-control")?"inner":a.closest(".form-layout")?"section":"outer";
       const size=distance<2?"thin":distance<6?"small":"large";
       return ["clip",scope,side,size].join("")
    }
 }
 // Sample the interior of each word. A pointer-transparent element may
 // hit its own ancestor but never a sibling overlay.
 for(const dy of [.28,.53,.75]){
   for(let x=Math.ceil(r.left+1);x<=Math.floor(r.right-1);x+=2){
     const hit=document.elementFromPoint(x,Math.floor(r.top+r.height*dy));
     if(!hit||!(element.contains(hit)||(css.pointerEvents==="none"&&hit.contains(element))))return "covered";
   }
 }
 return "clear";
}
function painted(element){
 return !element.scrollLeft&&(!element.clientWidth||element.scrollWidth<=element.clientWidth+2)&&
   rendered(element,box(element))
}

const overlays=all(".modal,.modal-backdrop,[role=dialog],#freeze").filter(box);
const forms=all(".form-layout").filter(box);
const route=path===expected;
const rx={patient:/^P[A-F0-9]{7}$/,inpatient_record:/^S[A-F0-9]{7}$/,admission_encounter:/^V[A-F0-9]{7}$/,
          status:/^(?:Completed|Admitted|Discharged)$/,inpatient_status:/^Admitted$/};
const widgets=k=>all(".form-layout [data-fieldname='"+k+"']").filter(e=>!e.closest(".form-in-grid,.grid-row"));
const grid=widgets("inpatient_occupancies").find(box);
const rows=grid?all(".grid-body .grid-row",grid).filter(box):[];
if(phase==="diagnostic"){
   const modal=overlays.map(text).join(" ");
   const ws=widgets(key);
   return [route?"same":"other",overlays.length?(/permission|denied/i.test(modal)?"rights":"popup"):forms.length?"form":"pending",
     ws.some(box)?"cell":ws.length?"hidden":"absent",rows.length===0?"none":rows.length===2?"two":rows.length===3?"three":"some",
     ws.some(w=>all("a",w).some(a=>click(a)))?"anchor":"plain"].join("_")
}
if(!route||overlays.length||!forms.length)return null;
function cells(w,pattern){
  const hits=new Set();
  const walker=document.createTreeWalker(w,NodeFilter.SHOW_TEXT);
  while(walker.nextNode()){
     const n=walker.currentNode,e=n.parentElement,s=n.data.trim();
     if(!s||!pattern.test(s)||!e||!box(e)||e.closest("option,script,style,.help-box,.dropdown-menu,.tooltip,.popover,.control-label"))continue;
     const range=new Range(),i=n.data.indexOf(s);
     range.setStart(n,i);
     range.setEnd(n,i+s.length);
     if(rangeReason(e,range.getBoundingClientRect())==="clear")hits.add(s)
  }
  for(const b of all("input:not([type=hidden]):not([type=password])",w)){
      if(painted(b)&&pattern.test(b.value.trim()))hits.add(b.value.trim())
  }
  return [...hits]
}
function single(w,r){
 const values=cells(w,r);
 return values.length===1?values[0]:null
}
function show(w){
 const pane=w.closest(".tab-pane");
 if(pane&&!box(pane)){
    const a=all("a.nav-link,[role=tab]").find(e=>click(e)&&pane.id&&
       (e.hash==="#"+pane.id||e.getAttribute("aria-controls")===pane.id||e.getAttribute("data-target")==="#"+pane.id));
    if(a)return click(a)
 }
 const section=w.closest(".form-section")?.querySelector(".section-head.collapsed");
 if(section&&click(section))return click(section);
 return move(w)
}
if(phase==="open"){
 const blocks=all(".page-head,#navbar-breadcrumbs,.form-sidebar,.form-layout [data-fieldname=name]").filter(box);
 const names=new Set(blocks.flatMap(w=>cells(w,rx[key])));
 if(names.size!==1)return null;
 const value=[...names][0];
 if(!path.endsWith("/"+value))return null;
 return {value};
}
if(phase==="moves"){
 if(!grid){
    const a=widgets("inpatient_occupancies").map(show).find(Boolean);
    return a?{action:a}:null
 }
 const allRows=[];
 for(const r of rows){
    const ix=all(".row-index,.grid-form-row-index",r).filter(box).flatMap(e=>cells(e,/^[1-9]\d?$/));
    const bed=single(r,/^B[A-F0-9]{7}$/);
    const since=single(r,/^\d{4}-\d\d-\d\d \d\d:\d\d(?::\d\d)?(?: (?:AM|PM))?$/i);
    if(ix.length!==1||!bed||!since){
       const mv=move(r);
       if(mv)return {action:mv}
       return null
    }
    allRows.push({idx:Number(ix[0]),bed,since});
 }
 if(allRows.length>=2)return {value:allRows};
 const a=show(grid);
 return a?{action:a}:null
}
let action;
for(const w of widgets(key)){
 if(box(w)){
    const value=single(w,rx[key]);
    if(phase==="field"&&value)return {value};
    if(phase==="follow"&&value){
       const anchors=all("a[href]",w).filter(a=>a.origin===location.origin&&click(a)&&a.target!=="_blank"&&
             single(a,rx[key])===value &&
             decodeURIComponent(a.pathname).replace(/\/$/,"")===(key==="inpatient_record"?"/app/inpatient-record/":"/app/patient-encounter/")+value);
       if(anchors.length===1)return {action:click(anchors[0]),target:value}
    }
 }
 action ||= show(w);
}
return action?{action}:null
"""
)


def stamp(value):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d %I:%M:%S %p", "%Y-%m-%d %I:%M %p"):
        try:
            return datetime.strptime(value, fmt).isoformat(" ", timespec="seconds")
        except ValueError:
            continue
    raise shared._Diagnostic("chartlinks_clock")


def resolve(rows, query):
    check(
        len(rows) in (2, 3)
        and len({x["bed"] for x in rows}) == len(rows)
        and [x["idx"] for x in rows] == list(range(1, len(rows) + 1)),
        "chartlinks_grid",
    )
    starts = [stamp(x["since"]) for x in rows]
    check(starts == sorted(set(starts)) and starts[-1] <= query["at"], "chartlinks_times")
    current = rows[-1]
    check(current["bed"] == query["bed"], "chartlinks_destination")
    return dict(bed=current["bed"], occupancy=current["idx"], since=starts[-1], at=query["at"])


class Desk(ward.Desk):
    def view(self, phase, key):
        try:
            return self.stable("links_" + phase, _VIEW, phase, self.path, key)
        except shared._Diagnostic:
            hint = self.browser.evaluate(_VIEW, "diagnostic", self.path, key)
            if not re.fullmatch(
                "(?:same|other)_(?:rights|popup|form|pending)_(?:cell|hidden|absent)_(?:none|two|three|some)_(?:anchor|plain)",
                hint or "",
            ):
                hint = "unknown"
            raise shared._Diagnostic("chartlinks_" + phase + "_" + key + "_" + hint) from None

    def open(self):
        self.path = ROOT + "/" + self.query["patient"]
        self.browser.open(self.path)
        check(self.view("open", "patient")["value"] == self.query["patient"], "chartlinks_handoff")
        self.steps = self.reference()

    def read_field(self, field, phase="field"):
        for _ in range(14):
            found = self.view(phase, field)
            if "value" in found:
                return found["value"]
            yield dict(action=found["action"])
            if "target" in found:
                return found["target"]
        raise shared._Diagnostic("chartlinks_scroll_" + field)

    def follow(self, key, path):
        seen = yield from self.read_field(key)
        clicked = yield from self.read_field(key, "follow")
        check(seen == clicked, "chartlinks_redirect")
        self.path = path + "/" + seen
        check(self.view("open", key)["value"] == seen, "chartlinks_landed")
        return seen

    def reference(self):
        patient = self.view("open", "patient")["value"]
        check(patient == self.query["patient"], "chartlinks_visible_patient")
        check((yield from self.read_field("inpatient_status")) == "Admitted", "chartlinks_admitted")
        stay = yield from self.follow("inpatient_record", "/app/inpatient-record")
        check((yield from self.read_field("patient")) == patient, "chartlinks_stay_patient")
        check((yield from self.read_field("status")) == "Admitted", "chartlinks_status")
        moves = yield from self.read_field("inpatient_occupancies", "moves")
        active = resolve(moves, self.query)
        visit = yield from self.follow("admission_encounter", "/app/patient-encounter")
        check((yield from self.read_field("patient")) == patient, "chartlinks_encounter_patient")
        yield dict(records=dict(patient=patient, encounter=visit, stay=stay, **active))
