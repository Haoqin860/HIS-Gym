"""Sao desktop navigation. No API calls, hidden data, URLs or runtime object reads."""

import re
import time

from pilot.runner import EpisodeError

from . import booking_gnuhealth_ui as booking
from . import clinic_gnuhealth_data as data
from . import clinic_gnuhealth_ui as clinic

_ADMIT = re.compile(r"A[A-F0-9]{8}")
_STATUS = {"checked in", "checked-in", "checked_in"}
_NEXT = {"type": "press", "key": "Enter"}
_ADMIN = r"""
const root=document.querySelector('#tabs');
if(!root) return null;
for(const e of root.querySelectorAll('li a,a[data-toggle=tab],[role=tab]')){
 const r=e.getBoundingClientRect();
 if(!r.width||!r.height||r.left<0||r.top<0||r.right>innerWidth||r.bottom>innerHeight
    || !/^Administrative$/i.test(e.innerText.trim()) || e.closest('.disabled')) continue;
 const x=Math.floor(r.left+r.width/2),y=Math.floor(r.top+r.height/2);
 if(e.contains(document.elementFromPoint(x,y))) return {type:"click",x,y};
}
return null;
"""


# Sao exposes this many-to-one action as a clickable image, separately
# from the Clear control. Only accept the painted patient editor.
_OPEN_PATIENT = r"""
const root=document.querySelector('#tabs');
if (!root || document.querySelector('.modal.in,.modal.show'))return null;
const hit=(e)=>{
 if(!e)return null;
 const b=e.getBoundingClientRect();
 if(!b.width||!b.height||b.left<0||b.top<0||b.bottom>innerHeight||b.right>innerWidth)return null;
 for(let n=e;n;n=n.parentElement){
   const s=getComputedStyle(n);
   if(s.visibility!=='visible'||+s.opacity===0||s.display==='none')return null;
 }
 const x=Math.floor(b.left+b.width/2),y=Math.floor(b.top+b.height/2);
 const over=document.elementFromPoint(x,y);
 return e.contains(over)||(over&&over.contains(e)&&getComputedStyle(e).pointerEvents==='none')
    ?{type:"click",x,y}:null;
};
const opens=[];
for(const el of root.querySelectorAll('.form-many2one input:not([type=hidden])')){
 if(!hit(el)||el.closest('.treeview,.filter-box')||el.scrollLeft) continue;
 const input=el.closest('.input-group');
 const label=document.getElementById(el.getAttribute("aria-labelledby"));
 const patient=hit(label)&&/^patient\s*:?$/i.test(label.innerText.trim());
 if(!input||(!patient&&!(el.scrollWidth<=el.clientWidth+2&&/^Case\s/i.test(el.value))))continue;
 for(const icon of input.querySelectorAll('.icon-primary img')){
   const action=hit(icon);
   if (!action||icon.closest(".disabled,[aria-disabled=true]")) continue;
   if([icon.title,icon.getAttribute("data-original-title"),icon.alt].some(
     s=>/^Open( the record)?$/i.test((s||'').trim())))opens.push(action);
 }
}
return opens.length===1?opens[0]:null;
"""


_READONLY_CLOSE = r"""
const dialogs=[...document.querySelectorAll(".modal.in,.modal.show")].filter(d=>d.getClientRects().length);
const topDialog=dialogs.at(-1);
if(!topDialog?.matches(".window-form.modal"))return null;
const hit=e=>{
 const b=e.getBoundingClientRect();
 if(!b.width||!b.height||b.left<0||b.top<0||b.bottom>innerHeight||b.right>innerWidth)return null;
 for(let n=e;n;n=n.parentElement){
    const s=getComputedStyle(n);
    if(s.visibility!=="visible"||+s.opacity===0||s.display==="none")return null;
 }
 const x=Math.floor(b.left+b.width/2),y=Math.floor(b.top+b.height/2);
 if([.15,.5,.85].some(f=>!e.contains(document.elementFromPoint(b.x+f*b.width,y))))return null;
 return {type:"click",x,y};
};
const buttons=[...topDialog.querySelectorAll("form.modal-content>.modal-footer>:is(button,input[type=submit])")]
 .filter(b=>b.closest(".modal")===topDialog&&hit(b));
if(!buttons.length){
 const off=[...topDialog.querySelectorAll('form.modal-content>.modal-footer')]
  .filter(e=>e.getClientRects().length&&e.closest(".modal")===topDialog&&
   e.getBoundingClientRect().bottom>=innerHeight-5);
 if(off.length===1 && topDialog.scrollHeight>topDialog.scrollTop+topDialog.clientHeight+1){
    const r=off[0].getBoundingClientRect(), y=Math.floor(innerHeight*.55);
    for(const f of [.025,.975,.5]){
      const x=Math.floor(r.left+r.width*f), h=document.elementFromPoint(x,y);
      if(h && topDialog.contains(h)&&!h.closest('.treeview,textarea,select')){
        return {type:"move",x,y};
      }
    }
 }
}
if(buttons.length!==1)return null;
const b=buttons[0],labels=[b.title,b.getAttribute("aria-label"),b.getAttribute("data-original-title")];
if(!b.matches("button.btn-primary[type=submit]")||b.disabled||b.matches(".disabled,[aria-disabled=true]")||
    b.innerText.trim()!=="Close"||![b.title,labels[2]].includes("Close")||
    labels.some(s=>s&&s.trim()!=="Close"))return null;
return hit(b);
"""


_FOCUS = r"""
const dialog=[...document.querySelectorAll(".modal.in,.modal.show")].filter(e=>e.getClientRects().length).at(-1);
if(!dialog?.matches(".window-form.modal"))return {state:"other"};
const own=e=>!!e&&e.closest('.modal')===dialog;
const point=e=>{
 if(!own(e))return null;
 const r=e.getBoundingClientRect(),x=Math.floor(r.x+r.width*.5),y=Math.floor(r.y+r.height*.5);
 if(!r.width||!r.height||r.top<0||r.bottom>innerHeight||r.left<0||r.right>innerWidth)return null;
 for(let n=e;n;n=n.parentElement)if(getComputedStyle(n).visibility!=="visible"||+getComputedStyle(n).opacity===0)return null;
 return e.contains(document.elementFromPoint(x,y))?{type:"click",x,y}:null;
};
const buttons=[...dialog.querySelectorAll('.modal-footer button')].filter(own);
const visible=buttons.filter(point);
const state=visible.some(b=>/^Close$/i.test(b.innerText.trim()))?"close":
   visible.length?"buttons":buttons.length?"off":"none";
const ids=[...dialog.querySelectorAll('input[readonly]')].filter(e=>own(e)&&!e.disabled&&
   e.matches(':not([type=hidden]):not([type=password])')&&!e.closest('a,button,.treeview,.modal-footer')&&
   point(e)&&!e.scrollLeft&&e.scrollWidth<=e.clientWidth+2&&/^PC[A-F0-9]{5}$/.test(e.value.trim()));
return {state, owns:!!point(document.activeElement), key:ids.length===1?point(ids[0]):null};
"""


_BACKLINK = r"""
const root=document.querySelector('#tabs');
if(!root||document.querySelector('.modal.in,.modal.show'))return null;
const all=(s,r=root)=>Array.from(r.querySelectorAll(s));
const rect=e=>{
 if(!e)return null;
 const b=e.getBoundingClientRect();
 if(!b.width||!b.height||b.top<0||b.bottom>innerHeight||b.left<0||b.right>innerWidth)return null;
 for(let n=e;n;n=n.parentElement){
   const s=getComputedStyle(n);
   if(s.visibility!=='visible'||+s.opacity===0||s.display==='none')return null;
 }
 const over=document.elementFromPoint(b.left+b.width/2,b.top+b.height/2);
 return e.contains(over)||(over?.contains(e)&&getComputedStyle(e).pointerEvents==='none')?b:null;
};
const tabs=all('a[role=tab][aria-controls]').filter(e=>rect(e)&&
    /^administrative$/i.test(e.innerText.trim()));
const pane=tabs.length?document.getElementById(tabs[0].getAttribute("aria-controls")):root;
if(tabs.length>1||!pane||!root.contains(pane)||!pane.getClientRects().length)return null;
// A Sao table cell and its own label can both carry the form-label class.
// Collapse ancestor/descendant pairs only. Two sibling captions are ambiguous.
const candidates=all("label,.form-label",pane).filter(e=>rect(e)&&/^appointment\s*:?$/i.test(e.innerText.trim()));
const caps=candidates.filter(e=>!candidates.some(c=>e!==c&&e.contains(c)));
const inputs=all(".form-many2one input:not([type=hidden])",pane).filter(e=>rect(e)&&
   !e.closest('.treeview,.filter-box,.dropdown-menu'));
const links=inputs.filter(e=>caps.some(label=>{
   if((label.htmlFor&&label.htmlFor===e.id)||(label.id&&label.id===e.getAttribute("aria-labelledby")))
       return true;
   const a=rect(label),b=rect(e);
   return Math.abs(a.top+a.bottom-b.top-b.bottom)<32&&a.right<=b.left&&b.left-a.right<76;
}));
const issue=tag=>arguments[0]==="reason"?tag:null;
if(caps.length!==1)return issue(caps.length?"multi":"nocaption");
if(links.length!==1)return issue(links.length?"ambiguous":inputs.length?"unlinked":"noeditor");
const el=links[0],r=rect(el),style=getComputedStyle(el);
const canvas=document.createElement("canvas").getContext("2d");
canvas.font=style.font;
const x=r.left+parseFloat(style.borderLeftWidth)+parseFloat(style.paddingLeft);
const w=canvas.measureText(el.value).width;
const fits=el.scrollLeft===0&&el.scrollWidth<=el.clientWidth+2&&x+w<=r.right-parseFloat(style.paddingRight);
if(fits&&/^A[A-F0-9]{8}$/.test(el.value)&&
    Array.from({length:9},(_,i)=>document.elementFromPoint(x+w*(i+.5)/9,r.y+r.height/2)).every(h=>
        el.contains(h)||(h?.contains(el)&&style.pointerEvents==="none")))return {code:el.value};
const group=el.closest(".input-group");
if(!group)return issue("nogroup");
const icons=all(".icon-primary img",group).filter(e=>rect(e)&&
  !e.closest(".disabled,[aria-disabled=true]")&&[e.title,e.alt,e.getAttribute("data-original-title")]
    .some(s=>/^open(?: the record)?$/i.test((s||"").trim())));
if(icons.length===1){
  const b=rect(icons[0]);return {open:{type:"click",x:Math.floor(b.x+b.width/2),y:Math.floor(b.y+b.height/2)}};
}
return issue(fits?"noid":"clipped");
"""


def _codes(display):
    return {value.strip() for _, value in display if _ADMIT.fullmatch(value.strip())}


def visible_booking(display):
    if not display or not any(v.strip().lower() in _STATUS for _, v in display):
        return None
    codes = _codes(display)
    return next(iter(codes)) if len(codes) == 1 else None


def _open(rows, perform, probe):
    if not rows[0]["selected"]:
        perform(rows[0]["action"])
    clinic.wait(
        lambda: [i for i, r in enumerate(probe("rows") or []) if r["selected"]] == [0], "queue_selection"
    )
    if not rows[0].get("visit"):
        perform(clinic.wait(lambda: probe("switch"), "queue_booking_switch"))
        return
    _open_visit(rows, perform, probe)


def _open_visit(rows, perform, probe):
    """Reacquire the exact selected row after Sao repaints a second tab."""
    keys = [r["visit"] for r in rows]

    def target():
        current = probe("rows") or []
        if [r["visit"] for r in current] != keys or [r["visit"] for r in current if r["selected"]] != keys[
            :1
        ]:
            raise EpisodeError("queue_encounter_selection_changed")
        return current[0]["click"]

    for _ in range(6):
        if control := probe("switch"):
            target()
            perform(control)
            return
        time.sleep(0.12)
    if probe("master_scroll"):
        perform(dict(target(), type="move"))
        perform({"type": "scroll", "dx": 0, "dy": -420})
        time.sleep(0.35)
        if control := probe("switch"):
            target()
            perform(control)
            return
    # Sao trees also activate non-editable rows with two mouse clicks. Only
    # hit the same visible cell twice. The caller must then see the form key.
    point = target()
    perform(point)
    if probe("opened"):
        return
    current = probe("rows") or []
    if (
        [r["visit"] for r in current] != keys
        or current[0]["click"] != point
        or any(r["selected"] for r in current[1:])
    ):
        raise EpisodeError("queue_encounter_moved")
    perform(point)
    clinic.wait(lambda: probe("opened"), "queue_encounter_activate")


def _master(rows, expected, locale, *, selected=False):
    found = {}
    for row in rows:
        record = {}
        clinic.observe(record, row["display"], locale, "patient")
        key = record.get("patient")
        if not key or key in found:
            raise EpisodeError("queue_master_ambiguous")
        found[key] = row
    if len(found) != 2 or expected not in found:
        raise EpisodeError("queue_master_mismatch")
    if selected:
        return [key for key, row in found.items() if row["selected"]] == [expected]
    return found[expected]


class Desk(booking.Desk):
    def __init__(self, gui, q, locale):
        super().__init__(gui, q["series"], locale, 8)
        self.q = q
        self.visits = clinic.Desk(gui, q["prefix"], locale)

    def active_booking(self):
        return visible_booking(self.probe("form"))

    def active_visit(self):
        if not self.visits.probe("opened") or self.visits.probe("modal"):
            return None
        view = self.visits.probe("form")
        ids = view["visits"] if view else []
        return ids[0] if len(ids) == 1 else None

    def _booking(self, perform):
        for action in (
            clinic.wait(lambda: self.probe("search"), "queue_filter"),
            {"type": "press", "key": "Control+a"},
            {"type": "type", "text": self.q["booking"]},
            _NEXT,
        ):
            perform(action)
        single = booking.Desk(self.gui, self.series, self.locale, 1)
        _open(clinic.wait(lambda: single.probe("rows"), "queue_one_booking"), perform, single.probe)
        clinic.wait(lambda: self.active_booking() == self.q["booking"], "queue_booking_form")
        return self.active_booking()

    def _modal_actions(self, perform, path):

        def action(step):
            if step == {"type": "press", "key": "Escape"}:
                # Bootstrap keyboard dismissal is disabled. Sao's own
                # cancellation key listener is scoped to the linked window.
                # Never use another submit control to acquire focus.
                depth = (self.visits.probe("modal") or {}).get("depth")
                for _ in range(5):
                    option = self.gui.script(_READONLY_CLOSE)
                    if not option or option["type"] == "click":
                        if option:
                            path.append("footer")
                            step = option
                        else:
                            focus = self.gui.script(_FOCUS)
                            path.append(focus["state"])
                            for i in range(3):
                                if focus.get("owns") or focus["state"] == "other":
                                    break
                                use_field = not i and focus.get("key")
                                path.append("input" if use_field else "tab")
                                perform(use_field or {"type": "press", "key": "Tab"})
                                time.sleep(0.22)
                                if depth is None or (self.visits.probe("modal") or {}).get("depth") != depth:
                                    raise EpisodeError("queue_patient_focus_changed")
                                focus = self.gui.script(_FOCUS)
                            if not focus.get("owns"):
                                raise EpisodeError("queue_no_focus_" + "_".join(path))
                            path.append("esc")
                        break
                    path.append("wheel")
                    perform(option)
                    perform({"type": "scroll", "dx": 0, "dy": 355})
                    time.sleep(0.32)
                    if depth is None or (self.visits.probe("modal") or {}).get("depth") != depth:
                        raise EpisodeError("queue_patient_window_changed")
                else:
                    raise EpisodeError("queue_patient_footer")
            perform(step)

        return action

    def _linked(self, perform, link, record):
        path = []
        try:
            self.visits._linked(self._modal_actions(perform, path), link, record)
        except EpisodeError as exc:
            if str(exc) == "clinic_gnu_dismiss":
                status = self.gui.script(_FOCUS)
                path.extend([status["state"], "in" if status.get("owns") else "out"])
                raise EpisodeError("queue_close_" + "_".join(path)) from None
            raise

    def _evaluations(self, perform):
        # The all-patient action exposes only a reporting tree. First verify
        # the appointment's own linked PUID before locating the same master.
        form = clinic.wait(lambda: self.visits.probe("form"), "queue_booking_detail")
        patient = {}
        clinic.observe(patient, form["display"], self.locale, "patient")
        if "patient" not in patient:
            link = clinic.wait(
                lambda: self.visits.probe("form").get("link") or self.gui.script(_OPEN_PATIENT),
                "queue_booking_patient",
            )
            self._linked(perform, link, patient)
        # The modal class is cleared before its fading backdrop disappears.
        # Reacquire the visible form, then bind it to the same queue record.
        current = clinic.wait(self.active_booking, "queue_booking_restore")
        if "patient" not in patient or current != self.q["booking"]:
            raise EpisodeError("queue_booking_changed")
        self.visits._menu(perform, "Evaluations")
        time.sleep(0.5)
        if action := self.visits.probe("all"):
            perform(action)
        self.visits._search(perform, 'Code: "' + self.q["prefix"] + '%"')
        rows = clinic.wait(lambda: self.visits.probe("rows"), "queue_encounter_list")
        names = {r["person"] for r in rows}
        if len(names) != 1 or not next(iter(names)):
            raise EpisodeError("queue_report_population")
        name = names.pop()
        index = {r["visit"]: r for r in rows}
        self.visits._menu(perform, "Patients")
        self.visits._search(perform, '"' + name + '"')

        def masters():
            return self.visits.probe("masters", name)

        chosen = _master(clinic.wait(masters, "queue_masters"), patient["patient"], self.locale)
        if not chosen["selected"]:
            perform(chosen["click"])
        clinic.wait(
            lambda: _master(masters() or [], patient["patient"], self.locale, selected=True),
            "queue_master_selection",
        )
        perform(clinic.wait(lambda: self.visits.probe("relate"), "queue_relate"))
        perform(clinic.wait(lambda: self.visits.probe("eval_action"), "queue_related_evaluations"))

        def probe(mode):
            return self.visits.probe("related" if mode == "rows" else mode)

        related = clinic.wait(lambda: probe("rows"), "queue_related_list")
        if not {r["visit"] for r in related} < index.keys() or len(related) < 2:
            raise EpisodeError("queue_related_scope")
        _open([{**r, "action": r["click"]} for r in related], perform, probe)
        return {r["visit"]: index[r["visit"]] for r in related}, patient["patient"]

    def _administrative(self, perform):
        visit = clinic.wait(self.active_visit, "queue_current_visit")
        if not self.gui.script(_BACKLINK):
            perform(clinic.wait(lambda: self.gui.script(_ADMIN), "queue_administrative"))
        try:
            step = clinic.wait(lambda: self.gui.script(_BACKLINK), "queue_appointment_ref")
        except EpisodeError:
            why = self.gui.script(_BACKLINK, "reason")
            if why not in {
                "multi",
                "nocaption",
                "ambiguous",
                "unlinked",
                "noeditor",
                "nogroup",
                "noid",
                "clipped",
            }:
                why = "unstable"
            raise EpisodeError("queue_backlink_" + why) from None
        if "code" in step:
            return step["code"]
        perform(step["open"])

        def related():
            modal = self.visits.probe("modal")
            if not modal or modal["depth"] != 1:
                return None
            keys = _codes(modal["display"])
            if len(keys) > 1:
                raise EpisodeError("queue_ref_ambiguous")
            return next(iter(keys), None)

        key = clinic.wait(related, "queue_linked_id")
        self._modal_actions(perform, [])({"type": "press", "key": "Escape"})
        if clinic.wait(self.active_visit, "queue_returned_visit") != visit:
            raise EpisodeError("queue_link_changed")
        return key

    def read_link(self, perform):
        booking_id = self._booking(perform)
        if not booking_id:
            raise EpisodeError("queue_booking_observation")
        reports, who = self._evaluations(perform)
        seen = set()
        for i in range(len(reports)):
            if i:
                perform(clinic.wait(lambda: self.probe("next"), "queue_next"))

            def arrived():
                code = self.active_visit()
                return code if code in reports and code not in seen else None

            code = clinic.wait(arrived, "queue_encounter_form")
            seen.add(code)
            record = {}
            clinic.observe(record, reports[code]["display"], self.locale, data.VITAL, tree=True)
            clinic.observe(record, self.visits.probe("form")["display"], self.locale, data.VITAL)
            back = self._administrative(perform)
            if back != booking_id:
                continue
            view = self.visits.probe("form")
            clinic.observe(record, view["display"], self.locale, data.VITAL)
            if "patient" not in record:
                link = view.get("link") or self.gui.script(_OPEN_PATIENT)
                if not link:
                    raise EpisodeError("queue_patient_control")
                self._linked(perform, link, record)
            missing = [k for k in ("patient", "day", "time", "done") if k not in record]
            if missing:
                raise EpisodeError("queue_missing_" + "_".join(missing))
            if record["patient"] != who:
                raise EpisodeError("queue_wrong_master")
            current = clinic.wait(self.active_visit, "queue_visit_restore")
            if record["done"] is not False or current != code:
                raise EpisodeError("queue_not_current")
            return dict(
                booking=booking_id,
                queue="checked_in",
                patient=record["patient"],
                visit=code,
                state="open",
                started=record["day"] + " " + record["time"],
                backlink=back,
            )
        raise EpisodeError("queue_no_link")
