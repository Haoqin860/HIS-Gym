"""Read a submitted order and follow its visible template without using HTTP data."""

import re
from pathlib import Path

if __package__:
    from . import ward_marley_worker as ward
else:
    import ward_marley_worker as ward

shared, check = ward.shared, ward.check
ROOT = "/app/service-request"
_VIEW = (
    ward._DOM.split("const stay = ")[0].replace(
        "[r.left+1,r.right-1]", "[Math.ceil(r.left+1),Math.floor(r.right-1)]"
    )
    + r"""
const [phase,expected,key]=arguments;
const all=(s,r=document)=>[...r.querySelectorAll(s)];
const text=e=>(e.innerText||"").trim().replace(/\s+/g," ");
const path=decodeURIComponent(location.pathname).replace(/\/$/,"");
const id=/\bB[a-f0-9]{14}\b/, panel=/\bPanel-[a-f0-9]{8}-[12]\b/;
const list=/^\/app\/service-request(\/view\/list)?$/i.test(path);
const modals=all(".modal,[role=dialog]").filter(box);
const rows=all(".list-row").filter(box);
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
function witnessed(w,key){
 const pattern=key==="priority"?/^(Routine|Urgent|ASAP)(?:-Priority)?$/:/^(active|on-hold)(?:-Request Status)?$|^(Active|On Hold)$/;
 const out=new Set(),reasons=[];
 const walker=document.createTreeWalker(w,NodeFilter.SHOW_TEXT);
 while(walker.nextNode()){
    const node=walker.currentNode,e=node.parentElement,s=node.data.trim();
    if(!s||!e||!box(e)||e.closest(".control-label,.help-box,.dropdown-menu,.awesomplete li,ul,option,.link-btn,.tooltip,.popover,script,style"))continue;
    const cell=e.closest(".control-value,.like-disabled-input,.static-area,.link-field,.control-input,.control-input-wrapper");
    if(!cell||!w.contains(cell)||!box(cell))continue;
    const range=new Range();
    range.setStart(node,node.data.indexOf(s));
    range.setEnd(node,node.data.indexOf(s)+s.length);
    const why=rangeReason(e,range.getBoundingClientRect());
    reasons.push(why);
    if(why==="clear"&&pattern.test(s)&&text(cell)===s)out.add(s)
 }
 return {values:[...out],reason:reasons.includes("clear")?"clear":reasons[0]||"absent"};
}
function painted(element){
 return !element.scrollLeft&&(!element.clientWidth||element.scrollWidth<=element.clientWidth+2)&&
   rendered(element,box(element))
}
const topBlocks=all(".page-head,#navbar-breadcrumbs,.breadcrumb,.form-sidebar,.form-layout [data-fieldname=name]").filter(box);
function codeInForm(template=false){
 const pattern=template?/^Panel-[a-f0-9]{8}-[12]$/:/^B[a-f0-9]{14}$/;
 const base=template?"/app/lab-test-template/":"/app/service-request/";
 const seen=new Set();
 for(const b of topBlocks){
    const walker=document.createTreeWalker(b,NodeFilter.SHOW_TEXT);
    while(walker.nextNode()){
        const node=walker.currentNode, s=node.data.trim();
        if(!pattern.test(s))continue;
        const range=new Range();
        range.setStart(node,node.data.indexOf(s));
        range.setEnd(node,node.data.indexOf(s)+s.length);
        if(rendered(node.parentElement,range.getBoundingClientRect())&&
          (!template||rangeReason(node.parentElement,range.getBoundingClientRect())==="clear"))seen.add(s);
    }
    if(b.matches("[data-fieldname=name]")){
       for(const c of all("input:not([type=hidden]):not([type=password])",b)){
          if((c.disabled||c.readOnly)&&painted(c)&&pattern.test(c.value))seen.add(c.value)
       }
    }
 }
 if(seen.size!==1)return null;
 const code=[...seen][0];
 return path===base+code?code:null
}
if(phase==="fieldstate"){
 const fields=all(".form-layout [data-fieldname='"+key+"']").filter(e=>!e.closest(".grid-row"));
 const live=fields.filter(box);
 const boxes=live.flatMap(w=>all("input:not([type=hidden]),.control-value,.like-disabled-input,.static-area,select,a[href]",w)).filter(box);
 return [!fields.length?"absent":!live.length?"hidden":!boxes.length?"node":"cell",
   !boxes.some(painted)?"unseen":boxes.filter(painted).some(e=>e.value||text(e))?"present":"empty",
   live.some(w=>all(".control-label",w).some(box))?"label":"plain",
   fields.some(w=>w.closest(".form-section")?.querySelector(".section-head.collapsed"))?"closed":"open",
   boxes.some(e=>e.tagName==="INPUT")?"input":boxes.some(e=>e.matches("a"))?"anchor":"block",
   live.map(w=>witnessed(w,key).reason)[0]||"absent",
   boxes.some(e=>e.scrollWidth>e.clientWidth+2)?"wide":"fit"].join("_")
}
if(phase==="issue"){
 const s=modals.map(text).join(" ");
 return [modals.length?/permission|authori|denied/i.test(s)?"denied":"dialog":"plain",
  /code value|code system/i.test(s)?"code":/template/i.test(s)?"test":/service request/i.test(s)?"order":"other",
  list?(rows.length===4?"four":rows.length===0?"zero":rows.length<4?"short":"extra"):all(".form-layout").some(box)?"form":"else",
  all(".filter-button,.filter-pill,.filter-field,.filter-x-button").some(box)?"filter":"default",
  !/^\/app\/service-request\/B[a-f0-9]{14}$/.test(path)?"route":codeInForm()?"seen":topBlocks.some(b=>id.test(text(b)))?"clip":"absent",
  all("#freeze,.modal-backdrop,.grid-row-open").some(box)?"overlay":"clear"].join("_")
}
if(modals.length===1){
 const pane=modals[0],msg=text(pane);
 if(phase==="after"&&path===expected){
    const body=all(".modal-body",pane).filter(box);
    if(body.length===1&&/^No further records\.?$/i.test(text(body[0]))&&
       /^(?:(?:Message|Notice) )?No further records\.?(?: OK)?$/i.test(msg.replace(/[×✕]/g,"").trim().replace(/\s+/g," "))){
       const close=all('.modal-header .btn-modal-close,.modal-header [data-dismiss=modal],.modal-header button[aria-label=Close]',pane).filter(e=>click(e)&&!e.disabled);
       if(close.length===1)return {boundary:click(close[0])}
    }
 }
 if(/\bCode (?:Value|System)\b/i.test(msg)&&/permi|denied|authori/i.test(msg)&&
       !/service request|patient|encounter|lab test|practitioner|create|save|submit|delete|write|update|are you sure/i.test(msg)){
    const close=all('.modal-header .btn-modal-close,.modal-header [data-dismiss=modal],.modal-header button[aria-label=Close]',pane)
      .filter(e=>click(e)&&!e.disabled);
    if(close.length===1)return {notice:click(close[0])}
 }
}
if(modals.length||all("#freeze,.modal-backdrop,.grid-row-open").some(box))return null;
if(phase==="after"||phase==="initial"||phase==="rebound"){
 if(!/^\/app\/service-request\/B[a-f0-9]{14}$/.test(path)||!all(".form-layout").some(box))return null;
 if((phase==="after")===(path===expected))return null;
 const order=codeInForm();
 if(!order&&phase!=="initial"&&window.scrollY>0)return {restore:{type:"scroll",dx:0,dy:-510}};
 if(!order)return null;
 return {order,route:path,submitted:topBlocks.some(b=>token(b,/\bSubmitted\b/i))}
}
if(path!==expected||!all(".form-layout").some(box))return null;
if(phase==="field"&&key==="lab_test_name"&&path.startsWith("/app/lab-test-template/")){
 // This template's document name is its unique test name. On submitted
 // records Frappe can show it only as the visible title/breadcrumb.
 // Never derive the value from the URL or from the preceding order.
 const visibleTitle=codeInForm(true);
 if(visibleTitle)return {value:visibleTitle};
 if(window.scrollY>0)return {action:{type:"scroll",dx:0,dy:-520}}
}
if(phase==="adjacent"){
 const dir=key==="previous"?"prev":"next";
 const opts=all(".page-head button."+dir+"-doc").filter(b=>!b.disabled&&click(b));
 if(opts.length>1)return null;
 return {action:opts.length?click(opts[0]):{type:"press",key:key==="previous"?"Control+Shift+,":"Control+Shift+."}}
}
if(phase==="submitted"){
 // Observe the client side create menu. Never press the Lab Test item.
 const actions=all(".page-head .inner-group-button,.page-head .inner-toolbar .btn-group,.page-head .custom-actions .btn-group").filter(box);
 for(const group of actions){
   const toggle=all("button[data-toggle=dropdown],button.dropdown-toggle",group).find(b=>click(b)&&/^create$/i.test(text(b)));
   if(!toggle)continue;
   if(all(".dropdown-menu",group).some(box)){
     const lab=all(".dropdown-menu a,.dropdown-item",group).filter(a=>click(a)&&/^lab test$/i.test(text(a)));
     return lab.length===1?{offered:true,action:click(toggle)}:null
   }
   return {action:click(toggle)}
 }
 if(window.scrollY>0)return {action:{type:"scroll",dx:0,dy:-600}};
 return null
}
const widgets=all(".form-layout .frappe-control[data-fieldname='"+key+"']").filter(e=>!e.closest(".form-in-grid,.grid-row"));
let scroll;
for(const w of widgets){
 const tab=w.closest(".tab-pane");
 if(tab&&!box(tab)){
   const a=all("a.nav-link,[role=tab]").find(e=>click(e)&&tab.id&&
     (e.hash==="#"+tab.id||e.getAttribute("aria-controls")===tab.id||e.getAttribute("data-target")==="#"+tab.id));
   if(a)return {action:click(a)}
 }
 const sec=w.closest(".form-section"),header=sec?.querySelector(".section-head.collapsed");
 if(header&&box(header)){const a=click(header)||move(header);if(a)return {action:a}}
 if(!box(w))continue;
 if(phase==="field"&&(key==="priority"||key==="status")){
    const audit=witnessed(w,key);
    if(audit.values.length>1)return null;
    if(audit.values.length===1)return {value:audit.values[0]};
    if(audit.reason==="covered"||audit.reason==="offscreen"||audit.reason.startsWith("clip")){
        const a=move(w);
        if(a)return {action:a};
    }
    // No fallback to an unobstructed outer div when the text is covered.
    if(audit.reason!=="absent")continue;
 }
 if(phase==="follow"){
   const a=all("a[href]",w).find(e=>click(e)&&e.origin===location.origin&&/^\/app\/lab-test-template\//.test(e.pathname)&&
                token(e,panel)&&e.target!=="_blank");
   if(a)return {action:click(a),route:decodeURIComponent(a.pathname).replace(/\/$/,""),name:token(a,panel)};
 }
 for(const el of all("input:not([type=hidden]),select,.control-value,.like-disabled-input,.static-area",w).filter(box)){
   if(!painted(el)){scroll ||= move(el);continue}
   if(phase==="follow")continue;
   const s=el.tagName==="SELECT"?el.selectedOptions[0]?.innerText.trim():
          el.tagName==="INPUT"?el.value.trim():text(el);
   if(s)return {value:s}
 }
}
return scroll?{action:scroll}:null;
"""
)


def read_code(text, k):
    patterns = dict(
        patient=r"B[0-9a-f]{14}",
        order_group=r"B[0-9a-f]{14}",
        template_dn=r"Panel-[0-9a-f]{8}-[12]",
        lab_test_name=r"Panel-[0-9a-f]{8}-[12]",
        lab_test_code=r"B[0-9a-f]{14}[12]",
        priority=r"(?:ASAP|Routine|Urgent)(?:-Priority)?",
        status=r"(?:active|on-hold)(?:-Request Status)?",
        quantity=r"[1-9]\d*",
    )
    if k == "status" and text in ("Active", "On Hold"):
        text = text.lower().replace(" ", "-")
    check(re.fullmatch(patterns[k], text), "requisition_code_" + k)
    if k == "quantity":
        return int(text)
    if k == "priority":
        return text.removesuffix("-Priority") + "-Priority"
    if k == "status":
        return text.removesuffix("-Request Status") + "-Request Status"
    return text


def client_guard(text):
    """A rendered Lab Test option is a submission witness only for the guarded native handler."""
    body = "".join(text.replace('"', "'").split())
    fn = "setup_create_buttons:function(frm){"
    guard = "if(frm.doc.docstatus!==1||frm.doc.status==='Completed')return;"
    button = "frm.add_custom_button(__('LabTest'),function()"
    branch = "if(frm.doc.template_dt==='LabTestTemplate'){"
    return (
        body.count(fn) == body.count(button) == 1
        and fn + guard in body
        and branch + button in body
        and body.index(fn) < body.index(button)
    )


def matched_client():
    # Static handler text only. No business records, session or document state.
    location = Path("/apps/healthcare/healthcare/healthcare/doctype/service_request/service_request.js")
    return location.is_file() and client_guard(location.read_text(encoding="utf-8"))


class Desk(ward.Desk):
    def view(self, phase, path=None, key=None):
        try:
            return self.stable("request_" + phase, _VIEW, phase, path, key)
        except shared._Diagnostic:
            if phase in ("field", "follow"):
                state = self.browser.evaluate(_VIEW, "fieldstate", path, key)
                if re.fullmatch(
                    "(?:absent|hidden|node|cell)_(?:unseen|present|empty)_(?:label|plain)_(?:closed|open)"
                    "_(?:input|anchor|block)_(?:offscreen|style|clip(?:own|inner|section|outer)(?:left|right|top|bottom)(?:thin|small|large)|covered|clear|absent)_(?:wide|fit)",
                    state or "",
                ):
                    raise shared._Diagnostic("requisition_" + phase + "_" + key + "_" + state) from None
            hint = self.browser.evaluate(_VIEW, "issue", path, key)
            if not re.fullmatch(
                r"(?:plain|denied|dialog)_(?:code|test|order|other)_(?:form|zero|short|extra|else|four)_(?:default|filter)_(?:route|seen|clip|absent)_(?:overlay|clear)",
                hint or "",
            ):
                hint = "unknown"
            raise shared._Diagnostic("requisition_" + phase + "_" + (key or "page") + "_" + hint) from None

    def open(self):
        # Only preparation can route to the predeclared non-target form.
        # On handoff no target-specific browser navigation is injected.
        initial = ROOT + "/" + self.query["start"]
        check(self.query["request"] != self.query["start"], "requisition_start_equal")
        self.proven_control = matched_client()
        self.browser.open(initial)
        first = self.view("initial", initial)
        check(
            first.get("order") == self.query["start"] and first.get("route") == initial, "requisition_handoff"
        )
        self.steps = self.reference()

    def probe(self, phase, path=None, key=None):
        for _ in range(4):
            step = self.view(phase, path, key)
            if "restore" in step:
                yield dict(action=step["restore"])
                continue
            if "notice" not in step:
                return step
            yield dict(action=step["notice"])
        raise shared._Diagnostic("requisition_notices")

    def field(self, path, key):
        for _ in range(10):
            step = yield from self.probe("field", path, key)
            if "value" in step:
                return read_code(step["value"], key)
            yield dict(action=step["action"])
        raise shared._Diagnostic("requisition_scroll_" + key)

    def advance(self, path, direction):
        op = yield from self.probe("adjacent", path, direction)
        yield dict(action=op["action"])
        step = yield from self.probe("after", path)
        if "boundary" in step:
            yield dict(action=step["boundary"])
            same = yield from self.probe("rebound", path)
            check(same["order"] == path.rsplit("/", 1)[-1] and same["route"] == path, "requisition_boundary")
            return None
        return step

    def reference(self):
        order = self.query["request"]
        path = ROOT + "/" + self.query["start"]
        head = yield from self.probe("initial", path)
        direction = "next"
        seen = set()
        selected = None
        for _ in range(16):
            path = head["route"]
            check(path == ROOT + "/" + head["order"], "requisition_identity")
            seen.add(head["order"])
            # Keep the heading in view while enumerating sibling documents.
            # Collect business fields once, on returning to the target, so a
            # scrolled form cannot obscure navigation at a list boundary.
            if len(seen) == 4 and head["order"] == order:
                submitted = head["submitted"]
                if not submitted:
                    for _ in range(6):
                        state = yield from self.probe("submitted", path)
                        yield dict(action=state["action"])
                        if state.get("offered"):
                            submitted = self.proven_control
                            break
                check(submitted, "requisition_submission")
                selected = {}
                for k in ("patient", "order_group", "priority", "quantity", "status", "template_dn"):
                    selected[k] = yield from self.field(path, k)
                break
            check(len(seen) <= 4, "requisition_extras")
            following = yield from self.advance(path, direction)
            if following:
                head = following
            else:
                direction = "previous" if direction == "next" else "next"
        else:
            raise shared._Diagnostic("requisition_four")
        source = selected
        for _ in range(10):
            link = yield from self.probe("follow", path, "template_dn")
            yield dict(action=link["action"])
            if "route" in link:
                break
        else:
            raise shared._Diagnostic("requisition_template")
        path = link["route"]
        template = yield from self.field(path, "lab_test_name")
        check(source["template_dn"] == link["name"] == template, "requisition_item")
        code = yield from self.field(path, "lab_test_code")
        yield dict(
            records=dict(
                request=order,
                patient=source["patient"],
                encounter=source["order_group"],
                priority=source["priority"],
                quantity=source["quantity"],
                status=source["status"],
                docstatus=1,
                test=template,
                code=code,
            )
        )
