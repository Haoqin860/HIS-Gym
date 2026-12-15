"""Visible-only N02 policy and separately frozen, per-observation evidence.

The route is an equality guard and a boundary for combining several screens
of one form. An order number is recorded only when visibly painted.
"""

import re
import time
from hashlib import sha256

if __package__:
    from . import ward_marley_worker as ward
else:
    import ward_marley_worker as ward

shared, check = ward.shared, ward.check
ID = re.compile(r"M[0-9a-f]{16}")
BASE = {"order": "/app/service-request", "report": "/app/lab-test"}
SIZE = {"order": 4, "report": 2}


def stable_view(before, after):
    if not before or not after or (before["kind"], before["page"]) != (after["kind"], after["page"]):
        return None
    fields = {k: v for k, v in before["fields"].items() if after["fields"].get(k) == v}
    if not fields:
        return None
    return dict(kind=before["kind"], page=sha256(before["page"].encode()).hexdigest(), fields=fields)


_VIEW = (
    shared._DOM
    + r"""
const [phase,kind,expect,field]=arguments;
const all=(s,root=document)=>Array.from(root.querySelectorAll(s));
const text=e=>(e.innerText||"").trim();
const path=decodeURIComponent(location.pathname).replace(/\/$/,"");
const base=kind==="report"?"/app/lab-test":"/app/service-request";
const isList=path.toLowerCase()===base||path.toLowerCase()===base+"/view/list";
const id=/^M[0-9a-f]{16}$/;
const token=e=>id.test(e)||false;
const forms=all(".form-layout").filter(e=>box(e)&&!e.closest(".form-in-grid,.modal"));
const form=forms.length===1?forms[0]:null;
const modal=all(".modal,[role=dialog]").filter(box);
const overlay=all("#freeze,.modal-backdrop,.grid-row-open").filter(box);
const rows=all(".list-row").filter(box);
const match=path.match(/^\/app\/(service-request|lab-test)\/(M[0-9a-f]{16})$/);
const doc=match?(match[1]==="lab-test"?"report":"order"):null;
function painted(e) {
 const b=box(e);if(!b||b.top<0||b.left<0||b.bottom>innerHeight||b.right>innerWidth||
    (e.clientWidth&&e.scrollWidth>e.clientWidth+2)||e.scrollLeft)return false;
 return [.1,.5,.9].every(f=>{
     const h=document.elementFromPoint(b.left+b.width*f,b.top+b.height/2);
     if(!h)return false;
     if(e.contains(h))return true;
     return getComputedStyle(e).pointerEvents==="none"&&h.contains(e);
 });
}
function reveal(e){
 const b=box(e); if(!b)return null;
 const dy=Math.max(-475,Math.min(475,Math.round(b.y+b.height/2-innerHeight*.52)));
 return Math.abs(dy)>20?{action:{type:"scroll",dx:0,dy}}:null;
}
function matches(s,name){return name==="status"?/^(Approved|Completed)$/.test(s):token(s);}
function textNode(p,n,s){
 if(!box(p)||!s||getComputedStyle(p).fontSize==="0px")return false;
 const range=new Range();range.selectNodeContents(n);
 const r=range.getBoundingClientRect();
 if(!r.width||!r.height||r.left<0||r.right>innerWidth||r.top<0||r.bottom>innerHeight)return false;
 return [r.left+1,r.left+r.width/2,r.right-1].every(x=>p.contains(document.elementFromPoint(x,r.y+r.height/2)));
}
function heading(name){
 const blocks=all(".page-head,.form-sidebar,#navbar-breadcrumbs,.breadcrumb").filter(box);
 for(const b of blocks){
    const walker=document.createTreeWalker(b,NodeFilter.SHOW_TEXT);
    while(walker.nextNode()){
        const node=walker.currentNode,s=node.data.trim();
        if(!matches(s,name)||(name==="order"&&s!==match[2]))continue;
        if(textNode(node.parentElement,node,s))return s;
    }
 }
 return null;
}
const roles=doc==="order"?{patient:["patient"],group:["order_group"],test:["template_dn"],order:["name"]}:
   {patient:["patient"],order:["service_request"],test:["template","lab_test_name"],status:["status"]};
function widgets(name){
 return !form?[]:(roles[name]||[]).flatMap(f=>all("[data-fieldname='"+f+"']",form).filter(e=>
     e.matches(".frappe-control,.form-group")&&!e.closest(".grid-row,.form-in-grid")));
}
function cells(w){
 return all("input:not([type=hidden]):not([type=password]),select,.control-value,.like-disabled-input",w)
   .filter(e=>box(e)&&(!e.matches("input,select")||e.disabled||e.readOnly));
}
function read(name){
 if((name==="order"&&doc==="order")||name==="status"){
    const value=heading(name);
    if(value)return value;
 }
 let values=new Set();
 for(const w of widgets(name).filter(box)){
    for(const e of cells(w)){
       if(!painted(e))continue;
       const s=e.tagName==="SELECT"?e.selectedOptions[0]?.innerText.trim():
           e.tagName==="INPUT"?e.value.trim():text(e);
       if(matches(s,name)&&!(name==="order"&&doc==="order"&&s!==match[2]))values.add(s);
    }
 }
 return values.size===1?[...values][0]:null;
}
if(phase==="issue"){
 const s=modal.map(text).join(" ");
 const plain=s.trim().replace(/\s+/g," ");
 const msg=modal[0]&&all(".modal-body,.msgprint",modal[0]).filter(box).some(e=>/^No further records\.?$/i.test(text(e)));
 return [msg?"boundary":/further|records|navigate|next|previous|last|first/i.test(s)?"navigate":"",
  modal.length?(modal.length===1?"single":"multiple"):"",
  /message|notice/i.test(plain)?"notice":"",
  /modified|timestamp|changed/i.test(plain)?"updated":"",
  /invalid|wrong|cannot|mandatory/i.test(plain)?"invalid":"",
  /service request/i.test(s)?"order":"",/lab test/i.test(s)?"lab":"",
  /patient encounter/i.test(s)?"visit":"",/patient/i.test(s)?"patient":"",
  /practitioner/i.test(s)?"staff":"",/code value|code system/i.test(s)?"code":"",
  /healthcare settings/i.test(s)?"settings":"",/template/i.test(s)?"template":"",
  /not permitted|denied|permission|authori/i.test(s)?"rights":"",
  /filter/i.test(s)?"filter":"",/list/i.test(s)?"list":"",
  /report/i.test(s)?"report":"",/read/i.test(s)?"read":"",
  /write|create/i.test(s)?"write":"",/doctype|doc type/i.test(s)?"model":"",
  /error/i.test(s)?"error":"",rows.some(r=>all("a[href]",r).some(e=>e.pathname.startsWith(base+"/")&&click(e)))?"link":"nolink",
  all(".no-result,.no-results,.no-result-box,.list-view .msg-box").some(box)?"empty":"",
  all(".filter-x-button,.clear-filters").some(b=>click(b))?"filtered":""]
 .filter(Boolean).join("_")||"unknown";
}
if(phase==="state"){
 const w=widgets(field), shown=w.filter(box), ready=shown.flatMap(cells);
 return [isList?"list":doc&&form?"form":"else",
   modal.length?/permi|authori/i.test(modal.map(text).join(" "))?"denied":"dialog":overlay.length?"overlay":"plain",
   rows.length>4?"many":String(rows.length),
   !w.length?"absent":!shown.length?"hidden":!ready.length?"blank":ready.some(painted)?"format":"clip"].join("_");
}
// Desk may ask to look up the optional status dictionary while
// drawing this queue. Close only that notice. Never read the dictionary,
// alter permissions, dismiss a denied request, or waive a required field.
if(modal.length===1 && kind==="order" && ["list","open","field","back","adjacent","reached"].includes(phase)){
 const pane=modal[0], msg=text(pane).replace(/\s+/g," ");
 if(phase==="reached" && doc==="order" && path===expect){
   const bodies=all(".modal-body",pane).filter(box);
   if(bodies.length===1 && /^No further records\.?$/i.test(text(bodies[0]).trim()) &&
      /^(?:(?:Message|Notice) )?(?:× )?No further records\.?(?: OK)?$/i.test(msg.replace(/[×✕]/g,"").trim().replace(/\s+/g," "))){
      const close=all('.modal-header .btn-modal-close,.modal-header [data-dismiss=modal],.modal-header button[aria-label=Close]',pane)
           .filter(e=>click(e)&&!e.disabled);
      if(close.length===1)return {boundary:click(close[0])};
   }
 }
 if(/\bCode (?:Value|System)\b/i.test(msg)&&/permi|denied|authori/i.test(msg)&&
       !/service request|patient|encounter|lab test|practitioner|create|save|submit|delete|write|update|are you sure/i.test(msg)){
    const close=all('.modal-header .btn-modal-close,.modal-header [data-dismiss=modal],.modal-header button[aria-label=Close]',pane)
      .filter(e=>click(e)&&!e.disabled);
    if(close.length===1)return {notice:click(close[0])};
 }
}
if(modal.length||overlay.length)return null;
if(phase==="trace"){
 if(!doc||!form)return null;
 const fields={};
 for(const key of Object.keys(roles)){
    const s=read(key);if(s)fields[key]=s;
 }
 return {kind:doc,page:path,fields};
}
if(phase==="list"){
 if(!isList)return null;
 if(rows.length!==(kind==="report"?2:4)){
    if(kind==="order"){
      const clear=all(".filter-x-button,.clear-filters,.filter-section button").find(e=>
        !e.disabled&&click(e)&&(e.matches(".filter-x-button,.clear-filters")||/^clear (?:all )?filters?$/i.test(text(e))));
      if(clear)return {clear:click(clear)};
    }
    return null;
 }
 const entries=[];
 for(const row of rows){
   const a=all("a[href]",row).find(e=>e.origin===location.origin&&
      e.pathname.startsWith(base+"/")&&token(e.pathname.split("/")[3])&&click(e));
   if(!a)return null;
   entries.push({route:decodeURIComponent(a.pathname).replace(/\/$/,""),action:click(a)});
 }
 return entries;
}
if(phase==="lookup"){
 const choices=all(".navbar .awesomplete li,.navbar [role=option],#navbar-search-results li").filter(e=>
    painted(e)&&click(e)&&/^(?:service requests? list|list (?:of )?service requests?)$/i.test(text(e).replace(/\s+/g," ")));
 return choices.length===1?{action:click(choices[0])}:null;
}
if(phase==="reached"){
 if(!form||kind!=="order"||doc!=="order"||expect===path||!read("order"))return null;
 return {route:path};
}
if(!form||doc!==kind||expect!==path)return null;
if(phase==="open")return true;
if(phase==="adjacent"){
 const dir=field==="previous"?"prev":"next";
 const candidates=all(".page-head button."+dir+"-doc").filter(e=>!e.disabled&&click(e)&&
  (e.title||e.getAttribute("data-original-title")||e.getAttribute("aria-label")||"").toLowerCase()===field+" document");
 if(candidates.length===1)return {action:click(candidates[0])};
 // The icon group is optional. Desk registers the same next/previous
 // shortcuts on an existing form even when navigation icons are off.
 // Send physical punctuation keys, never a route or a scripted action.
 if(candidates.length===0 && doc==="order" && ["next","previous"].includes(field))
   return {action:{type:"press",key:field==="next"?"Control+Shift+.":"Control+Shift+,"}};
 return null;
}
if(phase==="back"){
 const a=all("#navbar-breadcrumbs a[href],.breadcrumb a[href], .page-head a[href],.navbar a[href]").find(e=>{
    const route=e.pathname.toLowerCase().replace(/\/$/,"");
    return e.origin===location.origin&&e.target!=="_blank"&&(route===base||route===base+"/view/list")&&click(e);
 });
 return a?{action:click(a)}:null;
}
if(phase==="orders"){
 const a=widgets("order").flatMap(w=>all("a[href]",w)).find(e=>e.origin===location.origin&&
   e.target!=="_blank"&&painted(e)&&token(text(e))&&click(e)&&e.pathname==="/app/service-request/"+text(e));
 const search=all("input#navbar-search, .navbar .search-bar input[type=text], .navbar input[type=search]")
    .find(e=>click(e)&&!e.disabled&&!e.readOnly&&!e.value);
 // An authorized detail page can have working sibling controls even
 // when Desk cannot render the status dictionary in the list.
 return a?{action:click(a),route:a.pathname}:search?{search:click(search)}:null;
}
if(phase!=="field")return null;
const s=read(field);if(s)return {value:s};
let move;
for(const w of widgets(field)){
  const tab=w.closest(".tab-pane");
  if(tab&&!box(tab)){
    const link=all('a.nav-link,[role=tab]').find(e=>!!tab.id&&click(e)&&
      (e.hash==="#"+tab.id||e.getAttribute("data-target")==="#"+tab.id||e.getAttribute("aria-controls")===tab.id));
    if(link)return {action:click(link)};
  }
  const sec=w.closest(".form-section"),head=sec?.querySelector(".section-head.collapsed");
  if(head&&click(head))return {action:click(head)};
  if(!box(w)){move ||= reveal(head);continue;}
  for(const e of cells(w)){
    if(!painted(e))move ||= reveal(e);
  }
}
return move||null;
"""
)


def reconcile(query, orders, reports):
    check(len(orders) == 4 and len(reports) == 2, "pending_population")
    check(
        len({r["order"] for r in orders}) == 4 and len({r["order"] for r in reports}) == 2,
        "pending_duplicate",
    )
    check(
        all(ID.fullmatch(v) for r in [*orders, *reports] for k, v in r.items() if k != "status"),
        "pending_format",
    )
    for report in reports:
        check(
            report["status"] in ("Completed", "Approved")
            and sum(all(report[key] == o[key] for key in ("patient", "order", "test")) for o in orders) == 1,
            "pending_result_owner",
        )
    original = [o for o in orders if o["patient"] == query["patient"] and o["group"] == query["group"]]
    items = sorted([[r["order"], r["test"]] for r in original])
    results = sorted(
        [
            [r["patient"], r["order"], r["test"]]
            for r in reports
            if r["patient"] == query["patient"] and [r["order"], r["test"]] in items
        ]
    )
    check(len(items) == 2 and len(results) == 1, "pending_original")
    return dict(**query, items=items, results=results)


class Desk(ward.Desk):
    def visible(self):
        return self.browser.evaluate(_VIEW, "trace", None, None, None)

    def probe(self, phase, kind, path=None, name=None):
        args = (kind, path, name)
        try:
            return self.stable("pending", _VIEW, phase, *args)
        except shared._Diagnostic:
            state = self.browser.evaluate(_VIEW, "state", *args)
            if not isinstance(state, str) or not re.fullmatch(
                r"(list|form|else)_(denied|dialog|overlay|plain)_([0-4]|many)_(absent|hidden|blank|format|clip)",
                state,
            ):
                state = "unknown"
            for n, label in enumerate(("zero", "one", "two", "three", "four")):
                state = state.replace("_" + str(n) + "_", "_" + label + "_")
            issue = self.browser.evaluate(_VIEW, "issue", *args)
            keys = {
                "boundary",
                "navigate",
                "notice",
                "single",
                "multiple",
                "invalid",
                "updated",
                "order",
                "lab",
                "visit",
                "patient",
                "staff",
                "code",
                "settings",
                "template",
                "rights",
                "filter",
                "list",
                "report",
                "read",
                "write",
                "model",
                "error",
                "filtered",
                "link",
                "nolink",
                "empty",
                "unknown",
            }
            if not isinstance(issue, str) or not (set(issue.split("_")) <= keys):
                issue = "unknown"
            raise shared._Diagnostic(
                "_".join(["pending", kind, phase, name or "base", state, issue[:66]])
            ) from None

    def open(self):
        self.browser.open(BASE["report"] + "/view/list")
        self.probe("list", "report")
        self.steps = self.reference()

    def request(self, phase, kind, path=None, name=None):
        cleared = False
        for _ in range(5):
            result = self.probe(phase, kind, path, name)
            if isinstance(result, dict) and "clear" in result:
                if cleared:
                    issue = self.browser.evaluate(_VIEW, "issue", kind, path, name)
                    detail = "_links" if issue and "nolink" not in issue else "_no_links"
                    raise shared._Diagnostic("pending_incomplete_after_clear" + detail)
                cleared = True
                yield dict(action=result["clear"])
            elif isinstance(result, dict) and "notice" in result:
                yield dict(action=result["notice"])
            else:
                return result
        raise shared._Diagnostic("pending_repeated_dictionary_notice")

    def field(self, kind, path, name):
        for _ in range(12):
            step = yield from self.request("field", kind, path, name)
            if "value" in step:
                return step["value"]
            yield step
        raise shared._Diagnostic("pending_scroll_" + kind + "_" + name)

    def forms(self, kind, names):
        docs = []
        entries = yield from self.request("list", kind)
        routes = [r["route"] for r in entries]
        check(len(set(routes)) == SIZE[kind], "pending_distinct")
        for i, path in enumerate(routes):
            current = yield from self.request("list", kind)
            check(sorted(routes) == sorted(r["route"] for r in current), "pending_queue_changed")
            yield {"action": next(r["action"] for r in current if r["route"] == path)}
            yield from self.request("open", kind, path)
            doc = {}
            for name in names:
                doc[name] = yield from self.field(kind, path, name)
            docs.append(doc)
            if i + 1 < len(routes):
                yield (yield from self.request("back", kind, path))
        return docs, routes[-1]

    def adjacent(self, path, direction):
        step = yield from self.request("adjacent", "order", path, direction)
        yield step
        # At a boundary Desk leaves the current record in place, without
        # disabling the button. Only a new stable heading proves a move.
        previous = None
        for _ in range(25):
            s = self.browser.evaluate(_VIEW, "reached", "order", path, None)
            if s and s.get("boundary"):
                if s == previous:
                    yield dict(action=s["boundary"])
                    yield from self.request("open", "order", path)
                    return None
                previous = s
            elif s and s.get("notice"):
                yield dict(action=s["notice"])
                previous = None
            elif s and s == previous:
                return s["route"]
            else:
                previous = s
            time.sleep(0.14)
        return None

    def traverse(self, path):
        docs = {}
        direction = "next"
        for _ in range(10):
            if path not in docs:
                doc = {}
                for name in ("order", "patient", "group", "test"):
                    doc[name] = yield from self.field("order", path, name)
                check(path == BASE["order"] + "/" + doc["order"], "pending_id_conflict")
                docs[path] = doc
                if len(docs) == SIZE["order"]:
                    return list(docs.values())
            following = yield from self.adjacent(path, direction)
            if following:
                path = following
            elif direction == "next":
                direction = "previous"
            else:
                break
        raise shared._Diagnostic("pending_incomplete_siblings_" + ("zero", "one", "two", "three")[len(docs)])

    def reference(self):
        reports, path = yield from self.forms("report", ("test", "status", "patient", "order"))
        step = self.probe("orders", "report", path)
        if "route" in step:
            yield {"action": step["action"]}
            yield from self.request("open", "order", step["route"])
            orders = yield from self.traverse(step["route"])
        else:
            yield {"action": step["search"]}
            yield {"action": dict(type="type", text="Service Request")}
            yield self.probe("lookup", "order")
            orders, _ = yield from self.forms("order", ("order", "patient", "group", "test"))
        yield dict(records=reconcile(self.query, orders, reports))
