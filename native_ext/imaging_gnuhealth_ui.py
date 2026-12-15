"""Read Sao imaging grids, patient links and request forms through visible controls."""

import re
import time

from pilot.gnuhealth import DB
from pilot.runner import EpisodeError

from . import household_gnuhealth_ui as household
from . import plan_gnuhealth_ui as base

# Reuse the geometry checks and modal handling. No document model, DOM record
# identifier, hidden value, network response or SQL data is available here.
_H = household._VIEW
_VIEW = (
    base._VIEW.split('if(mode==="master"')[0]
    + _H[_H.index("const dialog=modals.length===1") : _H.index('if(mode==="gates"')]
    + _H[_H.index("function field(root, label)") : _H.index('if(mode==="unit"')]
    + r"""
const total=arguments[2],request=total===5;
const name=request?"Medical Imaging Requests":"Medical Imaging Results";
const code=k=>new RegExp("^"+series+"-"+k+"[A-F0-9]{5}$");
const patient="Synthetic "+series;
const root=dialog||document.querySelector("#tabs");
if(mode==="menu"){
 const opts=all(".global-search-text").filter(e=>target(e)&&
     e.innerText.trim().split("/").pop().replace(/\s*\[readonly\]$/i,"").trim().toLowerCase()===name.toLowerCase());
 return target(single(opts))
}
if(!root||(modals.length&&!dialog))return null;
if(mode==="gates"){
 const tr=all("tbody tr",root).filter(e=>exposed(e)&&e.closest(".treeview"));
 const cells=all("input:not([type=hidden]):not([type=password]),textarea",root).filter(e=>
  !e.closest(".filter-box,.dropdown-menu,.treeview")&&exposed(e));
 const words=cells.map(renderedInput).filter(s=>s!==null);
 const orders=all("td",root).filter(e=>visible(e)&&code("O").test(read(e)));
 const codes=["O","L","R","P","D","S","T"].filter(k=>words.some(s=>code(k).test(s))).join("");
 return [dialog?"dialog":"page",!tr.length?"empty":tr.length===total?"full":"some",
  orders.length===total?"orders":orders.length?"part":"none",
  !cells.length?"grid":!words.length?"clip":"form",codes||"missing",
  all(".global-search-text").some(target)?"choices":"plain",
  all("select",root).filter(visible).some(e=>/^(done|requested|draft)$/i.test(read(e)))?"state":"other"].join("_")
}
if(mode==="search")return target(all(".filter-box input[placeholder=Search]",root).find(target));
if(mode==="all"){
 const tabs=all("a[role=tab],.nav-tabs a,.tab-domain a",root).filter(e=>target(e)&&/^All(?:\s*\(\d+\))?$/i.test(read(e)));
 return target(single(tabs))
}
if(mode==="switch"||mode==="next"){
 const regex=mode==="switch"?/^switch(?: view)?(?:$|\s*\()/i:/^next(?: record)?(?:$|\s*\()/i;
 return target(all("button,a,[role=button]",root).find(e=>target(e)&&
   [e.title,e.innerText,e.getAttribute("data-original-title"),e.getAttribute("aria-label")].some(t=>regex.test((t||"").trim()))));
}
if(mode==="rows"&&!dialog){
 const result=[];
 for(const body of all("tbody",root)){
   if(body.rows.length!==total||!exposed(body))continue;
   const records=[];
   for(const row of body.rows){
      const cells=all("td",row).filter(visible);
      const order=single(cells.filter(c=>code("O").test(read(c))));
      const study=single(cells.filter(c=>code("S").test(read(c))));
      const accession=single(cells.filter(c=>code("R").test(read(c))));
      if(!order||!study||(!request&&!accession))break;
      const selected=all("td.selection-state input",row).find(target)?.checked??
               row.matches(".active,.selected,.info,[aria-selected=true]");
      records.push({order:read(order),study:read(study),number:accession?read(accession):null,point:target(order)||target(study),selected});
   }
   if(records.length===total&&records.every(v=>v.point))result.push(records);
 }
 return single(result);
}
const fields=all("input:not([type=hidden]):not([type=password]),textarea,select",root).filter(e=>
   !e.closest(".filter-box,.treeview,.dropdown-menu,.global-search-container,.modal-footer")&&exposed(e));
function value(e){
 if(!e)return null;
 if(e.tagName==="SELECT")return read(e);
 if(e.tagName==="TEXTAREA"&&(e.scrollTop||e.scrollHeight>e.clientHeight+2))return null;
 return renderedInput(e);
}
const codes=k=>single(fields.map(value).filter(v=>code(k).test(v)));
function link(el){
 if(!el)return null;
 const icons=all(".icon-primary img",el.closest(".input-group")||el).filter(e=>target(e)&&
   [e.title,e.alt,e.getAttribute("data-original-title")].some(t=>/^open(?: the record)?$/i.test((t||"").trim())));
 if(icons.length===1)return {action:target(icons[0])};
 return target(el)?{action:target(el),focus:true}:null;
}
if(mode==="master"&&dialog){
 const key=codes("P");
 if(key)return {key};
 const action=tab(dialog,"General Info")||tab(dialog,"Main")||reveal(dialog,/^(PUID|Identifier)$/i);
 return action?{action}:null;
}
if(mode==="patient"&&!dialog){
 const e=single(fields.filter(e=>e.closest(".form-many2one")&&value(e)===patient));
 return link(e)
}
if(mode==="link"&&!dialog){
 const e=field(root,/^(Request Info|Request)$/i);
 return e&&value(e)?link(e):null;
}
const order=codes("O"),study=codes("S"),line=codes("L"),number=codes("R");
const title=single(fields.map(value).filter(s=>s===patient));
const state=single(fields.map(value).filter(s=>/^(?:Done|Draft|Requested)$/i.test(s)));
if(mode==="form"&&!dialog)return order&&study&&title&&(request?line:number)?{order,study,title}:null;
if(mode==="order"&&(request?!dialog:!!dialog)){
 if(order&&line&&study&&title&&state)return {order,line,study,title,state:state.toLowerCase()};
 return null;
}
function timeFor(label){
 const labels=all("label",root).filter(l=>visible(l)&&label.test(read(l).replace(/:$/,"").trim()));
 if(labels.length!==1)return null;
 const l=labels[0], a=l.getBoundingClientRect();
 const stamps=fields.filter(e=>{
    const v=value(e);
    if(!v||!/\d+[-\/.]\d+[-\/.]\d+/.test(v))return false;
    if((l.id&&e.getAttribute("aria-labelledby")===l.id)||(l.htmlFor&&l.htmlFor===e.id))return true;
    const b=e.getBoundingClientRect();
    return a.right<=b.left&&b.left-a.right<76&&Math.abs((a.top+a.bottom)-(b.top+b.bottom))<32
 });
 return value(single(stamps))
}
if(mode==="report"&&!dialog&&!request){
 const text=codes("T"),reader=codes("D"),ordered=timeFor(/^Request Date$/i),reported=timeFor(/^Date$/i);
 if(order&&number&&study&&title&&text&&reader&&ordered&&reported)
   return {order,number,study,title,text,reader,ordered,reported};
 return null;
}
"""
)
_CLOSE = household._CLOSE.replace(
    "DU[A-F0-9]{6}|HBH[1-6]-[A-F0-9]{5}|Synthetic HBH[1-6] [A-F0-9]{4}",
    "ZIM[1-6]-[OLSRDP][A-F0-9]{5}|Synthetic ZIM[1-6]",
)


def select(rows, q, request):
    keys = [(r["order"], r["study"]) for r in rows]
    if len(keys) != (5 if request else 4) or len(set(keys)) != len(keys):
        raise EpisodeError("imaging_grid")
    items = [i for i, r in enumerate(rows) if r["order"] == q["order"]]
    if len(items) != 2:
        raise EpisodeError("imaging_items")
    if request:
        return items
    if len({r["number"] for r in rows}) != 4:
        raise EpisodeError("imaging_accessions")
    chosen = [i for i in items if rows[i]["study"] == q["study"]]
    if len(chosen) != 1:
        raise EpisodeError("imaging_target")
    return chosen


PREPARATION = "sao-queue-bookmark-v1"


def queue_bookmark(home, expected):
    """Sao user-facing permalink to an unfiltered read-only list before handoff.

    The role's native read rights are verified before browser startup. This is
    the same loopback browser. No patient, order, domain, query, or context
    can be passed to the bookmark.
    """
    if type(home) is not str or not re.fullmatch(
        r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/#" + re.escape(DB), home
    ):
        raise EpisodeError("imaging_home")
    if type(expected) is not int or expected not in (4, 5):
        raise EpisodeError("imaging_population")
    name = "request" if expected == 5 else "result"
    return home + "/model/gnuhealth.imaging.test." + name


class Desk(base.Desk):
    def probe(self, mode):
        return self.gui.script(_VIEW, mode, self.series, self.expected)

    def key(self, mode):
        try:
            return base.wait(lambda: self.probe(mode), "imaging_" + mode)
        except EpisodeError:
            hint = self.probe("gates")
            if not re.fullmatch(
                "(?:dialog|page)_(?:empty|full|some)_(?:orders|part|none)_(?:grid|clip|form)_(?:[OLRPDST]+|missing)_(?:choices|plain)_(?:state|other)",
                hint or "",
            ):
                hint = "unknown"
            raise EpisodeError("imaging_" + mode + "_" + hint) from None

    def open_list(self):
        send = self.gui.act
        home = self.gui.command("GET", "/url")
        link = queue_bookmark(home, self.expected)
        self.gui.command("POST", "/url", {"url": link})
        time.sleep(0.6)
        send(self.key("search"))
        send(dict(type="press", key="Control+a"))
        send(dict(type="type", text="Order: " + self.series))
        send(dict(type="press", key="Enter"))
        self.key("rows")

    def follow(self, perform, kind):
        step = self.key(kind)
        perform(step["action"])
        if step.get("focus"):
            perform(dict(type="press", key="F2"))
        self.key("owned")
        time.sleep(0.45)
        if kind == "link":
            result = self.key("order")
        else:
            for _ in range(5):
                item = self.key("master")
                if "key" in item:
                    result = item["key"]
                    break
                perform(item["action"])
                time.sleep(0.4)
            else:
                raise EpisodeError("imaging_no_puid")
        self.dismiss(perform)
        return result

    def dismiss(self, perform):
        for _ in range(5):
            if not self.probe("owned"):
                raise EpisodeError("imaging_modal_changed")
            option = self.gui.script(_CLOSE)
            if not option:
                raise EpisodeError("imaging_modal_ambiguous")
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
                raise EpisodeError("imaging_no_close_focus")
            time.sleep(0.3)
        else:
            raise EpisodeError("imaging_close_budget")
        base.wait(lambda: not self.probe("modal"), "imaging_closed")
        time.sleep(0.35)

    def goto(self, perform, original):
        def same(row):
            return all(row[k] == original[k] for k in ("order", "study", "number"))

        grid = self.key("rows")
        target = [r for r in grid if same(r)]
        if len(target) != 1:
            raise EpisodeError("imaging_moved")
        if not target[0]["selected"]:
            perform(target[0]["point"])
            time.sleep(0.4)
        if not self.probe("form"):
            selected = [r for r in self.key("rows") if r["selected"]]
            if len(selected) != 1 or not same(selected[0]):
                raise EpisodeError("imaging_selection")
            perform(self.key("switch"))
        # Sao reuses a form on view switches. The previous row can still
        # be painted in the first frame. Wait for two consecutive matching
        # identities, including the line's study even for a shared order.
        seen = 0

        def loaded():
            nonlocal seen
            form = self.probe("form")
            if form and all(form[k] == original[k] for k in ("order", "study")):
                seen += 1
            else:
                seen = 0
            return seen >= 2

        try:
            base.wait(loaded, "imaging_identity")
        except EpisodeError:
            current = self.probe("form")
            gate = (
                "absent"
                if not current
                else "order"
                if current["order"] != original["order"]
                else "study"
                if current["study"] != original["study"]
                else "unstable"
            )
            raise EpisodeError("imaging_identity_" + gate) from None

    def read(self, perform, q):
        request = self.expected == 5
        rows = self.key("rows")
        wanted = select(rows, q, request)
        result = None
        for position, i in enumerate(wanted):
            if position:
                perform(self.key("switch"))
                time.sleep(0.4)
            self.goto(perform, rows[i])
            phase = "order" if request else "report"
            observed = self.key(phase)
            if any(rows[i][k] != observed[k] for k in ("order", "study")):
                raise EpisodeError("imaging_form_drift")
            patient = self.follow(perform, "patient")
            if self.key(phase) != observed:
                raise EpisodeError("imaging_changed")
            if request:
                if result is None:
                    result = dict(order=observed["order"], patient=patient, lines=[])
                if patient != result["patient"] or q["order"] != observed["order"]:
                    raise EpisodeError("imaging_mixed_order")
                result["lines"].append({k: observed[k] for k in ("line", "study", "state")})
                continue
            if patient != q["patient"] or rows[i]["number"] != observed["number"]:
                raise EpisodeError("imaging_accession")
            link = self.follow(perform, "link")
            if (
                self.key("report") != observed
                or link["state"] != "done"
                or any(link[k] != observed[k] for k in ("order", "study", "title"))
            ):
                raise EpisodeError("imaging_mixed_report")
            result = {k: observed[k] for k in ("number", "order", "study", "reader", "text")}
            result.update(patient=patient, line=link["line"])
            for k in ("ordered", "reported"):
                stamp = base.timestamp(observed[k], self.locale)
                if not stamp.endswith(":00"):
                    raise EpisodeError("imaging_precision")
                result[k] = stamp[:16]
        return result
