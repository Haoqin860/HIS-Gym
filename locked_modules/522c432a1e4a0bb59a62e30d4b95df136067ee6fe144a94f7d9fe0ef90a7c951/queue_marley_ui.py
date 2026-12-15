"""Read the native queue and an existing encounter with visible Desk controls only."""

import re
from datetime import datetime

if __package__:
    from . import booking_marley_worker as booking
else:
    import booking_marley_worker as booking

shared, ward, check = booking.shared, booking.ward, booking.check
VISITS = "/app/patient-encounter"
_VIEW = (
    ward._DOM
    + r"""
const [phase,field]=arguments;
const all=(selector,root=document)=>[...root.querySelectorAll(selector)];
const shown=(selector,root)=>all(selector,root).filter(box);
const txt=e=>e.innerText.trim().replace(/\s+/g," ");
const path=location.pathname.replace(/\/$/,"");
const apt=/^\/app\/patient-appointment\/A[A-F0-9]{8}$/;
const enc=/^\/app\/patient-encounter\/EV[A-F0-9]{8}$/;
const index=/^\/app\/patient-encounter(?:\/view\/list)?$/;
const akey=/\bA[A-F0-9]{8}\b/;
const ekey=/\bEV[A-F0-9]{8}\b/;
const pkey=/\bPC[A-F0-9]{5}\b/;
const forms=shown(".form-layout");
const bars=shown(".page-head, .form-sidebar");
const lookup=(el,re)=>{
  if (!el || !box(el)) return null;
  if (el.matches("input,select")) {
      if (!visible(el) || el.type==="hidden") return null;
      const s=el.tagName==="SELECT"?el.selectedOptions[0]?.text:el.value;
      return s?.trim().match(re)?.[0]||null;
  }
  return token(el,re);
};
const first=(all,re)=>all.map(e=>lookup(e,re)).find(Boolean)||null;
const listRef=e=>e && e.origin===location.origin && index.test(e.pathname.replace(/\/$/,"")) && e.target!=="_blank";
const controls=name=>shown('.form-layout [data-fieldname="'+name+'"]');
const children=e=>[e,...shown("input,select,.control-value,.like-disabled-input,.static-area,a",e)];
const value=(name,re)=>first(controls(name).flatMap(children),re);
const header=(re)=>first(bars,re)||value("name",re);
let isForm=forms.length===1 && !shown(".list-row").some(visible);
if (phase==="diagnostic") {
    const dialog=shown(".modal,[role=dialog]").map(txt).join(" ");
    return {form:isForm,apt:apt.test(path),visit:enc.test(path),index:index.test(path),
        list:!!shown(".list-row").length,denied:/not permitted|permission|denied/i.test(dialog),
        notice:!!dialog,options:!!shown(".navbar .awesomplete li,.navbar [role=option]").length,
        match:shown(".navbar .awesomplete li,.navbar [role=option]").some(el=>/patient encounter/i.test(txt(el))),
        name:!!value("patient",/\bCase\s+\w+\b/),code:!!header(ekey),id:!!value("patient",pkey),
        ref:!!value("appointment",akey), open:!!value("status",/\bOpen\b/i),
        draft:!!first(bars,/\bDraft\b/i),scroll:controls(field).some(e=>!!move(e))};
}
if(shown(".modal,[role=dialog]").length) return null;
if(phase==="appointment" || phase==="visit"){
    if(!isForm) return null;
    const isVisit=phase==="visit", id=header(isVisit?ekey:akey);
    if(!id || path!==(isVisit?"/app/patient-encounter/":"/app/patient-appointment/")+id) return null;
    return id;
}
if(phase==="search"){
    const button=shown("input#navbar-search,.navbar .search-bar input[type=text],.navbar input[type=search]")
       .find(e=>click(e)&&!e.disabled&&!e.readOnly);
    if (button) return {action:click(button), clear:!!button.value};
    return null;
}
if(phase==="result"){
    const items=shown(".navbar .awesomplete li,.navbar [role=option],#navbar-search-results li")
        .filter(e=>click(e)&& /patient encounters?/i.test(txt(e)) && !/new|create|report|dashboard/i.test(txt(e)));
    const choices=items.filter(e=>listRef(e.querySelector("a[href]")) ||
        /^(?:patient encounters? list|list (?:of )?patient encounters?)$/i.test(txt(e)));
    return choices.length===1 ? click(choices[0]):null;
}
if(phase==="list"){
    if(!index.test(path)) return null;
    const rows=shown(".list-row");
    if(!rows.length) return null;
    const items=[];
    for(const row of rows){
        const anchors=shown("a[href]",row).filter(a=>a.origin===location.origin &&
          a.target!=="_blank" && enc.test(a.pathname.replace(/\/$/,"")));
        if(!anchors.length || new Set(anchors.map(a=>a.pathname)).size!==1) return null;
        const target=anchors.find(a=>click(a)&&token(a,ekey))||anchors.find(a=>click(a))||anchors[0];
        const action=click(target)||move(target)||move(row);
        if(!action) return null;
        const id=token(row,ekey), route=target.pathname.replace(/\/$/,"");
        if(id&&route!=="/app/patient-encounter/"+id) return null;
        items.push({action,route,id});
    }
    return items;
}
if(phase==="clear" && index.test(path)){
    const button=shown(".filter-x-button,.clear-filters").find(e=>click(e)&&!e.disabled);
    return button?click(button):null;
}
if(!isForm || !(apt.test(path)||enc.test(path))) return null;
if(phase==="back"){
    const target=shown("#navbar-breadcrumbs a[href], .breadcrumb a[href]").find(a=>listRef(a)&&click(a));
    return target?click(target):null;
}
const patterns={
    appointment:akey,patient:pkey,encounter_date:/\b\d{4}-\d{2}-\d{2}\b/,
    encounter_time:/\b\d{1,2}:\d{2}(?::\d{2})?(?: [AP]M)?\b/i,
    status:apt.test(path)?/\b(?:Checked In|Checked-in|Confirmed|Closed)\b/i:/\b(?:Open|Completed|Cancelled|Ordered)\b/i
};
if(phase==="field" && field in patterns){
    let data=value(field,patterns[field]);
    if(field==="status"&&!data) data=first(bars,patterns.status);
    if(data) return {value:data};
    for(const c of controls(field)){
        const action=move(c);
        if(action) return {action};
    }
    for(const e of all('.form-layout [data-fieldname="'+field+'"]')){
        const head=e.closest(".form-section")?.querySelector(".section-head.collapsed");
        if(head && click(head)) return {action:click(head)};
    }
    if(field==="patient" && value("patient",/\bCase\s+\w+\b/)) return {alias:true};
}
return null;
"""
)


def started(day, clock):
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
        try:
            t = datetime.strptime(day + " " + clock, "%Y-%m-%d " + fmt)
        except ValueError:
            continue
        check(not t.second and day == t.date().isoformat(), "booking_queue_seconds")
        return t.strftime("%Y-%m-%d %H:%M")
    raise shared._Diagnostic("booking_queue_datetime")


class Desk(booking.Desk):
    def active_booking(self):
        return self.browser.evaluate(_VIEW, "appointment", None)

    def active_visit(self):
        return self.browser.evaluate(_VIEW, "visit", None)

    def page(self, phase, field=None):
        try:
            return self.stable("queue", _VIEW, phase, field)
        except shared._Diagnostic:
            flags = self.browser.evaluate(_VIEW, "diagnostic", field) or {}
            tags = (
                "apt",
                "visit",
                "index",
                "form",
                "list",
                "denied",
                "notice",
                "options",
                "match",
                "name",
                "id",
                "code",
                "ref",
                "open",
                "draft",
                "scroll",
            )
            info = "_".join(k for k in tags if flags.get(k) is True)
            raise shared._Diagnostic("booking_link_" + (field or phase) + "_" + info) from None

    def field(self, name):
        for _ in range(6):
            result = self.page("field", name)
            if "action" in result:
                yield dict(action=result["action"])
            else:
                return result.get("value")
        raise shared._Diagnostic("booking_link_scroll_" + name)

    def open_target(self):
        key = self.query["booking"]
        for _ in range(6):
            rows = self.listing()
            target = [r for r in rows if r["booking"] == key]
            check(
                len(target) == 1 and target[0]["route"] == booking.BASE + "/" + key,
                "booking_link_visible_target",
            )
            item = target[0]
            yield dict(action=item["action"])
            if item["action"]["type"] == "click":
                break
        else:
            raise shared._Diagnostic("booking_link_select")
        view = self.form(item["route"])
        if "dismiss" in view:
            yield dict(action=view["dismiss"])
        found = self.page("appointment")
        check(found == key, "booking_link_target")
        state = yield from self.field("status")
        check(state.lower().replace("-", " ") == "checked in", "booking_link_checked_in")
        patient = yield from self.field("patient")
        return found, patient

    def find_encounters(self):
        control = self.page("search")
        yield dict(action=control["action"])
        if control.get("clear"):
            yield dict(action=dict(type="press", key="Control+a"))
        yield dict(action=dict(type="type", text="Patient Encounter"))
        yield dict(action=self.page("result"))

    def encounters(self):
        for _ in range(3):
            rows = self.page("list")
            if len(rows) == 6 and len({r["route"] for r in rows}) == 6:
                return rows
            action = self.browser.evaluate(_VIEW, "clear", None)
            if not action:
                break
            yield dict(action=action)
        raise shared._Diagnostic("booking_link_visit_scope")

    def reference(self):
        key, master = yield from self.open_target()
        yield from self.find_encounters()
        rows = yield from self.encounters()
        order = [r["route"] for r in rows]
        for path in order:
            for _ in range(6):
                rows = yield from self.encounters()
                check(sorted(r["route"] for r in rows) == sorted(order), "booking_link_visit_set")
                row = next(r for r in rows if r["route"] == path)
                yield dict(action=row["action"])
                if row["action"]["type"] == "click":
                    break
            else:
                raise shared._Diagnostic("booking_link_open_visit")
            code = self.page("visit")
            check(
                VISITS + "/" + code == path and (not row["id"] or row["id"] == code), "booking_link_identity"
            )
            back = yield from self.field("appointment")
            if back != key:
                yield dict(action=self.page("back"))
                continue
            patient = yield from self.field("patient")
            check(patient or master, "booking_link_no_patient_id")
            check(not patient or not master or patient == master, "booking_link_patient")
            day = yield from self.field("encounter_date")
            clock = yield from self.field("encounter_time")
            state = yield from self.field("status")
            check(state.lower() == "open" and self.active_visit() == code, "booking_link_active")
            record = dict(
                booking=key,
                queue="checked_in",
                patient=patient or master,
                visit=code,
                state="open",
                started=started(day, clock),
                backlink=back,
            )
            check(re.fullmatch("PC[A-F0-9]{5}", record["patient"]), "booking_link_chart")
            yield dict(records=dict(expected=record, opened=True, current=True))
            return
        raise shared._Diagnostic("booking_link_not_found")
