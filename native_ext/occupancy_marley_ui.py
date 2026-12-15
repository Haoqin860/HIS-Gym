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
 const clock=input(card,"check_in")?.value.trim()?"clock":"noclock";
 const bad=field&&(field.getAttribute("aria-invalid")==="true"||field.closest(".has-error,.has-errors,.invalid,.control-error"))?"red":"black";
 const preset=input(card,"expected_discharge")?.value.trim()?"estimate":"blank";
 const save=all(card,".modal-footer button").some(e=>click(e)&&!e.disabled&&/^(Admit|Transfer)$/i.test(text(e)))?"save":"nosave";
 return ["occupancy",problem,status,params,focus,hit,ok,option,label,clock,bad,preset,save].join("_")
}
if(!card)return null;
const title=card.querySelector(".modal-title");
if(!title || !box(title) || !(transfer?/^Transfer Patient$/i:/^Admit Patient$/i).test(text(title)))return null;
if(phase==="source")return {origin:display(card,"leave_from")};
if(phase==="focused")return input(card,"service_unit")===document.activeElement;
if(phase==="validate"){
 if(input(card,"service_unit")?.value.trim()!==desired)return null;
 // End editing by clicking only the visible title of the current dialog.
 return click(title)
}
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
 const unitField=input(card,"service_unit");
 if(!unitField||unitField===document.activeElement||unitField.getAttribute("aria-invalid")==="true"||
    unitField.closest(".has-error,.has-errors,.invalid,.control-error"))return null;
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


_ROOM = (
    ward._DOM.split("const stay = ")[0].replace(
        "[r.left+1,r.right-1]", "[Math.ceil(r.left+1),Math.floor(r.right-1)]"
    )
    + r"""
const [phase,desired,isBed]=arguments;
const here=decodeURIComponent(location.pathname).replace(/\/$/,"");
const root=isBed?"/app/healthcare-service-unit":"/app/inpatient-record";
const index=p=>[root,root+"/view/list"].includes(p.toLowerCase().replace(/\/$/,""));
const all=(s,r=document)=>[...r.querySelectorAll(s)];
const active=s=>all(s).filter(e=>!!click(e));
const unit=/\bW[A-F0-9]{6}-B[A-F0-9]{6}\b/, state=/\b(?:Vacant|Occupied)\b/i;
if([ ...document.querySelectorAll("#freeze,.modal-backdrop")].some(box))return null;
if(phase==="search"){
 const place=active("input#navbar-search,.navbar .search-bar input[type=text],.navbar input[type=search]").find(e=>!e.disabled&&!e.readOnly);
 if(place)return {action:click(place),clear:!!place.value};
 if(window.scrollY>0)return {scroll:{type:"scroll",dx:0,dy:-620}};
 return null
}
if(phase==="target"){
 const terms=active(".navbar .awesomplete li,.navbar [role=option],#navbar-search-results li");
 const item=terms.filter(e=>{
    const a=e.querySelector("a[href]");
    const label=(e.querySelector("span")?.innerText||e.innerText).split("\n")[0].replace(/\s+/g," ").trim();
    const expected=isBed?/^(?:healthcare service units? list|list (?:of )?healthcare service units?)(?:\s+list)?$/i:
                          /^(?:inpatient records? list|list (?:of )?inpatient records?)(?:\s+list)?$/i;
    return expected.test(label)||(a&&a.origin===location.origin&&index(a.pathname));
 });
 return item.length===1?click(item[0]):null;
}
if(phase==="stays")return index(here)&&active(".list-row").length>0;
if(phase==="directory"){
 if(here.toLowerCase()===root+"/view/tree"){
   const actions=active(".page-head a,.page-head button,.page-head .dropdown-item,.tree-toolbar a");
   const choose=actions.find(e=>/^list(?: view)?$/i.test(e.innerText.trim())||e.pathname&&index(e.pathname))||
       actions.find(e=>/^(?:tree(?: view)?|view)$/i.test(e.innerText.trim()));
   return choose?{action:click(choose)}:null;
 }
 if(!index(here))return null;
 const found=all(".list-row").filter(e=>box(e)&&token(e,unit)===desired);
 if(found.length===1){
    const row=found[0], a=all("a[href]",row).find(e=>e.origin===location.origin&&
      decodeURIComponent(e.pathname).replace(/\/$/,"")===root+"/"+desired&&click(e));
    if(!a)return null;
    const status=token(row,state);
    return {action:click(a),status:status||null,bed:token(row,unit),matched:true};
 }
 const field=active("input[data-fieldname=name], [data-fieldname=name] input, input[placeholder=ID]").find(
  e=>e.type==="text"&&visible(e)&&!e.disabled&&!e.readOnly&&
  (e.placeholder==="ID"||!!e.closest(".standard-filter-section,.list-filters")));
 if(!found.length&&field&&!field.value)return {filter:click(field)};
 return null;
}
if(phase==="form"){
 if(here!==root+"/"+desired)return null;
 const fields={};
 let scroll=null;
 for(const e of active(".page-head .title-text,.page-head h3")){
   const code=token(e,unit);
   if(code)fields.bed=code
 }
 for(const [label,key,pattern] of [["bed","healthcare_service_unit_name",unit],["status","occupancy_status",state]]){
  for(const c of all(".form-layout [data-fieldname='"+key+"']").filter(box)){
    for(const el of all("input,select,.control-value,.like-disabled-input,.static-area",c).filter(box)){
      if(!visible(el)){scroll ||= move(el);continue}
      const shown=el.tagName==="SELECT"?el.selectedOptions[0]?.text:el.tagName==="INPUT"?el.value:el.innerText;
      const part=shown?.match(pattern)?.[0];
      if(!part)continue;
      if(fields[label]&&fields[label]!==part)return null;
      fields[label]=part;
    }
  }
 }
 return fields.status||scroll?{...fields,scroll}:null;
}
return null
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

    def directory(self, is_bed, phase):
        return self.stable("occupancy_" + phase, _ROOM, phase, self.query["bed"], is_bed)

    def navigate(self, is_bed):
        for _ in range(4):
            step = self.directory(is_bed, "search")
            if step.get("scroll"):
                yield {"action": step["scroll"]}
            else:
                yield {"action": step["action"]}
                if step["clear"]:
                    yield {"action": dict(type="press", key="Control+a")}
                break
        else:
            raise ward.shared._Diagnostic("occupancy_search_field")
        term = "Healthcare Service Unit" if is_bed else "Inpatient Record"
        yield {"action": dict(type="type", text=term)}
        yield {"action": self.directory(is_bed, "target")}

    def check_room(self):
        # A real list lookup is required even on clients that permit typing
        # an exact unit identifier without presenting any autocomplete rows.
        yield from self.navigate(True)
        bed = self.query["bed"]
        for _ in range(7):
            row = self.directory(True, "directory")
            if row.get("filter"):
                yield {"action": row["filter"]}
                yield {"action": dict(type="type", text=bed)}
                yield {"action": dict(type="press", key="Tab")}
                continue
            if row.get("matched"):
                check(row["bed"] == bed, "occupancy_visible_room")
                if row["status"]:
                    check(row["status"].lower() == "vacant", "occupancy_not_vacant")
                    break
                yield {"action": row["action"]}
                for _ in range(5):
                    record = self.directory(True, "form")
                    check(record.get("bed", bed) == bed, "occupancy_wrong_unit")
                    if record.get("status"):
                        check(record["status"].lower() == "vacant", "occupancy_not_vacant")
                        break
                    yield {"action": record["scroll"]}
                else:
                    raise ward.shared._Diagnostic("occupancy_unseen_vacancy")
                break
            yield {"action": row["action"]}
        else:
            raise ward.shared._Diagnostic("occupancy_missing_room")
        yield from self.navigate(False)
        self.directory(False, "stays")
        listing = self.stable("inpatient_return", ward._LIST, size=len(self.routes))
        if len(listing) < len(self.routes) and (step := self.clear_action()):
            yield {"action": step}
            listing = self.stable("inpatient_clear", ward._LIST, size=len(self.routes))
        check(sorted(r["route"] for r in listing) == sorted(self.routes), "occupancy_return_scope")

    def reference(self):
        yield from self.check_room()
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
            choice = None
            for _ in range(10):
                time.sleep(0.15)
                hit = self.browser.evaluate(_TOOLS, route, "suggestion", q["bed"], transfer)
                if hit and hit == choice:
                    break
                choice = hit
            else:
                choice = None
        if choice:
            yield {"action": choice}
        # This is normal Link entry. After blur the application validates
        # the link, and the exact code must remain visible before commit.
        if self.browser.evaluate(_TOOLS, route, "focused", q["bed"], transfer):
            yield {"action": see("validate")}
        time.sleep(1.1)
        # The matched vacancy is selected, but no business action has
        # been submitted yet. The foil stops at this precise boundary.
        try:
            commit = see("commit")
        except ward.shared._Diagnostic:
            cause = self.browser.evaluate(_TOOLS, route, "diagnostic", q["bed"], transfer)
            raise ward.shared._Diagnostic(cause or "occupancy_unknown_popup") from None
        yield {"reviewed": True}
        yield {"action": commit}
        for _ in range(10):
            try:
                result = see("after")
            except ward.shared._Diagnostic:
                cause = self.browser.evaluate(_TOOLS, route, "diagnostic", q["bed"], transfer)
                raise ward.shared._Diagnostic("occupancy_after_" + (cause or "no_form")) from None
            if result.get("bed") == q["bed"]:
                yield {"records": True}
                return
            yield {"action": result["action"]}
        raise ward.shared._Diagnostic("occupancy_visible_result")
