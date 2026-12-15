"""Read only painted Sao cells, visible IDs in the native Logs dialog and form controls."""

import re
import time

from pilot.runner import EpisodeError


def wait(fn, gate, seconds=6):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(0.15)
    raise EpisodeError("location_" + gate)


def single(items, gate):
    if len(items) != 1:
        raise EpisodeError("location_" + gate)
    return items[0]


def visible_id(record, kind):
    model = {
        "wards": "gnuhealth.hospital.ward",
        "units": "gnuhealth.hospital.unit",
        "institutions": "gnuhealth.institution",
    }[kind]
    if (
        not record
        or record.get("model") != model
        or not re.fullmatch(r"[1-9][0-9]{0,9}", record.get("key") or "")
    ):
        return None
    key = int(record["key"])
    return key if key <= 2147483647 else None


def locate(rows, org, label, *, reverse=False):
    if len(rows) != 4 or len({(r["org"], r["label"]) for r in rows}) != 4:
        raise EpisodeError("location_list_coverage")
    in_org = [r for r in rows if r["org"] == org]
    other = [r for r in rows if r["org"] != org]
    if (
        len(in_org) != 2
        or len({r["org"] for r in other}) != 1
        or {r["label"] for r in in_org} != {r["label"] for r in other}
    ):
        raise EpisodeError("location_twins")
    candidates = (
        [r for r in in_org if r["label"] == label]
        if reverse
        else [r for r in rows if r["label"] == label and r["org"] == org]
    )
    return single(candidates, "target")


class Desk:
    def __init__(self, gui, series, locale, expected, *, kind):
        self.gui, self.series, self.expected, self.kind = gui, series, expected, kind
        self.view = kind

    def probe(self, mode):
        return self.gui.script(_VIEW, mode, self.series, self.view)

    def _get(self, mode):
        return wait(lambda: self.probe(mode), self.view + "_" + mode)

    def _menu(self, send, kind):
        self.view = kind

        def find(label):
            send(self.gui.click_on("#global-search-entry"))
            send(dict(type="press", key="Control+a"))
            send(dict(type="type", text=label))
            try:
                return wait(lambda: self.probe("menu"), "lookup", 3)
            except EpisodeError:
                return None

        link = find(kind.capitalize()) or find(kind.capitalize()[:-1])
        if not link:
            status = self.probe("options")
            # During setup only, also check if the native institution list
            # offers another way in. Never use a partial list as a handoff.
            if self.gui.act == send and kind != "institutions":
                self.view = "institutions"
                option = find("Institution")
                status += "_org_" + ("visible" if option else self.probe("options"))
                self.view = kind
            raise EpisodeError("location_" + kind + "_menu_" + status)
        send(link)
        time.sleep(0.5)
        self._get("search")

    def _search(self, send, text):
        send(self._get("search"))
        send(dict(type="press", key="Control+a"))
        send(dict(type="type", text=text))
        send(dict(type="press", key="Enter"))

    def _rows(self):
        return wait(
            lambda: r if len(r := self.probe("rows") or []) == self.expected else None,
            self.view + "_complete",
        )

    def open_list(self):
        self._menu(self.gui.act, self.kind)
        self._search(self.gui.act, self.series)
        self._rows()

    def _select(self, perform, row):
        if not row["selected"]:
            perform(row["click"])

        def selected():
            return [(r["org"], r["label"]) for r in self.probe("rows") or [] if r["selected"]] == [
                (row["org"], row["label"])
            ]

        wait(selected, self.view + "_selection")

    def _record_id(self, perform):
        perform(self._get("bar"))
        perform(self._get("log_command"))
        key = wait(lambda: visible_id(self.probe("log"), self.view), self.view + "_log")
        perform(self._get("close"))
        wait(lambda: not self.probe("modal"), self.view + "_dismiss")
        return key

    def _code(self, perform, row, unit=False):
        self._select(perform, row)
        perform(self._get("switch"))

        def read():
            values = self.probe("form") or []
            if row["org"] not in values or unit and row["label"] not in values:
                return None
            rule = re.escape(self.series) + (r"(?:DQ|RL)[12]" if unit else r"[AB]")
            matches = {v for v in values if re.fullmatch(rule, v)}
            return next(iter(matches)) if len(matches) == 1 else None

        return wait(read, self.view + "_code")

    def _institution(self, perform, org):
        self._menu(perform, "institutions")

        def visible():
            return [r for r in self.probe("rows") or [] if r["org"] == org]

        rows = visible()
        if not rows:
            self._search(perform, 'Institution: "' + org + '"')
            rows = wait(visible, "institution_row")
        row = single(rows, "ambiguous_institution")
        self._select(perform, row)
        key = self._record_id(perform)
        code = self._code(perform, row)
        return dict(institution=key, campus=code)

    def read(self, perform, q):
        row = locate(self._rows(), q["org"], q["label"])
        self._select(perform, row)
        first = self._record_id(perform)
        if self.kind == "units":
            code = self._code(perform, row, unit=True)
            return dict(unit_id=first, unit_code=code, **self._institution(perform, row["org"]))
        institution = self._institution(perform, row["org"])
        self._menu(perform, self.kind)
        self._search(perform, self.series)
        back = locate(self._rows(), row["org"], row["label"], reverse=True)
        self._select(perform, back)
        reverse = self._record_id(perform)
        return dict(ward_id=first, reverse_ward_id=reverse, **institution)


_VIEW = r"""
const [mode,series,kind]=arguments;
const all=(s,r=document)=>Array.from(r.querySelectorAll(s));
function target(el) {
    if(!el || el.disabled || el.closest(".disabled,[aria-disabled=true]")) return null;
    const r=el.getBoundingClientRect();
    if(!r.width||!r.height||r.top<0||r.left<0||r.right>innerWidth||r.bottom>innerHeight) return null;
    for(let n=el;n;n=n.parentElement){
        const s=getComputedStyle(n);
        if(s.visibility!=="visible" || s.display==="none" || +s.opacity===0) return null;
    }
    const x=Math.floor(r.left+r.width/2),y=Math.floor(r.top+r.height/2);
    return el.contains(document.elementFromPoint(x,y))?{type:"click",x,y}:null;
}
function visible(el){
    if(!el || !el.getClientRects().length) return false;
    const r=el.getBoundingClientRect();
    if(!r.width||!r.height||r.top<0||r.left<0||r.right>innerWidth||r.bottom>innerHeight ||
        (el.clientWidth && el.scrollWidth>el.clientWidth+2)) return false;
    for(let n=el;n;n=n.parentElement){
        const s=getComputedStyle(n);
        if(s.visibility!=="visible" || s.display==="none" || +s.opacity===0) return false;
    }
    let surface=el;
    while(surface && getComputedStyle(surface).pointerEvents==="none") surface=surface.parentElement;
    if(!surface || ![.08,.5,.92].every(f=>{
        const hit=document.elementFromPoint(r.left+r.width*f,r.top+r.height/2);
        return hit && (el.contains(hit)||hit===surface);
    })) return false;
    return true;
}
function read(el){
    if(!visible(el)) return "";
    if(el.tagName==="SELECT") return el.selectedOptions[0]?.text.trim()||"";
    if(el.tagName==="INPUT") return el.value.trim();
    return el.innerText.trim();
}
if(mode==="login") return all(".login-dialog,.ask-dialog,input[type=password]").some(target);
const modals=all(".modal.in,.modal.show").filter(m=>m.getClientRects().length&&+getComputedStyle(m).opacity>0);
if(mode==="modal") return !!modals.length;
if(mode==="log"||mode==="close"){
    if(modals.length!==1) return null;
    const popup=modals[0];
    if(!all(".modal-title",popup).some(t=>/^Logs\s*\(/i.test(read(t)))) return null;
    if(mode==="close") return target(all("button",popup).find(b=>target(b)&&
        (b.matches(".close")||/^(?:cancel|close|ok)$/i.test(b.innerText.trim()))));
    const get=label=>{
        const fields=all("input[readonly]:not([type=hidden])",popup).filter(e=>{
            const key=e.getAttribute("aria-labelledby");
            const caption=key&&document.getElementById(key);
            return caption && popup.contains(caption) && read(caption)===label && visible(e);
        });
        return fields.length===1?read(fields[0]):null;
    };
    return {model:get("Model:"),key:get("ID:")};
}
if(modals.length) return null;
if(mode==="menu"||mode==="options"){
    const labels=all(".global-search-text").filter(e=>target(e));
    const results=labels.filter(e=>{
        const name=e.innerText.trim().split("/").pop().replace(/\s*\[readonly\]$/i,"").trim().toLowerCase();
        return name===kind||name===kind.slice(0,-1);
    });
    if(mode==="options")return results.length>1?"ambiguous":results.length?"visible":labels.length?"other":"empty";
    return results.length===1?target(results[0]):null;
}
const root=document.querySelector("#tabs");
if(!root) return null;
const filter=all(".filter-box input[placeholder=Search]",root).find(target);
if(mode==="search") return target(filter);
if(mode==="bar"||mode==="log_command"){
    const bars=all("nav.toolbar",root).filter(n=>n.getClientRects().length && getComputedStyle(n).visibility==="visible");
    const buttons=bars.flatMap(nav=>all("a.navbar-brand.dropdown-toggle",nav)).filter(e=>target(e)&&
        e.innerText.trim().split("/").pop().replace(/\s*\[readonly\]$/i,"").trim().toLowerCase()===kind);
    if(buttons.length!==1) return null;
    const button=buttons[0];
    if(mode==="bar") return target(button);
    const controls=all(".dropdown-menu a",button.parentElement).filter(a=>target(a)&&
        /^view logs(?:\.{3}|…)?$/i.test(a.innerText.trim()));
    return controls.length===1?target(controls[0]):null;
}
if(mode==="switch"){
    const item=all("button,a,[role=button]",root).find(e=>target(e)&&
        [e.title,e.innerText,e.getAttribute("data-original-title"),e.getAttribute("aria-label")]
            .some(s=>/^switch(?: view)?$/i.test((s||"").trim())));
    return target(item);
}
if(mode==="rows"&&filter){
    const result=[];
    const label=kind==="units"?"Care":"Ward";
    for(const tr of all("tbody tr",root)){
        const cells=all("td[data-title]",tr).filter(e=>target(e));
        const org=cells.find(e=>["North "+series,"South "+series].includes(read(e)));
        if(!org) continue;
        const entry=kind==="institutions"?org:cells.find(e=>[1,2].some(i=>read(e)===series+label+" "+i));
        if(!entry) continue;
        const input=all("td.selection-state input",tr).find(target);
        const selected=input?input.checked:tr.matches(".active,.selected,.info,[aria-selected=true]");
        result.push({org:read(org),label:read(entry),selected,click:target(entry)});
    }
    return result;
}
if(mode==="form"&&!filter){
    return all("input:not([type=hidden]):not([type=password]),.form-control-static,.widget>span,.widget>a",root)
        .filter(e=>!e.closest(".treeview,.filter-box,.dropdown-menu,td[data-title],.navbar"))
        .map(read).filter(s=>s.includes(series));
}
return null;
"""
