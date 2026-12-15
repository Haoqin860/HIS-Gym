"""Read the displayed request and result trees and each native View Logs dialog."""

import re
import time

from pilot.runner import EpisodeError

_VIEW = r"""
const [mode]=arguments;
const all=(sel,root=document)=>[...root.querySelectorAll(sel)];
const hit=e=>{
 if(!e)return null;
 const b=e.getBoundingClientRect();
 if(!b.width||!b.height||b.top<0||b.left<0||b.bottom>innerHeight||b.right>innerWidth)return null;
 for(let el=e;el;el=el.parentElement){
   const s=getComputedStyle(el);
   if(s.visibility!=="visible"||s.display==="none"||+s.opacity===0)return null;
 }
 let x=Math.floor(b.left+b.width/2),y=Math.floor(b.top+b.height/2);
 const over=document.elementFromPoint(x,y);
 if(!over||(!e.contains(over)&&!(over.contains(e)&&getComputedStyle(e).pointerEvents==="none")))return null;
 return {type:"click",x,y};
};
const one=(sel,fn,root=document)=>{const a=all(sel,root).filter(e=>hit(e)&&fn(e));return a.length===1?hit(a[0]):null;};
const str=e=>(e.innerText||"").trim().replace(/\s+/g," ");
const num=s=>/^(?:[1-9]\d*|[1-9]\d{0,2}(?:[, ]\d{3})+)$/.test(s)?s.replace(/[, ]/g,""):"";
const painted=e=>{
 if(!hit(e)||e.scrollLeft||e.scrollTop||e.clientWidth&&e.scrollWidth>e.clientWidth+2||
       e.clientHeight&&e.scrollHeight>e.clientHeight+2)return false;
 const r=e.getBoundingClientRect();
 return [.1,.5,.9].every(f=>{
  const a=document.elementFromPoint(r.left+r.width*f,r.top+r.height*.5);
  return a&&(e.contains(a)||(a.contains(e)&&getComputedStyle(e).pointerEvents==="none"));
 });
};
if(mode==="login")return all('.login-dialog,.ask-dialog,input[type=password]').some(hit);
const dialogs=all(".modal.in,.modal.show").filter(d=>d.getClientRects().length);
const root=document.querySelector("#tabs");
if(!root)return null;
if(dialogs.length){
 const d=dialogs.at(-1);
 const count=dialogs.length;
 const title=all(".modal-title",d).find(e=>hit(e)&&/^Logs\s*(\(|$)/i.test(str(e)));
 const labels=all("label",d).filter(e=>hit(e)&&/^ID\s*:?\s*$/i.test(str(e)));
 const input=labels.length===1?all("input[readonly]",d).find(e=>painted(e)&&
   (e.getAttribute("aria-labelledby")===labels[0].id&&labels[0].id||labels[0].htmlFor===e.id&&e.id)):null;
 const modelLabels=all("label",d).filter(e=>hit(e)&&/^Model\s*:?\s*$/i.test(str(e)));
 const model=modelLabels.length===1 && all("input[readonly]",d).some(e=>painted(e)&&
     e.getAttribute("aria-labelledby")===modelLabels[0].id && modelLabels[0].id &&
     e.value==="gnuhealth.patient.lab.test");
 if(mode==="debug")return count>1?"dialogs":!title?"modal":!labels.length?"label":!input?"input":!num(input.value)?"format":!model?"model":"logs";
 if(!title||!input||!num(input.value)||!model||count!==1)return null;
 if(mode==="close")return one(".modal-footer button,.modal-footer input[type=submit]",e=>
   !e.disabled && /^(?:OK|Close|Cancel)$/i.test(str(e)||e.value||""),d) ||
   one(".modal-header button.close",e=>!e.disabled,d);
 if(mode==="frame")return {kind:"log",id:num(input.value)};
 return null;
}
if(mode==="orders"||mode==="reports"){
 const title=mode==="orders"?/\blab(?:oratory)? (?:test )?requests?\s*$/i:/\blab(?:oratory)? (?:test )?results?\s*$/i;
 return one(".global-search-text",e=>title.test(str(e)));
}
if(mode==="all")return one(".tab-domain a",e=>/^All\b/i.test(str(e)),root);
if(mode==="filter")return one(".filter-box input[placeholder='Search']",e=>!e.disabled&&!e.readOnly,root);
if(mode==="menu")return one(".navbar-header a.navbar-brand.dropdown-toggle",e=>!e.closest(".disabled"),root);
const logs=one(".navbar-header .dropdown-menu a",e=>/^View Logs(?:\.{3}|…)?$/i.test(str(e))&&!e.closest(".disabled"),root);
if(mode==="logs")return logs;
if(logs&&mode==="frame")return {kind:"menu"};
let reason="empty";
const exact=(td)=>{
 if(!painted(td))return "";
 const val=str(td);
 if(!val)return "";
 for(const sub of all("*",td)){
    if(str(sub)===val&&sub.getClientRects().length&&(sub.scrollLeft||sub.clientWidth&&sub.scrollWidth>sub.clientWidth+2||
        sub.clientHeight&&sub.scrollHeight>sub.clientHeight+2))return "";
 }
 return val;
};
const byLabel=(cells,re)=>cells.find(e=>re.test((e.getAttribute("data-title")||"").trim().replace(/:$/,"").trim()));
const views=[];
for(const body of all("tbody",root)){
 const tr=[...body.rows].filter(r=>r.querySelector("td[data-title]")&&r.getClientRects().length);
 if(!tr.length)continue;
 const rows=[], picks=[];let chosen=[];
 for(const row of tr){
   const cells=all("td[data-title]",row);
   const order=byLabel(cells,/^order$/i), test=byLabel(cells,/^(lab )?test( type)?$/i),
      source=byLabel(cells,/^source name$/i), state=byLabel(cells,/^state$/i), report=byLabel(cells,/^ID$/i);
   if(!order||!test||!source||!state){reason=!order?"order":!test?"test":!source?"source":"state";continue;}
   const q=num(exact(order)), person=exact(source), t=exact(test), op=exact(state).toLowerCase();
   if(!/^\d{6}$/.test(q)||!/^Synthetic Audit [13]$/.test(person)||!t||!op){
     reason=!q?"orderclip":!/^Synthetic Audit [13]$/.test(person)?"personclip":!t?"testclip":"stateclip";continue;
   }
   let record;
   if(report){
     const name=exact(report);
     if(op!=="done"||!/^HBQ[1-6]-RESULT-\d{6}$/.test(name)){reason="reportclip";continue;}
     record=[q,person,t,name];
   }else{
     if(!["tested","ordered"].includes(op)){reason="status";continue;}
     record=[q,person,t,op];
   }
   const marked=all("td.selection-state input:checked",row).some(hit)||row.matches(".active,.selected,.info,[aria-selected=true]");
   if(marked&&!report)chosen.push(record);
   rows.push(record);picks.push(hit(order));
 }
 if(!rows.length)continue;
 const kind=rows[0][3].includes("RESULT-")?"reports":"orders";
 if(rows.length>(kind==="orders"?4:2)){reason="large";continue;}
 if(rows.length!==tr.length && reason==="empty")reason="partial";
 views.push({data:{kind,rows,selected:chosen.length===1?chosen[0]:null},picks,total:tr.length});
}
if(mode==="debug")return views.length>1?"views":views.length===1&&views[0].data.rows.length===views[0].total?"complete":reason;
if(views.length!==1)return null;
return mode==="frame"?views[0].data:mode==="list"?views[0]:null;
"""


def wait(fn, error, seconds=6):
    stop = time.monotonic() + seconds
    prev = None
    while time.monotonic() < stop:
        value = fn()
        if value and value == prev:
            return value
        prev = value
        time.sleep(0.16)
    raise EpisodeError("gnu_shortfall_" + error)


class Desk:
    def __init__(self, gui, series, locale, *, expected):
        if expected != 4 or not re.fullmatch("HBQ[1-6]", series):
            raise EpisodeError("gnu_shortfall_scope")
        self.gui, self.series = gui, series

    def probe(self, mode):
        return self.gui.script(_VIEW, mode)

    def visible(self):
        return self.probe("frame")

    def get(self, mode):
        try:
            return wait(lambda: self.probe(mode), mode)
        except EpisodeError:
            self.diagnose(mode)

    def diagnose(self, where):
        label = self.probe("debug")
        if label not in {
            "views",
            "dialogs",
            "modal",
            "label",
            "input",
            "model",
            "format",
            "logs",
            "order",
            "test",
            "source",
            "state",
            "orderclip",
            "personclip",
            "testclip",
            "stateclip",
            "reportclip",
            "status",
            "large",
            "partial",
            "empty",
            "complete",
        }:
            label = "unknown"
        raise EpisodeError("gnu_shortfall_" + where + "_" + label)

    def open(self, perform, kind):
        term = "Lab Test Requests" if kind == "orders" else "Lab Results"
        for attempt in (term, "Lab"):
            perform(self.gui.click_on("#global-search-entry"))
            perform(dict(type="press", key="Control+a"))
            perform(dict(type="type", text=attempt))
            try:
                pos = wait(lambda: self.probe(kind), kind + "_menu", 5)
                perform(pos)
                time.sleep(0.55)
                return
            except EpisodeError:
                perform(dict(type="press", key="Escape"))
        raise EpisodeError("gnu_shortfall_" + kind + "_menu")

    def table(self, kind):
        x = self.probe("list")
        n = 4 if kind == "orders" else 2
        if (
            x
            and x["total"] == n
            and x["data"]["kind"] == kind
            and len(x["data"]["rows"]) == n
            and all(x["picks"])
        ):
            return x

    def search(self, perform, kind, queries):
        self.get("filter")
        all_rows = self.probe("all")
        if all_rows:
            perform(all_rows)
        for text in (None, *queries):
            if text:
                perform(self.get("filter"))
                perform(dict(type="press", key="Control+a"))
                perform(dict(type="type", text=text))
                perform(dict(type="press", key="Enter"))
            try:
                return wait(lambda: self.table(kind), kind, 3)
            except EpisodeError:
                pass
        self.diagnose(kind)

    def open_list(self):
        # Fixed for the whole episode, including the formal policy. Use
        # the wider native desktop before querying the four-column evidence.
        self.gui.command("POST", "/window/rect", {"width": 2560, "height": 1440})
        self.open(self.gui.act, "orders")
        lo = 545000 + 10 * int(self.series[-1])
        self.search(self.gui.act, "orders", [f"Order: {lo}..{lo + 2}", f"Order: {lo};{lo + 1};{lo + 2}"])

    def read(self, perform, q):
        initial = wait(lambda: self.table("orders"), "queue")
        items = []
        for record in initial["data"]["rows"]:
            row = wait(lambda: self.table("orders"), "return")
            if sorted(row["data"]["rows"]) != sorted(initial["data"]["rows"]):
                raise EpisodeError("gnu_shortfall_changed")
            if row["data"]["selected"] != record:
                perform(row["picks"][row["data"]["rows"].index(record)])
                wait(lambda: (x := self.table("orders")) and x["data"]["selected"] == record, "selected")
            perform(self.get("menu"))
            perform(self.get("logs"))

            def log_id():
                f = self.visible()
                if f and f["kind"] == "log":
                    return f["id"]

            try:
                uid = wait(log_id, "id")
            except EpisodeError:
                self.diagnose("id")
            items.append([*record, uid])
            perform(self.get("close"))
        wait(lambda: self.table("orders"), "return")
        self.open(perform, "reports")
        reports = self.search(
            perform, "reports", [q["series"] + "-RESULT-", f"Order: {q['group']}..{int(q['group']) + 2}"]
        )
        return dict(orders=items, reports=reports["data"]["rows"])
