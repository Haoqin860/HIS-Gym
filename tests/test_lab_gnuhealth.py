"""No native processes. Synthetic SQL projections and rendered-control stand-ins."""

import json
import os
import re
import shutil
import subprocess
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

try:
    from native_ext import lab_gnuhealth as lab
    from native_ext import lab_gnuhealth_server as server
    from native_ext import lab_gnuhealth_ui as ui
    from pilot.runner import EpisodeError, InvalidAction
except ModuleNotFoundError as exc:
    if exc.name != "pilot":
        raise
    raise unittest.SkipTest("Requires pinned native worker") from None


def reader(task=lab.RESULT, profile=1):
    return lab.Reader(Path(), Path(), task, profile)


def projected(profile, target=None):
    """A stand-in for an independent SQL response, never for calibration."""
    rows = lab._input(profile)
    for i, row in enumerate(rows):
        time = datetime.fromisoformat(row["analysis"])
        row.update(id=i+1, puid=row["patient"], pid=[1, 1, 1, 2, 1, 2][i], tid=[5, 5, 6, 5, 5, 6][i],
                   person="Case Twin", source="patient", valid=True,
                   requested=(time - timedelta(hours=2)).isoformat(" "),
                   included=row["report"] == target if target else i in {1, 2, 3})
    return rows


def controls(profile):
    result = []
    for i, row in enumerate(projected(profile)):
        result.append(dict(report=row["report"], selected=i == 1,
                           click={"type": "click", "x": 20, "y": 10+i*20},
                           display=[("Date Requested", row["requested"]),
                                    ("Date of Analysis", row["analysis"]),
                                    ("State", row["state"].title()), ("Patient", row["patient"]),
                                    ("Test", row["test"]), ("Material", row["specimen"].title()),
                                    ("Results", row["result"] or "")]))
    return result


class LabTest(unittest.TestCase):
    @patch.object(ui.time, "sleep")
    def test_resize_only_after_stable_authenticated_desktop(self, _sleep):
        r = reader()
        r.initial = r.baseline = "bound"
        r.driver = r.browser = r.log = r.port = None
        r.date_format = "%m/%d/%Y"
        r._directory = Mock()
        r._session = Mock(return_value=(True,True))
        r._readonly = Mock(return_value=True)
        r._snapshot = Mock(return_value=r.baseline)
        r.secrets["lab"] = lab.secrets.token_urlsafe(12)
        events = []
        gui = Mock()

        def visible(selector):
            events.append("desktop" if selector == "#global-search-entry" else "dialog")
            return dict(type="click",x=40,y=50)

        gui.visible.side_effect = visible
        gui.command.side_effect = lambda *args: events.append("resize")
        desk = Mock()
        desk.open_list.side_effect = lambda: events.append("list")
        desk.probe.return_value = False
        with patch.object(lab.gh,"_Firefox",return_value=gui), patch.object(ui,"Desk",return_value=desk), \
                patch.object(lab.gh.Adapter,"observe",return_value=b""), \
                patch.object(lab,"dimensions",return_value=(2160,1200)):
            r.enter()
        self.assertEqual(events[-6:], ["desktop","desktop","resize","desktop","desktop","list"])
        self.assertEqual(r.screen, (2160,1200))
        self.assertNotIn("lab",r.secrets)
        gui.command.assert_called_once_with("POST","/window/rect",{"width":2160,"height":1200})

    @patch.object(ui.time, "sleep")
    def test_login_rejects_transient_coordinates(self, _sleep):
        r = reader()
        r.gui = Mock()
        a, b = (dict(type="click",x=x,y=50) for x in (40,80))
        r.gui.visible.side_effect = [a,None,a,b,b]
        self.assertEqual(r._control("control","login_prompt"), b)
        r.gui.visible.side_effect = None
        r.gui.visible.return_value = None
        with patch.object(ui.time, "monotonic", side_effect=[0,1,22]):
            with self.assertRaisesRegex(EpisodeError, "^lab_login_prompt$"):
                r._control("control","login_prompt")
        r.gui.act.assert_not_called()

    def test_all_six_both_contracts(self):
        sites = set()
        for profile in range(1, 7):
            for task in lab.TASKS:
                r = reader(task, profile)
                sites.add(r.pin)
                raw = projected(profile, r.target)
                r._sql = Mock(return_value=json.dumps(raw))
                sql, _ = r._records()
                r._sql.reset_mock()
                desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
                desk.probe = Mock(return_value=list(reversed(controls(profile))))
                perform = Mock()
                got = desk.read(perform, r.target, r.day)
                self.assertEqual(got, sql)
                self.assertEqual(perform.call_count, 1 if task == lab.RESULT else 6)
                r._sql.assert_not_called()
                if task == lab.RESULT:
                    self.assertEqual(set(got), {"report", "test", "date", "specimen", "patient", "value", "unit"})
                    self.assertTrue(got["value"].endswith("0") and got["unit"] == "AU/mL")
                else:
                    self.assertEqual((got["total"], got["people"]), (3, 2))
                    self.assertEqual(len({x["patient"] for x in got["records"]}), 2)
        self.assertEqual(len(sites), 6)

    def test_prompts_and_scope(self):
        self.assertIn("party_party(code,ref,name", lab._seed(1))
        self.assertIn("SELECT patient,patient,", lab._seed(1))
        for task in lab.TASKS:
            r = reader(task)
            with patch.object(lab, "_input", side_effect=AssertionError("no answers in prompt")):
                prompt = r.instruction()
            for row in projected(1):
                self.assertNotIn(row["patient"], prompt)
                self.assertNotIn(row["person"], prompt)
                self.assertNotIn(row["test"], prompt)
                if row["report"] != r.target:
                    self.assertNotIn(row["report"], prompt)
            self.assertIn(r.target or r.day, prompt)
            self.assertIn("JSON", prompt)
            self.assertIn("PUID", prompt)
            self.assertIn("分析", prompt)
        for invalid in (False, 0, 7, 1.0):
            with self.assertRaises(ValueError):
                reader(profile=invalid)
        with self.assertRaises(ValueError):
            reader("unknown")

    def test_boundary_and_decoys(self):
        for profile in range(1, 7):
            raw = projected(profile)
            self.assertEqual(raw[0]["analysis"][-8:], "23:59:00")
            self.assertEqual(raw[1]["analysis"][-8:], "00:00:00")
            self.assertNotEqual(raw[1]["analysis"][:10], raw[1]["requested"][:10])
            self.assertNotEqual(raw[1]["analysis"][:10], raw[4]["analysis"][:10])
            self.assertEqual(raw[1]["result"].split()[0], raw[2]["result"].split()[0])
            self.assertNotEqual(raw[1]["result"].split()[1], raw[2]["result"].split()[1])
            self.assertEqual(raw[1]["person"], raw[3]["person"])
            self.assertNotEqual(raw[1]["patient"], raw[3]["patient"])
            self.assertEqual(raw[5]["state"], "draft")
            self.assertEqual(raw[1]["analysis"][:10], raw[5]["analysis"][:10])

    def test_sql_fails_on_changed_links_and_foils(self):
        for k, value in (("puid", "changed"), ("pid", 2), ("tid", 6), ("source", "other"), ("valid", False),
                         ("specimen", "serum"), ("result", None), ("state", "draft"),
                         ("analysis", ""), ("patient", "wrong")):
            rows = projected(1)
            rows[1][k] = value
            with self.assertRaises(ValueError):
                lab._audit_rows(rows, 1)
        with self.assertRaises(ValueError):
            lab._audit_rows(projected(1)[:-1], 1)
        with self.assertRaises(ValueError):
            lab._literal("unsafe'")
        self.assertIn("BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE", lab._seed(1))

    def test_no_inference_from_request_missing_unit_or_name(self):
        row = {}
        ui._observe(row, [("Request", "12/12/2030"), ("Patient", "Case Twin"),
                          ("Results", "1.20"), ("Date Requested", "2030-02-01"),
                          ("Material", "Plasma")], "%m/%d/%Y")
        self.assertEqual(row, {"specimen":"plasma"})
        for v in ("1.2 AU/L", "1.20", "1.20 au/l", "1.20 AU/L extra"):
            scratch = {}
            ui._observe(scratch, [("Results", v)], "%m/%d/%Y")
            self.assertEqual(scratch, {})
        self.assertIsNone(ui._day("31/02/2030","%d/%m/%Y"))
        self.assertEqual(ui._day("04/19/2030 12:20 PM", "%m/%d/%Y"), "2030-04-19")

    def test_control_conflicts_fail_closed(self):
        for pair in [[("State","Draft"), ("State","Done")],
                     [("Results","1.20 AU/L"), ("Results","1.20 AU/mL")],
                     [("Analysis Date","2030-01-02"), ("Analysis Date","2030-01-01")]]:
            with self.assertRaises(EpisodeError):
                ui._observe({}, pair, "%m/%d/%Y")
        desk = ui.Desk(Mock(), "", "%m/%d/%Y")
        rows = controls(1)
        desk.probe = Mock(return_value=rows[:-1]+[rows[0]])
        with self.assertRaisesRegex(EpisodeError, "lab_report_scope"):
            desk.read(Mock(), None, reader().day)

    @patch.object(ui.time, "sleep")
    def test_gui_navigation_patient_modal(self, _):
        r = reader()
        desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
        initial = controls(1)
        complete = initial[1]["display"]
        initial[1]["display"] = complete[:3]
        click = initial[1]["click"]
        modal = iter([{"depth":1}, {"depth":1, "display":[complete[3]]}, None])
        view = dict(reports=[r.target], display=complete[4:], link=click, tabs=[], move=None)
        def probe(mode):
            if mode == "modal":
                return next(modal)
            return {"rows": initial, "switch":click, "opened":True, "form":view}[mode]
        desk.probe = probe
        actions = []
        answer = desk.read(actions.append, r.target, r.day)
        self.assertEqual(answer["patient"], complete[3][1])
        self.assertEqual([a["type"] for a in actions], ["click", "click", "click", "press"])

    @patch.object(ui.time, "sleep")
    def test_footer_cancel_restores_report_after_overlay(self, _):
        r = reader()
        rows = controls(1)
        patient = rows[1]["display"].pop(3)
        desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
        link = dict(type="click", x=80, y=40)
        cancel = dict(type="click", x=90, y=170)
        actions = []
        overlay = iter([True, False, True])

        def probe(mode):
            if mode == "opened":
                return next(overlay)
            if mode == "modal":
                if actions[-1] == cancel:
                    return None
                return dict(depth=1, display=[patient], dismiss=dict(kind="Cancel",click=cancel))
            return {"rows":rows, "switch":rows[1]["click"],
                    "form":dict(reports=[r.target],display=[],link=link)}[mode]

        desk.probe = probe
        got = desk.read(actions.append, r.target, r.day)
        self.assertEqual(got["patient"],patient[1])
        self.assertEqual(actions[-2:], [link,cancel])
        self.assertEqual(desk.events["dismissCancel"],1)
        self.assertEqual(desk.events["reportRestored"],1)
        self.assertNotIn("dismissEscape",desk.events)

    @patch.object(ui.time, "sleep")
    def test_nested_dismiss_reacquires_parent_and_checks_selection(self, _):
        r = reader()
        desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
        desk.events = {}
        actions = []
        cancel = dict(type="click",x=30,y=70)
        close = dict(type="click",x=95,y=10)
        switch = dict(type="click",x=130,y=20)
        wide = dict(depth=2, footerScroll=dict(x=80,y=90,dy=300))
        top = dict(depth=2, dismiss=dict(kind="Cancel",click=cancel))
        parent = dict(depth=1, dismiss=dict(kind="Cross",click=close))
        rows = controls(1)

        def probe(mode):
            if mode == "modal":
                if actions[-1] == close:
                    return None
                return parent if actions[-1] == cancel else top
            return {"form":dict(reports=[]), "rows":rows, "opened":True, "switch":switch}[mode]

        desk.probe = probe
        desk._return_report(actions.append, wide, r.target)
        self.assertEqual([a["type"] for a in actions[:2]], ["move","scroll"])
        self.assertEqual(actions[2:], [cancel,close,switch,switch])
        self.assertEqual(desk.events["linkClosed"],2)
        self.assertEqual(desk.events["rowRechecked"],1)
        rows[1]["selected"] = False
        rows[0]["selected"] = True
        with self.assertRaisesRegex(EpisodeError,"^lab_return_selection$"):
            desk._return_report(actions.append, parent, r.target)

    @patch.object(ui.time, "sleep")
    def test_unexpected_dialog_or_wrong_report_fails_closed(self, _):
        r = reader()
        desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
        desk.events = {}
        action = dict(type="click",x=50,y=10)
        actions = []
        modal = dict(depth=1, dismiss=dict(kind="Close",click=action))
        with self.assertRaisesRegex(EpisodeError, "lab_unsafe_dismiss"):
            desk._return_report(actions.append,dict(depth=1,dismiss=dict(kind="Save",click=action)),r.target)
        self.assertFalse(actions)
        desk.probe = Mock(return_value={"depth":2})
        with self.assertRaisesRegex(EpisodeError, "lab_unexpected_dialog"):
            desk._return_report(actions.append,modal,r.target)
        self.assertEqual(actions,[action])
        desk.probe = lambda mode: {"modal":None, "opened":True, "form":dict(reports=["other"])}[mode]
        with self.assertRaisesRegex(EpisodeError, "lab_wrong_return_form"):
            desk._return_report(actions.append,modal,r.target)
        self.assertNotIn("reportRestored",desk.events)

    @patch.object(ui.time, "sleep")
    def test_escape_stays_inside_current_modal_without_clicking_any_submit(self, _):
        for focus in (True, False):
            for tab in (True, False):
                r = reader()
                desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
                desk.events = {}
                actions = []
                modal = dict(depth=1, ownsFocus=False)
                readonly = {"type": "click", "x": 45, "y": 22}
                if not tab:
                    modal["keyFocus"] = readonly
                esc = {"type":"press", "key":"Escape"}
                def probe(mode):
                    if mode == "modal":
                        return None if actions[-1] == esc else dict(depth=1, ownsFocus=focus)
                    return {"opened":True, "form":{"reports":[r.target]}}[mode]
                desk.probe = probe
                if focus:
                    desk._return_report(actions.append, modal, r.target)
                    self.assertEqual(actions, [{"type":"press","key":"Tab"} if tab else readonly, esc])
                else:
                    with self.assertRaisesRegex(EpisodeError, "lab_unfocused_link"):
                        desk._return_report(actions.append, modal, r.target)
                    self.assertNotIn(esc,actions)
                    self.assertEqual(len(actions),3)

    @unittest.skipUnless(shutil.which("node"), "Node needed for synthetic dialog controls")
    def test_only_visible_native_dismissal_controls(self):
        code = r"""
        const innerWidth=900,innerHeight=500,buttons=[];
        const root={querySelectorAll:()=>[]};
        const getComputedStyle=()=>({opacity:"1",visibility:"visible"});
        const rect=(x,y,w,h)=>({left:x,top:y,width:w,height:h,right:x+w,bottom:y+h});
        const modal={matches:()=>false,getClientRects:()=>[1],getBoundingClientRect:()=>rect(0,0,600,400),
            closest:()=>null,contains:e=>e===modal,querySelectorAll:s=>
            s==='button,a,[role=button]'?buttons:[]};
        const document={querySelector:()=>root,
            querySelectorAll:s=>s.includes('.modal.in')?[modal]:[],
            elementFromPoint:(x,y)=>buttons.find(e=>e.x===x && e.y===y && !e.covered)||modal};
        function add(text,x,place,attrs={}){
            const y=place==='header'?20:360;
            const el={innerText:text,x,y,...attrs,getAttribute:()=>null,
                getBoundingClientRect:()=>rect(x-10,y-8,20,16),contains:e=>e===el,
                closest:s=>s==='.modal'?modal:s==='.modal-'+place?{}:null,
                matches:s=>s.includes('.close') && place==='header'};
            buttons.push(el);
            return el;
        }
        add('Save',40,'footer');
        add('OK',80,'footer');
        add('Cancel',100,'body');
        add('Cancel registration',120,'footer');
        add('Save',140,'footer',{title:'Cancel'});
        const cancel=add('Cancel',200,'footer');
        const cross=add('×',580,'header');
        const close=add('Close',240,'footer');
        const probe=function(){
        """ + ui._VIEW + """
        };
        const action=()=>probe("modal","GL").dismiss?.kind || "none";
        const result=[action()];
        cancel.covered=true;
        result.push(action());
        close.disabled=true;
        result.push(action());
        cross.covered=true;
        result.push(action());
        process.stdout.write(JSON.stringify(result));
        """
        proc = subprocess.run(["node","-e",code], text=True, capture_output=True)
        self.assertEqual(proc.returncode,0)
        self.assertEqual(json.loads(proc.stdout), ["Cancel","Close","Cross","none"])

    @patch.object(ui.time, "sleep")
    def test_missing_unit_and_wrong_form(self, _):
        r = reader()
        desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
        rows = controls(1)
        rows[1]["display"].pop()
        view = dict(reports=[r.target], display=[], link=None, tabs=[], move=None)
        desk.probe = lambda mode: {"rows":rows, "switch":rows[1]["click"], "opened":True, "form":view}[mode]
        with self.assertRaisesRegex(EpisodeError, "lab_missing_visible_value_unit"):
            desk.read(Mock(), r.target, r.day)
        view["reports"] = [rows[0]["report"]]
        with self.assertRaisesRegex(EpisodeError, "lab_wrong_form"):
            desk.read(Mock(), r.target, r.day)

    def test_wrong_selection_prevents_switch(self):
        r = reader()
        desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
        rows = controls(1)
        rows[1]["display"].pop()
        rows[0]["selected"] = True
        desk.probe = lambda mode: {"rows":rows}[mode]
        actions = []
        with patch.object(ui.time, "monotonic", side_effect=[0,0,0,0,0,5]):
            with self.assertRaisesRegex(EpisodeError, "lab_row_selection"):
                desk.read(actions.append, r.target, r.day)
        self.assertEqual(actions, [rows[1]["click"]])

    def test_receipt_and_session(self):
        r = reader()
        r.role, r.users["lab"] = "lab", 9
        r._actor, r.audit, r._sql = Mock(return_value=9), Mock(), Mock(return_value="1")
        events = "login\ncohort\nlab_read"
        for suffix, verdict in (("",(True,True)), ("\nmutation",(True,False)),
                                ("\nactor_change",(False,True)), ("\nlogin",(False,True))):
            r.audit.read_text.return_value = events+suffix
            self.assertEqual(r._session(), verdict)
        r.audit.read_text.return_value = "login\nlab_read"
        self.assertFalse(r._session()[0])
        r.audit.read_text.return_value = events
        r._sql.return_value = "2"
        self.assertFalse(r._session()[0])
        ids = list(range(1, 7))
        self.assertTrue(server._cohort([{"id": k} for k in ids[::-1]], ids))
        for sample in ([True, *ids[1:]], ids[:-1], ids[:-1]+[1], None):
            self.assertFalse(server._cohort(sample, ids))

    def test_no_step_outside_validated_surface(self):
        r = reader()
        with self.assertRaises(ValueError):
            r.reference(Mock())
        with self.assertRaises(ValueError):
            r.verify()
        r.gui, r.screen = Mock(), (640,480)
        with self.assertRaises(InvalidAction):
            r.act({"type":"click","x":640,"y":1})
        r.gui.act.assert_not_called()

    def test_role_and_protection_are_independent(self):
        r = reader()
        r.role, r.initial, r.screen, r.baseline = "lab", "baseline", (640,480), "before"
        r.tables = sorted(lab._TABLES)
        r._scope, r._records = Mock(return_value=r.tables), Mock(return_value=({}, []))
        r._readonly, r._snapshot = Mock(return_value=True), Mock(return_value="before")
        r._session = Mock(return_value=(True,False))
        receipt = r.verify()
        self.assertTrue(receipt["role"] and receipt["preserved"])
        self.assertFalse(receipt["read_only"])
        r._snapshot.return_value = "after"
        r._session.return_value = (False,True)
        receipt = r.verify()
        self.assertFalse(receipt["preserved"] or receipt["role"])
        self.assertTrue(receipt["read_only"])

    @patch.object(ui.time, "sleep")
    def test_report_nested_patient_and_result_page(self, _):
        r = reader()
        desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
        rows = controls(1)
        complete = rows[1]["display"]
        rows[1]["display"] = complete[:3] + complete[4:6]
        actions = []
        depth = 0
        focused = result_tab = id_tab = scrolled = False

        def click(x):
            return {"type":"click", "x":x, "y":30}

        def probe(mode):
            if mode == "form":
                return dict(reports=[r.target], display=complete[6:] if scrolled else [],
                            focus=click(40), focused=focused,
                            tabs=[] if result_tab else [dict(slot=3, click=click(60))],
                            plan=[dict(slot=2,offset="0,0",x=30,y=40,dx=0,dy=235)] if result_tab else [])
            if mode == "modal":
                if depth == 1:
                    return dict(depth=1, display=[("Patient", "Case Twin")], link=click(50))
                if depth == 2:
                    return dict(depth=2, display=[complete[3]] if id_tab else [],
                                tabs=[dict(slot=1,click=click(55))])
                return None
            return {"opened":True, "rows":rows, "switch":click(35)}[mode]

        def perform(action):
            nonlocal depth, focused, result_tab, id_tab, scrolled
            actions.append(action)
            if action == click(40):
                focused = True
            elif action.get("key") == "F2":
                self.assertTrue(focused)
                depth = 1
            elif action == click(50):
                depth = 2
            elif action == click(55):
                id_tab = True
            elif action.get("key") == "Escape":
                depth -= 1
            elif action == click(60):
                self.assertEqual(depth, 0)
                result_tab = True
            elif action["type"] == "scroll":
                self.assertTrue(result_tab)
                scrolled = True

        desk.probe = probe
        result = desk.read(perform, r.target, r.day)
        self.assertEqual(result["patient"], complete[3][1])
        self.assertEqual(result["value"] + " " + result["unit"], complete[6][1])
        self.assertEqual(depth, 0)
        self.assertLess(len(actions), 20)
        self.assertEqual(desk.events["partyDialog"], 1)
        self.assertEqual(desk.events["codeRead"], 1)

    @patch.object(ui.time, "sleep")
    def test_ledger_reopens_each_link_without_name_join(self, _):
        r = reader(lab.LEDGER)
        rows = controls(1)[::-1]
        keys = {row["report"]:row["display"].pop(3) for row in rows}
        selected = None
        dialog = False
        visits = []
        desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")

        def probe(mode):
            if mode == "rows":
                return [dict(row, selected=selected == row["report"]) for row in rows]
            if mode == "form":
                return dict(reports=[selected], display=[("Patient","Case Twin")],
                            link=dict(type="click", x=12,y=30))
            if mode == "modal":
                return dict(depth=1,display=[keys[selected]]) if dialog else None
            return {"switch":dict(type="click",x=10,y=20), "opened":True}[mode]

        def perform(action):
            nonlocal selected, dialog
            if action.get("x") == 12:
                dialog = True
                visits.append(selected)
            elif action.get("key") == "Escape":
                dialog = False
            else:
                for row in rows:
                    if action == row["click"]:
                        selected = row["report"]

        desk.probe = probe
        result = desk.read(perform, None, r.day)
        self.assertEqual(len(visits), 3)
        self.assertEqual(result["people"], 2)
        for item in result["records"]:
            self.assertEqual(item["patient"], keys[item["report"]][1])

    @patch.object(ui.time, "sleep")
    def test_visible_puid_below_main_notepad(self, _):
        r = reader()
        rows = controls(1)
        patient = rows[1]["display"].pop(3)[1]
        actions = []
        link = dict(type="click", x=65,y=200)
        desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
        def probe(mode):
            if mode == "modal":
                if actions[-1].get("key") == "Escape":
                    return None
                seen = actions[-1]["type"] == "scroll"
                return dict(depth=1,display=[("PUID",patient)] if seen else [],
                            link=link, plan=[dict(x=300,y=450,slot=1,offset=0,dx=0,dy=235)])
            return {"rows":rows, "opened":True, "switch":rows[1]["click"],
                    "form":dict(display=[], reports=[r.target], link=link)}[mode]
        desk.probe = probe
        self.assertEqual(desk.read(actions.append, r.target, r.day)["patient"], patient)
        self.assertEqual(actions.count(link), 1)
        self.assertEqual(desk.events["vertical"], 1)

    def test_approved_key_events_and_bounds(self):
        r = reader()
        r.gui = Mock()
        action = {"type":"press", "key":"F2"}
        with self.assertRaises(ValueError):
            r.act(action)
        r.screen = (640,480)
        with self.assertRaises(InvalidAction):
            r.act(dict(action, extra=True))
        r.gui.device.assert_not_called()
        r.act(action)
        r.gui.device.assert_called_once_with("key", [{"type":"keyDown","value":"\ue032"},
                                                   {"type":"keyUp","value":"\ue032"}])

    @patch.object(ui.time, "sleep")
    def test_no_blind_shortcut_or_unbounded_diagnostics(self, _):
        r = reader()
        desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
        rows = controls(1)
        rows[1]["display"].pop(3)
        click = rows[1]["click"]
        form = dict(reports=[r.target], display=[], focus=click, focused=False,
                    flags=["patientLabel"]*60 + [r.target, "untrusted", 42])
        desk.probe = lambda mode: {"opened":True,"form":form,"rows":rows,"switch":click}[mode]
        actions = []
        with patch.object(ui.time, "monotonic", side_effect=range(100)), patch("builtins.print") as out:
            with self.assertRaisesRegex(EpisodeError, "lab_patient_focus"):
                desk.read(actions.append, r.target, r.day)
        self.assertFalse(any(a.get("key") == "F2" for a in actions))
        self.assertEqual(out.call_args.args[0], "GNU_LAB_WIDGETS")
        self.assertEqual(json.loads(out.call_args.args[1]), {"patientLabel":40, "form":1})

    @patch.object(ui.time, "sleep")
    def test_scroll_stall_fails_closed(self, _):
        r = reader()
        rows = controls(1)
        rows[1]["display"].pop()
        desk = ui.Desk(Mock(), r.prefix, "%m/%d/%Y")
        view = dict(reports=[r.target], display=[], plan=[
            dict(slot=1,offset="0,0",x=30,y=40,dx=230,dy=0)])
        desk.probe = lambda mode: {"opened":True,"form":view,"rows":rows,"switch":rows[1]["click"]}[mode]
        actions = []
        with patch("builtins.print"), self.assertRaisesRegex(EpisodeError, "lab_missing_visible_value_unit"):
            desk.read(actions.append, r.target, r.day)
        self.assertEqual(sum(a["type"] == "scroll" for a in actions), 1)

    @unittest.skipUnless(shutil.which("node"), "Node needed for synthetic widgets")
    def test_native_line_and_relation_geometry(self):
        # The bottom of a multiline box can be offscreen while its first
        # line is entirely readable. A partially obscured line cannot pass.
        code = r"""
        const innerWidth=800,innerHeight=300;
        const style={opacity:"1", visibility:"visible",direction:"ltr",textIndent:"0px",
          transform:"none",textTransform:"none",fontSize:"14px",lineHeight:"20px"};
        const getComputedStyle=e=>style;
        function field(x,y,w,h,tag,value){
            return {value,clientWidth:w,clientHeight:h,scrollWidth:w,scrollHeight:h,scrollTop:0,
             scrollLeft:0,clientLeft:0,clientTop:0,labels:[],
             getBoundingClientRect(){return {left:x,top:y,width:w,height:h,right:x+w,bottom:y+h}},
             contains(v){return v===this},matches(s){return s.split(',').includes(tag)},
             closest(){return null},querySelectorAll(){return []},getAttribute(){return null}};
        }
        const area=field(20,260,320,200,'textarea','0.10 AU/L');
        const name=field(20,40,42,22,'input','Case Twin');
        name.scrollWidth=160;
        const label=field(20,10,80,20,'label','');
        label.innerText="Patient";
        name.labels=[label];
        const open=field(64,40,25,22,'button','');
        const icon=field(66,41,12,12,'span','');
        icon.title='Open the record (F2)';
        open.querySelectorAll=()=>[icon];
        const group={querySelectorAll:s=>s.startsWith('input')?[name]:[open]};
        name.closest=s=>s.includes('many2one')?group:null;
        const root={querySelectorAll:s=>s.startsWith('input')?[name]:s.startsWith('td')?[area]:[],
            getBoundingClientRect(){return {left:0,width:800,height:300}},closest(){return null}};
        let blocked=false;
        const document={querySelector:()=>root,createElement:()=>({getContext:()=>({
            measureText:t=>({width:8*t.length})})}),elementFromPoint:(x,y)=>
            y>=innerHeight?null:y>=260?(blocked?null:area):y<40?label:x>=64?open:name};
        const check=function(){
        """ + ui._VIEW + """
        };
        const view=check('form','GL');
        blocked=true;
        const obscured=check('form','GL');
        // Report-specific source group. The name is too narrow to read,
        // and there is no standalone Patient label for its relation.
        name.labels=[];
        label.innerText='Source';
        const type=field(20,80,80,22,'select','');
        type.labels=[label];
        type.selectedOptions=[{text:'Patient'}];
        const sourceGroup={contains:e=>e===type||e===name,parentElement:root};
        type.parentElement=sourceGroup;
        name.getBoundingClientRect=()=>({left:104,top:80,width:42,height:22,right:146,bottom:102});
        document.elementFromPoint=(x,y)=>y<40?label:y<70?open:y>120?null:x<100?type:name;
        root.querySelectorAll=s=>s.startsWith('input')?[name]:s.startsWith('select,')?[type]:
            s.startsWith('label')?[label]:[];
        const grouped=check('form','GL');
        type.selectedOptions=[{text:'Other'}];
        name.scrollWidth=name.clientWidth;
        const other=check('form','GL');
        name.scrollWidth=160;
        type.selectedOptions=[{text:'Patient'}];
        sourceGroup.contains=e=>e===type;
        const unrelated=check('form','GL');
        process.stdout.write(JSON.stringify([view,obscured,grouped,other,unrelated]));
        """
        raw = subprocess.run(["node","-e",code], text=True,capture_output=True,check=True)
        visible, obscured, grouped, other, unrelated = json.loads(raw.stdout)
        self.assertIn("areaVisible", visible["flags"])
        self.assertEqual(visible["link"], dict(type="click",x=76,y=51))
        self.assertTrue(visible["display"])
        self.assertFalse(obscured["display"])
        self.assertIn("sourceGrouped", grouped["flags"])
        self.assertIn("sourceNarrow", grouped["flags"])
        self.assertEqual(grouped["link"], visible["link"])
        self.assertFalse(grouped["display"])
        self.assertIn("sourceOther",other["flags"])
        self.assertFalse(other.get("link"))
        self.assertFalse(unrelated.get("link"))

    @unittest.skipUnless(shutil.which("node"), "Node needed to parse browser observer")
    def test_observer_boundary(self):
        subprocess.run(["node","--check"], input="function probe(){"+ui._VIEW+"}",
                       text=True, check=True, capture_output=True)
        self.assertIsNone(re.search(r"\b(?:fetch|XMLHttpRequest|href|Sao|localStorage|dataset)\b",
                                    ui._VIEW))

    @unittest.skipUnless(shutil.which("node"), "Node needed for synthetic widgets")
    def test_visible_queue_headers_and_clipping(self):
        code = r"""
        const input=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const innerWidth=1300, innerHeight=800, positions=new Map();
        function cell(text,col,row){
            const e={innerText:text,cellIndex:col,clientWidth:100,scrollWidth:100,
                matches(s){return s==='td'}, contains(n){return n===this},
                getBoundingClientRect(){return {left:col*130,right:col*130+100,top:row*40,
                    bottom:row*40+24,width:100,height:24}},
                closest(s){return s==='table'?table:null},querySelector(){return null}};
            positions.set(row*10+col,e);
            return e;
        }
        const labels=['Report','Date Requested','Date of Analysis','State','Patient','Test','Material','Results'];
        const table={tHead:{rows:[{cells:labels.map((s,j)=>cell(s,j,0))}]}};
        const rows=input.rows.map((r,i)=>{
            const fields=[r.report,...r.display.map(k=>k[1])].map((s,j)=>cell(s,j,i+1));
            if(i===1) {fields[4].transparent=true; fields[7].scrollWidth=400}
            return {querySelectorAll:s=>s.includes('selection-state')?[]:fields,matches:()=>false};
        });
        const search=cell('Search',0,7);
        const root={querySelectorAll:s=>s==='tbody'?[{rows}]:[search]};
        const document={querySelector:s=>root,
          elementFromPoint:(x,y)=>positions.get(Math.floor(y/40)*10+Math.floor(x/130))};
        const getComputedStyle=el=>({visibility:'visible',opacity:el.transparent?'0':'1'});
        const check=function(){
        """ + ui._VIEW + """
        };
        process.stdout.write(JSON.stringify(check('rows',input.prefix)));
        """
        r = reader()
        raw = subprocess.run(["node","-e",code], input=json.dumps(dict(prefix=r.prefix, rows=controls(1))),
                             text=True, capture_output=True, check=True)
        rows = json.loads(raw.stdout)
        self.assertEqual(len(rows), 6)
        record = {}
        ui._observe(record, rows[1]["display"], "%m/%d/%Y")
        self.assertEqual(record["date"], r.day)
        self.assertFalse({"patient","value","unit"} & record.keys())


    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER")=="1", "offline Chromium geometry")
    def test_only_readonly_sao_close_submit(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                def dismiss(text="Close", title="Close", dialog="window-form", extra="", style=""):
                    page.set_content(f"""
                      <div id="tabs"></div><div role="dialog" class="{dialog} modal in">
                        <form class="modal-content"><div class="modal-body"><input readonly /></div>
                        <div class="modal-footer"><button class="btn btn-primary" type="submit"
                          title="{title}" style="{style}">{text}</button>{extra}</div></form>
                      </div>""")
                    obj = page.evaluate("()=>(function(){"+ui._VIEW+"})('modal','GL')")
                    if text=="Save" and dialog=="window-form":
                        self.assertIn("submitWrite",obj["flags"])
                        self.assertFalse(obj["ownsFocus"])
                        page.locator("button").first.focus()
                        focused = page.evaluate("()=>(function(){"+ui._VIEW+"})('modal','GL')")
                        self.assertTrue(focused["ownsFocus"])
                        self.assertNotIn("dismiss", focused)
                    return obj.get("dismiss")
                self.assertEqual(dismiss()["kind"], "Close")
                for wrong in ("Save","Delete","Apply changes","Add","OK","", "Close and save"):
                    self.assertIsNone(dismiss(text=wrong))
                self.assertIsNone(dismiss(title="Save"))
                self.assertIsNone(dismiss(dialog="generic"))
                self.assertIsNone(dismiss(extra='<button type="button">Add</button>'))
                self.assertIsNone(dismiss(style="opacity:0"))
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
