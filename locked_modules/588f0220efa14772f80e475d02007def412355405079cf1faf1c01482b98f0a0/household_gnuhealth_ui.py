"""N05 reference, using visible patient list, GP, and Party → Health → DU only."""

import re
import time

from pilot.runner import EpisodeError

from . import plan_gnuhealth_ui as base

_VIEW = (
    base._VIEW.split('if(mode==="master"')[0]
    + r"""
const unit=/^DU[A-F0-9]{6}$/;
const patient=new RegExp("^"+series+"-[A-F0-9]{5}$");
const title=new RegExp("^Synthetic "+series+" [A-F0-9]{4}$");
const dialog=modals.length===1&&modals[0].matches(".window-form")?modals[0]:null;
function single(set){return set.length===1?set[0]:null}
function exposed(el){
 if(!el||!el.getClientRects().length)return false;
 for(let n=el;n;n=n.parentElement) {
    const s=getComputedStyle(n);
    if(s.visibility!=="visible"||s.display==="none"||+s.opacity===0)return false;
 }
 return true;
}
function renderedInput(e){
 if(!exposed(e)||e.scrollLeft||e.scrollWidth>e.clientWidth+2||e.matches("[type=hidden],[type=password]"))return null;
 const css=getComputedStyle(e),r=e.getBoundingClientRect();
 if(r.top<0||r.bottom>innerHeight||r.left<0||r.right>innerWidth||r.height<8||css.fontSize==="0px")return null;
 // Sao places an Open icon in the padded left edge. Probe the text area,
 // including both ends, instead of treating this icon as an occluded value.
 const left=r.left+parseFloat(css.paddingLeft)+parseFloat(css.borderLeftWidth)+1;
 const right=r.right-parseFloat(css.paddingRight)-parseFloat(css.borderRightWidth)-1;
 if(right-left<18)return null;
 let front=e;
 while(front&&getComputedStyle(front).pointerEvents==="none")front=front.parentElement;
 if(!front||![0,.2,.4,.6,.8,1].every(f=>{
    const layer=document.elementFromPoint(left+f*(right-left),r.y+r.height/2);
    return !!layer&&(layer===front||e.contains(layer));
 }))return null;
 return e.value.trim()
}
if(mode==="gates"){
 const area=dialog||document.querySelector("#tabs");
 if(!area)return "other";
 const cells=all(".form-many2one input:not([type=hidden]):not([type=password])",area).filter(e=>!e.closest(".treeview,.filter-box,.dropdown-menu")&&exposed(e));
 const visibleEdits=cells.filter(e=>renderedInput(e)!==null);
 const words=all("label",area).filter(visible).map(read);
 return [dialog?"dialog":"page",!cells.length?"zero":!visibleEdits.length?"clipped":"controls",
        visibleEdits.some(e=>title.test(renderedInput(e)))?"title":"missing",
        words.some(x=>/^(?:GP|Primary Care Doctor)/i.test(x))?"gp":"nogp",
        words.some(x=>/^(?:DU|Domiciliary Unit)/i.test(x))?"unit":"nodu"].join("_");
}
function field(root, label){
 const labels=all("label",root).filter(e=>visible(e)&&label.test(read(e).replace(/:$/,"").trim()));
 const cells=all(".form-many2one input:not([type=hidden]):not([type=password])",root).filter(e=>
   !e.closest(".treeview,.filter-box,.dropdown-menu")&&renderedInput(e)!==null);
 const match=cells.filter(e=>labels.some(l=>l.htmlFor&&l.htmlFor===e.id||
      l.id&&e.getAttribute("aria-labelledby")===l.id));
 if(match.length)return single(match);
 return single(cells.filter(e=>labels.some(l=>{
   const a=l.getBoundingClientRect(),b=e.getBoundingClientRect();
   return a.right<=b.left&&b.left-a.right<92&&Math.abs((a.top+a.bottom)-(b.top+b.bottom))<32;
 })));
}
function reveal(root,re){
 const labels=all("label",root).filter(e=>exposed(e)&&re.test(e.innerText.trim().replace(/:$/,"").trim()));
 const label=single(labels);
 if(!label||visible(label))return null;
 const box=label.getBoundingClientRect();
 const dy=Math.round(box.top+box.height/2-innerHeight*.47);
 if(Math.abs(dy)<40)return null;
 return {type:"scroll",dx:0,dy:Math.max(-420,Math.min(420,dy))};
}
if(mode==="owned")return !!dialog;
if(mode==="unit"){
 if(!dialog)return null;
 const cell=field(dialog,/^(DU|Domiciliary Unit)$/i);
 if(cell&&unit.test(renderedInput(cell)))return {value:renderedInput(cell)};
 const action=tab(dialog,"Health")||reveal(dialog,/^(DU|Domiciliary Unit)$/i);
 return action?{action}:null;
}
if(modals.length)return null;
if(mode==="menu"){
 const opts=all(".global-search-text").filter(e=>target(e)&&
    /^patients?$/i.test(e.innerText.trim().split("/").pop().replace(/\s*\[readonly\]$/i,"").trim()));
 return target(single(opts))
}
const root=document.querySelector("#tabs");
if(!root)return null;
if(mode==="search")return target(all(".filter-box input[placeholder=Search]",root).find(target));
if(mode==="switch"||mode==="next"){
 const regex=mode==="switch"?/^switch(?: view)?(?:$|\s*\()/i:/^next(?: record)?(?:$|\s*\()/i;
 return target(all("button,a,[role=button]",root).find(e=>target(e)&&
   [e.title,e.innerText,e.getAttribute("data-original-title"),e.getAttribute("aria-label")].some(t=>regex.test((t||"").trim()))));
}
if(mode==="rows"){
 const result=[];
 for(const b of all("tbody",root)){
   if(b.rows.length!==3||!exposed(b))continue;
   let records=[];
   for(const row of b.rows){
      const cells=all("td",row).filter(visible);
      const p=single(cells.filter(c=>patient.test(read(c))));
      const n=single(cells.filter(c=>title.test(read(c))));
      if(!p||!n)break;
      const selected=all("td.selection-state input",row).find(target)?.checked??
               row.matches(".active,.selected,.info,[aria-selected=true]");
      records.push({patient:read(p),title:read(n),point:target(p)||target(n),selected});
   }
   if(records.length===3&&records.every(r=>r.point))result.push(records);
 }
 return single(result)
}
const controls=all(".form-many2one input:not([type=hidden]):not([type=password])",root).filter(e=>
      !e.closest(".treeview,.filter-box,.dropdown-menu")&&renderedInput(e)!==null);
const person=single(controls.filter(c=>title.test(renderedInput(c))));
if(mode==="form")return !!person||all("a[role=tab]",root).some(e=>target(e)&&/^General Info$/i.test(read(e)));
if(mode==="person"){
 if(person)return {title:renderedInput(person)};
 const top=all(".form-many2one input",root).find(e=>!e.closest(".treeview")&&exposed(e));
 if(top&&top.getBoundingClientRect().top<90)return {action:{type:"scroll",dx:0,dy:-385}};
 return null;
}
if(mode==="party"){
 if(!person)return null;
 const icons=all(".icon-primary img",person.closest(".input-group")||person).filter(e=>target(e)&&
   [e.title,e.alt,e.getAttribute("data-original-title")].some(t=>/^open(?: the record)?$/i.test((t||"").trim())));
 if(icons.length===1)return {action:target(icons[0]),title:renderedInput(person)};
 return target(person)?{action:target(person),focus:true,title:renderedInput(person)}:null;
}
if(mode==="doctor"){
 const label=/^(GP|Primary Care Doctor|General Practitioner)$/i;
 const el=field(root,label);
 if(el){
    if(!el.matches(":disabled,[readonly]")||el.matches("[aria-busy=true]")||el.closest(".has-error,.has-warning"))return null;
    return {assigned:renderedInput(el).length>0}
 }
 const action=tab(root,"General Info")||tab(root,"Main")||reveal(root,label);
 return action?{action}:null;
}
"""
)


# A Party may show additional, unrelated footer controls. A click is
# allowed only on the sole submit in the active read-only form and only
# when its visible caption and all nonempty accessibility labels agree.
_CLOSE = r"""
const modals=Array.from(document.querySelectorAll(".modal.in,.modal.show")).filter(m=>m.getClientRects().length);
if(modals.length!==1)return null;
const dialog=modals[0];
if(!dialog.matches(".window-form"))return null;
function hit(e){
 if(!e||e.closest(".modal")!==dialog||e.disabled||e.closest(".disabled,[aria-disabled=true]"))return null;
 for(let n=e;n;n=n.parentElement){
    const s=getComputedStyle(n);
    if(s.display==="none"||s.visibility!=="visible"||+s.opacity===0||s.fontSize==="0px"&&n===e)return null;
 }
 const r=e.getBoundingClientRect();
 if(!r.width||!r.height||r.top<0||r.bottom>innerHeight||r.left<0||r.right>innerWidth)return null;
 const x=Math.floor(r.left+r.width/2),y=Math.floor(r.top+r.height/2);
 return [.2,.5,.8].every(f=>e.contains(document.elementFromPoint(r.left+r.width*f,y)))?{type:"click",x,y}:null;
}
const submit=[...dialog.querySelectorAll("form.modal-content>.modal-footer>:is(button,input)")]
   .filter(e=>e.type==="submit"&&hit(e));
if(submit.length===1){
 const b=submit[0];
 const labels=[b.title,b.getAttribute("aria-label"),b.getAttribute("data-original-title")].filter(t=>t&&t.trim());
 if(b.matches("button.btn-primary[type=submit]")&&b.innerText.trim()==="Close"&&b.scrollWidth<=b.clientWidth+1&&
    labels.length&&labels.every(t=>t.trim()==="Close"))return {close:hit(b)}
}
const owns=!!hit(document.activeElement);
const own=Array.from(dialog.querySelectorAll("input[readonly]:not([type=hidden]):not([type=password])")).filter(e=>
 hit(e)&&!e.scrollLeft&&e.scrollWidth<=e.clientWidth+2&&!e.closest(".tab-domain,.treeview,.modal-footer,a,button")&&
    /^(?:DU[A-F0-9]{6}|HBH[1-6]-[A-F0-9]{5}|Synthetic HBH[1-6] [A-F0-9]{4})$/.test(e.value.trim()));
return {owns,focus:own.length?hit(own[0]):null}
"""


def summarize(people, forms, q):
    # The GP value is retained only as a visible empty/nonempty observation.
    # Membership uses the exact DU. The nearby unit never leaves this reader.
    if len(people) != 3 or len(forms) != 3 or len(set(people.values())) != 3:
        raise EpisodeError("household_count")
    if set(people) != {d["title"] for d in forms}:
        raise EpisodeError("household_pairing")
    if (
        any(type(d["assigned"]) is not bool or not re.fullmatch("DU[A-F0-9]{6}", d["unit"]) for d in forms)
        or len({d["unit"] for d in forms}) != 2
    ):
        raise EpisodeError("household_visible")
    matches = [d for d in forms if d["unit"] == q["unit"]]
    return dict(
        unit=q["unit"],
        members=sorted(people[d["title"]] for d in matches),
        unassigned=sorted(people[d["title"]] for d in matches if not d["assigned"]),
    )


class Desk(base.Desk):
    def probe(self, mode):
        return self.gui.script(_VIEW, mode, self.series)

    def key(self, mode):
        try:
            return base.wait(lambda: self.probe(mode), "household_" + mode)
        except EpisodeError:
            hint = self.probe("gates")
            if not re.fullmatch(
                "(?:dialog|page)_(?:zero|clipped|controls)_(?:title|missing)_(?:gp|nogp)_(?:unit|nodu)",
                hint or "",
            ):
                hint = "other"
            raise EpisodeError("household_" + mode + "_" + hint) from None

    def open_list(self):
        send = self.gui.act
        send(self.gui.click_on("#global-search-entry"))
        send(dict(type="press", key="Control+a"))
        send(dict(type="type", text="Patients"))
        send(self.key("menu"))
        time.sleep(0.45)
        send(self.key("search"))
        send(dict(type="press", key="Control+a"))
        send(dict(type="type", text=self.series))
        send(dict(type="press", key="Enter"))
        self.key("rows")

    def observe_field(self, perform, mode, k):
        for _ in range(6):
            step = self.key(mode)
            if k in step:
                time.sleep(0.25)
                if self.probe(mode) == step:
                    return step[k]
                continue
            perform(step["action"])
            time.sleep(0.35)
        raise EpisodeError("household_scroll_" + mode)

    def dismiss(self, perform):
        for _ in range(5):
            if not self.probe("owned"):
                raise EpisodeError("household_modal_changed")
            option = self.gui.script(_CLOSE)
            if not option:
                raise EpisodeError("household_modal_ambiguous")
            if option.get("close"):
                perform(option["close"])
                break
            # Retain the calibrated scroll path if the footer is below the fold.
            fallback = self.gui.script(base._READONLY_CLOSE)
            if fallback:
                perform(fallback)
                if fallback["type"] == "click":
                    break
                perform(dict(type="scroll", dx=0, dy=345))
            elif option.get("owns"):
                perform(dict(type="press", key="Escape"))
                break
            elif option.get("focus"):
                perform(option["focus"])
            else:
                raise EpisodeError("household_no_close_focus")
            time.sleep(0.3)
        else:
            raise EpisodeError("household_close_budget")
        base.wait(lambda: not self.probe("modal"), "household_closed")
        time.sleep(0.35)

    def read(self, perform, q):
        first = self.key("rows")
        people = {r["title"]: r["patient"] for r in first}
        if len(people) != 3 or len(set(people.values())) != 3:
            raise EpisodeError("household_distinct")
        if not first[0]["selected"]:
            perform(first[0]["point"])
            time.sleep(0.35)
        if not self.probe("form"):
            rows = self.key("rows")
            if not rows[0]["selected"] or any(r["selected"] for r in rows[1:]):
                raise EpisodeError("household_select")
            if action := self.probe("switch"):
                perform(action)
            else:
                perform(rows[0]["point"])
                if not self.probe("form"):
                    if self.key("rows")[0]["point"] != rows[0]["point"]:
                        raise EpisodeError("household_moved")
                    perform(rows[0]["point"])
            self.key("form")
        forms = []
        for i in range(self.expected):
            if i:
                perform(self.key("next"))
            time.sleep(0.5)
            name = self.observe_field(perform, "person", "title")
            if name not in people or name in {d["title"] for d in forms}:
                raise EpisodeError("household_repeat")
            assigned = self.observe_field(perform, "doctor", "assigned")
            if self.observe_field(perform, "person", "title") != name:
                raise EpisodeError("household_changed")
            party = self.key("party")
            if party["title"] != name:
                raise EpisodeError("household_party")
            perform(party["action"])
            if party.get("focus"):
                perform(dict(type="press", key="F2"))
            self.key("owned")
            time.sleep(0.45)
            unit = self.observe_field(perform, "unit", "value")
            self.dismiss(perform)
            if self.observe_field(perform, "person", "title") != name:
                raise EpisodeError("household_return")
            forms.append(dict(title=name, unit=unit, assigned=assigned))
        return summarize(people, forms, q)
