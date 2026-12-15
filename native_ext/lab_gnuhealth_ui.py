"""Visible Sao widgets only. No store identifiers, domain requests or model data."""

import re
import time
from datetime import datetime

from pilot.runner import EpisodeError


def _wait(fn, code, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = fn()
        if result:
            return result
        time.sleep(.15)
    raise EpisodeError(code)


def _day(text, locale):
    match = re.fullmatch(r"(\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4})(?:[ T]\d{1,2}:\d\d(?::\d\d)?(?: [AP]M)?)?",
                         text, re.I)
    if not match:
        return None
    text = match[1]
    if re.match(r"\d{4}[-/.]", text):
        locale = text[4].join(("%Y", "%m", "%d"))
    try:
        return datetime.strptime(text, locale).date().isoformat()
    except ValueError:
        return None


def _observe(fields, display, locale):
    """Require the analysis label. A request or finalization date is insufficient."""
    def take(key, value):
        if fields.setdefault(key, value) != value:
            raise EpisodeError("lab_conflicting_visible_" + key)

    for label, raw in display:
        text = " ".join(raw.split())
        for code in re.findall(r"\bPX[A-F0-9]{6}\b", text):
            take("patient", code)
        for test in re.findall(r"\bAssay [A-F0-9]{4}\b", text):
            take("test", test)
        if re.search(r"\banalysis\b|analy[sz]ed", label, re.I) and not re.search(
                r"request|sign|done|order", label, re.I):
            day = _day(text, locale)
            if day:
                take("date", day)
        if text.lower() in {"done", "draft"}:
            take("state", text.lower())
        if text.lower() in {"whole blood", "plasma", "serum"}:
            take("specimen", text.lower())
        # The result is one native text field. Do not coerce through float
        # or supply a missing unit from the test type or from the fixture.
        m = re.fullmatch(r"(\d+\.\d{2})\s+(AU/mL|AU/L)", text)
        if m:
            take("value", m[1])
            take("unit", m[2])


def _need(row, target, day):
    if "state" not in row:
        return ["state"]
    if row["state"] != "done":
        if target:
            raise EpisodeError("lab_target_not_done")
        return []
    if "date" not in row:
        return ["date"]
    if not target and row["date"] != day:
        return []
    keys = ("test", "specimen", "value", "unit", "patient") if target else ("test", "patient")
    return [k for k in keys if k not in row]


def _answer(rows, target, day):
    if target:
        if len(rows) != 1 or rows[0]["report"] != target or _need(rows[0], target, day):
            raise EpisodeError("lab_incomplete_report")
        return {k: rows[0][k] for k in ("report", "patient", "test", "date", "specimen", "value", "unit")}
    if (len(rows) != 6 or len({r["report"] for r in rows}) != len(rows)
            or any(_need(r, None, day) for r in rows)):
        raise EpisodeError("lab_incomplete_queue")
    selected = [{k: r[k] for k in ("report", "patient", "test")} for r in rows
                if r["state"] == "done" and r["date"] == day]
    if not selected or not any(r["state"] == "draft" for r in rows):
        raise EpisodeError("lab_missing_visible_contrast")
    return dict(date=next(r["date"] for r in rows if r["state"] == "done" and r["date"] == day),
                records=sorted(selected, key=lambda r: r["report"]), total=len(selected),
                people=len({r["patient"] for r in selected}))


class Desk:
    """The only case inputs are the query prefix, display locale, report or requested day."""

    def __init__(self, gui, prefix, locale):
        self.gui, self.prefix, self.locale = gui, prefix, locale

    def probe(self, mode):
        return self.gui.script(_VIEW, mode, self.prefix)

    def open_list(self):
        gui = self.gui
        for term in ("Lab", "Results", "Laboratory"):
            gui.act(gui.click_on("#global-search-entry"))
            gui.act({"type": "press", "key": "Control+a"})
            gui.act({"type": "type", "text": term})
            try:
                item = _wait(lambda: self.probe("menu"), "lab_menu", 5)
            except EpisodeError:
                gui.act({"type": "press", "key": "Escape"})
                continue
            gui.act(item)
            break
        else:
            raise EpisodeError("lab_menu")
        search = "#tabs .filter-box input[placeholder='Search']"
        _wait(lambda: gui.visible(search), "lab_filter")
        all_rows = self.probe("all")
        if all_rows:
            gui.act(all_rows)
        for query in (self.prefix, 'Name: "' + self.prefix + '%"', 'Test ID: "' + self.prefix + '%"'):
            gui.act(gui.click_on(search))
            gui.act({"type": "press", "key": "Control+a"})
            gui.act({"type": "type", "text": query})
            gui.act({"type": "press", "key": "Enter"})
            try:
                _wait(lambda: self.probe("queue"), "lab_queue_six", 6)
                return
            except EpisodeError:
                continue
        raise EpisodeError("lab_queue_six")

    def _switch(self, perform):
        perform(_wait(lambda: self.probe("switch"), "lab_switch_view"))

    def _linked_key(self, perform, row, button):
        # Open Patient, then the related Party when required. No edit/save.
        for depth in (1, 2):
            perform(button)
            modal = _wait(lambda: self.probe("modal"), "lab_patient_dialog")
            if modal["depth"] != depth:
                raise EpisodeError("lab_patient_dialog_depth")
            for _ in range(10):
                time.sleep(.2)
                modal = self.probe("modal")
                if not modal or modal["depth"] != depth:
                    raise EpisodeError("lab_patient_dialog_changed")
                keys = {}
                _observe(keys, modal["display"], self.locale)
                if "patient" in keys:
                    row["patient"] = keys["patient"]
                    for level in range(depth, 0, -1):
                        perform({"type": "press", "key": "Escape"})
                        _wait(lambda: (self.probe("modal") or {"depth": 0})["depth"] == level - 1,
                              "lab_close_link")
                    return
            if depth == 2 or not modal["link"]:
                raise EpisodeError("lab_missing_visible_patient")
            button = modal["link"]

    def _details(self, perform, row, target, day):
        self._switch(perform)
        _wait(lambda: self.probe("opened"), "lab_open_report")
        tried = set()
        scroll = 0
        for turn in range(15):
            time.sleep(.3)
            view = self.probe("form")
            if view["reports"] and view["reports"] != [row["report"]]:
                raise EpisodeError("lab_wrong_form")
            _observe(row, view["display"], self.locale)
            missing = _need(row, target, day)
            if not missing:
                return
            if turn < 2:
                continue
            if "patient" in missing and view["link"]:
                self._linked_key(perform, row, view["link"])
                continue
            tab = next((t for t in view["tabs"] if t["slot"] not in tried), None)
            if tab:
                tried.add(tab["slot"])
                perform(tab["click"])
                continue
            if not view["move"] or scroll >= 6:
                break
            perform(view["move"])
            perform({"type":"scroll", "dx":0, "dy":300 if scroll < 3 else -300})
            scroll += 1
        raise EpisodeError("lab_missing_visible_" + "_".join(_need(row, target, day)))

    def read(self, perform, target, day):
        def queue():
            return _wait(lambda: self.probe("rows"), "lab_visible_queue")
        displayed = queue()
        reports = [r["report"] for r in displayed]
        if len(set(reports)) != 6 or len(reports) != 6 or (target and target not in reports):
            raise EpisodeError("lab_report_scope")
        selected = [target] if target else reports
        observations = []
        for i, report in enumerate(selected):
            current = {r["report"]: r for r in queue()}
            if set(current) != set(reports):
                raise EpisodeError("lab_queue_changed")
            source = current[report]
            row = {"report": report}
            _observe(row, source["display"], self.locale)
            perform(source["click"])
            if _need(row, target, day):
                # Recheck after the click, even if the row was already highlighted.
                _wait(lambda: [r["report"] for r in self.probe("rows") or []
                               if r["selected"]] == [report], "lab_row_selection", 3)
                self._details(perform, row, target, day)
                if i + 1 < len(selected):
                    self._switch(perform)
                    queue()
            observations.append(row)
        return _answer(observations, target, day)


# Inspect only rendered controls. UI labels associate analysis dates with their
# widgets. Never read data-* values, URLs, hidden model fields or event handlers.
_VIEW = r"""
const [mode, prefix] = arguments;
const all = (sel, root=document) => Array.from(root.querySelectorAll(sel));
function painted(el) {
    for (let n=el; n; n=n.parentElement) {
        const s=getComputedStyle(n);
        if (s.display==='none' || s.visibility!=='visible' || +s.opacity===0) return false;
    }
    return true;
}
function click(el) {
    const b = el.getBoundingClientRect(), x = Math.floor(b.left+b.width/2), y = Math.floor(b.top+b.height/2);
    if (!b.width || !b.height || !el.contains(document.elementFromPoint(x,y)) || !painted(el)) return null;
    return {type:'click', x,y};
}
function visible(el) {
    const b=el.getBoundingClientRect();
    if (!b.width || !b.height || !painted(el) || b.left<0 || b.top<0 || b.right>innerWidth || b.bottom>innerHeight ||
        el.scrollWidth>el.clientWidth+2 && el.clientWidth) return false;
    return [.1,.5,.9].every(f=>{
        const hit=document.elementFromPoint(b.left+b.width*f,b.top+b.height/2);
        return hit && (el.contains(hit) ||
            (hit.contains(el) && getComputedStyle(el).pointerEvents==='none'));
    });
}
const button = (root, pattern) => {
    const el=all('button,a,[role=button]',root).find(e=>click(e) && !e.disabled &&
        [e.innerText,e.title,e.getAttribute('aria-label'),e.getAttribute('data-original-title')]
          .some(t=>pattern.test((t||'').trim())));
    return el ? click(el) : null;
};
if (mode==='login') return all('.login-dialog, .ask-dialog, input[type=password]').some(click);
if (mode==='menu') {
    const menu=all('.global-search-text').filter(e=>click(e) &&
        /lab/i.test(e.innerText) && /\bresults?\s*$/i.test(e.innerText.trim()));
    const el=menu.find(e=>/lab(oratory)? (test )?results?$/i.test(e.innerText.trim())) || menu[0];
    return el ? click(el) : null;
}
const root=document.querySelector('#tabs');
if (!root) return null;
if (mode==='switch') return button(root,/^switch( view)?\b/i);
if (mode==='all') {
    const link=all('.tab-domain a',root).find(e=>click(e) && /^all\b/i.test(e.innerText.trim()));
    return link? click(link):null;
}
const filter=all('.filter-box input[placeholder=Search]',root).some(click);
if (mode==='opened') return !filter && all('input:not([type=hidden]),select,textarea,label',root).some(click);
function values(container) {
    const display=[];
    const fields = all('td[data-title],input:not([type=hidden]):not([type=password]),textarea,select,'+
        '.form-control-static,.widget > span,.widget > a,output',container);
    for (const el of fields) {
        if (!visible(el) || el.closest('.filter-box') ||
            el.matches('td') && el.querySelector('input,textarea,select,button')) continue;
        let value=el.matches('input,textarea')?el.value:
            el.matches('select') ? el.selectedOptions[0]?.text : el.innerText;
        if (!value || value.length>140) continue;
        let label='';
        if (el.matches('td')) {
            const th=el.closest('table').tHead?.rows[0]?.cells[el.cellIndex];
            if (th && visible(th)) label=th.innerText;
        } else {
            const direct=Array.from(el.labels||[]).find(visible);
            const box=el.closest('.form-group,td');
            const nearby=box && all('label',box).filter(visible);
            const before=box?.previousElementSibling;
            const adjacent=before && all('label',before).filter(visible);
            const found=direct || (nearby?.length===1 && nearby[0]) || (adjacent?.length===1 && adjacent[0]);
            if (found) label=found.innerText;
        }
        display.push([label.trim(),value.trim()]);
    }
    return display;
}
function reports(display) {
    return [...new Set(display.flatMap(pair=>(pair[1].match(/\bGL[A-F0-9]{8}\b/g)||[])
        .filter(v=>v.startsWith(prefix))))];
}
if (mode==='queue' || mode==='rows') {
    if (!filter) return null;
    for (const body of all('tbody',root)) {
        if (body.rows.length!==6) continue;
        const rows=[];
        for (const row of body.rows) {
            const cell=all('td[data-title]',row).find(e=>visible(e) && e.innerText.includes(prefix));
            if (!cell) break;
            const ids=reports([['',cell.innerText]]);
            if (ids.length!==1) break;
            const selected = all('td.selection-state input:checked',row).some(click) ||
                row.matches('.active,.selected,.info,[aria-selected=true]');
            rows.push({report:ids[0],click:click(cell),selected,display:mode==='rows'?values(row):[]});
        }
        if (new Set(rows.map(r=>r.report)).size===6) return mode==='queue'?true:rows;
    }
    return null;
}
function link(container) {
    for (const el of all('input:not([type=hidden])',container)) {
        if (!visible(el) || !/\bCase\b/i.test(el.value) || !/\bTwin\b/i.test(el.value)) continue;
        const box=el.closest('.many2one,.input-group,.form-group,td');
        if (!box) continue;
        const open=button(box,/^open\b|^edit (record|resource)/i);
        if (open) return open;
    }
    return null;
}
if (mode==='modal') {
    const dialogs=all('.modal.in,.modal.show').filter(m=>m.getClientRects().length);
    if (!dialogs.length) return null;
    const modal=dialogs[dialogs.length-1];
    if (!click(modal)) return null;
    return {depth:dialogs.length,link:link(modal),display:values(modal)};
}
const tabs=all('.nav-tabs a, a[data-toggle=tab], [role=tab]',root)
    .map((el,slot)=>({el,slot})).filter(t=>click(t.el) && !t.el.closest('li.active,.tab-domain') &&
        /result|sample|specimen|analysis|general|information/i.test(t.el.innerText))
    .map(t=>({slot:t.slot,click:click(t.el)}));
const rect=root.getBoundingClientRect();
const x=Math.floor(rect.left+rect.width*.2),y=Math.floor((rect.top+Math.min(innerHeight,rect.bottom))/2);
const display=values(root);
return {display,tabs,reports:reports(display),link:link(root),
    move:root.contains(document.elementFromPoint(x,y)) ? {type:'move',x,y} : null};
"""
