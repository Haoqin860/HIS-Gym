"""Reference nurse. Action targets and identifiers must be painted on the GUI."""

from __future__ import annotations

import time

if __package__:
    from . import occupancy_events as events
    from . import ward_marley_worker as ward
else:
    import occupancy_events as events
    import ward_marley_worker as ward

check = ward.check
# The selector is a guard for staying inside the requested form. Never use
# a link target to fill in an absent list label, admission or patient code.
_TOOLS = (
    ward._DOM.split('if ([...document.querySelectorAll("#freeze,')[0]
    + r"""
const [path,phase,desired,transfer] = arguments;
const all=(root,sel)=>Array.from(root.querySelectorAll(sel));
const text=el=>(el?.innerText||"").trim().replace(/\s+/g," ");
const unitCode=/\bW[A-F0-9]{6}-B[A-F0-9]{6}\b/;
if(location.pathname.replace(/\/$/,"")!==path)return null;
if(!all(document,".form-layout").some(box) || all(document,"#freeze").some(box))return null;
const modals=all(document,".modal").filter(box);
const card=modals.length===1?modals[0]:null;
function tabs(control){
  const pane=control.closest(".tab-pane");
  if(pane&&!box(pane)){
    const tab=all(document,".nav-link,[role=tab]").find(el=>click(el)&&
      (el.hash==="#"+pane.id||el.getAttribute("aria-controls")===pane.id||
       el.getAttribute("data-target")==="#"+pane.id));
    if(tab)return click(tab)
  }
  const head=control.closest(".form-section")?.querySelector(".section-head.collapsed");
  return click(head)||move(control)
}
function input(root,key){
 return all(root,"[data-fieldname='"+key+"'] input:not([type=hidden])").find(visible)
}
function display(root,key){
 const entry=input(root,key);
 if(entry)return entry.value.trim();
 for(const control of all(root,"[data-fieldname='"+key+"']")){
   const val=token(control,unitCode);
   if(val)return val;
 }
 return null
}
if(phase==="opened")return modals.length===0;
if(phase==="invoke"){
 if(modals.length)return null;
 const valid=transfer?/^Transfer$/i:/^Admit$/i;
 const actions=all(document,".page-actions button,.custom-actions button,.form-layout button,"+
  ".page-head .dropdown-item,.page-actions .btn-group a").filter(el=>box(el)&&valid.test(text(el)));
 const act=actions.find(el=>click(el)&&!el.disabled);
 if(act)return {action:click(act),hit:true};
 for(const el of actions){if(move(el))return {action:move(el)}}
 if(transfer){
   for(const control of all(document,".form-layout [data-fieldname=btn_transfer]")){
     const action=tabs(control);
     if(action)return {action}
   }
 }else{
   const more=all(document,".page-actions button,.custom-actions button")
     .find(b=>click(b)&&/^(?:Actions|More)$/i.test(text(b)));
   if(more)return {action:click(more)}
 }
 return null
}
if(phase==="after"){
 if(modals.length||all(document,".modal-backdrop").some(box))return null;
 const rows=all(document,".form-layout [data-fieldname=inpatient_occupancies]");
 for(const form of rows){
   const rendered=all(form,".grid-body .grid-row").filter(box);
   for(const row of rendered){
      const value=token(row,unitCode);
      if(value===desired)return {bed:value}
   }
   const last=rendered[rendered.length-1];
   if(last&&move(last))return {action:move(last)};
   const button=last?.querySelector(".btn-open-row");
   if(button&&click(button))return {action:click(button)};
   const action=tabs(form);
   if(action)return {action}
 }
 return null
}
if(phase==="diagnostic"){
 const top=modals[modals.length-1]||document;
 const copy=text(top);
 let problem=/not permitted|permission|not allowed/.test(copy.toLowerCase())?"rights":
     (/missing|invalid|mandatory|not found|does not exist/i.test(copy)?"invalid":
     (/error|exception|traceback/i.test(copy)?"error":"plain"));
 if(!card)return "occupancy_popup_"+problem;
 const field=input(card,"service_unit"), group=field?.closest("[data-fieldname=service_unit]");
 const inside=group?all(group,".awesomplete li,[role=option]").filter(box):[];
 const outer=all(document,".awesomplete li,[role=option]").filter(box);
 const status=!field?"noinput":field.value===desired?"exact":field.value?"other":"empty";
 const params=input(card,"service_unit_type")?.value?"kind":"any";
 const hit=inside.some(e=>token(e,unitCode)===desired)?"key":inside.some(e=>text(e).includes(desired))?"partial":
   inside.some(e=>/W[A-F0-9]{6}-/.test(text(e)))?"foreign":inside.length?"misc":outer.length?"detached":"none";
 const focus=field===document.activeElement?"focus":"blur";
 const ok=outer.some(e=>click(e))?"live":"idle";
 const match=outer.find(e=>token(e,unitCode)===desired&&click(e));
 const option=match?(match.closest("[role=listbox]")?"listbox":match.closest("ul")?"list":"single"):
    outer.some(e=>text(e).includes(desired))?"part":outer.some(e=>token(e,unitCode))?"codes":"nokey";
 const label=match&&text(match.querySelector("strong")||match)===desired?"label":"other";
 return ["occupancy",problem,status,params,focus,hit,ok,option,label].join("_")
}
if(!card)return null;
const title=card.querySelector(".modal-title");
if(!title || !box(title) || !(transfer?/^Transfer Patient$/i:/^Admit Patient$/i).test(text(title)))return null;
if(phase==="source")return {origin:display(card,"leave_from")};
if(phase==="focus"){
 const box=input(card,"service_unit");
 return box&&!box.readOnly&&!box.disabled?click(box):null;
}
if(phase==="suggestion"||phase==="vacant"){
 const link=input(card,"service_unit");
 if(!link||link.value.trim()!==(phase==="vacant"?"":desired))return null;
 if(phase==="vacant"&&document.activeElement!==link)return null;
 const root=link.closest("[data-fieldname=service_unit]");
 const anchor=box(link);
 const options=document.querySelectorAll(".awesomplete li,[role=option]");
 const rows=Array.from(options).filter(e=>click(e)&&root.contains(e));
 if(!rows.length&&document.activeElement===link){
   // A detached list must belong to this focused link. Some browser
   // versions position the popup next to the link with no ARIA linkage.
   const controls=(link.getAttribute("aria-controls")||link.getAttribute("aria-owns")||"").split(/\s+/).filter(Boolean);
   if(Array.from(options).filter(e=>click(e)&&token(e,unitCode)===desired).length!==1)return null;
   for(const e of options){
     const owner=e.closest("[data-fieldname]");
     if(owner&&owner!==root)continue;
     const pane=e.closest("[role=listbox],.awesomplete>ul,ul[role],.awesomplete>div[role=listbox]");
     if(!pane||!box(pane)||!click(e))continue;
     const b=box(pane);
     const adjacent=Math.min(Math.abs(b.top-anchor.bottom),Math.abs(b.bottom-anchor.top))<40&&
        Math.min(b.right,anchor.right)-Math.max(b.left,anchor.left)>Math.min(anchor.width,b.width)/2;
     if(controls.length?!controls.includes(pane.id):!adjacent)continue;
     rows.push(e)
   }
 }
 // Frappe's autocomplete renders a div with an option role on some installations.
 // A description may repeat a different bed. Use only the visible leading label.
 const el=rows.filter(row=>{
   const title=row.querySelector("strong")||row;
   return click(row)&&token(title,unitCode)===desired&&text(title)===desired;
 });
 return el.length===1?click(el[0]):null;
}
if(phase==="commit"){
 if(display(card,"service_unit")!==desired)return null;
 const step=input(card,"check_in");
 if(!step||!step.value.trim())return null;
 if(!transfer && (input(card,"expected_discharge")?.value||"").trim())return null;
 const buttons=all(card,".modal-footer button").filter(b=>click(b)&&!b.disabled&&
   (transfer?/^Transfer$/i:/^Admit$/i).test(text(b)));
 return buttons.length===1?click(buttons[0]):null;
}
return null;
"""
)


class Desk(ward.Desk):
    reviewed = False
    inspected_id = False

    def inspect(self):
        route = "/app/inpatient-record/" + self.query["stay"]
        if not self.inspected_id:
            visible = self.browser.evaluate(ward._LIST) or []
            self.inspected_id = any(r["stay"] == self.query["stay"] and r["route"] == route for r in visible)
        if not self.reviewed and self.browser.evaluate(ward._FORM, route, "opened"):
            self.reviewed = (
                self.inspected_id
                or (self.browser.evaluate(ward._FORM, route, "stay") or {}).get("value") == self.query["stay"]
            )

    def reference(self):
        q = self.query
        transfer = q["task"] == events.TRANSFER
        queue = self.stable("census", ward._LIST, size=len(self.routes))
        matches = [r for r in queue if r["stay"] == q["stay"]]
        check(len(matches) == 1, "occupancy_visible_stay")
        item = matches[0]
        route = item["route"]
        check(route == "/app/inpatient-record/" + q["stay"], "occupancy_routing")
        yield from self.open_row(route)
        who = item["patient"] or (yield from self.field(route, "patient"))
        state = item["status"] or (yield from self.field(route, "status"))
        check(who == q["patient"], "occupancy_visible_person")
        check(state.lower() == ("admitted" if transfer else "admission scheduled"), "occupancy_visible_state")

        def see(key):
            return self.stable("nursing_" + key, _TOOLS, route, key, q["bed"], transfer)

        for _ in range(10):
            hit = see("invoke")
            yield {"action": hit["action"]}
            if hit.get("hit"):
                break
        else:
            raise ward.shared._Diagnostic("occupancy_button")
        if transfer:
            check(see("source")["origin"] == q["origin"], "occupancy_visible_prior")
        yield {"action": see("focus")}
        # Desk also lists the eligible units on focus. Choose by its painted
        # code only, never from the setup or the hidden dropdown data model.
        choice = None
        for _ in range(12):
            time.sleep(0.2)
            hit = self.browser.evaluate(_TOOLS, route, "vacant", q["bed"], transfer)
            if hit and hit == choice:
                break
            choice = hit
        else:
            yield {"action": {"type": "type", "text": q["bed"]}}
            try:
                choice = see("suggestion")
            except ward.shared._Diagnostic:
                cause = self.browser.evaluate(_TOOLS, route, "diagnostic", q["bed"], transfer)
                raise ward.shared._Diagnostic(cause or "occupancy_unknown_popup") from None
        yield {"action": choice}
        # The matched vacancy is selected, but no business action has
        # been submitted yet. The foil stops at this precise boundary.
        commit = see("commit")
        yield {"reviewed": True}
        yield {"action": commit}
        for _ in range(10):
            result = see("after")
            if result.get("bed") == q["bed"]:
                yield {"records": True}
                return
            yield {"action": result["action"]}
        raise ward.shared._Diagnostic("occupancy_visible_result")
