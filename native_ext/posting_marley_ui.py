"""Stock Entry Desk: read a visible draft and use only ordinary recorded actions."""

if __package__:
    from . import posting_marley_data as data
else:
    import posting_marley_data as data

shared, ward, check = data.shared, data.ward, data.check
BASE = "/app/stock-entry"
_VIEW = (
    shared._DOM
    + r"""
const [mode,order,which,field] = arguments;
const path=location.pathname.replace(/\/$/,"");
const all=(el,selector)=>[...el.querySelectorAll(selector)];
const txt=e=>e.innerText.trim().replace(/\s+/g," ");
const live=e=>box(e)&&!e.disabled&&click(e);
const dialogs=all(document,".modal,[role=dialog]").filter(box);
const layers=all(document,"#freeze,.modal-backdrop").filter(box);
const overlay=layers.length>0;
const token=(root,regex)=>{
    const walk=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
    while(walk.nextNode()){
        const t=walk.currentNode, p=t.parentElement, m=t.data.match(regex);
        if(!m||!box(p))continue;
        const range=document.createRange(); range.setStart(t,m.index); range.setEnd(t,m.index+m[0].length);
        const r=range.getBoundingClientRect();
        if(r.width && r.top>=0 && r.bottom<=innerHeight && click(p,r) &&
        [r.left+1,r.right-1].every(x=>p.contains(document.elementFromPoint(x,r.top+r.height/2))))return m[0];
    }
    return null;
};
const find=(root,selector,re)=> {
   const nodes=all(root,selector).filter(e=>live(e)&&re.test(txt(e)));
   return nodes.length===1?click(nodes[0]):null;
};
const scroll=(r)=>{
   const dy=Math.max(-480,Math.min(480, Math.floor((r.y+r.height/2)-innerHeight/2)));
   return Math.abs(dy)>10?{action:{type:"scroll",dx:0,dy}}:null;
};
if(mode==="list"){
    if(!/^\/app\/stock-entry(?:\/view\/list)?$/.test(path)||dialogs.length||overlay)return null;
    const rows=[];
    for(const r of all(document,".list-row").filter(box)){
        const id=token(r,/\bS[A-F0-9]{5}\b/);
        const a=all(r,"a[href]").find(a=>a.pathname.replace(/\/$/,"")==="/app/stock-entry/"+id && live(a));
        if(id&&a)rows.push({order:id,action:click(a),draft:!!token(r,/\bDraft\b/i)});
    }
    return rows.length?rows:null;
}
if(path!=="/app/stock-entry/"+order)return null;
const bar=all(document,".page-head").find(box);
const form=all(document,".form-layout").find(box);
if(!bar||!form)return null;
const flags=all(bar,".indicator-pill,.indicator").filter(box);
const draft=flags.some(e=>/^draft$/i.test(txt(e)));
const submitted=flags.some(e=>/^submitted$/i.test(txt(e)));
if(mode==="evidence")return draft&&!dialogs.length&&!overlay&&!!click(bar);
if(mode==="probe"){
   const text=dialogs.map(txt).join(" ");
   if(dialogs.length && /permi|authori|denied/i.test(text)){
       const labels=[
        ["type",/stock entry type/i],["config",/stock settings/i],
        ["accounts",/accounts? settings/i],["manufacturing",/manufacturing settings/i],
        ["selling",/selling settings/i],["buying",/buying settings/i],["system",/system settings/i],
        ["finance",/cost center|fiscal year|journal entry|account\b/i],["company",/\bcompany\b/i],
        ["project",/project/i],["opening",/opening stock/i],["report",/stock ledger|report/i],
        ["payment",/payment/i],["warehouse",/warehouse/i],["serial",/serial|batch/i],
        ["item",/\bitem\b/i],["uom",/\buom\b/i],["print",/print/i],["share",/docshare|user permission/i],
        ["clinical",/patient|healthcare|medical/i],["role",/doctype|role permission/i],
        ["entry",/stock entry/i],["tools",/method|command|function/i]
       ];
       const subject=labels.find(x=>x[1].test(text))?.[0]||"unknown";
       const verb=[["submit",/submit/i],["write",/create|write|amend|delete/i],["read",/read|view|access/i]]
         .find(x=>x[1].test(text))?.[0]||"general";
       return ["rights",subject,verb,dialogs.length===1?"single":"several",draft?"draft":"other",
               /\bnot permitted\b/i.test(text)?"denied":"alert"].join("_");
   }
   if (draft&&(field||which==="expand"||which==="collapse")&&!dialogs.length) {
      const grid=all(document,".grid-row-open").filter(box);
      const row=grid.length===1?grid[0].querySelector(".form-in-grid"):null;
      const nodes=field&&row?all(row,"[data-fieldname='"+field+"']").filter(box):[];
      const inputs=nodes.flatMap(n=>all(n,"input:not([type=hidden]),.control-value,.like-disabled-input,select").filter(box));
      const hit=inputs.find(e=>click(e));
      return ["draft",grid.length===1?"row":grid.length?"several":"closed",row?"detail":"plain",
        layers.length===1&&layers[0].matches("#freeze.modal-backdrop.grid-form")?"shade":overlay?"overlay":"clear",
        nodes.length?"control":"absent",inputs.length?"input":"blank",
        hit?(hit.scrollWidth>hit.clientWidth+2?"clip":"hit"):"out"].join("_");
   }
   return [draft?"draft":"",submitted?"posted":"",dialogs.length?"dialog":"",
       /permi|authori|denied/i.test(text)?"rights":"","",
       /account|fiscal|frozen/i.test(text)?"finance":"",
       /warehouse/i.test(text)?"store":"",/valuation|rate|amount/i.test(text)?"cost":"",
       /batch|serial/i.test(text)?"batch":"",/not enough|insufficient|negative/i.test(text)?"quantity":"",
       /mandatory|required/i.test(text)?"required":"",/submit|confirm/i.test(text)?"confirm":""
   ].filter(Boolean).join("_")||"none";
}
if(mode==="ready"){
    if(!draft)return null;
    if(!dialogs.length)return !overlay&&click(bar)?{ready:true}:null;
    // The Desk opens Stock Settings while displaying an existing voucher.
    // Only acknowledge this one ancillary access notice before inspection.
    if(dialogs.length!==1)return null;
    const pane=dialogs[0], text=txt(pane);
    if(!/\bstock settings\b/i.test(text)||!/permi|authori|denied/i.test(text)||
       /submit|stock entry|write|modify|save|create|cancel|delete|amend|override|proceed|continue|clinical|patient|warehouse|stock ledger|\bconfirm\b/i.test(text))
       return null;
    const closes=all(pane,".modal-header .btn-modal-close,.modal-header .close,button[data-dismiss=modal],button[aria-label=Close]")
        .filter(e=>live(e)&&/^([×x]|close|ok)?$/i.test(txt(e)));
    const close=closes.length===1?click(closes[0]):find(pane,".modal-footer button",/^(close|ok)$/i);
    return close?{action:close}:null;
}
if(mode==="confirm"){
    if(dialogs.length!==1)return null;
    const pane=dialogs[0];
    if(!/\bsubmit\b/i.test(txt(pane))||/error|invalid|denied|override|cannot|failed|warning/i.test(txt(pane)))return null;
    return find(pane,".modal-footer button",/^(yes|submit|confirm)$/i);
}
if(dialogs.length)return null;
const expanded=all(document,".grid-row-open").filter(box);
const focused=expanded.length===1 && expanded[0].closest("[data-fieldname=items]") &&
    form.contains(expanded[0])?expanded[0].querySelector(".form-in-grid"):null;
// Frappe places a blank backdrop behind an open row. Only inspect
// that single foreground form until its own Collapse control is used.
if(overlay||expanded.length){
    if(!draft||layers.length!==1||!layers[0].matches("#freeze.modal-backdrop.grid-form")||
       txt(layers[0])||!box(focused))return null;
    const index=all(focused,".grid-form-heading .grid-form-row-index").filter(box);
    if(index.length!==1 || all(form,"[data-fieldname=items] .grid-body .grid-row").filter(box).length!==1)
        return null;
    // The only item's header can scroll out of view after the ordinal
    // was observed. Recheck that ordinal before collapsing the same row.
    if(mode==="expand"||mode==="collapse"){
        if(!click(index[0])){
            const reveal=scroll(box(index[0]));
            return mode==="expand"?reveal:reveal?.action;
        }
        if(txt(index[0])!=="1")return null;
    }
    if(mode==="collapse"){
       const targets=all(focused,".grid-form-heading button.grid-collapse-row").filter(live);
       return targets.length===1?click(targets[0]):null;
    }
    if(mode!=="expand"&&!(mode==="field"&&which==="line"))return null;
}
if(mode==="posted")return submitted?{posted:true}:null;
if(!draft)return null;
if(mode==="submit")return find(bar,"button",/^submit$/i);
if(mode==="expand"){
    if(focused)return {opened:true};
    const grids=all(form,"[data-fieldname=items] .grid-row").filter(r=>box(r)&&!r.closest(".grid-heading-row"));
    const opened=grids.flatMap(r=>all(r,".btn-open-row,.grid-row-open-btn,.edit-row").filter(box));
    if(opened.length!==1)return null;
    const action=click(opened[0]);
    return action?{action}:scroll(box(opened[0]));
}
const root=which==="line"?focused:form;
if(!root)return null;
const controls=all(root,"[data-fieldname='"+field+"']").filter(e=>e.matches(".frappe-control,.form-group") &&
    (which==="line"||!e.closest(".grid-row")));
for(const wrapper of controls){
  for(const e of all(wrapper,"input:not([type=hidden]),.control-value,.like-disabled-input,select")){
     const r=box(e); if(!r)continue;
     const value=(e.tagName==="INPUT"?e.value:e.tagName==="SELECT"?e.selectedOptions[0]?.innerText:e.innerText)?.trim();
     if(!value)continue;
     if(r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth&&
        e.scrollWidth<=e.clientWidth+2 && e.scrollLeft===0 && click(e))return {value};
     if(r.top<90||r.bottom>innerHeight-5)return scroll(r);
  }
  const sec=wrapper.closest(".form-section"), toggle=sec?.querySelector(".section-head.collapsed");
  if(click(toggle))return {action:click(toggle)};
  const pane=wrapper.closest(".tab-pane");
  if(pane&&!box(pane)){
     for (const tab of all(document,"a.nav-link,[role=tab]")) {
        if ((tab.hash==="#"+pane.id||tab.getAttribute("aria-controls")===pane.id)&&click(tab))
             return {action:click(tab)};
     }
  }
}
return null;
"""
)


class Desk(ward.Desk):
    def open(self, size):
        ward._guard("posting_list_open", self.browser.open, BASE)
        rows = ward._guard("posting_list_render", lambda: self.stable("stock_list", _VIEW, "list", size=size))
        self.routes = [BASE + "/" + r["order"] for r in rows]
        check(len(set(self.routes)) == len(rows) == size, "posting_order_count")
        self.steps = self.reference()

    def opened(self):
        return self.browser.evaluate(_VIEW, "evidence", self.query["order"]) is True

    def probe(self, mode, which=None, field=None):
        try:
            return self.stable("stock_" + (field or mode), _VIEW, mode, self.query["order"], which, field)
        except shared._Diagnostic:
            hints = self.browser.evaluate(_VIEW, "probe", self.query["order"], mode, field)
            if not isinstance(hints, str) or not set(hints.split("_")) <= {
                "draft",
                "posted",
                "dialog",
                "row",
                "closed",
                "detail",
                "plain",
                "shade",
                "overlay",
                "clear",
                "control",
                "absent",
                "input",
                "blank",
                "clip",
                "hit",
                "out",
                "rights",
                "type",
                "config",
                "accounts",
                "manufacturing",
                "selling",
                "buying",
                "system",
                "company",
                "project",
                "opening",
                "report",
                "payment",
                "warehouse",
                "serial",
                "item",
                "uom",
                "print",
                "share",
                "clinical",
                "role",
                "entry",
                "tools",
                "unknown",
                "submit",
                "write",
                "read",
                "general",
                "single",
                "several",
                "other",
                "denied",
                "alert",
                "finance",
                "store",
                "cost",
                "batch",
                "quantity",
                "required",
                "confirm",
                "none",
            }:
                hints = "absent"
            raise shared._Diagnostic("posting_" + (field or mode) + "_" + hints) from None

    def value(self, level, key):
        for _ in range(9):
            step = self.probe("field", level, key)
            if "value" in step:
                return step["value"]
            yield step
        raise shared._Diagnostic("posting_scroll_" + key)

    def reference(self):
        q = self.query
        rows = self.stable("stock_target", _VIEW, "list", size=len(self.routes))
        target = [r for r in rows if r["order"] == q["order"] and r["draft"]]
        check(len(target) == 1, "posting_draft_link")
        yield {"action": target[0]["action"]}
        initial = self.probe("ready")
        if "action" in initial:
            yield initial
            check(self.probe("ready") == {"ready": True}, "posting_draft_prompt")
        for key, expected in (
            ("stock_entry_type", data.TYPES[bool(q["source"])]),
            ("posting_date", q["day"]),
        ):
            actual = yield from self.value("header", key)
            check(actual == expected, "posting_header_" + key)
        for _ in range(7):
            step = self.probe("expand")
            if step.get("opened"):
                break
            yield step
        else:
            raise shared._Diagnostic("posting_grid")
        pairs = [
            ("item_code", q["item"]),
            ("t_warehouse", q["destination"]),
            ("qty", q["qty"]),
            ("uom", q["unit"]),
            ("batch_no", q["batch"]),
        ]
        if q["source"]:
            pairs.insert(1, ("s_warehouse", q["source"]))
        for key, expected in pairs:
            value = yield from self.value("line", key)
            if key == "qty":
                check(
                    value in {str(expected), "%.2f" % expected, "%.3f" % expected, "%.6f" % expected},
                    "posting_qty",
                )
            else:
                check(value == expected, "posting_line_" + key)
        for _ in range(9):
            action = self.probe("collapse")
            yield {"action": action}
            if action["type"] == "click":
                break
        else:
            raise shared._Diagnostic("posting_grid_collapse")
        check(self.probe("ready") == {"ready": True}, "posting_draft_review")
        yield {"reviewed": True}
        yield {"action": self.probe("submit")}
        yield {"action": self.probe("confirm")}
        check(self.probe("posted") == {"posted": True}, "posting_state")
        yield {"records": True}
