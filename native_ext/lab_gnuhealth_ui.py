"""Visible Sao widgets only. No store identifiers, domain requests or model data."""

import json
import re
import time
from datetime import datetime

from pilot.runner import EpisodeError


_EVENTS = frozenset("""
    form open f2 patientDialog partyDialog codeRead widen horizontal vertical tab
    patientLabel patientName relation openDisabled focusable codeLabel codeClipped
    area areaClipped areaVisible resultText resultLabel resultTab identityTab otherTab
    clipped inputText nested scrollable sourceLabel sourcePatient sourceOther sourceGrouped sourceEmpty
    sourceNarrow sourceInput sourceEditor sourceDisabled sourceOpen puidLabel puidBlank
    puidNarrow puidShown patientPainted ambiguousLink
    footerVisible headerVisible cancelSeen closeSeen crossSeen dismissCancel dismissClose
    dismissCross dismissEscape dismissScroll linkClosed reportRestored rowRechecked
    footerSubmit readOnlyClose rejectedSubmit modalFocus modalUnfocused focusReadOnly focusTab
    submitDialog submitPrimary submitFooter submitContent submitOnly submitVisible submitClose
    submitLabels submitTitle submitOther submitAffirm submitWrite closePending closeBehind closeOther
""".split())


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

    def _note(self, event):
        if type(event) is str and event in _EVENTS:
            self.events[event] = min(40, self.events.get(event, 0) + 1)

    def _view(self, mode):
        view = self.probe(mode)
        if view:
            for flag in view.get("flags", ()):
                self._note(flag)
        return view

    def _advance(self, perform, view, tried, limit):
        """Apply one visible navigation choice, then re-observe its effect."""
        if view.get("widen") and not self.widened:
            self.widened = True
            self._note("widen")
            perform(view["widen"])
            return True
        for tab in view.get("tabs", ()):
            key = ("tab", tab["slot"])
            if key not in tried:
                tried.add(key)
                self._note("tab")
                perform(tab["click"])
                return True
        if sum(key[0] == "wheel" for key in tried) >= limit:
            return False
        for step in view.get("plan", ()):
            # A wheel event without a change of position is never repeated.
            key = ("wheel", step["slot"], step["offset"], step["dx"], step["dy"])
            if key in tried:
                continue
            tried.add(key)
            self._note("horizontal" if step["dx"] else "vertical")
            perform(dict(type="move", x=step["x"], y=step["y"]))
            perform(dict(type="scroll", dx=step["dx"], dy=step["dy"]))
            return True
        return False

    def _open_link(self, perform, view, depth):
        if view.get("link"):
            self._note("open")
            perform(view["link"])
        else:
            # F2 is scoped to the confirmed, visible many-to-one editor.
            # Never press it on an arbitrary focused field or a search box.
            perform(view["focus"])
            def focused():
                current = self._view("modal" if depth > 1 else "form")
                return (current and current.get("reports") == view.get("reports")
                        and current.get("focused") and current.get("focus") == view["focus"]
                        and current.get("depth", 0) == depth - 1)
            _wait(focused, "lab_patient_focus", 2)
            self._note("f2")
            perform({"type": "press", "key": "F2"})
        _wait(lambda: (self.probe("modal") or {}).get("depth") == depth, "lab_patient_dialog", 6)

    def _return_report(self, perform, modal, report):
        """Dismiss only the visible linked windows and recheck the report binding."""
        for level in range(modal["depth"], 0, -1):
            if modal["depth"] != level:
                raise EpisodeError("lab_patient_dialog_changed")
            # A tall form can put the footer outside the viewport. Reacquire
            # the button after each real wheel event, never guess its position.
            for _ in range(3):
                if modal.get("dismiss") or not modal.get("footerScroll"):
                    break
                step = modal["footerScroll"]
                self._note("dismissScroll")
                perform({"type":"move", "x":step["x"], "y":step["y"]})
                perform({"type":"scroll", "dx":0, "dy":step["dy"]})
                time.sleep(.35)
                modal = self._view("modal")
                if not modal or modal["depth"] != level:
                    raise EpisodeError("lab_patient_dialog_changed")
            dismiss = modal.get("dismiss")
            if dismiss:
                if dismiss["kind"] not in {"Cancel", "Close", "Cross"}:
                    raise EpisodeError("lab_unsafe_dismiss")
                self._note("dismiss" + dismiss["kind"])
                perform(dismiss["click"])
            else:
                # The Escape listener is local to the active native window.
                # Never click an unrecognised submit to acquire keyboard focus.
                if modal.get("ownsFocus") is False:
                    for turn in range(3):
                        if not turn and modal.get("keyFocus"):
                            self._note("focusReadOnly")
                            perform(modal["keyFocus"])
                        else:
                            self._note("focusTab")
                            perform({"type":"press", "key":"Tab"})
                        time.sleep(.22)
                        modal = self._view("modal")
                        if not modal or modal["depth"] != level:
                            raise EpisodeError("lab_patient_dialog_changed")
                        if modal.get("ownsFocus"):
                            break
                    if not modal.get("ownsFocus"):
                        raise EpisodeError("lab_unfocused_link")
                self._note("dismissEscape")
                perform({"type":"press", "key":"Escape"})

            def returned():
                parent = self.probe("modal")
                if parent and parent["depth"] > level:
                    raise EpisodeError("lab_unexpected_dialog")
                if level > 1:
                    return parent if parent and parent["depth"] == level - 1 else None
                return not parent and self.probe("opened")

            try:
                modal = _wait(returned, "lab_close_link", 8)
            except EpisodeError as exc:
                if str(exc) == "lab_close_link":
                    remaining = self.probe("modal")
                    self._note("closePending" if remaining else
                               "closeBehind" if self.probe("rows") else "closeOther")
                raise
            self._note("linkClosed")
            if level > 1:
                time.sleep(.35)
                modal = _wait(lambda: self._view("modal"), "lab_link_parent", 3)

        # Closing a dialog can leave a transition or a different record.
        # If the ID is clipped, prove the single selection in the native
        # list and reopen that selection before reading further details.
        time.sleep(.3)
        current = self.probe("form")
        if not current or not current["reports"]:
            self._switch(perform)
            rows = _wait(lambda: self.probe("rows"), "lab_return_list")
            if (len(rows) != 6 or len({r["report"] for r in rows}) != 6
                    or [r["report"] for r in rows if r["selected"]] != [report]):
                raise EpisodeError("lab_return_selection")
            self._note("rowRechecked")
            self._switch(perform)
            _wait(lambda: self.probe("opened"), "lab_return_form")
            current = self.probe("form")
        if not current or current["reports"] and current["reports"] != [report]:
            raise EpisodeError("lab_wrong_return_form")
        self._note("reportRestored")

    def _linked_key(self, perform, row, view):
        # Follow only the report's own Patient, then its Party, never a
        # name search. The two patients have the same demographics.
        for depth in (1, 2):
            self._open_link(perform, view, depth)
            self._note("patientDialog" if depth == 1 else "partyDialog")
            tried = set()
            for turn in range(12):
                time.sleep(.35)
                modal = self._view("modal")
                if not modal or modal["depth"] != depth:
                    raise EpisodeError("lab_patient_dialog_changed")
                keys = {}
                _observe(keys, modal["display"], self.locale)
                if "patient" in keys:
                    self._note("codeRead")
                    self._return_report(perform, modal, row["report"])
                    row["patient"] = keys["patient"]
                    return
                if turn < 2:
                    continue
                # GNU Health 5 places the PUID below the diseases and
                # notepad on General Info / Main. Inspect that page before
                # requesting the deeper Party form.
                if (modal.get("plan") and self._advance(
                        perform, {"plan": modal["plan"]}, tried, 3)):
                    continue
                if depth == 1 and (modal.get("link") or modal.get("focus")):
                    view = modal
                    break
                if not self._advance(perform, modal, tried, 3):
                    raise EpisodeError("lab_missing_visible_patient_" +
                                       ("party" if depth == 2 else "patient"))
            else:
                raise EpisodeError("lab_missing_visible_patient_dialog")

    def _details(self, perform, row, target, day):
        self._switch(perform)
        _wait(lambda: self.probe("opened"), "lab_open_report")
        self._note("form")
        tried = set()
        for turn in range(22):
            time.sleep(.45)
            view = self._view("form")
            if not view or view["reports"] and view["reports"] != [row["report"]]:
                raise EpisodeError("lab_wrong_form")
            _observe(row, view["display"], self.locale)
            missing = _need(row, target, day)
            if not missing:
                return
            if turn < 2:
                continue
            if "patient" in missing and (view.get("link") or view.get("focus")):
                self._linked_key(perform, row, view)
                continue
            if not self._advance(perform, view, tried, 6):
                break
        raise EpisodeError("lab_missing_visible_" + "_".join(_need(row, target, day)))

    def read(self, perform, target, day):
        self.events = {}
        self.widened = False
        try:
            return self._read(perform, target, day)
        except Exception:
            # Fixed vocabulary only. Never print DOM, selectors or input data.
            print("GNU_LAB_WIDGETS", json.dumps(self.events, sort_keys=True), flush=True)
            raise

    def _read(self, perform, target, day):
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
if (mode==='opened') return !filter &&
    !all('.modal.in,.modal.show,[role=dialog].modal,.modal-backdrop').some(
        e=>e.getClientRects().length && painted(e)) &&
    all('input:not([type=hidden]),select,textarea,label',root).some(click);
const flags = new Set();
const show = key => flags.add(key);
const patientLabel = /^(?:patient(?:\s+(?:name|record))?|party|person|name)\s*:?\s*$/i;
const resultLabel = /\b(results?|findings?|report|other tests?)\b/i;
const codeLabel = /^(?:(?:party |patient )?code|puid|party id)\b/i;
const partyKey = /\bPX[A-F0-9]{6}\b/;
const resultLine = /^\d+\.\d{2}\s+(?:AU\/mL|AU\/L)$/;
function labelFor(el) {
    if (el.matches('td')) {
        const th=el.closest('table').tHead?.rows[0]?.cells[el.cellIndex];
        return th && visible(th) ? th.innerText.trim() : '';
    }
    const direct=Array.from(el.labels||[]).find(visible);
    if (direct) return direct.innerText.trim();
    for (const box of [el.closest('.form-group'),el.closest('td'),el.closest('.widget')]) {
        if (!box) continue;
        for (const next of [box,box.previousElementSibling]) {
            if (!next) continue;
            const labels = [next,...all('label',next)].filter(e=>e.matches('label') && visible(e));
            if (labels.length===1) return labels[0].innerText.trim();
        }
    }
    return '';
}
// A large textarea often extends below the viewport. A single, completely
// painted line is sufficient even when the empty bottom of the box is cut.
function line(el) {
    const r=el.getBoundingClientRect(), s=getComputedStyle(el);
    if (!r.width || !r.height || !painted(el) || r.bottom<=0 || r.top>=innerHeight ||
        el.scrollLeft!==0 || el.scrollTop!==0 || s.direction!=='ltr' || s.transform!=='none' ||
        s.textIndent!=='0px' || s.color==='rgba(0, 0, 0, 0)' || s.textTransform!=='none') return null;
    const text=el.value;
    if (!text || text.length>80 || text!==text.trim() || /[\n\r\t]/.test(text)) return null;
    const px=t=>parseFloat(t)||0;
    const fs=px(s.fontSize), ctx=document.createElement('canvas').getContext('2d');
    ctx.font=s.font || (s.fontStyle+' '+s.fontWeight+' '+s.fontSize+' '+s.fontFamily);
    const width=ctx.measureText(text).width+Math.max(0,px(s.letterSpacing))*text.length;
    const w=el.clientWidth-px(s.paddingLeft)-px(s.paddingRight);
    const h=el.clientHeight-px(s.paddingTop)-px(s.paddingBottom);
    if (fs<8 || !width || w<width || h<fs) return null;
    const x=r.left+el.clientLeft+px(s.paddingLeft)+
        (['end','right'].includes(s.textAlign)?w-width:s.textAlign==='center'?(w-width)/2:0);
    const height=el.matches('textarea') ? Math.max(fs, px(s.lineHeight)||1.2*fs) : h;
    const y=r.top+el.clientTop+px(s.paddingTop)+(height-fs)/2;
    if (x<0 || y<0 || x+width>innerWidth || y+fs>innerHeight) return null;
    for (let p=el.parentElement; p; p=p.parentElement) {
        const a=p.getBoundingClientRect(), style=getComputedStyle(p);
        if (style.overflowX!=='visible' && (x<a.left+p.clientLeft ||
            x+width>a.left+p.clientLeft+p.clientWidth+.25)) return null;
        if (style.overflowY!=='visible' && (y<a.top+p.clientTop ||
            y+fs>a.top+p.clientTop+p.clientHeight+.25)) return null;
    }
    for (const fx of [.02,.25,.5,.75,.98]) for (const fy of [.1,.5,.9]) {
        const hit=document.elementFromPoint(x+fx*width,y+fy*fs);
        if (!hit || !(el.contains(hit) || (s.pointerEvents==='none' && hit.contains(el)))) return null;
    }
    return text;
}
function values(container) {
    const display=[];
    const fields = all('td[data-title],input:not([type=hidden]):not([type=password]),textarea,select,'+
        '.form-control-static,.widget > span,.widget > a,output,pre,[contenteditable],.richtext p',container);
    for (const el of fields) {
        if (el.closest('.filter-box') || el.matches('td') && el.querySelector('input,textarea,select,button'))
            continue;
        const area=el.matches('textarea');
        const input=el.matches('input,textarea');
        let value;
        if (visible(el) && (!input || (!el.scrollTop && !el.scrollLeft &&
            el.scrollHeight<=el.clientHeight+2))) {
            value=input?el.value:el.matches('select') ? el.selectedOptions[0]?.text : el.innerText;
        } else if (input && painted(el)) {
            show('clipped');
            if (area) show('areaClipped');
            if (fieldHit(el) && codeLabel.test(labelFor(el))) show('codeClipped');
            value=line(el);
            if (value) show('inputText');
        } else continue;
        if (area) show('area');
        if (!value || value.length>140) continue;
        if (area) show('areaVisible');
        if (resultLine.test(value.trim())) show('resultText');
        display.push([labelFor(el),value.trim()]);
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
function fieldHit(el) {
    if (!painted(el)) return false;
    const r=el.getBoundingClientRect();
    if (!r.width || !r.height) return false;
    const h=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
    return !!h && (el.contains(h) || (h.contains(el) && getComputedStyle(el).pointerEvents==='none'));
}
// The report's Main Info page has a Source label, a type selector
// showing Patient and a neighbouring *unlabelled* relation editor. In
// this layout the name-only Source name column is not the patient key.
function sourceEditor(container, inputs) {
    const labels=all('label,.form-label,.control-label',container).filter(visible);
    const sourceLabels=labels.filter(e=>/^source\s*:?$/i.test(e.innerText.trim()));
    if (sourceLabels.length) show('sourceLabel');
    const sameLine=(a,b)=>Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top) >=
        Math.min(a.height,b.height)*.4;
    const choices=all('select,.form-control-static,.select2-selection__rendered',container)
        .filter(e=>visible(e) && !e.closest('.filter-box,.treeview'));
    const selected=e=>(e.matches('select')?e.selectedOptions[0]?.text||'':e.innerText).trim();
    const types=choices.filter(e=>{
        if (!/^(patient|other)$/i.test(selected(e))) return false;
        const b=e.getBoundingClientRect();
        return /^source\s*:?$/i.test(labelFor(e)) || sourceLabels.some(label=>{
            const l=label.getBoundingClientRect();
            return sameLine(l,b) && l.right<=b.left+2 && b.left-l.right<180;
        });
    });
    if (types.some(e=>/^other$/i.test(selected(e)))) {show('sourceOther');return false;}
    if (types.length>1) {show('ambiguousLink');return false;}
    if (!types.length) return null;
    show('sourcePatient');
    const source=types[0], r=source.getBoundingClientRect();
    // Only follow a relation sharing a group with the source selector.
    // A neighbouring Test type, Health Prof or Pathologist is never a
    // plausible substitute for a missing Patient field.
    for (let group=source.parentElement;group && group!==container;group=group.parentElement) {
        const members=inputs.filter(e=>e!==source && group.contains(e) &&
            !e.closest('.select2-container,.dropdown-menu'));
        if (!members.length) continue;
        if (members.length!==1 || labels.some(e=>group.contains(e) && !sourceLabels.includes(e)))
            return null;
        const el=members[0], b=el.getBoundingClientRect();
        if (!sameLine(r,b) || b.left<r.right-2 || b.left-r.right>120) return null;
        const label=labelFor(el);
        if (label && !/^source\s*:?$/i.test(label) && !patientLabel.test(label)) return null;
        show('sourceGrouped');
        return el;
    }
    return null;
}
function related(container, depth) {
    if (depth>=2) return {};
    const candidates=[];
    const inputs=all('input:not([type=hidden]):not([type=password])',container)
        .filter(e=>fieldHit(e) && !e.closest('.filter-box,.treeview,.dropdown-menu') &&
            !e.matches('[type=checkbox],[type=radio],[type=button],[type=submit]'));
    const source=depth ? null : sourceEditor(container,inputs);
    if (source===false) return {};
    for (const el of inputs) {
        const label=labelFor(el);
        const rendered=visible(el) ? el.value : line(el);
        const named=rendered && /\bCase\b/i.test(rendered) && /\bTwin\b/i.test(rendered);
        if (named) show('patientName');
        // A clipped patient name is not evidence of identity. The adjacent
        // label can still locate its native Open button in the same editor.
        const labelled=patientLabel.test(label) && (depth || !/^name\b/i.test(label));
        if (source ? source!==el : !named && !labelled) continue;
        show('sourceInput');
        if (!el.value) {show('sourceEmpty');continue;}
        if (!rendered) show('sourceNarrow');
        if (el.disabled) show('sourceDisabled');
        const relation=el.closest('.many2one,.many-to-one') || el.closest('.input-group');
        if (relation) show('sourceEditor');
        const box=relation || el.closest('.widget,td,.form-group');
        if (!box || all('input:not([type=hidden])',box).filter(fieldHit).length!==1) continue;
        show('relation');
        let link=null;
        for (const b of all('button,a,[role=button],.btn',box)) {
            const target=click(b);
            if (!target) continue;
            const labels=[b,...all('img,svg,span',b)].flatMap(i=>[
                i.innerText,i.title,i.getAttribute('aria-label'),i.getAttribute('data-original-title'),
                i.getAttribute('alt')]);
            if (!labels.some(t=>/^(?:open\b|view (?:the )?record|edit(?: (?:the )?(?:record|resource))?(?:\s*\(F2\))?$)/i
                    .test(String(t||'').trim()))) continue;
            if (b.disabled || b.matches('.disabled,[aria-disabled=true]')) {show('openDisabled');continue;}
            link=target;
            show('sourceOpen');
            break;
        }
        const focus=relation && !el.disabled && !!el.value && click(el);
        if (focus) show('focusable');
        if (link || focus) candidates.push({link,focus,focused:document.activeElement===el});
    }
    if (candidates.length>1) show('ambiguousLink');
    return candidates.length===1 ? candidates[0] : {};
}
function pages(container, depth) {
    const tabs=[];
    for (const [slot,el] of all('.nav-tabs a, a[data-toggle=tab], [role=tab],'+
        '.panel-heading [data-toggle=collapse][aria-expanded=false]',container).entries()) {
        const action=click(el);
        if (!action || el.closest('li.active,.tab-domain,.treeview,.dropdown-menu') ||
            el.matches('[aria-selected=true],.disabled,[aria-disabled=true]')) continue;
        const text=el.innerText.trim();
        const result=/result|finding|report|test|extra|other|additional|text|comment|note|observation|diagnos/i.test(text);
        const identity=/patient|party|person|demograph|identif|identity|code|registration/i.test(text);
        const general=/sample|specimen|analysis|general|information|detail|main|basic|source|health/i.test(text);
        if (!(identity || general || !depth && result)) continue;
        const kind=identity?'identityTab':result?'resultTab':'otherTab';
        show(kind);
        tabs.push({slot,click:action,rank:(depth?identity:result)?0:1});
    }
    return tabs.sort((a,b)=>a.rank-b.rank);
}
function navigation(container, depth) {
    let widen=null;
    if (!depth && container.getBoundingClientRect().left>115) {
        for (const e of all('button,a[role=button]')) {
            if (container.contains(e) || !click(e) || e.disabled) continue;
            if ([e.title,e.innerText,e.getAttribute('aria-label'),e.getAttribute('data-original-title')].some(
                t=>/^(?:toggle|hide|collapse|show\/hide) (?:main )?(?:menu|side ?bar|navigation)\b/i
                    .test((t||'').trim()))) {widen=click(e); break;}
        }
    }
    const plan=[], areas=new Set(all('div,section,form,main,fieldset',container));
    for (let p=container; p; p=p.parentElement) areas.add(p);
    let slot=0;
    for (const a of areas) {
        slot++;
        const s=getComputedStyle(a), r=a.getBoundingClientRect();
        if (r.width<200 || r.height<90 || !painted(a) || a.closest('.treeview,.dropdown-menu')) continue;
        const vertical=/auto|scroll/.test(s.overflowY) && a.scrollHeight>a.clientHeight+5;
        const horizontal=/auto|scroll/.test(s.overflowX) && a.scrollWidth>a.clientWidth+5;
        if (!vertical && !horizontal) continue;
        show('scrollable');
        for (const fx of [.06,.7,.3,.93]) {
            const x=Math.floor(r.left+fx*a.clientWidth),y=Math.floor(r.top+.4*a.clientHeight);
            const hit=document.elementFromPoint(x,y);
            if (!hit || !a.contains(hit) || !container.contains(hit) ||
                hit.closest('.treeview,.dropdown-menu,td[data-title],textarea,select')) continue;
            const offset=Math.round(a.scrollTop)+','+Math.round(a.scrollLeft);
            if (vertical && a.scrollTop+a.clientHeight<a.scrollHeight-2) plan.push({x,y,slot,offset,dx:0,dy:235});
            if (horizontal && a.scrollLeft+a.clientWidth<a.scrollWidth-2) plan.push({x,y,slot,offset,dx:230,dy:0});
            if (vertical && a.scrollTop>1) plan.push({x,y,slot,offset,dx:0,dy:-350});
            if (horizontal && a.scrollLeft>1) plan.push({x,y,slot,offset,dx:-350,dy:0});
            break;
        }
    }
    return {plan,widen};
}
function dismissal(modal) {
    // The client can disable keyboard dismissal. Use only the active
    // dialog's chrome. In particular, never click a form's Save/OK,
    // workflow cancellation or an action in a nested table.
    const candidates={};
    for (const el of all('button,a,[role=button]',modal)) {
        if (el.closest('.modal')!==modal || el.closest('.modal-body,.dropdown-menu,.treeview') ||
            el.disabled || el.matches('.disabled,[aria-disabled=true],[type=reset]')) continue;
        const footer=el.closest('.modal-footer'), header=el.closest('.modal-header');
        if (!footer && !header) continue;
        const action=click(el);
        if (!action) continue;
        show(footer?'footerVisible':'headerVisible');
        const text=(el.innerText||'').replace(/\s+/g,' ').trim();
        const labels=[text,el.title,el.getAttribute('aria-label'),el.getAttribute('data-original-title')]
            .filter(v=>typeof v==='string' && v.trim()).map(v=>v.trim());
        // The pinned read-only dialog has exactly one visible
        // footer submit, "Close" (also its title). Other submits are actions.
        // Never use a caption from an attribute in place of readable text.
        if (el.matches('[type=submit]') || (el.tagName==='BUTTON' && el.type==='submit')) {
            if (footer) show('footerSubmit');
            const checks={
                submitDialog: modal.matches('.window-form.modal'),
                submitPrimary: el.matches('button.btn-primary[type=submit]'),
                submitFooter: footer && el.parentElement===footer && footer.closest('.modal')===modal,
                submitContent: footer && footer.parentElement?.matches('form.modal-content'),
                submitOnly: footer && all('button,input[type=submit]',footer).filter(e=>click(e)).length===1,
                submitVisible: visible(el),
                submitClose: text==='Close',
                submitLabels: labels.every(v=>v==='Close'),
                submitTitle: [el.title,el.getAttribute('data-original-title')].includes('Close')
            };
            for (const [k,v] of Object.entries(checks)) if (v) show(k);
            if (text!=='Close') show(/save|apply|create|add/i.test(text)?'submitWrite':
                /ok|confirm/i.test(text)?'submitAffirm':'submitOther');
            if (Object.values(checks).every(Boolean)) {
                show('readOnlyClose');
                candidates.Close=action;
            } else show('rejectedSubmit');
            continue;
        }
        if (labels.some(v=>/\b(save|submit|apply|ok|confirm|delete|discard|revert|validate)\b/i.test(v))) continue;
        if (text && !/^(?:cancel|close|×|✕|✖|x)(?:\s*\(esc(?:ape)?\))?$/i.test(text)) continue;
        if (footer && labels.some(v=>/^cancel(?:\s*\(esc(?:ape)?\))?$/i.test(v))) {
            show('cancelSeen');
            candidates.Cancel=action;
        } else if (labels.some(v=>/^close(?:\s*\(esc(?:ape)?\))?$/i.test(v))) {
            show('closeSeen');
            candidates.Close=action;
        } else if (header && el.matches('.close,.btn-close') && /^[×✕✖x]$/i.test(text)) {
            show('crossSeen');
            candidates.Cross=action;
        }
    }
    for (const kind of ['Cancel','Close','Cross']) {
        if (candidates[kind]) return {dismiss:{kind,click:candidates[kind]}};
    }
    const footer=all('.modal-footer',modal).find(e=>e.closest('.modal')===modal &&
        painted(e) && e.getBoundingClientRect().top>=innerHeight-15);
    if (footer && modal.scrollHeight>modal.scrollTop+modal.clientHeight+2) {
        const box=modal.querySelector('.modal-content')?.getBoundingClientRect();
        if (box) {
            const y=Math.floor(innerHeight*.55);
            for (const f of [.02,.98,.5]) {
                const x=Math.floor(box.left+box.width*f);
                const hit=document.elementFromPoint(x,y);
                if (hit && modal.contains(hit) && !hit.closest('.treeview,textarea,select'))
                    return {footerScroll:{x,y,dy:360}};
            }
        }
    }
    return {};
}
function inspect(container, depth) {
    const display=values(container);
    if (display.some(([,v])=>/\bCase\b/i.test(v) && /\bTwin\b/i.test(v))) show('patientPainted');
    if (display.some(([,v])=>partyKey.test(v))) show('puidShown');
    for (const el of all('input:not([type=hidden]):not([type=password])',container)) {
        if (!fieldHit(el) || !/^puid\b/i.test(labelFor(el))) continue;
        if (!el.value) show('puidBlank');
        else if (!visible(el)) show('puidNarrow');
    }
    for (const label of all('label,.panel-title,legend',container).filter(visible)) {
        const text=label.innerText.trim();
        if (patientLabel.test(text)) show('patientLabel');
        if (/^puid\b/i.test(text)) show('puidLabel');
        if (codeLabel.test(text)) show('codeLabel');
        if (resultLabel.test(text)) show('resultLabel');
    }
    // Some read-only multiline widgets render static text instead of an
    // input. Take only whole, visible fields, never title or tooltip data.
    for (const e of all('span,p,pre,output,.widget > div,.form-control-static',container)) {
        if (!visible(e) || e.closest('button,.dropdown-menu,.treeview,.filter-box') ||
            e.querySelector('input,textarea,button,select') || e.scrollHeight>e.clientHeight+2) continue;
        const text=e.innerText.trim();
        if (text.length>100) continue;
        if (resultLine.test(text)) {show('resultText');display.push(['',text]);}
        if (partyKey.test(text)) display.push(['',text]);
    }
    if (all('.treeview td[data-title]',container).some(click)) show('nested');
    return {depth,display,reports:reports(display),...related(container,depth),
        ...(depth ? dismissal(container) : {}),
        tabs:pages(container,depth),...navigation(container,depth),flags:[...flags]};
}
if (mode==='modal') {
    const dialogs=all('.modal.in,.modal.show,[role=dialog].modal')
        .filter(m=>m.getClientRects().length && painted(m));
    if (!dialogs.length) return null;
    const modal=dialogs[dialogs.length-1];
    if (!click(modal)) return null;
    const result=inspect(modal,dialogs.length);
    if (modal.matches('.window-form.modal') && !result.dismiss) {
        const current=document.activeElement;
        result.ownsFocus=!!(current && current.closest('.modal')===modal && click(current));
        result.flags.push(result.ownsFocus ? 'modalFocus':'modalUnfocused');
        const fields=all('input[readonly]',modal).filter(el=>visible(el) && !el.disabled &&
            (el.type==='text' || el.type==='search') && el.closest('.modal')===modal &&
            !el.closest('.treeview,.dropdown-menu,.modal-footer,a,button') &&
            /^puid\b/i.test(labelFor(el)) && partyKey.test(el.value));
        if (fields.length===1) result.keyFocus=click(fields[0]);
    }
    return result;
}
return inspect(root,0);
"""
