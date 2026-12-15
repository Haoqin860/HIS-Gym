"""Screen-only ward census reference. All navigation uses recorded input events."""

import json
import re
import time
from collections import Counter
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


def _put(row, key, value):
    if row.setdefault(key, value) != value:
        raise EpisodeError("ward_visible_conflict_" + key)


def _safe_counts(raw):
    allowed = {"filter", "allTab", "registration", "patient", "puid", "admin", "bed",
               "status", "tables", "rows", "complete", "cells", "codes", "loading", "dialog",
               "from", "to", "history"}
    if type(raw) is not dict:
        return {}
    return {k: v for k, v in raw.items() if k in allowed and type(v) is int and 0 < v <= 40}


def _parse(display, locale, *, beds=False):
    data = {}
    for label, raw in display:
        text = " ".join(raw.split())
        label = label.lower().strip(" :")
        # Avoid bed_from/bed_to in a nested transfer table.
        if re.search(r"\b(from|to|transfer|previous)\b", label):
            continue
        if beds:
            for ward in re.findall(r"\bW[0-9A-F]{6}\b", text):
                _put(data, "ward", ward)
            if text.lower() in {"occupied", "free", "to clean", "reserved", "needs cleaning"}:
                _put(data, "occupancy", text.lower())
            continue
        for code in re.findall(r"\bPX[0-9A-F]{6}\b", text):
            _put(data, "patient", code)
        if "bed" in label or not label:
            for bed in re.findall(r"\bBD[0-9A-F]{6}\b", text):
                _put(data, "bed", bed)
        states = {"hospitalized":"active", "hospitalised":"active", "confirmed":"scheduled",
                  "admitted":"active", "admission scheduled":"scheduled",
                  "discharged":"ended", "done":"ended", "finished":"ended",
                  "discharged - needs cleaning":"ended"}
        if text.lower() in states:
            _put(data, "state", states[text.lower()])
        if re.search(r"hospitali[zs]ation|admission|admitted", label) and not re.search(
                r"discharge|schedule|estimate|planned|type", label):
            m = re.fullmatch(r"(\d{1,4}[-./]\d{1,2}[-./]\d{1,4})(?:[ T](\d{1,2}:\d\d(?::\d\d)?(?: [AP]M)?))?", text, re.I)
            if m:
                try:
                    fmt = (m[1][4].join(("%Y","%m","%d")) if m[1][:4].isdigit()
                           else re.sub(r"[-./]", re.search(r"[-./]", m[1])[0], locale))
                    day = datetime.strptime(m[1], fmt).date().isoformat()
                except ValueError:
                    continue
                _put(data, "day", day)
                if m[2]:
                    fmt = "%I:%M" if " " in m[2] else "%H:%M"
                    fmt += (":%S" if m[2].count(":") == 2 else "") + (" %p" if " " in m[2] else "")
                    try:
                        _put(data, "time", datetime.strptime(m[2], fmt).time().isoformat())
                    except ValueError:
                        raise EpisodeError("ward_invalid_time") from None
    return data


def _eligible(row, roster, scope):
    if row["state"] == "scheduled":
        return False
    if roster:
        if row["state"] != "active":
            return False
        if row["day"] == scope["asof"][:10]:
            if "time" not in row:
                raise EpisodeError("ward_clock_precision")
            return row["time"] <= scope["asof"][11:]
        return row["day"] < scope["asof"][:10]
    # Both bounds are local midnight. Date-only rendering is sufficient.
    return scope["start"][:10] <= row["day"] < scope["end"][:10]


def _needs(row, roster, scope):
    if "state" not in row:
        return "state"
    if row["state"] == "scheduled" or roster and row["state"] == "ended":
        return None
    if "day" not in row:
        return "admission"
    if not _eligible(row, roster, scope):
        return None
    if "bed" not in row:
        return "bed"
    if not roster and "original" not in row:
        return "transfer"
    return None


def _origin(current, history):
    # An empty, visibly labelled transfer table is the only no-transfer path.
    if not isinstance(current, str) or not re.fullmatch(r"BD[A-F0-9]{6}", current):
        raise EpisodeError("ward_missing_current_bed")
    if history == []:
        return current
    if (not isinstance(history, list) or len(history) != 1
            or not isinstance(history[0], list) or len(history[0]) != 2
            or not all(isinstance(k, str) for k in history[0])):
        raise EpisodeError("ward_ambiguous_transfer")
    source, destination = history[0]
    if (not re.fullmatch(r"BD[A-F0-9]{6}", source) or source == current or destination != current):
        raise EpisodeError("ward_wrong_transfer")
    return source


def _answer(rows, beds, roster, scope):
    entries, counts = [], Counter()
    if len({r["stay"] for r in rows}) != len(rows):
        raise EpisodeError("ward_duplicate_stay")
    for r in rows:
        missing = _needs(r, roster, scope)
        if missing:
            raise EpisodeError("ward_missing_" + missing)
        if not _eligible(r, roster, scope):
            continue
        bed = beds.get(r["bed"] if roster else r["original"], {})
        if not bed.get("ward"):
            raise EpisodeError("ward_missing_bed_link")
        if roster:
            if bed.get("occupancy") != "occupied":
                raise EpisodeError("ward_unverified_occupancy")
            if bed["ward"] == scope["ward"]:
                if not r.get("patient"):
                    raise EpisodeError("ward_missing_patient_key")
                entries.append(dict(stay=r["stay"], patient=r["patient"]))
        else:
            counts[bed["ward"]] += 1
    if roster:
        if len({e["patient"] for e in entries}) < 2:
            raise EpisodeError("ward_roster_incomplete")
        return dict(ward=scope["ward"], asof=scope["asof"], entries=sorted(entries, key=lambda e:e["stay"]))
    if len(counts) < 2:
        raise EpisodeError("ward_groups_incomplete")
    return dict(start=scope["start"], end=scope["end"], total=sum(counts.values()), by_ward=dict(counts))


class Desk:
    def __init__(self, gui, series, locale, expected=None):
        self.gui, self.series, self.locale = gui, series, locale
        # Count only the complete synthetic list (including all distractors).
        # No patient identifiers, inclusion flags or ward totals enter the UI.
        self.expected = expected

    def probe(self, mode):
        return self.gui.script(_VIEW, mode, self.series, self.expected)

    def _open(self, perform, beds):
        search = "#global-search-entry"
        for term in (("Beds","Bed") if beds else ("Hospitalizations","Hospitalization","Inpatient")):
            perform(self.gui.click_on(search))
            perform({"type":"press","key":"Control+a"})
            perform({"type":"type","text":term})
            try:
                item = _wait(lambda: self.probe("bedMenu" if beds else "stayMenu"), "ward_menu", 5)
            except EpisodeError:
                perform({"type":"press", "key":"Escape"})
                continue
            perform(item)
            break
        else:
            raise EpisodeError("ward_bed_menu" if beds else "ward_registration_menu")
        time.sleep(.4)
        search = "#tabs .filter-box input[placeholder='Search']"
        _wait(lambda: self.gui.visible(search), "ward_search")
        full = self.probe("all")
        if full:
            perform(full)
            time.sleep(.45)
        # If default name search indexes the patient, try the actual
        # registration column displayed in this installation.
        term = "BD" if beds else self.series
        heading = self.probe("bedHeading" if beds else "stayHeading")
        # Prefer the visible Registration Code column over rec_name,
        # which may also match patient or bed names.
        queries = [term]
        if heading:
            queries.insert(0, f'{heading}: {term}%')
            if " " in heading:
                queries.append(f'"{heading}": "{term}%"')
        if not beds:
            # A deployment may index the patient by default. The common
            # synthetic name prefix cannot distinguish any two registrations.
            queries.append("Case")
        diagnostics = []
        code = "ward_beds" if beds else "ward_queue"
        for query in queries:
            perform(self.gui.click_on(search))
            perform({"type":"press", "key":"Control+a"})
            perform({"type":"type", "text":query})
            perform({"type":"press", "key":"Enter"})
            try:
                time.sleep(.45)
                _wait(lambda: self.probe("beds" if beds else "queue"), code, 5)
                return
            except EpisodeError:
                diagnostics.append(_safe_counts(self.probe("diagnostics")))
        print("GNU_WARD_QUEUE", json.dumps(diagnostics, sort_keys=True), flush=True)
        raise EpisodeError(code)

    def open_list(self):
        self._open(self.gui.act, False)

    def _switch(self, perform):
        perform(_wait(lambda: self.probe("switch"), "ward_switch"))

    def _form(self, perform, key, mode):
        rows = _wait(lambda:self.probe(mode), "ward_rows")
        match = [r for r in rows if r["key"] == key]
        if len(match) != 1:
            raise EpisodeError("ward_row_changed")
        perform(match[0]["click"])
        _wait(lambda:[r["key"] for r in self.probe(mode) or [] if r["selected"]] == [key],
              "ward_row_selection", 3)
        self._switch(perform)
        _wait(lambda:self.probe("opened"), "ward_open_form")

    def _read_stay(self, perform, row, roster, scope):
        self._form(perform, row["stay"], "stays")
        tabs, scroll, history = set(), 0, None
        for turn in range(11):
            time.sleep(.35)
            view = self.probe("form")
            if view["keys"] and view["keys"] != [row["stay"]]:
                raise EpisodeError("ward_wrong_form")
            for k, v in _parse(view["display"], self.locale).items():
                _put(row, k, v)
            missing = _needs(row, roster, scope)
            if not roster and missing and view["history"] is not None:
                time.sleep(.35)
                if self.probe("form")["history"] != view["history"]:
                    continue
                if history is not None and history != view["history"]:
                    raise EpisodeError("ward_unstable_transfer")
                history = view["history"]
            if missing == "transfer" and history is not None:
                row["original"] = _origin(row["bed"], history)
                missing = None
            if not missing:
                self._switch(perform)
                return
            if turn == 0:
                continue
            tab = next((t for t in view["tabs"] if t["slot"] not in tabs), None)
            if tab:
                tabs.add(tab["slot"])
                perform(tab["click"])
            elif view["move"] and scroll < 4:
                perform(view["move"])
                perform({"type":"scroll","dx":0,"dy":300 if scroll < 2 else -300})
                scroll += 1
            else:
                break
        print("GNU_WARD_FORM", json.dumps(_safe_counts(self.probe("diagnostics")),
                                           sort_keys=True), flush=True)
        raise EpisodeError("ward_missing_visible_" + missing)

    def _patient(self, perform, row):
        self._form(perform, row["stay"], "stays")
        path = set()
        for depth in range(3):
            tried = set()
            mode = "modal" if depth else "form"
            for turn in range(11):
                time.sleep(.35)
                view = self.probe(mode)
                if not view or depth and view.get("depth") != depth:
                    raise EpisodeError("ward_patient_dialog_changed")
                if depth == 0 and view["keys"] and view["keys"] != [row["stay"]]:
                    raise EpisodeError("ward_wrong_patient_form")
                patient = _parse(view["display"], self.locale).get("patient")
                if patient:
                    row["patient"] = patient
                    for level in range(depth, 0, -1):
                        perform({"type":"press", "key":"Escape"})
                        _wait(lambda:(self.probe("modal") or {"depth":0})["depth"] == level-1,
                              "ward_close_link")
                    self._switch(perform)
                    return
                if turn < 2:
                    continue
                if view.get("codeLabel"):
                    path.add("puid")
                # Patient > General Info > Main has a PUID below Notepad.
                step = next((s for s in view.get("plan", ()) if
                             (s["slot"],s["offset"],s["dy"]) not in tried), None)
                if step and len(tried)<3 and (depth or not (view.get("link") or view.get("focus"))):
                    tried.add((step["slot"],step["offset"],step["dy"]))
                    path.add("scroll")
                    perform(dict(type="move",x=step["x"],y=step["y"]))
                    perform(dict(type="scroll",dx=0,dy=step["dy"]))
                    continue
                if depth<2 and (view.get("link") or view.get("focus")):
                    if view.get("link"):
                        path.add("open")
                        perform(view["link"])
                    else:
                        perform(view["focus"])
                        def focused():
                            current = self.probe(mode)
                            return (current and current.get("depth",0) == depth
                                    and current.get("keys") == view.get("keys")
                                    and current.get("focus") == view["focus"] and current.get("focused"))
                        _wait(focused,"ward_patient_focus",2)
                        path.add("f2")
                        perform(dict(type="press",key="F2"))
                    _wait(lambda:(self.probe("modal") or {}).get("depth")==depth+1,
                          "ward_patient_dialog",6)
                    break
                tab = next((t for t in view.get("pages", ()) if t["slot"] not in tried), None)
                if tab:
                    tried.add(tab["slot"])
                    path.add("tab")
                    perform(tab["click"])
                    continue
                raise EpisodeError("ward_missing_visible_patient_" + str(depth) + "_" + "_".join(sorted(path)))
            else:
                raise EpisodeError("ward_missing_visible_patient_timeout")

    def read(self, perform, roster, scope):
        source = _wait(lambda:self.probe("stays"), "ward_visible_stays")
        rows = []
        for visible in source:
            row = dict(stay=visible["key"], **_parse(visible["display"], self.locale))
            if _needs(row, roster, scope):
                self._read_stay(perform, row, roster, scope)
            rows.append(row)
        wanted = {r["bed" if roster else "original"] for r in rows if _eligible(r,roster,scope)}
        self._open(perform, True)
        def directory():
            displayed = self.probe("beds") or []
            return displayed if wanted <= {r["key"] for r in displayed} else None

        listed = _wait(directory, "ward_missing_bed_directory")
        beds = {}
        for item in listed:
            key = item["key"]
            if key not in wanted:
                continue
            if key in beds:
                raise EpisodeError("ward_duplicate_bed")
            bed = _parse(item["display"],self.locale,beds=True)
            if "ward" not in bed or roster and "occupancy" not in bed:
                self._form(perform, key, "beds")
                time.sleep(.35)
                view = self.probe("form")
                if view["bedKeys"] and view["bedKeys"] != [key]:
                    raise EpisodeError("ward_wrong_bed_form")
                for k,v in _parse(view["display"],self.locale,beds=True).items():
                    _put(bed,k,v)
                self._switch(perform)
            beds[key] = bed
        if roster:
            missing = [r for r in rows if _eligible(r, True, scope) and not r.get("patient")
                       and beds[r["bed"]].get("ward") == scope["ward"]]
            if missing:
                perform(_wait(lambda:self.probe("stayTab"),"ward_return_tab"))
                for row in missing:
                    self._patient(perform, row)
        return _answer(rows, beds, roster, scope)


_VIEW = r"""
const [mode, prefix, expected] = arguments;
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
        el.scrollWidth>el.clientWidth+2 && el.clientWidth ||
        el.scrollHeight>el.clientHeight+2 && el.clientHeight) return false;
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
const stayTitle=/\b(inpatient registrations?|hospitali[sz]ations?|inpatients?|admissions?)\s*$/i;
if (mode==='stayMenu' || mode==='bedMenu') {
    const pat=mode==='bedMenu'? /\b(hospital )?beds?\s*$/i : stayTitle;
    const menus=all('.global-search-text').filter(e=>click(e) && pat.test(e.innerText.trim()));
    const el=menus.find(e=>/hospitalizations$|hospital beds$/i.test(e.innerText.trim())) || menus[0];
    return el ? click(el) : null;
}
if (mode==='stayTab') {
    const el=all('.nav-tabs a,[role=tab],a[data-toggle=tab]').find(e=>click(e) &&
        !e.closest('.tab-domain,li.active') && stayTitle.test(e.innerText.trim()));
    return el ? click(el) : null;
}
const root=document.querySelector('#tabs');
if (!root) return null;
function rendered(el) {
    // Sao may wrap a fully visible string inside a taller scrollable
    // cell. A clipped element contributes only its fully painted children.
    if (visible(el)) return el.innerText.trim();
    const leaves=all('span,a,div',el).filter(e=>!e.children.length && visible(e) && e.innerText.trim());
    return leaves.length===1 ? leaves[0].innerText.trim() : '';
}
if (mode==='switch') return button(root,/^switch( view)?\b/i);
if (mode==='bedHeading' || mode==='stayHeading') {
    const pat=mode==='bedHeading' ? /^(hospital bed|bed|product|code)$/i :
        /^(registration( (code|number|id))?|hospitalization (code|id)|code|number|name)$/i;
    return all('thead th',root).map(rendered).map(v=>v.replace(/\s+/g,' '))
        .find(text=>pat.test(text)) || null;
}
if (mode==='all') {
    const link=all('.tab-domain a',root).find(e=>click(e) && /^all\b/i.test(e.innerText.trim()));
    return link? click(link):null;
}
const filter=all('.filter-box input[placeholder=Search]',root).some(click);
if (mode==='diagnostics') {
    const stats={filter:Number(filter)};
    const inc=k=>stats[k]=Math.min(40,1+(stats[k]||0));
    const patterns={registration:/registration code/i,patient:/^patient$/i,puid:/^puid$/i,
        admin:/hospitalization date/i,bed:/\bbed\b/i,status:/^status$/i,
        from:/^from$/i,to:/^to$/i,history:/transfer history/i};
    for (const e of all('thead th,label,legend,.panel-title,.one2many .title',root)) {
        const text=rendered(e).replace(/\s+/g,' ');
        for (const [k,re] of Object.entries(patterns)) if (re.test(text)) inc(k);
    }
    if (all('.tab-domain a',root).some(e=>click(e) && /^all\b/i.test(e.innerText.trim()))) inc('allTab');
    if (all('.loading,[aria-busy=true]',root).some(click)) inc('loading');
    if (all('.modal.in,.modal.show').some(click)) inc('dialog');
    for (const body of all('tbody',root)) {
        if (!Array.from(body.rows).some(r=>click(r))) continue;
        inc('tables');
        if (body.rows.length===expected) inc('complete');
        for (const row of body.rows) {
            if (!click(row)) continue;
            inc('rows');
            for (const cell of all('td[data-title]',row)) {
                const text=rendered(cell);
                if (!text) continue;
                inc('cells');
                if (codes(text,false).length===1) inc('codes');
            }
        }
    }
    return stats;
}
if (mode==='opened') return !filter && all('input:not([type=hidden]),select,textarea,label',root).some(click);
function values(container) {
    const display=[];
    const fields = all('td[data-title],input:not([type=hidden]):not([type=password]),textarea,select,'+
        '.form-control-static,.widget > span,.widget > a,output',container);
    for (const el of fields) {
        if (container===root && el.closest('.treeview,td[data-title]')) continue;
        if ((!el.matches('td') && !visible(el)) || el.closest('.filter-box') ||
            el.matches('td') && el.querySelector('input,textarea,select,button')) continue;
        let value=el.matches('td') ? rendered(el) : el.matches('input,textarea')?el.value:
            el.matches('select') ? el.selectedOptions[0]?.text : el.innerText;
        if (!value || value.length>140) continue;
        let label='';
        if (el.matches('td')) {
            const th=el.closest('table').tHead?.rows[0]?.cells[el.cellIndex];
            if (th) label=rendered(th);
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
function codes(text,beds) {
    const pattern=beds ? /\bBD[0-9A-F]{6}\b/g : /\bRG[0-9A-F]{7}\b/g;
    return [...new Set((text.match(pattern)||[]).filter(v=>beds || v.startsWith(prefix)))];
}
if (mode==='queue' || mode==='stays' || mode==='beds') {
    if (!filter) return null;
    const beds=mode==='beds';
    for (const body of all('tbody',root)) {
        if (!beds && body.rows.length!==expected) continue;
        const rows=[];
        for (const row of body.rows) {
            const cell=all('td[data-title]',row).find(e=>codes(rendered(e),beds).length===1);
            if (!cell || !click(cell)) continue;
            const selected=all('td.selection-state input:checked',row).some(click) ||
                row.matches('.active,.selected,.info,[aria-selected=true]');
            rows.push({key:codes(rendered(cell),beds)[0],click:click(cell),selected,
                       display:mode==='queue'?[]:values(row)});
        }
        if (rows.length && (beds || rows.length===body.rows.length) &&
            new Set(rows.map(r=>r.key)).size===rows.length) return mode==='queue'?true:rows;
    }
    return null;
}
// Require a visible labelled bed history, including explicit empty tables.
function historyRows() {
    if (all('.loading,[aria-busy=true]',root).some(click)) return null;
    for (const table of all('table',root)) {
        const headers=Array.from(table.tHead?.rows[0]?.cells || []).filter(h=>rendered(h));
        const from=headers.find(h=>/\b(from|source|previous|origin)\b/i.test(rendered(h)));
        const to=headers.find(h=>/\b(to|destination|new)\b/i.test(rendered(h)));
        const body=table.tBodies[0];
        if (!from || !to || from===to || !body || !painted(body) || table.closest('[aria-busy=true]')) continue;
        // The native Administrative data page embeds Transfer History.
        // Its table has Date, Date, From, To, Reason with no "bed" in
        // either heading and no dedicated transfer tab.
        const signature=headers.some(h=>/^date\b/i.test(rendered(h))) &&
            headers.some(h=>/^reason\b/i.test(rendered(h))) && from.cellIndex+1===to.cellIndex;
        if (!signature && !/\bbed\b/i.test(rendered(from)+' '+rendered(to)) &&
            !all('li.active a,.panel-title,legend,label,.one2many .title',root)
                .some(e=>visible(e) && /transfer/i.test(e.innerText))) continue;
        if (!body.rows.length) return [];
        if (mode==='timeline') {
            // Both clock components must be readable. Only shown cells enter the
            // handover. The column order follows the native Date, Time, From, To.
            const dates=headers.filter(h=>/^(date|time)\b/i.test(rendered(h)));
            if (dates.length!==2 || dates[1].cellIndex+1!==from.cellIndex) continue;
            const result=[];
            for (const row of body.rows) {
                const [day,clock,left,right]=[...dates,from,to].map(h=>{
                    const cell=row.cells[h.cellIndex];
                    return cell ? rendered(cell) : '';
                });
                const a=codes(left,true), b=codes(right,true);
                if (!day || !clock || a.length!==1 || b.length!==1) return null;
                result.push([day,clock,a[0],b[0]]);
            }
            return result;
        }
        if (body.rows.length!==1) return null;
        const pair=[];
        for (const h of [from,to]) {
            const cell=body.rows[0].cells[h.cellIndex];
            if (!cell) return null;
            const key=codes(rendered(cell),true);
            if (key.length!==1) return null;
            pair.push(key[0]);
        }
        return [pair];
    }
    return null;
}
const patientLabel = /^(?:patient(?: name)?|party|person|name)\s*:?$/i;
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
function fieldHit(el) {
    if (!painted(el)) return false;
    const r=el.getBoundingClientRect();
    if (!r.width || !r.height) return false;
    const h=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
    return !!h && (el.contains(h) || (h.contains(el) && getComputedStyle(el).pointerEvents==='none'));
}
function related(container, depth) {
    if (depth>=2) return {};
    const candidates=[];
    for (const el of all('input:not([type=hidden]):not([type=password])',container)) {
        if (!fieldHit(el) || el.closest('.filter-box,.treeview,td[data-title]')) continue;
        const label=labelFor(el);
        const named=visible(el) && /\bCase\b/i.test(el.value);

        // A clipped patient name is not evidence of identity. The adjacent
        // label can still locate its native Open button in the same editor.
        const labelled=patientLabel.test(label) && (depth || !/^name\b/i.test(label));
        if (!named && !labelled) continue;
        const relation=el.closest('.many2one,.many-to-one') || el.closest('.input-group');
        const box=relation || el.closest('.widget,td,.form-group');
        if (!box || all('input:not([type=hidden])',box).filter(fieldHit).length!==1) continue;

        let link=null;
        for (const b of all('button,a,[role=button],.btn',box)) {
            const target=click(b);
            if (!target) continue;
            const labels=[b,...all('img,svg,span',b)].flatMap(i=>[
                i.innerText,i.title,i.getAttribute('aria-label'),i.getAttribute('data-original-title'),
                i.getAttribute('alt')]);
            if (!labels.some(t=>/^(?:open\b|view (?:the )?record|edit(?: (?:the )?(?:record|resource))?(?:\s*\(F2\))?$)/i
                    .test(String(t||'').trim()))) continue;
            if (b.disabled || b.matches('.disabled,[aria-disabled=true]')) {continue;}
            link=target;
            break;
        }
        const focus=relation && !el.disabled && !!el.value && click(el);

        if (link || focus) candidates.push({link,focus,focused:document.activeElement===el});
    }
    return candidates.length===1 ? candidates[0] : {};
}
function patientControls(container,depth) {
    const plan=[], pages=[];
    const codeLabel=all('label',container).some(e=>visible(e) && /^PUID\b/i.test(e.innerText.trim()));
    for (const [slot,e] of all('.nav-tabs a,[role=tab],a[data-toggle=tab]',container).entries()) {
        if (click(e) && !e.closest('li.active,.tab-domain') &&
            /^(General Info|Main|Patient|Person|Identification)\b/i.test(e.innerText.trim()))
            pages.push({slot,click:click(e)});
    }
    const areas=[container,...all('div,form,section,main',container)];
    for (const [slot,a] of areas.entries()) {
        const r=a.getBoundingClientRect();
        if (!painted(a) || r.width<200 || r.height<90 || !/auto|scroll/.test(getComputedStyle(a).overflowY) ||
            a.scrollHeight<=a.clientHeight+5 || a.closest('.treeview')) continue;
        for (const f of [.04,.75,.23,.91]) {
            const x=Math.floor(r.left+f*a.clientWidth), y=Math.floor(r.top+.42*a.clientHeight);
            const h=document.elementFromPoint(x,y);
            if (!h || !a.contains(h) || h.closest('.treeview,td[data-title],textarea,select')) continue;
            const offset=Math.round(a.scrollTop);
            if (offset+a.clientHeight<a.scrollHeight-2) plan.push({slot,offset,x,y,dy:260});
            if (offset>1) plan.push({slot,offset,x,y,dy:-420});
            break;
        }
    }
    return {...related(container,depth),codeLabel,pages,plan};
}
if (mode==='modal') {
    const dialogs=all('.modal.in,.modal.show,[role=dialog].modal')
        .filter(m=>m.getClientRects().length && painted(m));
    if (!dialogs.length) return null;
    const modal=dialogs[dialogs.length-1];
    if (!click(modal)) return null;
    return {depth:dialogs.length,display:values(modal),...patientControls(modal,dialogs.length)};
}
const tabs=all('.nav-tabs a, a[data-toggle=tab], [role=tab]',root)
    .map((el,slot)=>({el,slot})).filter(t=>click(t.el) && !t.el.closest('li.active,.tab-domain') &&
        /administrative data|transfer|movement|hospitali[zs]ation|admission|general|information|beds?/i.test(t.el.innerText))
    .sort((a,b)=>Number(/transfer/i.test(b.el.innerText))-Number(/transfer/i.test(a.el.innerText)))
    .map(t=>({slot:t.slot,click:click(t.el)}));
const rect=root.getBoundingClientRect();
const x=Math.floor(rect.left+rect.width*.2),y=Math.floor((rect.top+Math.min(innerHeight,rect.bottom))/2);
const display=values(root);
return {display,tabs,keys:codes(display.map(pair=>pair[1]).join(' '),false),
    bedKeys:codes(display.map(pair=>pair[1]).join(' '),true),
    history:historyRows(),...patientControls(root,0),
    move:root.contains(document.elementFromPoint(x,y)) ? {type:'move',x,y} : null};
"""
