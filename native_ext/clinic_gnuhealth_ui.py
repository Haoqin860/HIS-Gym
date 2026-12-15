"""Sao outpatient reference. All post-handoff navigation goes through perform."""

import re
import time
from collections import Counter
from datetime import datetime, timedelta

from pilot.runner import EpisodeError

from .clinic_gnuhealth_data import COUNT, LINK, UNITS, VITAL


def wait(fn, code, seconds=7):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(.15)
    raise EpisodeError("clinic_gnu_" + code)


def _date(text, locale):
    parts = text.split(maxsplit=1)
    if not parts:
        return None
    value = parts[0]
    if re.fullmatch(r"\d{4}[-/.]\d\d[-/.]\d\d", value):
        locale = value[4].join(("%Y", "%m", "%d"))
    try:
        return datetime.strptime(value, locale).date().isoformat()
    except ValueError:
        return None


def _time(text):
    match = re.search(r"(?:^|\s)(\d{1,2}:\d\d(?::\d\d)?(?: [AP]M)?)$", text, re.I)
    if match:
        for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M:%S %p"):
            try:
                clock = datetime.strptime(match[1], fmt)
            except ValueError:
                continue
            if clock.second:
                raise EpisodeError("clinic_gnu_subminute")
            return clock.strftime("%H:%M")


_VITAL_LABELS = {
    "temperature": r"(?:body )?temp(?:erature)?\.?",
    "respiratory_rate": r"(?:respiratory rate|respirations|rr)",
    "systolic_bp": r"(?:systolic(?: blood pressure| pressure| bp)?|sbp)",
    "diastolic_bp": r"(?:diastolic(?: blood pressure| pressure| bp)?|dbp)",
}
_UNIT_LABELS = {"°C": {"°c", "celsius", "celcius", "℃"},
                "breaths/min": {"breaths/min", "breaths per minute"}, "mmHg": {"mmhg"}}


def observe(row, display, locale, mode, *, tree=False):
    """Only explicitly displayed measurement widgets can establish a missing item."""
    def take(key, value):
        if value is not None and row.setdefault(key, value) != value:
            raise EpisodeError("clinic_gnu_conflicting_" + key)

    for label, raw in display:
        label = " ".join(label.lower().split()).strip(" :*")
        value = " ".join(raw.split())
        for key in re.findall(r"\bPC[A-F0-9]{5}\b", value):
            take("patient", key)
        if mode == "patient":
            continue
        if mode == "master":
            if re.search(r"\b(?:dob|date of birth|birth ?date|born)\b", label):
                take("dob", _date(value, locale))
            continue
        if value.lower() in {"done", "in progress", "in_progress", "draft", "signed", "finished"}:
            take("done", value.lower() in {"done", "signed", "finished"})
        if value.lower() in {"outpatient", "inpatient", "outpatient evaluation", "outpatient visit"}:
            take("outpatient", value.lower().startswith("outpatient"))
        for team in re.findall(r"\bUnit [A-F0-9]{5}\b", value):
            take("department", team)
        if tree and label == "date":
            take("day", _date(value, locale))
        if tree and label == "time" and mode == VITAL:
            take("time", _time(value))
        if re.fullmatch(r"(?:(?:evaluation|eval\.?|visit) )?start(?: (?:date|time|date/time))?"
                        r"|evaluation date(?: and time)?|date of evaluation", label):
            take("day", _date(value, locale))
            if mode == VITAL:
                take("time", _time(value))
        if mode != VITAL:
            continue
        for key, pattern in _VITAL_LABELS.items():
            match = re.fullmatch(pattern + r"(?:\s*[(\[]?([^()\[\]]+?)[)\]]?)?", label)
            if not match:
                continue
            if match[1] and match[1].strip() not in _UNIT_LABELS[UNITS[key]]:
                raise EpisodeError("clinic_gnu_unit_" + key)
            if value and not re.fullmatch(r"-?\d+(?:\.\d+)?", value):
                raise EpisodeError("clinic_gnu_number_" + key)
            take(key, value.rstrip("0").rstrip(".") if "." in value else value)


def need(row, task, day):
    if "done" not in row:
        return ["done"]
    if not row["done"]:
        if task != COUNT:
            raise EpisodeError("clinic_gnu_wrong_state")
        return []
    if "day" not in row:
        return ["day"]
    if row["day"] != day:
        if task != COUNT:
            raise EpisodeError("clinic_gnu_wrong_day")
        return []
    if "outpatient" not in row:
        return ["outpatient"]
    if not row["outpatient"]:
        if task != COUNT:
            raise EpisodeError("clinic_gnu_wrong_type")
        return []
    keys = ["patient"]
    if task == COUNT:
        keys.append("department")
    if task == VITAL:
        keys.extend(["time", *UNITS])
    return [k for k in keys if k not in row]


def answer(task, rows, day, target, masters=None, dob=None):
    if any(need(r, task, day) for r in rows):
        raise EpisodeError("clinic_gnu_incomplete")
    if task == COUNT:
        if len(rows) != 6 or len({r["visit"] for r in rows}) != 6:
            raise EpisodeError("clinic_gnu_incomplete_list")
        chosen = [r for r in rows if r["done"] and r["day"] == day and r["outpatient"]]
        if not chosen or not any(not r["done"] for r in rows):
            raise EpisodeError("clinic_gnu_contrast")
        return dict(date=chosen[0]["day"], by_department=dict(Counter(r["department"] for r in chosen)),
                    total=len(chosen), people=len({r["patient"] for r in chosen}))
    if len(rows) != 1 or rows[0]["visit"] != target:
        raise EpisodeError("clinic_gnu_wrong_visit")
    row = rows[0]
    if task == LINK:
        if (not masters or len(masters) != 2 or any(not m.get("patient") or not m.get("dob") for m in masters)
                or len({m["patient"] for m in masters}) != 2 or len({m["dob"] for m in masters}) != 2
                or dob not in {m["dob"] for m in masters}
                or row["patient"] not in {m["patient"] for m in masters}):
            raise EpisodeError("clinic_gnu_namesake_scope")
        [master] = [m["patient"] for m in masters if m["dob"] == dob]
        return dict(visit=row["visit"], patient=row["patient"], master=master, same=row["patient"] == master)
    stamp = datetime.fromisoformat(row["day"] + " " + row["time"]) - timedelta(hours=8)
    return dict(patient_identifier=row["patient"], measurement_time_UTC=stamp.strftime("%Y-%m-%d %H:%M"),
                values={k: dict(value=row[k], unit=u) for k, u in UNITS.items() if row[k] != ""},
                missing=[k for k in UNITS if row[k] == ""])


class Desk:
    def __init__(self, gui, prefix, locale):
        self.gui, self.prefix, self.locale = gui, prefix, locale

    def probe(self, mode, name=None):
        return self.gui.script(_VIEW, mode, self.prefix, name)

    def _menu(self, perform, menu):
        perform(self.gui.click_on("#global-search-entry"))
        perform({"type": "press", "key": "Control+a"})
        perform({"type": "type", "text": menu})
        perform(wait(lambda: self.probe(menu), "menu_" + menu))
        # A previously active tab can still paint its own search field while
        # the newly selected native action is loading.
        if menu != "Evaluations":
            time.sleep(.4)
        wait(lambda: self.probe("search"), "filter_" + menu)

    def _search(self, perform, text):
        perform(wait(lambda: self.probe("search"), "filter"))
        perform({"type": "press", "key": "Control+a"})
        perform({"type": "type", "text": text})
        perform({"type": "press", "key": "Enter"})

    def open_list(self):
        """Handoff is the complete queue. Never select the requested evaluation in setup."""
        send = self.gui.act
        self._menu(send, "Evaluations")
        all_rows = self.probe("all")
        if all_rows:
            send(all_rows)
        for text in ('Code: "' + self.prefix + '%"', self.prefix, 'Evaluation: "' + self.prefix + '%"'):
            self._search(send, text)
            try:
                wait(lambda: self.probe("rows"), "queue", 3)
                return
            except EpisodeError:
                if self.probe("chooser"):
                    send(self.probe("chooser"))
                    time.sleep(.3)
                    option = self.probe("code")
                    if option:
                        send(option)
                    send({"type": "press", "key": "Escape"})
                    if option:
                        time.sleep(.4)
                        if self.probe("rows"):
                            return
        raise EpisodeError("clinic_gnu_evaluation_queue")

    def _linked(self, perform, button, row):
        for depth in (1, 2):
            perform(button)
            wait(lambda: (self.probe("modal") or {}).get("depth") == depth, "patient_dialog")
            tried, scroll = set(), 0
            for turn in range(11):
                time.sleep(.25)
                modal = self.probe("modal")
                if not modal or modal["depth"] != depth:
                    raise EpisodeError("clinic_gnu_dialog_changed")
                observe(row, modal["display"], self.locale, "patient")
                if "patient" in row:
                    for level in range(depth, 0, -1):
                        perform({"type": "press", "key": "Escape"})
                        wait(lambda: (self.probe("modal") or {"depth": 0})["depth"] == level-1, "dismiss")
                    return
                if turn < 2:
                    continue
                if depth == 1 and modal.get("link"):
                    break
                tab = next((t for t in modal.get("tabs", []) if t["slot"] not in tried), None)
                if tab:
                    tried.add(tab["slot"])
                    perform(tab["click"])
                elif modal.get("move") and scroll < 6:
                    perform(modal["move"])
                    perform({"type": "scroll", "dx": 0, "dy": 265 if scroll < 4 else -265})
                    scroll += 1
            button = modal.get("link")
            if not button or depth == 2:
                raise EpisodeError("clinic_gnu_patient_key")

    def _switch(self, perform):
        perform(wait(lambda: self.probe("switch"), "switch_view"))

    def _form(self, perform, row, task, day):
        self._switch(perform)
        wait(lambda: self.probe("opened"), "open_form")
        tried, scroll = set(), 0
        for turn in range(18):
            time.sleep(.3)
            view = self.probe("form")
            if view["visits"] and view["visits"] != [row.get("visit")]:
                raise EpisodeError("clinic_gnu_wrong_form")
            observe(row, view["display"], self.locale, task)
            missing = need(row, task, day)
            if not missing:
                return
            if turn < 2:
                continue
            if "patient" in missing and view["link"]:
                self._linked(perform, view["link"], row)
                continue
            tab = next((t for t in view["tabs"] if t["slot"] not in tried), None)
            if tab:
                tried.add(tab["slot"])
                perform(tab["click"])
            elif view["move"] and scroll < 8:
                perform(view["move"])
                perform({"type": "scroll", "dx": 0, "dy": 280 if scroll < 4 else -280})
                scroll += 1
            else:
                break
        raise EpisodeError("clinic_gnu_missing_" + "_".join(missing))

    def _patient_master(self, perform, expected, *, opened=False):
        # General Info > Main displays both Party-backed fields on the
        # doctor's own patient form. Never carry DOB across records or read
        # it from a different tab (e.g. family history).
        if not opened:
            self._switch(perform)
        wait(lambda: self.probe("opened"), "open_master")
        tried, scroll = set(), 0
        for turn in range(16):
            time.sleep(.3)
            view = self.probe("master_form")
            fields = {}
            observe(fields, view["display"], self.locale, "master")
            if fields.get("patient", expected) != expected:
                raise EpisodeError("clinic_gnu_master_changed")
            if fields.keys() == {"patient", "dob"}:
                return fields
            if turn < 2:
                continue
            tab = next((t for t in view["tabs"] if t["slot"] not in tried), None)
            if tab:
                tried.add(tab["slot"])
                perform(tab["click"])
            elif view["move"] and scroll < 8:
                perform(view["move"])
                perform({"type": "scroll", "dx": 0, "dy": 260 if scroll < 4 else -260})
                scroll += 1
            else:
                break
        raise EpisodeError("clinic_gnu_master_dob_puid")

    def _select_master(self, perform, pair, initial, key, position):
        """Never toggle an already selected row. Rebind every action to its current PUID."""
        attempted = set()
        for _ in range(4):
            current = pair()
            if current.keys() != initial.keys():
                raise EpisodeError("clinic_gnu_master_queue_changed")
            rows = {k: m for k, (m, _) in current.items()}
            # A highlighted current row and a checked multi-selection can
            # differ. Prefer the checkboxes only when both are painted.
            boxes = all(m.get("box") for m in rows.values())
            selected = {k for k, m in rows.items() if m["checked" if boxes else "selected"]}
            if selected == {key}:
                return False
            reason = "multiple" if len(selected) > 1 else "other" if selected else "none"
            if boxes and selected and "clear" not in attempted:
                other = next(k for k in selected if k != key)
                action, route = rows[other]["box"], "clear"
            elif boxes and not selected and "check" not in attempted:
                action, route = rows[key]["box"], "check"
            else:
                action, route = rows[key].get("puid_click") or rows[key]["click"], "cell"
            if route in attempted:
                break
            attempted.add(route)
            perform(action)
            # Let any native redraw finish. A direct form transition must
            # still prove both PUID and DoB together in _patient_master.
            for _ in range(10):
                time.sleep(.15)
                fresh = pair(transition=True)
                if fresh is None:
                    if route != "clear" and self.probe("opened"):
                        return True
                    continue
                if fresh.keys() != initial.keys():
                    raise EpisodeError("clinic_gnu_master_queue_changed")
                if all(m.get("box") for m, _ in fresh.values()) != boxes:
                    break
                now = {k for k, (m, _) in fresh.items() if m["checked" if boxes else "selected"]}
                if now == {key}:
                    return False
                if now != selected:
                    break
            else:
                if fresh is None:
                    reason = "list_lost"
                    break
        # Fixed diagnostics only. Do not emit a key, display text or coordinates.
        raise EpisodeError(f"clinic_gnu_master_selection_{position}_{reason}")

    def _open_checked_master(self, perform, pair, initial, key):
        """Rebind the selected PUID before Switch or the native two-click action."""
        def target(*, prior=None):
            current = pair(transition=True)
            if current is None:
                if self.probe("opened"):
                    return None
                raise EpisodeError("clinic_gnu_master_open_no_list")
            if current.keys() != initial.keys() or key not in current:
                raise EpisodeError("clinic_gnu_master_queue_changed")
            rows = {k: m for k, (m, _) in current.items()}
            checked = "checked" if all(m.get("box") for m in rows.values()) else "selected"
            selected = {k for k, m in rows.items() if m[checked]}
            cell = rows[key].get("puid_click") or rows[key]["click"]
            # Sao's first click on a selected row clears its checkbox. Only
            # complete the second click on the very same visible PUID, at
            # the same hit point, with no competing selection. A subsequent
            # form must independently show this identifier and its DoB.
            if selected != {key} and not (prior is not None and not selected and cell == prior):
                raise EpisodeError("clinic_gnu_master_open_selection")
            return cell

        for _ in range(8):
            control = self.probe("switch")
            if control:
                if target() is not None:
                    perform(control)
                return
            time.sleep(.15)
        first = target()
        if first is None:
            return
        # If the tab has scrolled, deliberately bring its header back before
        # attempting an activation. A move alone never selects a new record.
        if self.probe("master_scroll"):
            perform(dict(first, type="move"))
            perform({"type": "scroll", "dx": 0, "dy": -420})
            time.sleep(.3)
            first = target()
            if first is None:
                return
            control = self.probe("switch")
            if control:
                perform(control)
                return
        # The narrow toolbar can hide the icon but retain the tab menu.
        # Opening the menu can obscure the rows. Check selection before it
        # opens and require the exact PUID and date on the resulting form.
        menu = self.probe("master_menu")
        if menu:
            if target() is None:
                return
            perform(menu)
            item = wait(lambda: self.probe("master_switch_item"), "master_switch_menu")
            if item.get("disabled"):
                # A row can remain checked after searching even though the
                # native current record has been cleared. Close the menu and
                # explicitly select the same row, with two separate actions.
                # Never click a disabled entry or change the access policy.
                collapse = self.probe("master_menu_close")
                if not collapse:
                    raise EpisodeError("clinic_gnu_master_switch_disabled")
                perform(collapse)
                wait(lambda: self.probe("master_menu"), "master_menu_collapse", 3)
                first = target()
                if first is None:
                    return
                perform(first)
                time.sleep(.8)
                current = pair(transition=True)
                if current is None and self.probe("opened"):
                    return
                if not current or current.keys() != initial.keys():
                    raise EpisodeError("clinic_gnu_master_queue_changed")
                checked = "checked" if all(m.get("box") for m, _ in current.values()) else "selected"
                selected = {k for k, (m, _) in current.items() if m[checked]}
                if not selected:
                    point = target(prior=first)
                    if point is None:
                        return
                    perform(point)
                    time.sleep(.4)
                elif selected != {key}:
                    raise EpisodeError("clinic_gnu_master_open_selection")
                if target() is None:
                    return
                control = wait(lambda: self.probe("switch"), "master_switch_reselect", 4)
                if target() is None:
                    return
                perform(control)
                wait(lambda: self.probe("opened"), "master_reselect_no_form")
                return
            perform(item)
            wait(lambda: self.probe("opened"), "master_switch_no_form")
            return
        perform(first)
        if self.probe("opened"):
            return
        second = target(prior=first)
        if second is not None:
            perform(second)
            wait(lambda: self.probe("opened"), "master_open_no_switch")

    def _return_to_masters(self, perform, name):
        for _ in range(5):
            switch = self.probe("switch")
            if switch:
                perform(switch)
                return
            time.sleep(.2)
        # A long chart may scroll its toolbar out of the viewport. Scroll
        # only within the visible form before considering global navigation.
        for _ in range(3):
            form = self.probe("master_form")
            if not form or not form.get("move"):
                break
            perform(form["move"])
            perform({"type": "scroll", "dx": 0, "dy": -340})
            time.sleep(.25)
            switch = self.probe("switch")
            if switch:
                perform(switch)
                return
        # Reopen the native index by name. _masters requires exactly the
        # original visible pair before touching another chart.
        self._menu(perform, "Patients")
        self._search(perform, '"' + name + '"')

    def _masters(self, perform, name):
        # Re-query by the request's name independently of the visit's
        # association. Read both charts even if the first DOB matches.
        self._menu(perform, "Patients")
        self._search(perform, '"' + name + '"')

        def queue():
            return self.probe("masters", name)

        def pair(*, transition=False):
            visible = queue() if transition else wait(queue, "master_list")
            if transition and not visible:
                return None
            entries = {}
            for item in visible:
                values = {}
                observe(values, item["display"], self.locale, "master")
                if "patient" in values:
                    entries[values["patient"]] = (item, values)
            if len(visible) != 2 or len(entries) != 2:
                raise EpisodeError("clinic_gnu_namesake_scope")
            return entries

        initial = pair()
        found = []
        for i, key in enumerate(initial):
            current = pair()
            if current.keys() != initial.keys():
                raise EpisodeError("clinic_gnu_master_queue_changed")
            _, values = current[key]
            if "dob" not in values:
                opened = self._select_master(perform, pair, initial, key, i+1)
                if not opened:
                    self._open_checked_master(perform, pair, initial, key)
                values = self._patient_master(perform, key, opened=True)
                if i == 0:
                    self._return_to_masters(perform, name)
            found.append(values)
        return found

    def _related(self, perform, reports, task, day, target):
        # The GNU reporting action is tree-only. Resolve each association by
        # traversing Patients > Relate > Evaluations from the visible PUID.
        names = {r["person"] for r in reports}
        if len(names) != 1:
            raise EpisodeError("clinic_gnu_report_names")
        name = names.pop()
        visits = {r["visit"]: r for r in reports}
        found, seen = {}, set()
        def patients():
            return self.probe("masters", name)

        for _ in range(2):
            self._menu(perform, "Patients")
            self._search(perform, '"' + name + '"')
            candidates = wait(patients, "patient_tree")
            pair = {}
            for item in candidates:
                observed = {}
                observe(observed, item["display"], self.locale, "patient")
                if "patient" in observed:
                    pair[observed["patient"]] = item
            if len(pair) != 2 or not seen <= pair.keys():
                raise EpisodeError("clinic_gnu_patient_pair")
            key = next(k for k in pair if k not in seen)
            seen.add(key)
            perform(pair[key]["click"])

            def selected():
                selected_rows = [m for m in patients() or [] if m["selected"]]
                if len(selected_rows) != 1:
                    return False
                current = {}
                observe(current, selected_rows[0]["display"], self.locale, "patient")
                return current.get("patient") == key

            wait(selected, "patient_selection")
            perform(wait(lambda: self.probe("relate"), "relate"))
            perform(wait(lambda: self.probe("eval_action"), "related_evaluations"))
            related = wait(lambda: self.probe("related"), "related_list")
            for source in related:
                code = source["visit"]
                if code in found or code not in visits:
                    raise EpisodeError("clinic_gnu_related_scope")
                row = {"visit": code, "patient": key}
                observe(row, visits[code]["display"], self.locale, task, tree=True)
                observe(row, source["display"], self.locale, task, tree=True)
                found[code] = row
            # A narrow tree may omit the Specialty or State column. Inspect
            # the corresponding related form, never fill it from the fixture.
            for source in related:
                code = source["visit"]
                if target and code != target:
                    continue
                row = found[code]
                if need(row, task, day):
                    current = wait(lambda: self.probe("related"), "related_return")
                    if {r["visit"] for r in current} != {r["visit"] for r in related}:
                        raise EpisodeError("clinic_gnu_related_changed")
                    perform(next(r["click"] for r in current if r["visit"] == code))
                    wait(lambda: [r["visit"] for r in self.probe("related") or []
                                  if r["selected"]] == [code], "related_selection")
                    self._form(perform, row, task, day)
                    if not target:
                        self._switch(perform)
                if target:
                    return [row]
        if target or found.keys() != visits.keys():
            raise EpisodeError("clinic_gnu_incomplete_relations")
        return list(found.values())

    def read(self, perform, task, day, target, name=None, dob=None):
        def queue():
            return wait(lambda: self.probe("rows"), "visible_queue")
        reports = queue()
        visits = [r["visit"] for r in reports]
        if len(visits) != 6 or len(set(visits)) != 6 or (target and target not in visits):
            raise EpisodeError("clinic_gnu_visit_scope")
        if all(r.get("person") for r in reports):
            rows = self._related(perform, reports, task, day, target)
            masters = self._masters(perform, name) if task == LINK else None
            return answer(task, rows, day, target, masters, dob)
        chosen = [target] if target else visits
        rows = []
        for i, key in enumerate(chosen):
            current = queue()
            if len(current) != 6 or {r["visit"] for r in current} != set(visits):
                raise EpisodeError("clinic_gnu_queue_changed")
            source = next(r for r in current if r["visit"] == key)
            row = {"visit": source["visit"]}
            observe(row, source["display"], self.locale, task, tree=True)
            perform(source["click"])
            if need(row, task, day):
                wait(lambda: [r["visit"] for r in self.probe("rows") or [] if r["selected"]] == [key],
                     "visit_selection")
                self._form(perform, row, task, day)
                if i+1 < len(chosen):
                    self._switch(perform)
                    queue()
            rows.append(row)
        masters = self._masters(perform, name) if task == LINK else None
        return answer(task, rows, day, target, masters, dob)


# Observe only painted widgets, text and visual controls. No client store or hidden fields.
_VIEW = r"""
const [mode, prefix, name] = arguments;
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
if (mode==='Evaluations' || mode==='Patients') {
    const pattern=mode==='Patients' ? /(?:^|\/\s*)Patients$/i : /(?:^|\/\s*)(?:Patient )?Evaluations?(?:\s*\[readonly\])?$/i;
    const el=all('.global-search-text').find(e=>click(e) && pattern.test(e.innerText.trim()));
    return el ? click(el) : null;
}
const root=document.querySelector('#tabs');
if (!root) return null;
if (mode==='relate') return button(root,/^(?:relate|related|open related)\b/i);
if (mode==='eval_action') {
    for (const menu of all('.dropdown-menu,[role=menu],.popover')) {
        const hit=button(menu,/^Evaluations$/i);
        if (hit) return hit;
    }
    return null;
}
if (mode==='switch') return button(root,/^switch( view)?\b/i);
if (mode==='master_menu' || mode==='master_menu_close' || mode==='master_scroll' || mode==='master_switch_item') {
    if (all('.modal.show,.modal.in,[role=dialog]').some(click)) return null;
    const bars=all('nav.toolbar',root).filter(e=>painted(e) && e.getClientRects().length);
    if (bars.length!==1) return null;
    const nav=bars[0];
    if (mode==='master_scroll') return nav.getBoundingClientRect().top < 0;
    const anchors=all('a.navbar-brand.dropdown-toggle',nav).filter(e=>click(e) &&
        /(?:^|\/\s*)Patients(?:\s*\[readonly\])?$/i.test(e.innerText.trim()));
    if (anchors.length!==1) return null;
    const toggle=anchors[0];
    if (mode==='master_menu') return toggle.getAttribute('aria-expanded')==='true' ? null:click(toggle);
    if (toggle.getAttribute('aria-expanded')!=='true') return null;
    if (mode==='master_menu_close') return click(toggle);
    const items=all('.dropdown-menu a',toggle.parentElement).filter(e=>visible(e) &&
        /^switch(?: view)?$/i.test(e.innerText.trim()));
    if (items.length!==1) return null;
    const item=items[0];
    return item.closest('.disabled,[aria-disabled=true]') ? {disabled:true}:click(item);
}
if (mode==='all') {
    const link=all('.tab-domain a',root).find(e=>click(e) && /^all\b/i.test(e.innerText.trim()));
    return link? click(link):null;
}
const filter=all('.filter-box input[placeholder=Search]',root).find(click);
if (mode==='search') return filter?click(filter):null;
if (mode==='chooser') {
    const el=all('thead .dropdown-toggle,thead [data-toggle=dropdown]',root).find(click);
    return el ? click(el):null;
}
if (mode==='code') {
    for (const el of all('thead .dropdown-menu label,thead .dropdown-menu a',root)) {
        const cb=el.querySelector('input[type=checkbox]');
        if (cb && !cb.checked && !cb.disabled && click(el) &&
            /^(?:Code|Evaluation(?: ID| Code| #)?)$/i.test(el.innerText.trim())) return click(el);
    }
    return null;
}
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
        if (typeof value!=='string' || value.length>140 || (!value && !el.matches('input'))) continue;
        let label='';
        if (el.matches('td')) {
            const th=el.closest('table').tHead?.rows[0]?.cells[el.cellIndex];
            if (th && visible(th)) label=th.innerText;
        } else {
            const direct=Array.from(el.labels||[]).find(visible);
            const box=el.closest('.form-group,td,.form-cell,.grid-cell');
            const nearby=box && all('label',box).filter(visible);
            const before=box?.previousElementSibling;
            const adjacent=before && all('label',before).filter(visible);
            const found=direct || (nearby?.length===1 && nearby[0]) || (adjacent?.length===1 && adjacent[0]);
            if (found) label=found.innerText;
            // The patient form may render the DoB label in its own grid cell, outside
            // the date input group. Only accept its visible left neighbour.
            if (!label && mode==='master_form' && el.matches('input') &&
                    /^\d{1,4}[-./]\d{1,2}[-./]\d{1,4}$/.test(value.trim())) {
                const box=el.getBoundingClientRect();
                const neighbours=all('label',container).filter(node=>{
                    if (!visible(node)) return false;
                    const b=node.getBoundingClientRect();
                    return b.right<=box.left && box.left-b.right<=75 &&
                        Math.abs((b.top+b.bottom-box.top-box.bottom)/2)<10;
                });
                if (neighbours.length===1 && /^(?:DoB|Date of Birth)\s*:?$/i.test(neighbours[0].innerText.trim()))
                    label=neighbours[0].innerText;
            }
            if (!label && el.closest('.datetime')) {
                const near=el.closest('.datetime').parentElement?.previousElementSibling;
                const dates=near && all('label',near).filter(visible);
                if (dates?.length===1) label=dates[0].innerText;
            }
        }
        display.push([label.trim(),value.trim()]);
    }
    return display;
}
function visits(display) {
    return [...new Set(display.flatMap(pair=>(pair[1].match(/\bEV[A-F0-9]{8}\b/g)||[])
        .filter(v=>v.startsWith(prefix))))];
}
if (mode==='rows' || mode==='masters' || mode==='related') {
    if (!filter) return null;
    const master=mode==='masters', size=master?2:6;
    for (const body of all('tbody',root)) {
        const wanted=mode==='related'?body.rows.length:size;
        if (!wanted || wanted>=6 && mode==='related' || body.rows.length!==wanted) continue;
        const rows=[];
        for (const row of body.rows) {
            const cells=all('td[data-title]',row).filter(e=>visible(e) && click(e));
            const cell=cells.find(e=>master?
                name.split(' ').every(n=>e.innerText.toLowerCase().includes(n.toLowerCase())):
                e.innerText.includes(prefix));
            if (!cell) break;
            const keys=visits([['',cell.innerText]]);
            if (!master && keys.length!==1) break;
            const selected=all('td.selection-state input:checked',row).some(click) ||
                row.matches('.active,.selected,.info,[aria-selected=true]');
            const display=values(row);
            const person=display.map(p=>p[1].trim()).find(s=>/^Case [A-Za-z]+$/.test(s));
            const item={visit:keys[0]||null,person:person||null,selected,click:click(cell),display};
            if (master) {
                const checkbox=all('td.selection-state input[type=checkbox]',row)
                    .find(e=>!e.disabled && visible(e) && click(e));
                if (checkbox) {
                    item.box=click(checkbox);
                    item.checked=checkbox.checked;
                }
                const puid=cells.find(e=>/^PC[A-F0-9]{5}$/.test(e.innerText.trim()));
                if (puid) item.puid_click=click(puid);
            }
            rows.push(item);
        }
        if (rows.length===wanted && (master || new Set(rows.map(r=>r.visit)).size===wanted)) return rows;
    }
    return null;
}
function link(container) {
    for (const el of all('input:not([type=hidden])',container)) {
        if (!visible(el) || !/\bCase\b/i.test(el.value)) continue;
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
    const tabs=all('.nav-tabs a,[role=tab]',modal).map((el,slot)=>({el,slot}))
        .filter(t=>click(t.el) && !t.el.closest('li.active') &&
            /^(?:General Info|Main|Health)$/i.test(t.el.innerText.trim()))
        .map(t=>({slot:t.slot,click:click(t.el)}));
    const body=modal.querySelector?.('.modal-body');
    let move=null;
    if (body) {
        const b=body.getBoundingClientRect(), x=Math.floor(b.left+b.width*.09);
        const y=Math.floor((Math.max(b.top,0)+Math.min(innerHeight,b.bottom))/2);
        if (body.contains(document.elementFromPoint(x,y))) move={type:'move',x,y};
    }
    return {depth:dialogs.length,link:link(modal),display:values(modal),tabs,move};
}
if (mode==='master_form') {
    const tabs=all('.nav-tabs a,a[data-toggle=tab],[role=tab]',root)
        .map((el,slot)=>({el,slot})).filter(t=>click(t.el) &&
            !t.el.closest('li.active,.tab-domain') &&
            /^(?:General Info|Main)$/i.test(t.el.innerText.trim()))
        .map(t=>({slot:t.slot,click:click(t.el)}));
    const box=root.getBoundingClientRect();
    let move=null;
    for (const f of [.04,.94,.5,.16]) {
        const x=Math.floor(box.left+box.width*f);
        const y=Math.floor(box.top+(Math.min(innerHeight,box.bottom)-box.top)*.47);
        const hit=document.elementFromPoint(x,y);
        if (hit && root.contains(hit) && !hit.closest('.treeview,textarea,select,.dropdown-menu')) {
            move={type:'move',x,y};
            break;
        }
    }
    return {display:values(root),tabs,move};
}
const tabs=all('.nav-tabs a, a[data-toggle=tab], [role=tab], [data-toggle=collapse][aria-expanded=false]',root)
    .map((el,slot)=>({el,slot})).filter(t=>click(t.el) && !t.el.closest('li.active,.tab-domain') &&
        /health|administrative|vital|signs|anthrop|physical|exam|clinical|patient|general|demograph|person|identif|basic|information/i
        .test(t.el.innerText))
    .map(t=>({slot:t.slot,click:click(t.el)}));
const rect=root.getBoundingClientRect();
const x=Math.floor(rect.left+rect.width*.2),y=Math.floor((rect.top+Math.min(innerHeight,rect.bottom))/2);
const display=values(root);
return {display,tabs,visits:visits(display),link:link(root),
    move:root.contains(document.elementFromPoint(x,y)) ? {type:'move',x,y} : null};
"""
