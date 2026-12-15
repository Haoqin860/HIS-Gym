"""Read the requested lab, its service request and actual UOM labels from Desk."""

import re
from datetime import datetime

if __package__:
    from . import ward_marley_worker as ward
else:
    import ward_marley_worker as ward

shared, check = ward.shared, ward.check
ID = re.compile(r"Links-P01-[0-9a-f]{16}")
UOM = re.compile(r"[A-Za-z]+/[A-Za-z]+")
_VIEW = (
    shared._DOM
    + r"""
const [phase,kind,expected,name,index]=arguments;
const base={report:"/app/lab-test",order:"/app/service-request",unit:"/app/lab-test-uom"}[kind];
const path=decodeURIComponent(location.pathname).replace(/\/$/,"");
const list=path.toLowerCase()===base||path.toLowerCase()===base+"/view/list";
const key=/^Links-P01-[0-9a-f]{16}$/;
const all=(s,r=document)=>[...r.querySelectorAll(s)];
const txt=e=>(e.innerText||"").trim();
const forms=all(".form-layout").filter(e=>box(e)&&!e.closest(".form-in-grid,.modal"));
const form=forms.length===1?forms[0]:null;
const rows=all(".list-row").filter(box);
const modal=all(".modal,[role=dialog]").filter(box);
const grid=all(".grid-row-open").filter(box);
const overlays=all("#freeze,.modal-backdrop").filter(box);
function seen(e) {
 const b=box(e);
 if(!b||b.top<0||b.left<0||b.bottom>innerHeight||b.right>innerWidth||
      (e.clientWidth&&e.scrollWidth>e.clientWidth+2)||e.scrollLeft)return false;
 return [.12,.5,.88].every(f=>{
   const t=document.elementFromPoint(b.x+f*b.width,b.y+b.height*.5);
   return t&&(e.contains(t)||getComputedStyle(e).pointerEvents==="none"&&t.contains(e));
 });
}
function reveal(e){
 const b=box(e);if(!b)return null;
 const dy=Math.max(-465,Math.min(465,Math.round(b.y+b.height/2-innerHeight*.52)));
 return Math.abs(dy)>18?{action:{type:"scroll",dx:0,dy}}:null;
}
function headings(){
 const labels=[];
 for(const root of all(".page-head,.form-sidebar,#navbar-breadcrumbs,.breadcrumb").filter(box)){
   const walk=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
   while(walk.nextNode()){
     const node=walk.currentNode,t=node.data.trim(),p=node.parentElement;
     if(!t||!box(p))continue;
     const r=document.createRange();r.selectNodeContents(node);
     const b=r.getBoundingClientRect();
     if(!b.width||!b.height||b.left<0||b.top<0||b.right>innerWidth||b.bottom>innerHeight)continue;
     if([b.x+1,b.x+b.width/2,b.right-1].every(x=>p.contains(document.elementFromPoint(x,b.y+b.height/2))))labels.push(t);
   }
 }
 return labels;
}
const parts=form?all("[data-fieldname=normal_test_items] .grid-body .grid-row",form).filter(e=>
      box(e)&&!e.closest(".grid-heading-row,.grid-footer")):[];
const requested=index==null?form:parts.length===2?parts[index]:null;
const slots=requested&&name?all("[data-fieldname='"+name+"']",requested)
   .filter(w=>w.matches(".frappe-control,.form-group,.grid-static-col")&&
        (index==null?!w.closest(".grid-row"):w.closest(".grid-row")===requested)):[];
const controls=w=>all("input:not([type=hidden]):not([type=password]),select,.control-value,.like-disabled-input,.static-area",w)
   .filter(e=>box(e)&&(!e.matches("input,select")||e.disabled||e.readOnly));
if(phase==="state"){
 const shown=slots.filter(box),fields=shown.flatMap(controls);
 return [list?"list":form?"form":"other",modal.length?"dialog":grid.length?"grid":overlays.length?"overlay":"plain",
 rows.length>3?"many":String(rows.length),!slots.length?"absent":!shown.length?"hidden":!fields.length?"blank":
     fields.some(seen)?"format":"clip"].join("_");
}
if(modal.length||overlays.length&&!(grid.length===1&&overlays.every(e=>e.matches("#freeze.modal-backdrop.grid-form"))))return null;
if(phase==="narrow"||phase==="hit"){
 if(!list||kind!=="report")return null;
 const ids=all('.standard-filter-section input[data-fieldname=name],.standard-filter-section [data-fieldname=name] input,.standard-filter-section input[placeholder=ID]')
     .filter(e=>click(e)&&!e.disabled&&!e.readOnly);
 if(ids.length!==1)return null;
 const input=ids[0];
 if(phase==="narrow")return !input.value?{action:click(input)}:null;
 // Search by the ID supplied by the user, never select from hidden URLs.
 // An exact filter with a single visible row must match the route guard.
 if(!key.test(expected)||rows.length!==1||input.value.trim()!==expected)return null;
 const buttons=all("a[href]",rows[0]).filter(e=>e.origin===location.origin&&click(e)&&
     e.pathname.replace(/\/$/,"")===base+"/"+expected);
 if(!buttons.length)return null;
 return {action:click(buttons[0])};
}
if(phase==="list"){
 if(!list||rows.length!==(kind==="unit"?2:3))return null;
 const out=[];
 for(const row of rows){
   const a=all("a[href]",row).find(e=>e.origin===location.origin&&e.pathname.startsWith(base+"/")&&
        key.test(e.pathname.split("/")[3])&&click(e));
   if(!a)return null;
   out.push({path:a.pathname.replace(/\/$/,""),action:click(a)});
 }
 return out;
}
if(phase==="search"){
 const input=all("input#navbar-search, .navbar .search-bar input[type=text], .navbar input[type=search]")
    .find(e=>click(e)&&!e.disabled&&!e.readOnly&&!e.value);
 return input?{action:click(input)}:null;
}
if(phase==="lookup"){
 const options=all(".navbar .awesomplete li,.navbar [role=option],#navbar-search-results li").filter(e=>
   seen(e)&&click(e)&&/^(?:Lab Test UOMs? List|List (?:of )?Lab Test UOMs?)$/i.test(txt(e).replace(/\s+/g," ")));
 return options.length===1?{action:click(options[0])}:null;
}
if(!form||list||path!==expected||!path.startsWith(base+"/"))return null;
if(phase==="opened")return true;
if(phase==="back"){
 const a=all("#navbar-breadcrumbs a[href], .breadcrumb a[href], .page-head a[href],.navbar a[href]").find(e=>{
    const route=e.pathname.toLowerCase().replace(/\/$/,"");
    return e.origin===location.origin&&e.target!=="_blank"&&(route===base||route===base+"/view/list")&&click(e);
 });
 return a?{action:click(a)}:null;
}
if(phase==="close"){
 if(!grid.length)return {closed:true};
 const close=grid.length===1&&grid[0]===requested&&all(".grid-form-heading button.grid-collapse-row",requested)
     .find(e=>click(e)&&!e.disabled);
 return close?{action:click(close)}:null;
}
if(phase==="pasteBox"||phase==="pasted"){
 const inputs=all("#navbar-search, .navbar input.search-bar, .navbar .search-bar input").filter(e=>
    e.matches('input:not([type=password])')&&!e.disabled&&!e.readOnly&&seen(e)&&click(e));
 if(inputs.length!==1)return null;
 const el=inputs[0];
 if(phase==="pasteBox")return el.value?null:{action:click(el)};
 if(document.activeElement!==el||el.selectionStart!==el.selectionEnd)return null;
 return key.test(el.value)&&path===base+"/"+el.value?{value:el.value}:null;
}
if(phase==="identity"){
 const t=headings().find(v=>key.test(v)&&path===base+"/"+v);
 if(t)return {value:t};
 const sub=all(".page-head h6, .page-head .sub-heading, .page-head .title-sub-text")
      .filter(e=>click(e)&&getComputedStyle(e).cursor==="copy"&&txt(e));
 return sub.length===1?{copy:click(sub[0])}:null;
}
if(phase==="field"&&name==="name"){
 const t=headings().find(v=>key.test(v)&&path===base+"/"+v);
 if(t)return {value:t};
}
if(phase==="field"&&kind==="report"&&name==="status"){
 const t=headings().find(v=>/^(Approved|Completed|Rejected)$/.test(v));
 if(t)return {value:t};
}
let move;
for(const w of slots){
 const section=w.closest(".form-section"),head=section?.querySelector(".section-head.collapsed");
 if(head&&click(head))return {action:click(head)};
 if(!box(w)){move ||= reveal(head);continue;}
 if(phase==="follow"){
    for(const el of all("a[href]",w).filter(e=>box(e)&&e.target!=="_blank"&&e.origin===location.origin)){
       if(seen(el)&&click(el)&&key.test(txt(el))&&el.pathname==="/app/service-request/"+txt(el))
          return {action:click(el),path:el.pathname,value:txt(el)};
       move ||= reveal(el);
    }
    continue;
 }
 for(const e of controls(w)){
    if(!seen(e)){move ||= reveal(e);continue;}
    const v=e.tagName==="SELECT"?e.selectedOptions[0]?.innerText.trim():e.tagName==="INPUT"?e.value.trim():txt(e);
    if(v&&!(name==="name"&&base+"/"+v!==path))return {value:v};
 }
}
if(move)return move;
if(index!=null&&requested&&!grid.length){
 const open=all(".btn-open-row,.grid-row-open-button",requested).find(e=>box(e));
 if(open&&click(open))return {action:click(open)};
 return reveal(open);
}
return null;
"""
)


def approved(text):
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %I:%M:%S %p"):
        try:
            return datetime.strptime(text, pattern).isoformat(" ")
        except ValueError:
            pass
    raise shared._Diagnostic("report_approval_precision")


class Desk(ward.Desk):
    def probe(self, phase, kind, path=None, name=None, index=None):
        args = (kind, path, name, index)
        try:
            return self.stable("report", _VIEW, phase, *args)
        except shared._Diagnostic:
            state = self.browser.evaluate(_VIEW, "state", *args)
            if not isinstance(state, str) or not re.fullmatch(
                r"(list|form|other)_(dialog|grid|overlay|plain)_([0-3]|many)_(absent|hidden|blank|format|clip)",
                state,
            ):
                state = "unknown"
            for n, label in enumerate(("zero", "one", "two", "three", "four")):
                state = state.replace("_" + str(n) + "_", "_" + label + "_")
            raise shared._Diagnostic("_".join(["report", kind, phase, name or "base", state])) from None

    def open(self):
        self.browser.open("/app/lab-test/view/list")
        self.probe("list", "report")
        self.steps = self.reference()

    def value(self, kind, path, field, index=None):
        for _ in range(10):
            step = self.probe("field", kind, path, field, index)
            if "value" in step:
                return step["value"]
            yield step
        raise shared._Diagnostic("report_scroll_" + field)

    def identity(self, kind, path):
        shown = self.probe("identity", kind, path)
        if "value" in shown:
            return shown["value"]
        # A click on Desk's visibly marked copy subtitle is a normal UI
        # action. Read only text painted in an initially blank search field.
        yield {"action": shown["copy"]}
        yield self.probe("pasteBox", kind, path)
        yield {"action": {"type": "press", "key": "Control+v"}}
        value = self.probe("pasted", kind, path)["value"]
        for key in ("Control+a", "Backspace", "Escape"):
            yield {"action": {"type": "press", "key": key}}
        return value

    def candidate(self, kind):
        routes = [r["path"] for r in self.probe("list", kind)]
        check(len(set(routes)) == len(routes), "report_duplicates")
        for i, path in enumerate(routes):
            current = self.probe("list", kind)
            check(sorted(routes) == sorted(r["path"] for r in current), "report_changed")
            yield dict(action=next(r["action"] for r in current if r["path"] == path))
            self.probe("opened", kind, path)
            ident = yield from self.identity(kind, path)
            check(ID.fullmatch(ident), "report_id")
            if kind == "report" and ident == self.query["report"]:
                return path, ident
            if kind == "unit":
                yield dict(unit=ident, label=(yield from self.value(kind, path, "lab_test_uom")))
            if i + 1 < len(routes):
                yield self.probe("back", kind, path)
        check(kind == "unit", "report_not_found")

    def reference(self):
        narrow = self.browser.evaluate(_VIEW, "narrow", "report", None, None, None)
        if narrow:
            report = self.query["report"]
            yield narrow
            yield dict(action=dict(type="type", text=report))
            yield dict(action=dict(type="press", key="Enter"))
            yield self.probe("hit", "report", report)
            path = "/app/lab-test/" + report
            self.probe("opened", "report", path)
        else:
            path, report = yield from self.candidate("report")
        state = yield from self.value("report", path, "status")
        check(state == "Approved", "report_version")
        at = approved((yield from self.value("report", path, "approved_date")))
        patient = yield from self.value("report", path, "patient")
        panel = yield from self.value("report", path, "template")
        items = []
        for index in (0, 1):
            row = []
            for name in ("lab_test_name", "result_value", "lab_test_uom"):
                row.append((yield from self.value("report", path, name, index)))
            items.append(row)
            close = self.probe("close", "report", path, None, index)
            if "action" in close:
                yield close
        for _ in range(12):
            follow = self.probe("follow", "report", path, "service_request")
            yield dict(action=follow["action"])
            if "path" in follow:
                break
        else:
            raise shared._Diagnostic("report_order_link")
        source = follow["path"]
        self.probe("opened", "order", source)
        request = yield from self.identity("order", source)
        check(request == follow["value"], "report_request_reference")
        request_state = yield from self.value("order", source, "status")
        check((yield from self.value("order", source, "patient")) == patient, "report_patient_reference")
        check((yield from self.value("order", source, "template_dn")) == panel, "report_template_reference")
        if any(not UOM.fullmatch(row[2]) for row in items):
            yield self.probe("search", "unit")
            yield {"action": dict(type="type", text="Lab Test UOM")}
            yield self.probe("lookup", "unit")
            labels = {}
            for step in self.candidate("unit"):
                if "unit" in step:
                    labels[step["unit"]] = step["label"]
                else:
                    yield step
            check(len(labels) == 2, "report_unit_set")
            for row in items:
                if not UOM.fullmatch(row[2]):
                    check(row[2] in labels, "report_unit_label")
                    row[2] = labels[row[2]]
        yield dict(
            records=dict(
                report=report,
                patient=patient,
                request=request,
                results=items,
                state=state,
                request_state=request_state,
                approved_at=at,
            )
        )
