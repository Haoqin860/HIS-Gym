"""Read a submitted order and follow its visible template without using HTTP data."""

import re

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
if(phase==="issue"){
 const s=modals.map(text).join(" ");
 return [modals.length?/permission|authori|denied/i.test(s)?"denied":"dialog":"plain",
  /code value|code system/i.test(s)?"code":/template/i.test(s)?"test":/service request/i.test(s)?"order":"other",
  list?(rows.length===4?"four":rows.length===0?"zero":rows.length<4?"short":"extra"):all(".form-layout").some(box)?"form":"else",
  all(".filter-button,.filter-pill,.filter-field,.filter-x-button").some(box)?"filter":"default"].join("_")
}
if(modals.length===1){
 const pane=modals[0],msg=text(pane);
 if(/\bCode (?:Value|System)\b/i.test(msg)&&/permi|denied|authori/i.test(msg)&&
       !/service request|patient|encounter|lab test|practitioner|create|save|submit|delete|write|update|are you sure/i.test(msg)){
    const close=all('.modal-header .btn-modal-close,.modal-header [data-dismiss=modal],.modal-header button[aria-label=Close]',pane)
      .filter(e=>click(e)&&!e.disabled);
    if(close.length===1)return {notice:click(close[0])}
 }
}
if(modals.length||all("#freeze,.modal-backdrop,.grid-row-open").some(box))return null;
if(phase==="queue"){
 if(!list)return null;
 if(rows.length!==4){
    const clear=all(".filter-x-button,.filter-section .clear-filters,.filter-section button,.filter-area button").find(e=>
       click(e)&&!e.disabled&&(e.matches(".filter-x-button,.clear-filters")||/^clear (?:all )?filters?$/i.test(text(e))));
    return clear?{clear:click(clear)}:null
 }
 const entries=[];
 for(const row of rows){
    const a=all("a[href]",row).find(e=>click(e)&&e.origin===location.origin&&
     /^\/app\/service-request\/B[0-9a-f]{14}\/?$/.test(e.pathname));
    if(!a)return null;
    const code=token(row,id);
    const status=token(row,/\b(?:Active|On Hold|Submitted|Cancelled|Draft)\b/i);
    entries.push({code,status,route:a.pathname.replace(/\/$/,""),action:click(a)});
 }
 const applied=all(".filter-pill,.filter-section,.filter-list,.filter-field,.filter-button,.filter-area").filter(box);
 const submitted=applied.some(el=>token(el,/\bSubmitted\b/i));
 return {entries,submitted}
}
if(path!==expected||!all(".form-layout").some(box))return null;
if(phase==="back"){
 const a=all("a[href]").find(e=>e.origin===location.origin&&/^\/app\/service-request(\/view\/list)?\/?$/i.test(e.pathname)&&
     click(e)&&text(e)&&e.target!=="_blank");
 if(a)return {action:click(a)};
 return window.scrollY>0?{scroll:{type:"scroll",dx:0,dy:-600}}:null
}
if(phase==="heading"){
 const blocks=all(".page-head,#navbar-breadcrumbs,.breadcrumb,.form-sidebar").filter(box);
 return {order:blocks.map(h=>token(h,id)).find(Boolean)||null,
         submitted:blocks.some(h=>token(h,/\bSubmitted\b/i))};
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
 if(phase==="follow"){
   const a=all("a[href]",w).find(e=>click(e)&&e.origin===location.origin&&/^\/app\/lab-test-template\//.test(e.pathname)&&
                token(e,panel)&&e.target!=="_blank");
   if(a)return {action:click(a),route:decodeURIComponent(a.pathname).replace(/\/$/,""),name:token(a,panel)};
 }
 for(const el of all("input:not([type=hidden]),select,.control-value,.like-disabled-input,.static-area",w).filter(box)){
   if(!visible(el)){scroll ||= move(el);continue}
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


class Desk(ward.Desk):
    def view(self, phase, path=None, key=None):
        try:
            return self.stable("request_" + phase, _VIEW, phase, path, key)
        except shared._Diagnostic:
            hint = self.browser.evaluate(_VIEW, "issue", path, key)
            if not re.fullmatch(
                r"(?:plain|denied|dialog)_(?:code|test|order|other)_(?:form|zero|short|extra|else|four)_(?:default|filter)",
                hint or "",
            ):
                hint = "unknown"
            raise shared._Diagnostic("requisition_" + phase + "_" + (key or "page") + "_" + hint) from None

    def open(self):
        self.browser.open(ROOT + "/view/list")
        self.view("queue")
        self.steps = self.reference()

    def probe(self, phase, path=None, key=None):
        cleared = False
        for _ in range(6):
            step = self.view(phase, path, key)
            if "clear" in step:
                if cleared:
                    hint = self.browser.evaluate(_VIEW, "issue", path, key)
                    tag = next(
                        (k for k in ("zero", "short", "extra") if "_" + k + "_" in (hint or "")), "list"
                    )
                    raise shared._Diagnostic("requisition_filter_" + tag)
                yield dict(action=step["clear"])
                cleared = True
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

    def reference(self):
        order = self.query["request"]
        queue = yield from self.probe("queue")
        entries = queue["entries"]
        matches = [r for r in entries if r["code"] == order]
        check(len(matches) <= 1 and len({r["route"] for r in entries}) == 4, "requisition_list")
        path = None
        for i, row in enumerate(matches or entries):
            if i:
                for _ in range(6):
                    link = yield from self.probe("back", path)
                    if "action" in link:
                        yield dict(action=link["action"])
                        break
                    yield dict(action=link["scroll"])
                queue = yield from self.probe("queue")
                (row,) = [x for x in queue["entries"] if x["route"] == row["route"]]
            path = row["route"]
            yield dict(action=row["action"])
            head = yield from self.probe("heading", path)
            codes = {v for v in (row["code"], head["order"]) if v}
            check(len(codes) == 1 and path == ROOT + "/" + next(iter(codes)), "requisition_visible_order")
            if order in codes:
                break
        else:
            raise shared._Diagnostic("requisition_not_found")
        check(
            queue["submitted"] or head["submitted"] or row["status"] == "Submitted", "requisition_submission"
        )
        source = {}
        for k in ("patient", "order_group", "priority", "quantity", "status", "template_dn"):
            source[k] = yield from self.field(path, k)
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
