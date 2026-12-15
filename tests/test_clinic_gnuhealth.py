"""Offline controls. No site dump, native process, model or external API."""

import json
import os
import re
import shutil
import subprocess
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from hisgym.vitals import assess, check_reference

try:
    from pilot.runner import EpisodeError, InvalidAction

    from native_ext import clinic_gnuhealth as gh
    from native_ext import clinic_gnuhealth_data as data
    from native_ext import clinic_gnuhealth_server as server
    from native_ext import clinic_gnuhealth_ui as ui
except ModuleNotFoundError as exc:
    if exc.name != "pilot":
        raise
    raise unittest.SkipTest("Requires pinned native worker") from None


CLICK = dict(type="click", x=30, y=90)


def reader(task=gh.LINK, profile=1):
    return gh.Reader(Path(), Path(), task, profile)


def projection(profile):
    rows = data.inputs(profile)
    masters, teams = {}, {}
    for i, r in enumerate(rows):
        k = len(masters)
        master = masters.setdefault(r["patient"], dict(id=100+k, pid=30+k, code=r["patient"], puid=r["patient"], dob=r["dob"]))
        r.update(puid=r["patient"], id=7+i, pid=master["pid"], party=master["id"],
                 sid=teams.setdefault(r["department"], 60+len(teams)), valid=True, included=i < 3)
    return dict(visits=rows, masters=list(masters.values())[::-1])


def display(profile=1):
    raw = projection(profile)
    visits = []
    for i, r in enumerate(raw["visits"]):
        local = datetime.fromisoformat(r["stamp"]) + timedelta(hours=8)
        values = [("End", (local + timedelta(minutes=20)).isoformat(" ")),
                  ("Start", local.strftime("%m/%d/%Y %I:%M:%S %p")),
                  ("State", r["state"].replace("_", " ").title()), ("Type", "Outpatient"),
                  ("Patient", r["name"] + " [" + r["patient"] + "]"),
                  ("Specialty", r["department"]), ("Temperature (°C)", r["temperature"]),
                  ("RR", r["respiratory_rate"]), ("Systolic", r["systolic_bp"]),
                  ("Diastolic (mmHg)", r["diastolic_bp"] or "")]
        visits.append(dict(visit=r["visit"], selected=i == 0, display=values, click=CLICK))
    masters = [dict(display=[("PUID", m["puid"]), ("Date of Birth", m["dob"])], click=CLICK)
               for m in raw["masters"]]
    return visits[::-1], masters


def desktop(r, rows, masters):
    desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
    desk.gui.click_on.return_value = CLICK
    desk.probe = Mock(side_effect=lambda mode, name=None: {
        "rows": rows, "masters": masters, "Patients": CLICK, "search": CLICK,
    }[mode])
    return desk


class ClinicTest(unittest.TestCase):
    @patch.object(ui.time, "sleep", new=lambda _: None)
    def test_all_profiles_and_contracts(self):
        pins, outcomes = set(), set()
        for n in range(1, 7):
            for task in gh.TASKS:
                r = reader(task, n)
                pins.add(r.pin)
                self.assertEqual(r.roles, ("doctor",))
                self.assertEqual(gh.role_for(task), r.roles[0])
                r._sql = Mock(return_value=json.dumps(projection(n)))
                reference, _ = r._records()
                rows, masters = display(n)
                r.desk, r.screen = desktop(r, rows, masters), (1200, 800)
                r._sql.reset_mock()
                actions = []
                with patch.object(data, "inputs", side_effect=AssertionError("No seed oracle")):
                    seen = r.reference(actions.append)
                    prompt = r.instruction()
                r._sql.assert_not_called()
                self.assertEqual(seen, reference)
                self.assertIn("JSON", prompt)
                self.assertIn(r.day, prompt)
                self.assertIn("医生", prompt)
                for record in projection(n)["visits"]:
                    self.assertNotIn(record["patient"], prompt)
                    self.assertNotIn(record["department"], prompt)
                    if record["visit"] != r.target:
                        self.assertNotIn(record["visit"], prompt)
                if task == gh.LINK:
                    self.assertIn(dict(type="type", text="Patients"), actions)
                    self.assertNotIn("Parties", prompt)
                    self.assertIn("DoB", prompt)
                    self.assertIn(dict(type="type", text='"' + r.name + '"'), actions)
                    self.assertEqual(seen["same"], seen["patient"] == seen["master"])
                    outcomes.add(seen["same"])
                elif task == gh.COUNT:
                    self.assertEqual(len(actions), 6)
                    self.assertEqual((seen["people"], seen["total"]), (2, 3))
                    self.assertEqual(sorted(seen["by_department"].values()), [1, 2])
                else:
                    check_reference(seen, scale=gh.SCALE)
                    self.assertEqual(seen["values"]["respiratory_rate"]["value"], "0")
                    self.assertEqual(seen["missing"], ["diastolic_bp"])
                    self.assertNotEqual(seen["measurement_time_UTC"][:10], r.day)
        self.assertEqual(len(pins), 6)
        self.assertEqual(outcomes, {True, False})


    def test_puid_same_as_code_checked_at_both_ends(self):
        r = reader()
        self.assertIn("PUID", r.instruction())
        r._sql = Mock(return_value="t|t|t|t")
        r._seed()
        precheck, seed = [c.args[0] for c in r._sql.call_args_list]
        self.assertIn("OR ref IN", precheck)
        self.assertIn("party_party(code,ref,name", seed)
        self.assertIn("SELECT DISTINCT patient,patient,name", seed)
        self.assertEqual(data.projection(r.prefix, r.day, r.name).count("a.ref AS puid"), 2)
        for group in ("visits", "masters"):
            for wrong in ("wrong", None):
                raw = projection(1)
                raw[group][0]["puid"] = wrong
                with self.assertRaisesRegex(ValueError, "puid"):
                    data.gold(gh.LINK, 1, raw)

    @patch.object(ui.time, "sleep")
    def test_open_second_modal_or_scroll_to_visible_puid(self, _):
        key = projection(1)["masters"][0]["puid"]
        for nested in (True, False):
            desk = ui.Desk(Mock(), "", "%m/%d/%Y")
            actions, observed = [], {}
            def probe(mode):
                self.assertEqual(mode, "modal")
                depth = sum(a["type"] == "click" for a in actions) - sum(
                    a["type"] == "press" for a in actions)
                shown = depth == 2 if nested else actions[-1]["type"] == "scroll"
                return dict(depth=depth, display=[("PUID", key)] if shown else [],
                            tabs=[],
                            move=dict(type="move", x=50, y=300), link=CLICK if nested else None)
            desk.probe = probe
            desk._linked(actions.append, CLICK, observed)
            self.assertEqual(observed["patient"], key)
            self.assertEqual(sum(a["type"] == "press" for a in actions), 2 if nested else 1)
            self.assertEqual(any(a["type"] == "scroll" for a in actions), not nested)

    @patch.object(ui.time, "sleep")
    def test_readonly_tree_related_patients_by_puid(self, _):
        for task in gh.TASKS:
            r = reader(task)
            rows, masters = display()
            people = projection(1)["masters"]
            links = {}
            for item in rows:
                fields = item["display"]
                key = fields[4][1].split("[")[1][:-1]
                links.setdefault(key, []).append(item)
                item["person"] = r.name
                date, clock = fields[1][1].split(" ", 1)
                item["display"] = [("Patient", r.name), ("Date", date), ("Time", clock),
                                   fields[2], fields[3], fields[5]]
            desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
            desk.gui.click_on.return_value = CLICK
            actions = []
            def probe(mode, name=None):
                index = sum(a.get("text") == "Patients" for a in actions)-1
                if mode == "masters" and index == 2:
                    return masters
                if mode == "masters":
                    return [dict(click=CLICK, selected=i == index, display=[("PUID", m["puid"])])
                            for i, m in enumerate(people)]
                if mode == "related":
                    return links[people[index]["puid"]]
                if mode == "form":
                    return dict(visits=[r.target], link=None, tabs=[], move=None,
                                display=[("Systolic Pressure", display()[0][-1]["display"][8][1]),
                                         ("Diastolic Pressure", ""), ("Respiratory Rate", "0"),
                                         display()[0][-1]["display"][6]])
                return {"rows": rows, "Patients": CLICK, "search": CLICK,
                        "relate": CLICK, "eval_action": CLICK, "opened": True, "switch": CLICK}[mode]
            desk.probe = probe
            observed = desk.read(actions.append, task, r.day, r.target, r.name, r.dob)
            self.assertEqual(observed, data.gold(task, 1, projection(1)))
            self.assertEqual(sum(a.get("text") == "Patients" for a in actions), 2 + int(task == gh.LINK))
            self.assertFalse(any(a.get("text") == "Parties" for a in actions))

    @patch.object(ui.time, "sleep")
    def test_doctor_master_forms_reordered_after_switch(self, _):
        for profile in range(1, 7):
            r = reader(gh.LINK, profile)
            rows, masters = display(profile)
            desk = desktop(r, rows, [])
            actions = []
            switch = dict(type="click", x=54, y=9)
            tab = dict(type="click", x=65, y=9)
            move = dict(type="move", x=45, y=60)
            cells = [dict(type="click", x=15, y=29+i*30) for i in range(2)]
            def probe(mode, name=None):
                if mode == "masters":
                    self.assertEqual(name, r.name)
                    items = [dict(click=cells[i], selected=actions[-1] == cells[i],
                                  display=m["display"][:1]) for i, m in enumerate(masters)]
                    return items[::-1] if actions.count(switch) >= 2 else items
                if mode == "master_form":
                    i = int(actions.count(switch) >= 2)
                    visible = sum(a["type"] == "scroll" for a in actions) > i
                    puid, birth = masters[i]["display"]
                    return dict(display=[puid, ("DoB", birth[1])] if visible else [puid],
                                tabs=[dict(slot=1, click=tab)] if actions.count(tab) <= i else [],
                                move=move)
                return {"rows": rows, "Patients": CLICK, "search": CLICK,
                        "opened": True, "switch": switch}[mode]
            desk.probe = probe
            seen = desk.read(actions.append, gh.LINK, r.day, r.target, r.name, r.dob)
            self.assertEqual(seen, data.gold(gh.LINK, profile, projection(profile)))
            self.assertEqual([a for a in actions if a in cells], cells)
            self.assertEqual(actions.count(switch), 3)
            self.assertEqual(actions.count(tab), 2)
            self.assertNotIn(dict(type="type", text="Parties"), actions)

    @patch.object(ui.time, "sleep")
    def test_return_to_selected_chart_avoids_toggle_and_rebinds_boxes(self, _):
        r = reader()
        _, masters = display()
        desk = desktop(r, [], [])
        selected, actions = {0}, []
        buttons = [dict(type="click", x=21, y=50+i*35) for i in range(2)]
        switch = dict(type="click", x=150, y=25)
        def perform(action):
            actions.append(action)
            if action in buttons:
                i = buttons.index(action)
                # Visible row order changes after the first switch.
                selected.symmetric_difference_update({1-i if switch in actions else i})
        def probe(mode, name=None):
            if mode == "masters":
                order = [1, 0] if switch in actions else [0, 1]
                return [dict(click=CLICK, box=buttons[pos], checked=i in selected,
                             selected=i == 0, display=masters[i]["display"][:1])
                        for pos, i in enumerate(order)]
            if mode == "master_form":
                self.assertEqual(len(selected), 1)
                return dict(display=masters[next(iter(selected))]["display"], move=None, tabs=[])
            return {"Patients": CLICK, "search": CLICK, "opened": True, "switch": switch}[mode]
        desk.probe = probe
        result = desk._masters(perform, r.name)
        self.assertEqual([v["patient"] for v in result], [m["display"][0][1] for m in masters])
        self.assertEqual([a for a in actions if a in buttons], buttons[::-1])
        self.assertEqual(actions.count(switch), 3)

    @patch.object(ui.time, "sleep")
    def test_selection_stale_multiple_and_puid_fallback(self, _):
        desk = ui.Desk(Mock(), "", "")
        keys = ("first", "second")
        box = [dict(type="click", x=10, y=25+i*40) for i in range(2)]
        puid = dict(type="click", x=170, y=25)
        for start, expected in (({0, 1}, [box[1]]), (set(), [box[0], puid])):
            selected, actions = set(start), []
            def pair(**kwargs):
                return {key: (dict(click=CLICK, box=box[i], checked=i in selected,
                                   selected=True, puid_click=puid), {}) for i, key in enumerate(keys)}
            def perform(action):
                actions.append(action)
                if action == box[1]:
                    selected.remove(1)
                if action == puid:
                    selected.add(0)
            self.assertFalse(desk._select_master(perform, pair, pair(), keys[0], 1))
            self.assertEqual(actions, expected)

    @patch.object(ui.time, "sleep")
    def test_selection_privacy_safe_failures(self, _):
        desk = ui.Desk(Mock(), "", "")
        desk.probe = Mock(return_value=False)
        keys = ("opaque-a", "opaque-b")
        for selected, diagnostic in ((set(), "none"), ({1}, "other"), ({0, 1}, "multiple"),
                                     (None, "list_lost")):
            def pair(*, transition=False):
                if selected is None and transition:
                    return None
                return {key: (dict(click=CLICK, selected=i in (selected or set())), {})
                        for i, key in enumerate(keys)}
            with self.assertRaises(EpisodeError) as failure:
                desk._select_master(Mock(), pair, pair(), keys[0], 2)
            self.assertEqual(str(failure.exception), "clinic_gnu_master_selection_2_" + diagnostic)

    @patch.object(ui.time, "sleep")
    def test_direct_open_still_requires_same_visible_key(self, _):
        desk = ui.Desk(Mock(), "", "")
        _, masters = display()
        key = masters[0]["display"][0][1]
        def pair(*, transition=False):
            if transition:
                return None
            return {m["display"][0][1]: (dict(click=CLICK, selected=False), {}) for m in masters}
        desk.probe = lambda mode: {"opened": True, "master_form": dict(display=masters[1]["display"],
                                                                        tabs=[], move=None)}[mode]
        perform = Mock()
        opened = desk._select_master(perform, pair, pair(), key, 1)
        self.assertTrue(opened)
        with self.assertRaisesRegex(EpisodeError, "master_changed"):
            desk._patient_master(perform, key, opened=opened)
        perform.assert_called_once_with(CLICK)

    @patch.object(ui.time, "sleep")
    def test_hidden_switch_activates_only_the_checked_puid(self, _):
        desk = ui.Desk(Mock(), "", "%m/%d/%Y")
        clicked = []
        cell = dict(type="click", x=260, y=84)
        row = dict(box=CLICK, checked=True, selected=False, click=CLICK, puid_click=cell)
        entries = {"correct": (row, {}), "other": (dict(row, checked=False, selected=True), {})}
        desk.probe = lambda mode: mode == "opened" and cell in clicked
        desk._open_checked_master(clicked.append, lambda **kw: entries, entries, "correct")
        self.assertEqual(clicked, [cell])
        for live, code in ((dict(entries, third=({},{})), "queue_changed"),
                           (dict(entries, other=(row, {})), "open_selection")):
            with self.assertRaisesRegex(EpisodeError, "master_" + code):
                desk._open_checked_master(clicked.append, lambda **kw: live, entries, "correct")
        self.assertEqual(clicked, [cell])

    @patch.object(ui.time, "sleep")
    def test_native_clear_during_activation_requires_the_same_hit_point_and_key(self, _):
        desk = ui.Desk(Mock(), "", "%m/%d/%Y")
        hit = dict(type="click", x=90, y=85)
        for drift in ("none", "reordered","other", "missing"):
            actions=[]
            def current(**kwargs):
                point=hit if not actions or drift!="reordered" else dict(hit,y=125)
                left=dict(box=CLICK, checked=not actions, puid_click=point)
                right=dict(box=CLICK, checked=bool(actions) and drift=="other", puid_click=CLICK)
                return {("bad" if actions and drift=="missing" else "key"):(left,{}),"other":(right,{})}
            desk.probe=lambda mode: mode=="opened" and len(actions)==2
            if drift=="none":
                desk._open_checked_master(actions.append,current,current(),"key")
                self.assertEqual(actions,[hit,hit])
            else:
                with self.assertRaisesRegex(EpisodeError, "master_(open_selection|queue_changed)"):
                    desk._open_checked_master(actions.append,current,current(),"key")
                self.assertEqual(actions,[hit])

    @patch.object(ui.time, "sleep")
    def test_reveal_patient_toolbar_for_checked_record_only(self, _):
        desk = ui.Desk(Mock(), "", "%m/%d/%Y")
        row = dict(box=CLICK, checked=True, click=CLICK)
        entries = {"correct": (row, {}), "other": (dict(row, checked=False), {})}
        menu = dict(CLICK, y=83)
        item = dict(CLICK, y=95)
        for disabled in (True, False):
            actions = []
            def probe(mode):
                return {"master_menu": menu, "opened": item in actions,
                        "master_switch_item": {"disabled": True} if disabled else item}.get(mode)
            desk.probe = probe
            if disabled:
                with self.assertRaisesRegex(EpisodeError,"master_switch_disabled"):
                    desk._open_checked_master(actions.append, lambda **kw: entries, entries,"correct")
                self.assertEqual(actions, [menu])
            else:
                desk._open_checked_master(actions.append, lambda **kw: entries, entries,"correct")
                self.assertEqual(actions, [menu, item])
            actions.clear()
            with self.assertRaisesRegex(EpisodeError, "master_open_selection"):
                desk._open_checked_master(actions.append, lambda **kw: entries, entries, "other")
            self.assertFalse(actions)

    @patch.object(ui.time, "sleep")
    def test_refresh_disabled_menu_with_separate_clicks_on_exact_puid(self, _):
        desk = ui.Desk(Mock(), "", "%m/%d/%Y")
        menu, point, ready = [dict(CLICK,y=y) for y in (72,125,180)]
        actions=[]
        def pair(transition=False):
            selected = actions.count(point) != 1
            row = dict(box=CLICK, checked=selected, click=CLICK, puid_click=point)
            return {"first": (row, {}), "other": (dict(row,checked=False), {})}
        def probe(mode):
            return {"master_menu":menu, "master_menu_close":menu, "master_switch_item":{"disabled":True},
                    "opened":ready in actions,"switch":ready if actions.count(point)==2 else None}.get(mode)
        desk.probe = probe
        desk._open_checked_master(actions.append,pair,pair(),"first")
        self.assertEqual(actions,[menu,menu,point,point,ready])

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "offline Chromium toolbar")
    def test_patient_tab_menu_scopes_switch_to_the_visible_patient_tab(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.set_content("""<div id=tabs><nav class=toolbar><div>
                  <a role=button class="navbar-brand dropdown-toggle"
                    aria-expanded="false"><span>Health / Patients</span></a>
                  <ul class=dropdown-menu><li><a style="display:block">Switch</a></li></ul>
                  </div></nav></div>""")
                def probe(mode):
                    return page.evaluate("mode=>(function(){"+ui._VIEW+"})(mode,'EV','')", mode)
                self.assertEqual(probe("master_menu")["type"],"click")
                self.assertIsNone(probe("master_switch_item"))
                page.locator(".dropdown-toggle").evaluate("e=>e.setAttribute('aria-expanded','true')")
                self.assertEqual(probe("master_switch_item")["type"],"click")
                page.locator("li").evaluate("e=>e.classList.add('disabled')")
                self.assertEqual(probe("master_switch_item"),{"disabled":True})
                page.locator("span").evaluate("e=>e.innerText='Evaluations'")
                self.assertIsNone(probe("master_switch_item"))
            finally:
                browser.close()

    @patch.object(ui.time, "sleep")
    def test_master_switch_reappears_after_visible_scroll(self, _):
        desk = ui.Desk(Mock(), "", "%m/%d/%Y")
        actions = []
        cursor = dict(type="move", x=50, y=80)
        def probe(mode):
            if mode == "switch":
                return CLICK if len(actions) == 2 else None
            self.assertEqual(mode, "master_form")
            return dict(move=cursor)
        desk.probe = probe
        desk._return_to_masters(actions.append, "Case Amber")
        self.assertEqual(actions,[cursor,dict(type="scroll",dx=0,dy=-340),CLICK])

    @patch.object(ui.time, "sleep")
    def test_master_reopens_index_on_absent_toolbar(self, _):
        desk = ui.Desk(Mock(), "", "%m/%d/%Y")
        perform=Mock()
        desk.probe = lambda mode: None
        desk._menu, desk._search = Mock(), Mock()
        desk._return_to_masters(perform, "Case Amber")
        desk._menu.assert_called_once_with(perform,"Patients")
        desk._search.assert_called_once_with(perform,'"Case Amber"')
        perform.assert_not_called()

    @patch.object(ui.time, "sleep")
    def test_missing_or_wrong_master_form_is_not_inferred(self, _):
        r = reader()
        _, records = display()
        desk = desktop(r, [], [])
        expected = records[0]["display"][0][1]
        for shown, diagnostic in ((records[0]["display"][:1], "dob_puid"),
                                  (records[0]["display"][1:], "dob_puid"),
                                  (records[1]["display"], "changed")):
            view = dict(display=shown, tabs=[], move=None)
            desk.probe = lambda mode: {"master_form": view, "switch": CLICK, "opened": True}[mode]
            with self.assertRaisesRegex(EpisodeError, "clinic_gnu_master_" + diagnostic):
                desk._patient_master(Mock(), expected)

    @patch.object(ui.time, "sleep")
    def test_modal_main_tab_and_no_key_fallback(self, _):
        desk = ui.Desk(Mock(), "", "%m/%d/%Y")
        key = projection(1)["masters"][0]["puid"]
        actions = []
        def probe(mode):
            if actions[-1]["type"] == "press":
                return None
            return dict(depth=1, display=[("PUID", key)] if len(actions) == 2 else [],
                        tabs=[dict(slot=3, click=CLICK)], move=None, link=None)
        desk.probe = probe
        row = {}
        desk._linked(actions.append, CLICK, row)
        self.assertEqual(row, {"patient": key})
        self.assertEqual([a["type"] for a in actions], ["click", "click", "press"])
        desk.probe = Mock(return_value=dict(depth=1, display=[("Name", "Case Twin")]))
        with self.assertRaisesRegex(EpisodeError, "patient_key"):
            desk._linked(Mock(), CLICK, {})

    @unittest.skipUnless(shutil.which("node"), "Node needed for menu check")
    def test_readonly_reporting_menu_label(self):
        code = """
        const el={innerText:"Health / Reporting / Patient Evaluations [readonly]",
            contains:n=>n===el,getBoundingClientRect:()=>({left:0,top:0,width:60,height:30})};
        const document={querySelectorAll:()=>[el],elementFromPoint:()=>el};
        const getComputedStyle=()=>({visibility:'visible',opacity:'1'});
        const probe=function(){
        """ + ui._VIEW + """
        };
        if(probe('Evaluations')?.type!=='click') process.exit(1);
        el.innerText='Health / Reporting / ECG Evaluations';
        if(probe('Evaluations')) process.exit(2);
        """
        subprocess.run(["node", "-e", code], check=True, text=True, capture_output=True)

    @unittest.skipUnless(shutil.which("node"), "Node needed for master label check")
    def test_visible_doctor_master_grid_label(self):
        code = """
        const innerWidth=960,innerHeight=640;
        const cell=(left,width,tag,value)=>({innerText:value,value,
            getBoundingClientRect:()=>({left,top:8,right:left+width,bottom:32,width,height:24}),
            closest:()=>null,matches:s=>s.split(',').includes(tag),contains(n){return n===this}});
        const dob=cell(54,110,'input','12/11/1986'),label=cell(10,34,'label','DoB:');
        const root={getBoundingClientRect:()=>({left:0,top:0,width:960,bottom:640}),
            contains:()=>false,querySelectorAll:s=>s==='label'?[label]:s.startsWith('td[')?[dob]:[]};
        const document={querySelector:()=>root,elementFromPoint:x=>x<50?label:dob};
        const getComputedStyle=e=>({visibility:'visible',opacity:e.hidden?'0':'1'});
        const probe=function(){
        """ + ui._VIEW + """
        };
        if(probe('master_form').display[0][0]!=='DoB:') process.exit(1);
        label.hidden=true;
        if(probe('master_form').display[0][0]!=='') process.exit(2);
        """
        subprocess.run(["node", "-e", code], check=True, text=True, capture_output=True)

    def test_seed_isolation_and_input_validation(self):
        for invalid in (0, 7, True, 2.0):
            with self.assertRaises(ValueError):
                reader(profile=invalid)
        with self.assertRaises(ValueError):
            reader("unknown")
        with self.assertRaises(ValueError):
            data.literal("x';")
        r = reader()
        r._sql = Mock(return_value="f|t|t|t")
        with self.assertRaisesRegex(ValueError, "overlap"):
            r._seed()
        self.assertEqual(r._sql.call_count, 1)
        sql = data.seed(1)
        self.assertIn("BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE", sql)
        self.assertNotRegex(sql, r"(?:DELETE FROM|UPDATE) (?:party|gnuhealth)_")
        self.assertIn("perm_write=FALSE", sql)

    def test_sql_binding_and_guard_fail_closed(self):
        for field, value in (("pid", 0), ("party", True), ("sid", -1), ("valid", False),
                             ("state", "draft"), ("included", False), ("temperature", "33.9"),
                             ("respiratory_rate", None), ("diastolic_bp", "0"),
                             ("stamp", "2025-01-01 12:30:00"), ("patient", "other")):
            raw = projection(1)
            raw["visits"][0][field] = value
            with self.assertRaises(ValueError):
                data.gold(gh.VITAL, 1, raw)
        for key in ("visits", "masters"):
            raw = projection(1)
            raw[key].pop()
            with self.assertRaises(ValueError):
                data.gold(gh.LINK, 1, raw)
        raw = projection(1)
        raw["masters"][0]["pid"] = raw["masters"][1]["pid"]
        with self.assertRaisesRegex(ValueError, "masters"):
            data.gold(gh.LINK, 1, raw)

    @patch.object(ui.time, "sleep", new=lambda _: None)
    def test_missing_master_or_duplicate_namesake_rejected(self):
        r = reader()
        rows, masters = display()
        for wrong in (masters[:1], masters[:1]*2, [{"display": []}]*2):
            if not wrong[0]["display"]:
                with self.assertRaisesRegex(EpisodeError, "namesake_scope"):
                    ui.answer(gh.LINK, [dict(visit=r.target, patient="a", done=True,
                              outpatient=True, day=r.day)], r.day, r.target, [{}, {}], r.dob)
                continue
            with self.assertRaisesRegex(EpisodeError, "namesake_scope"):
                desktop(r, rows, wrong).read(Mock(), r.task, r.day, r.target, r.name, r.dob)

    @patch.object(ui.time, "sleep", new=lambda _: None)
    def test_visible_master_independent_of_visit_and_order(self):
        r = reader()
        rows, masters = display()
        def run(pair):
            return desktop(r, rows, pair).read(Mock(), r.task, r.day, r.target, r.name, r.dob)
        a = run(masters)
        self.assertEqual(a, run(masters[::-1]))
        left, right = [m["display"] for m in masters]
        left[1], right[1] = right[1], left[1]
        b = run(masters)
        self.assertEqual(a["patient"], b["patient"])
        self.assertNotEqual(a["master"], b["master"])
        self.assertNotEqual(a["same"], b["same"])

    def test_count_does_not_use_end_date_or_name(self):
        r = reader(gh.COUNT)
        rows, _ = display()
        prior = rows[1]
        self.assertNotEqual(prior["display"][1][1][:10], rows[-1]["display"][1][1][:10])
        self.assertEqual(prior["display"][0][1][:10], r.day)
        seen = desktop(r, rows, []).read(Mock(), r.task, r.day, None)
        self.assertEqual(seen["people"], 2)
        rows[-1]["display"][3] = ("Type", "Inpatient")
        changed = desktop(r, rows, []).read(Mock(), r.task, r.day, None)
        self.assertEqual(changed["total"], 2)
        self.assertEqual(changed["people"], 2)
        for broken in (rows[:-1], rows[1:] + rows[1:2]):
            with self.assertRaisesRegex(EpisodeError, "visit_scope"):
                desktop(r, broken, []).read(Mock(), r.task, r.day, None)

    def test_vital_unit_and_missing_distinction(self):
        r = reader(gh.VITAL)
        rows, _ = display()
        target = rows[-1]["display"]
        partial = {}
        ui.observe(partial, target[:-1], "%m/%d/%Y", gh.VITAL)
        self.assertEqual(ui.need(partial, gh.VITAL, r.day), ["diastolic_bp"])
        with self.assertRaisesRegex(EpisodeError, "unit_temperature"):
            ui.observe({}, [("Temperature (°F)", "98.6")], "", gh.VITAL)
        with self.assertRaisesRegex(EpisodeError, "conflicting"):
            ui.observe({}, [("RR", "0"), ("RR", "")], "", gh.VITAL)
        with self.assertRaisesRegex(EpisodeError, "number"):
            ui.observe({}, [("RR", "?")], "", gh.VITAL)
        ref = data.gold(gh.VITAL, 1, projection(1))
        for bad in ("0", rows[-3]["display"][-1][1]):
            target[-1] = ("Diastolic", bad)
            changed = desktop(r, rows, []).read(Mock(), r.task, r.day, r.target)
            checks, _ = assess(changed, ref, scale=gh.SCALE)
            self.assertFalse(checks["reconcile"] or checks["basis"])

    @patch.object(ui.time, "sleep")
    def test_trajectory_for_linked_patient_and_vitals_tab(self, _):
        r = reader(gh.VITAL)
        rows, _ = display()
        fields = rows[-1]["display"]
        rows[-1]["display"] = fields[:4]
        modal = iter([{"depth": 1}, {"depth": 1, "display": fields[4:5]}, None])
        desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
        view = dict(visits=[r.target], display=[], tabs=[{"slot": 1, "click": CLICK}],
                    move=None, link=CLICK)
        actions = []
        def probe(mode):
            if mode == "modal":
                return next(modal)
            if mode == "form" and len(actions) >= 5:
                return dict(view, display=fields[6:])
            return {"rows": rows, "form": view, "opened": True, "switch": CLICK}[mode]
        desk.probe = probe
        seen = desk.read(actions.append, r.task, r.day, r.target)
        self.assertEqual(seen, data.gold(gh.VITAL, 1, projection(1)))
        self.assertEqual([a["type"] for a in actions], ["click"]*3 + ["press", "click"])

    @patch.object(ui.time, "sleep")
    def test_missing_control_and_wrong_selection(self, _):
        r = reader(gh.VITAL)
        rows, _ = display()
        rows[-1]["display"].pop()
        view = dict(visits=[], display=[], tabs=[], move=None, link=None)
        desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
        desk.probe = lambda mode: {"rows": rows, "form": view, "opened": True, "switch": CLICK}[mode]
        with self.assertRaisesRegex(EpisodeError, "missing_diastolic"):
            desk.read(Mock(), r.task, r.day, r.target)
        view["visits"] = [rows[0]["visit"]]
        with self.assertRaisesRegex(EpisodeError, "wrong_form"):
            desk.read(Mock(), r.task, r.day, r.target)
        rows[0]["selected"] = True
        with patch.object(ui.time, "monotonic", side_effect=[0, 0, 0, 0, 0, 10]):
            with self.assertRaisesRegex(EpisodeError, "visit_selection"):
                desk.read(Mock(), r.task, r.day, r.target)

    def test_session_and_native_receipts(self):
        r = reader()
        r.role, r.users[gh.ROLE] = gh.ROLE, 9
        r._actor, r.audit, r._sql = Mock(return_value=9), Mock(), Mock(return_value="1")
        events = "login\ncohort\nvisit_read"
        for suffix, verdict in (("", (True, True)), ("\nmutation", (True, False)),
                                ("\nactor_change", (False, True)), ("\nlogin", (False, True))):
            r.audit.read_text.return_value = events + suffix
            self.assertEqual(r._session(), verdict)
        r.audit.read_text.return_value = "login\nvisit_read"
        self.assertFalse(r._session()[0])
        ids = list(range(1, 7))
        self.assertTrue(server._cohort([{"id": x} for x in ids[::-1]], ids))
        for bad in (ids[:-1], ids[:-1]+[1], [True]+ids[1:], None):
            self.assertFalse(server._cohort(bad, ids))

    def test_readback_safety_independent_of_ui(self):
        r = reader()
        with self.assertRaises(ValueError):
            r.verify()
        with self.assertRaises(ValueError):
            r.reference(Mock())
        r.gui, r.screen = Mock(), (800, 600)
        with self.assertRaises(InvalidAction):
            r.act({"type": "click", "x": 800, "y": 1})
        r.gui.act.assert_not_called()
        r.role, r.initial, r.baseline = gh.ROLE, "start", "before"
        r.tables = sorted(gh.base._REQUIRED)
        r._scope, r._records = Mock(return_value=r.tables), Mock(return_value=({}, []))
        r._readonly, r._snapshot = Mock(return_value=True), Mock(return_value="before")
        r._session = Mock(return_value=(True, False))
        result = r.verify()
        self.assertEqual(set(result), {"records", "tables", "role", "preserved", "read_only"})
        self.assertTrue(result["role"] and result["preserved"])
        self.assertFalse(result["read_only"])
        r._snapshot.return_value = "after"
        r._session.return_value = (False, True)
        result = r.verify()
        self.assertFalse(result["preserved"] or result["role"])
        self.assertTrue(result["read_only"])
        r._scope.return_value = []
        with self.assertRaisesRegex(ValueError, "scope_changed"):
            r.verify()

    @unittest.skipUnless(shutil.which("node"), "Node needed for observer syntax check")
    def test_observer_boundary(self):
        subprocess.run(["node", "--check"], input="function probe(){"+ui._VIEW+"}",
                       text=True, check=True, capture_output=True)
        self.assertIsNone(re.search(r"\b(?:fetch|XMLHttpRequest|href|Sao|localStorage|dataset)\b", ui._VIEW))


    def test_temperature_representation_not_rounded(self):
        raw = projection(1)
        raw["visits"][0]["temperature"] += "0"
        ref = data.gold(gh.VITAL, 1, raw)
        rows, _ = display()
        label, number = rows[-1]["display"][6]
        rows[-1]["display"][6] = (label, number+"00")
        r = reader(gh.VITAL)
        self.assertEqual(desktop(r, rows, []).read(Mock(), r.task, r.day, r.target), ref)
        raw["visits"][0]["temperature"] += "1"
        with self.assertRaisesRegex(ValueError, "visit_binding"):
            data.gold(gh.VITAL, 1, raw)

    @unittest.skipUnless(shutil.which("node"), "Node needed for synthetic selection controls")
    def test_only_visible_selection_controls_are_actionable(self):
        code = r"""
        const innerWidth=800, innerHeight=600, grid=new Map();
        function widget(text,col,row) {
            const el={innerText:text,cellIndex:col,clientWidth:80,scrollWidth:80,
                contains(n){return n===this},matches:s=>s==='td',querySelector:()=>null,
                closest:s=>s==='table'?table:null,
                getBoundingClientRect:()=>({left:col*100,right:col*100+80,top:row*40,
                    bottom:row*40+22,width:80,height:22})};
            grid.set(row*10+col,el);
            return el;
        }
        const table={tHead:{rows:[{cells:['','Party','PUID'].map((s,j)=>widget(s,j,0))}]}};
        const rows=[1,2].map(i=>{
            const cells=[widget('Case Twin',1,i),widget('PC0000'+i,2,i)];
            const box=widget('',0,i);
            box.checked=true;
            box.hidden=i===2;
            return {querySelectorAll:s=>s.includes('selection-state')?[box]:cells,matches:()=>false};
        });
        const search=widget('Search',0,4);
        const root={querySelectorAll:s=>s==='tbody'?[{rows}]:[search]};
        const document={querySelector:()=>root,
            elementFromPoint:(x,y)=>grid.get(Math.floor(y/40)*10+Math.floor(x/100))};
        const getComputedStyle=e=>({visibility:'visible',opacity:e.hidden?'0':'1'});
        const check=function(){
        """ + ui._VIEW + """
        };
        const [first,second]=check('masters','','Case Twin');
        if (!first.checked || first.box.x!==40 || first.puid_click.x!==240) process.exit(1);
        if (second.box || second.checked || second.selected) process.exit(2);
        """
        subprocess.run(["node", "-e", code], check=True, text=True, capture_output=True)

    @unittest.skipUnless(shutil.which("node"), "Node needed for synthetic widgets")
    def test_rendered_list_and_modal_clipping(self):
        code = r"""
        const input=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const innerWidth=1400, innerHeight=900, positions=new Map();
        function widget(text,col,row,tag='td') {
            const e={innerText:text,value:text,cellIndex:col,clientWidth:90,scrollWidth:90,
                matches:s=>s.split(',').includes(tag), contains(n){return n===this},
                getBoundingClientRect(){return {left:col*120,right:col*120+90,top:row*40,
                    bottom:row*40+24,width:90,height:24}},
                closest:s=>s==='table'?table:null,querySelector:()=>null};
            positions.set(row*16+col,e);
            return e;
        }
        const headers=['Code',...input.rows[0].display.map(x=>x[0])];
        const table={tHead:{rows:[{cells:headers.map((s,j)=>widget(s,j,0))}]}};
        const rows=input.rows.map((r,i)=>{
            const fields=[r.visit,...r.display.map(k=>k[1])].map((s,j)=>widget(s,j,i+1));
            if(i===5) {fields[5].transparent=true; fields[6].scrollWidth=300;}
            return {querySelectorAll:s=>s.includes('selection-state')?[]:fields,matches:()=>false};
        });
        const search=widget('Search',0,7);
        const root={querySelectorAll:s=>s==='tbody'?[{rows}]:[search]};
        const blank=widget('',0,8,'input');
        blank.labels=[widget('Diastolic',0,9,'label')];
        const modal=widget('',0,10);
        modal.getClientRects=()=>[1];
        modal.querySelectorAll=s=>[blank];
        const document={querySelector:s=>root,querySelectorAll:s=>[modal],
            elementFromPoint:(x,y)=>positions.get(Math.floor(y/40)*16+Math.floor(x/120))};
        const getComputedStyle=e=>({visibility:'visible',opacity:e.transparent?'0':'1'});
        const check=function(){
        """ + ui._VIEW + """
        };
        const list=check('rows',input.prefix),dialog=check('modal',input.prefix);
        blank.transparent=true;
        const missing=check('modal',input.prefix);
        process.stdout.write(JSON.stringify([list,dialog,missing]));
        """
        r = reader()
        rows, _ = display()
        result = subprocess.run(["node", "-e", code], check=True, text=True, capture_output=True,
                                input=json.dumps(dict(prefix=r.prefix, rows=rows)))
        visible, modal, hidden = json.loads(result.stdout)
        self.assertEqual([v["visit"] for v in visible], [v["visit"] for v in rows])
        fields = {}
        ui.observe(fields, visible[-1]["display"], "%m/%d/%Y", gh.VITAL)
        self.assertEqual(fields["day"], r.day)
        self.assertFalse({"department", "patient"} & fields.keys())
        self.assertEqual(modal["display"], [["Diastolic", ""]])
        self.assertEqual(hidden["display"], [])


if __name__ == "__main__":
    unittest.main()
