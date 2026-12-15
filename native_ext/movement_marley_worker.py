"""Marley transfer handover. Only rendered child rows inform the navigator."""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta

if __package__:
    from . import movement_events as events
    from . import paired_marley_worker as paired
else:
    import movement_events as events
    import paired_marley_worker as paired

ward, shared, marley, check = paired.ward, paired.shared, paired.marley, paired.check
ROLE = "Benchmark Inpatient Nursing Reader"
ACTOR = "nursing-reader@example.invalid"
USER_ZONE = paired.USER_ZONE


def _install(site, secret, demo, zone):
    return paired._install(site, secret, demo, zone, actor=ACTOR, role=ROLE, title="Nursing Reader")


def _fixture(profile, zone):
    def local(value):
        return paired._clock(value, USER_ZONE, zone)

    rows, wards = [], set()
    for r in events.events(profile):
        moves = []
        for span in r["intervals"]:
            bed = span["bed"]
            wards.add(span["ward"])
            # A discharged distractor has no shared actual release clock.
            # Close the native occupancy 30 minutes after its final move.
            end = (
                span.get("end")
                if "end" in span
                else (datetime.fromisoformat(span["start"]) + timedelta(minutes=30)).isoformat(" ")
            )
            moves.append(
                dict(
                    name="M" + marley._sha(bed.encode())[:12],
                    ward=span["ward"],
                    service_unit=span["ward"] + " " + bed,
                    check_in=local(span["start"]),
                    check_out=local(end),
                    left=int(end is not None),
                )
            )
        rows.append(
            dict(
                name=r["stay"],
                patient=r["patient"],
                patient_name=r["title"],
                status=paired._STATUS[r["state"]],
                scheduled_date=r["intervals"][0]["start"][:10],
                admitted_datetime=moves[0]["check_in"],
                discharge_datetime=moves[-1]["check_out"],
                moves=moves,
            )
        )
    return {"wards": sorted(wards), "records": rows}


def _projection(raw, zone):
    by_stay = defaultdict(list)
    current, links = {}, {}
    ids = set()
    for values in raw:
        r = dict(zip(paired._COLUMNS, values, strict=True))
        for field in ("admitted", "closed", "check_in", "check_out"):
            r[field] = paired._clock(r[field], zone, USER_ZONE)
        check(
            r["patient"] == r["person"]
            and r["title"] == r["display"]
            and r["active"] == "Active"
            and r["company"]
            and r["movement"] not in ids,
            "history_patient",
        )
        ids.add(r["movement"])
        by_stay[r["stay"]].append(r)
        links[r["patient"]] = (r["current"] or None, r["patient_status"] or None)
    records = []
    for stay, parts in by_stay.items():
        row = parts[0]
        state = {"Discharged": "done", "Admitted": "hospitalized"}.get(row["status"])
        check(
            state
            and row["admitted"] == row["check_in"]
            and row["scheduled"] == row["admitted"][:10]
            and row["closed"] == parts[-1]["check_out"],
            "history_admission",
        )
        if state == "hospitalized":
            check(row["patient"] not in current and row["closed"] is None, "history_multiple_active")
            current[row["patient"]] = (stay, row["status"])
        spans = []
        for idx, r in enumerate(parts, 1):
            bed = paired._location(r, idx)
            check(
                r["movement"] == "M" + marley._sha(bed.encode())[:12]
                and all(
                    r[k] == row[k] for k in ("patient", "status", "admitted", "closed", "title", "scheduled")
                ),
                "history_links",
            )
            opened, closed = r["check_in"], r["check_out"]
            check(
                (closed is None or opened < closed) and (idx == 1 or opened == spans[-1].get("end")),
                "history_contiguous",
            )
            span = dict(bed=bed, ward=r["ward"], start=opened)
            if idx == len(parts) and state == "done":
                check(
                    closed == (datetime.fromisoformat(opened) + timedelta(minutes=30)).isoformat(" "),
                    "history_native_release",
                )
            else:
                span["end"] = closed
            spans.append(span)
        records.append(
            dict(stay=stay, patient=row["patient"], title=row["title"], state=state, intervals=spans)
        )
    check(all(v == current.get(p, (None, None)) for p, v in links.items()), "history_patient_pointer")
    return records


class Oracle(ward.Oracle):
    actor, role, allowed_roles = ACTOR, ROLE, (ward.ROLE_SET - {ward.ROLE}) | {ROLE}

    def __init__(self, sql, demo, task, profile, zone):
        self.sql, self.profile, self.zone = sql, profile, zone
        self.query = events.query(task, profile)
        self.keys = {r["name"] for r in demo["records"]}
        self.original = self.history()
        check(self.original == ward._expected(demo), "history_sql_mismatch")
        self.initial_witness = self.witness()
        self.pristine = self.answer()
        check(self.principal() and self.grants(), "history_role_sql")
        columns = [
            line.split("\t", 1)[0] for line in sql("SHOW COLUMNS FROM `tabInpatient Record`").splitlines()
        ]
        check(
            {"modified", "modified_by", "patient", "admitted_datetime", "status"} <= set(columns),
            "history_columns",
        )
        self.columns = [k for k in columns if k != "_seen"]
        self.receipts = self.seen() if "_seen" in columns else None
        self.before = self.snapshot()

    def principal(self):
        return (
            super().principal()
            and paired._site_zone(self.sql) == self.zone
            and self.rows("tabUser", ["time_zone"], "name=" + self.quote(self.actor)) == [[USER_ZONE]]
        )

    def witness(self):
        rows = self.fetch(paired._PROJECTION)
        check(
            self.sql("SELECT COUNT(*) FROM `tabInpatient Occupancy`") == str(len(rows)),
            "history_movement_count",
        )
        return events.witness(self.profile, _projection(rows, self.zone))

    def answer(self):
        # An independent SQL read is scoped by the public stay, never by UI selections.
        rows = self.fetch(
            """SELECT HEX(JSON_ARRAY(r.name,m.service_unit,m.check_in,m.check_out,m.`left`))"""
            + ward._JOIN
            + "r.name="
            + self.quote(self.query["stay"])
            + """
                        AND r.status='Admitted' AND p.inpatient_record=r.name AND p.inpatient_status='Admitted'
                        ORDER BY m.check_in"""
        )
        check(rows and rows[-1][3] is None, "history_open_occupancy")
        spans, transitions = [], []
        for stay, label, opened, closed, left in rows:
            start = paired._clock(opened, self.zone, USER_ZONE)
            end = paired._clock(closed, self.zone, USER_ZONE)
            check(stay == self.query["stay"] and left == int(end is not None), "history_stay")
            ward_code, bed = label.split(" ")
            check(ward_code and bed and start <= self.query["asof"], "history_bed")
            if spans:
                prior = spans[-1]
                check(start == prior["end"], "history_gap")
                transitions.append(
                    dict(event=stay + "@" + start, at=start, from_bed=prior["bed"], to_bed=bed)
                )
            spans.append(dict(bed=bed, start=start, end=end))
        return dict(
            stay=self.query["stay"], intervals=spans, events=transitions, current_bed=spans[-1]["bed"]
        )

    def verify(self, sid, current):
        checked = super().verify(sid, current)
        return dict(checked, events_sha256=self.witness())

    def check_display(self, clocks):
        check(clocks == [r["start"] for r in self.answer()["intervals"]], "history_display_clock")


# A public route guards navigation. It never supplies a stay identifier.
# Read display text, visible inputs and labeled blank cells only. The form's
# route, child IDs, JS model values and internal Frappe data are not answers.
_GENERIC_OVERLAY = 'if ([...document.querySelectorAll("#freeze, .modal-backdrop")].some(box)) return null;'
check(ward._DOM.strip().endswith(_GENERIC_OVERLAY), "history_overlay_pin")
_TIMELINE = (
    paired._selectors(ward._DOM.strip().removesuffix(_GENERIC_OVERLAY))
    + r"""
const [path,cursor,phase]=arguments;
if(location.pathname.replace(/\/$/,"")!==path) return null;
const all=(sel,root=document)=>[...root.querySelectorAll(sel)];
const control=".form-layout [data-fieldname=inpatient_occupancies]";
const data=(field,root)=>all('[data-fieldname="'+field+'"]',root).filter(box);
const hit=e=>box(e) && visible(e);
const overlay=all("#freeze,.modal-backdrop").filter(box);
const details=all(".grid-row-open",document).filter(box);
const openedRow=details.length===1?details[0]:null;
const expanded=openedRow?.querySelector(".form-in-grid");
const projected=Number.isInteger(cursor);
if(all(".modal,[role=dialog]").some(box)) return null;
if(overlay.length || details.length) {
    // Frappe adds a specific backdrop while one child form is expanded.
    // It must not be used to inspect another grid, or anything behind it.
    if(!projected || phase==="closed" || !openedRow || !box(expanded) ||
       !openedRow.closest(control) || overlay.length!==1 ||
       !overlay[0].matches("#freeze.modal-backdrop.grid-form") ||
       overlay[0].innerText.trim()) return null;
}
let scroll,expand;
function reveal(c) {
    const pane=c.closest(".tab-pane");
    if(pane && !box(pane)){
        for(const a of all("a.nav-link,[role=tab]")){
            if((a.hash==="#"+pane.id || a.getAttribute("aria-controls")===pane.id ||
                a.getAttribute("data-target")==="#"+pane.id) && click(a)) return click(a);
        }
    }
    const head=c.closest(".form-section")?.querySelector(".section-head.collapsed");
    return click(head);
}
function text(el){
    if(!hit(el)) return "";
    if(el.tagName==="INPUT") return el.value.trim();
    return el.innerText.trim();
}
function capture(row,field){
    for(const c of data(field,row)){
        for(const el of all("input,.control-value,.like-disabled-input,.static-area,.static-area a",c)){
            const value=text(el);
            if(value) return value;
        }
        if(c.matches(".grid-static-col,.grid-column") && text(c)) return text(c);
    }
    return "";
}
function locate(row,field) {
    for(const c of data(field,row)){
        if(!hit(c) && move(c)) return move(c);
    }
}
for(const c of all(control)){
    if(!openedRow) expand ||= reveal(c);
    if(!box(c) || openedRow && !c.contains(openedRow)) continue;
    const rows=all(".grid-body .grid-row",c).filter(e=>box(e) && e.closest(control)===c);
    if(projected && !rows[cursor]) return {missing:"sequence"};
    if(openedRow && openedRow!==rows[cursor]) return {missing:"unexpected_row"};
    if(projected && phase==="closed") return {closed:true,count:rows.length};
    const result=[];
    const header=c.querySelector(".grid-heading-row,.grid-header");
    let issue="rows";
    for(const row of (projected?[rows[cursor]]:rows)){
        const wrapper=all(".form-in-grid",row).find(box);
        if(!!wrapper !== !!openedRow) return null;
        const scope=wrapper||row;
        let close;
        if(wrapper){
            const indices=all(".grid-form-heading .grid-form-row-index",wrapper).filter(box);
            if(indices.length!==1) return {missing:"detail_index"};
            const index=indices[0];
            // Firefox may report scrollWidth > clientWidth for an inline
            // ordinal without clipping the actual glyph. Check the painted
            // text bounds and all three hit points, accepting transparent
            // labels only when their immediate heading is the hit surface.
            const heading=index.closest(".grid-form-heading");
            const region=document.createRange();
            region.selectNodeContents(index);
            const rects=[...region.getClientRects()].filter(r=>r.width && r.height);
            if(rects.length!==1) return {missing:"detail_glyph"};
            const r=rects[0];
            if(r.top<0 || r.bottom>innerHeight || r.left<0 || r.right>innerWidth)
                return move(index)?{action:move(index)}:{missing:"detail_offscreen"};
            let surface=index;
            while(surface!==heading && getComputedStyle(surface).pointerEvents==="none")
                surface=surface.parentElement;
            const hits=[0.15,0.5,0.85].map(k=>document.elementFromPoint(
                Math.floor(r.x+k*r.width),Math.floor(r.y+r.height/2)));
            if(!hits.every(e=>e && (index.contains(e) || e===surface)))
                return hits.some(e=>e?.id==="freeze")?{missing:"detail_backdrop"}
                    :move(index)?{action:move(index)}
                    :{missing:hits.some(e=>e && heading.contains(e))?"detail_inside":"detail_covered"};
            if(index.innerText.trim()!==String(cursor+1)) return {missing:"detail_heading"};
            const collapse=all(".grid-form-heading button.grid-collapse-row", wrapper)
                .filter(e=>!e.disabled && click(e));
            if(collapse.length>1) return {missing:"detail_multiple"};
            // In a read-only grid Frappe hides row actions. The visible
            // heading remains a native toggle. Hit only its verified
            // ordinal, never the surrounding action buttons.
            if(!collapse.length && index.closest("a,button,[role=button],.row-actions,input,select"))
                return {missing:"detail_unsafe_target"};
            close=collapse.length?click(collapse[0]):click(surface,r);
            if(!close) return {missing:"detail_collapse"};
        }
        let bed,area;
        for(const cell of data("service_unit",scope)){
            bed ||= token(cell,/\bBD[A-F0-9]{6}\b/);
            area ||= token(cell,/\bW[A-F0-9]{6}\b/);
            const service=capture(scope,"service_unit");
            if(/^W[A-F0-9]{6} BD[A-F0-9]{6}$/.test(service)){
                [area,bed]=service.split(" ");
            }
        }
        const opened=capture(scope,"check_in"), closed=capture(scope,"check_out");
        // A release cell must be visible under its native heading or an
        // explicit unselected 'left' control must be readable on this row.
        let current=false;
        if(!closed){
            const named=!wrapper && header && data("check_out",header).some(e=>hit(e) && /check\s*out/i.test(e.innerText));
            current=!!named && data("check_out",scope).some(e=>hit(e) &&
                e.matches(".grid-static-col,.grid-column,.col") && !e.innerText.trim() &&
                !all("input",e).some(input=>box(input) && input.value));
            const flags=[];
            for(const field of data("left",scope)){
                // Read-only Check controls can contain both a hidden editor
                // and an independent display checkbox. Never infer a false
                // value from the DOM default of an unchecked input.
                const label=token(field,/\bLeft\b/i);
                if(!label) continue;
                for(const flag of all("input[type=checkbox]",field)){
                    if(!box(flag)) continue;
                    const r=box(flag);
                    if(r.width<6 || r.height<6 || r.left<0 || r.top<0 ||
                        r.right>innerWidth || r.bottom>innerHeight) continue;
                    let surface=flag;
                    while(surface!==field && getComputedStyle(surface).pointerEvents==="none")
                        surface=surface.parentElement;
                    const shown=[.2,.5,.8].every(k=>{
                        const at=document.elementFromPoint(r.x+r.width*k,r.y+r.height/2);
                        return at===flag || at===surface;
                    });
                    if(!shown || flag.indeterminate) continue;
                    const yes=flag.classList.contains("disabled-selected");
                    const no=flag.classList.contains("disabled-deselected");
                    if(yes && no || no && flag.checked) return {missing:"contradictory_flag"};
                    if(yes || no){
                        if(!flag.disabled) return {missing:"unexpected_flag"};
                        flags.push(yes);
                    } else if(getComputedStyle(flag).appearance!=="none"){
                        flags.push(!!flag.checked);
                    }
                }
            }
            if(flags.length>1) return {missing:"duplicate_flag"};
            if(flags.length && flags[0]) return {missing:"release_without_clock"};
            if(flags.length) current=true;
            if(wrapper) for(const field of data("check_out",scope)){
                const label=all("label",field).some(e=>hit(e) && /^check\s*out:?$/i.test(e.innerText.trim()));
                const cells=all("input,.control-value,.like-disabled-input",field).filter(hit);
                if(label && cells.length && cells.every(e=>!text(e))) current=true;
            }
        }
        if(bed && area && opened && (closed||current)){
            const record={bed,area,opened,closed:closed||null};
            if(projected) return {record,close:close||null,count:rows.length};
            result.push(record);
            continue;
        }
        issue=!bed || !area?"service_unit":!opened?"check_in":"check_out";
        const shift=locate(scope,issue) || (issue==="check_out" && locate(scope,"left"));
        if(wrapper && !shift && issue==="check_out"){
            const fc=data("left",scope), outs=data("check_out",scope);
            const flags=all('input[type=checkbox]',scope).filter(box);
            const clues=[fc.length?"label":null,fc.some(e=>token(e,/\bLeft\b/i))?"title":null,
                flags.length?"check":null,flags.some(e=>e.classList.contains("disabled-deselected"))?"clear":null,
                outs.length?"time":null,outs.some(e=>hit(e))?"visible":null];
            issue+="_"+(clues.filter(Boolean).join("_")||"absent");
        }
        if(shift) return {action:shift};
        if(!wrapper){
            const toggle=all(".btn-open-row",row).find(box);
            if(click(toggle)) return {action:click(toggle)};
            scroll ||= move(toggle) || move(row);
        }
        break;
    }
    if(rows.length && result.length===rows.length) return {rows:result};
    if(!scroll && !expand) return {missing:issue};
}
return expand || scroll ? {action:expand||scroll} : {missing:"grid"};
"""
)


def visible_answer(stay, admission, raw):
    check(raw, "history_empty_grid")
    parts = []
    for item in raw:
        check(
            re.fullmatch(r"BD[0-9A-F]{6}", item["bed"]) and re.fullmatch(r"W[0-9A-F]{6}", item["area"]),
            "history_visible_code",
        )
        parts.append(
            dict(
                bed=item["bed"],
                start=paired._visible_time(item["opened"]),
                end=paired._visible_time(item["closed"]) if item["closed"] is not None else None,
            )
        )
    parts.sort(key=lambda r: r["start"])
    check(parts[0]["start"] == admission and parts[-1]["end"] is None, "history_visible_limits")
    changes = []
    for a, b in zip(parts, parts[1:]):
        at = b["start"]
        check(a["start"] < at and a["end"] == at and a["bed"] != b["bed"], "history_visible_discontinuity")
        changes.append(dict(event=stay + "@" + at, at=at, from_bed=a["bed"], to_bed=b["bed"]))
    return dict(stay=stay, intervals=parts, current_bed=parts[-1]["bed"], events=changes)


class Desk(paired.Desk):
    def reference(self):
        target = self.query["stay"]
        route = "/app/inpatient-record/" + target
        # Locate a row only from its visible registration code.
        listing = self.stable("history_candidates", ward._LIST, size=len(self.routes))
        matches = [r for r in listing if r.get("stay") == target]
        check(len(matches) == 1 and matches[0]["route"] == route, "history_visible_target")
        row = yield from self.open_row(route)
        check(row["stay"] == target, "history_selection")
        status = (row.get("status") or (yield from self.field(route, "status"))).lower()
        check(status == "admitted", "history_visible_status")
        admission = paired._visible_time((yield from self.field(route, "admission")))
        rows = yield from self.timeline(route)
        answer = visible_answer(target, admission, rows)
        self.clocks = [p["start"] for p in answer["intervals"]]
        yield {"records": answer}

    def timeline(self, route):
        # Only one grid row can be opened at a time. Bind each expanded
        # panel to its visible ordinal and close it before moving on.
        rows, expected = [], None
        for _ in range(28):
            result = self.stable("history_grid", _TIMELINE, route, len(rows), "observe")
            if "action" in result:
                yield result
                continue
            if "missing" in result:
                raise shared._Diagnostic("history_visible_" + result["missing"])
            if expected is None:
                expected = result["count"]
            check(0 < expected == result["count"], "history_grid_size")
            if result["close"]:
                yield {"action": result["close"]}
                closed = self.stable("history_collapse", _TIMELINE, route, len(rows), "closed")
                check(closed == {"closed": True, "count": expected}, "history_collapse_changed")
            rows.append(result["record"])
            if len(rows) == expected:
                return rows
        raise shared._Diagnostic("history_grid_navigation")


def _entry(*args):
    try:
        paired._serve(*args, station=sys.modules[__name__])
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    marley._run_native = _entry
    marley._worker()
