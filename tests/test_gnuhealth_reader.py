"""Offline GNU station contracts, no DB, server, GeckoDriver or model."""

import hashlib
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

try:
    from native_ext import engine, gnuhealth as g, gnuhealth_server as wsgi
    from pilot.runner import InvalidAction
except ModuleNotFoundError as exc:
    if exc.name != "pilot":
        raise
    raise unittest.SkipTest("Requires the pinned native pilot archive") from None


def reader(profile=1, pattern=1):
    return g.Reader(Path(), Path(), profile, pattern)


def readback(seed):
    result = []
    for i, row in enumerate(seed, 1):
        record = dict(row)
        enabled = record.pop("active")
        result.append(dict(record, puid=row["code"], person=enabled, chart=enabled, contact=enabled,
                           party_id=i, chart_id=i+10, contact_id=i+20))
    return result


class GNUStationTest(unittest.TestCase):
    def test_pins_and_seed(self):
        self.assertEqual(hashlib.sha256(Path(g.gh.__file__).read_bytes()).hexdigest(), g._PILOT)
        self.assertEqual(len(set(g._PINS.values())), 6)
        for profile, kind in enumerate(("com", "sec", "ter", "tcm", "mch", "reh"), 1):
            for pattern in range(1, 6):
                r = reader(profile, pattern)
                self.assertEqual(r.dump.name, kind + ".dump")
                self.assertEqual(r.pin, g._PINS[kind])
                self.assertEqual(g._seed(profile, pattern), r.rows)
                live = g._readback(readback(r.rows), r.rows)
                self.assertEqual(live, g.validate_pair(live, profile, pattern))
                self.assertTrue(all(len(row["code"]) == 8 for row in live))

    def test_strict_active_and_linkage(self):
        seed = reader().rows
        for field, value in [("phone", None), ("puid", None), ("puid", "ZZ"), ("party_id", 0), ("chart_id", 12),
                             ("contact_id", 22), ("code", ""), ("name", ""), ("birthDate", "")]:
            raw = readback(seed)
            raw[0]["telephone" if field == "phone" else field] = value
            with self.assertRaises(ValueError):
                g._readback(raw, seed)
        for flag in ("person", "contact", "chart"):
            raw = readback(seed)
            next(r for r in raw if not r[flag])[flag] = True
            with self.assertRaises(ValueError):
                g._readback(raw, seed)
        raw = readback(seed)
        with self.assertRaises(ValueError):
            g._readback(raw[:-1], seed)

    def test_synthetic_scorer_grid(self):
        for p in range(1, 7):
            for c in range(1, 6):
                factory = engine.factory(engine.selector("gnuhealth", p, c), reference=True)
                r = factory(Path(), Path()).reader
                rows = g._readback(readback(r.rows), r.rows)
                mock = dict(role=True, read_only=True, preserved=True,
                            tables=len(g._REQUIRED), records=rows)
                self.assertTrue(all(engine.truth_controls(rows, mock, p, c).values()))

    def test_unsafe_fixture(self):
        rows = g.fixture(1, 1)
        rows[0]["name"] += "'"
        with patch.object(g, "fixture", return_value=rows), self.assertRaises(ValueError):
            g._seed(1, 1)

    def test_exact_witness(self):
        expected = [2, 4]
        self.assertTrue(wsgi._pair([{"id": 4}, {"id": 2}], expected))
        self.assertTrue(wsgi._pair([2, 4], expected))
        for sample in ([2], [2, 4, 5], [4, 5], [4, 4], [{"id": 4}, {}], None):
            self.assertFalse(wsgi._pair(sample, expected))

    def test_session_and_mutation(self):
        r = reader()
        r.role, r.users["front"] = "front", 4
        r._actor, r._sql, r.audit = Mock(return_value=4), Mock(return_value="1"), Mock()
        for events, verdict in [
            ("login\npair\nparty_read", (True, True)),
            ("login", (False, True)),
            ("login\nparty_read", (False, True)),
            ("login\npair\nparty_read\nmutation", (True, False)),
            ("login\npair\nparty_read\nactor_change", (False, True)),
            ("login\npair\nparty_read\nlogin", (False, True)),
        ]:
            r.audit.read_text.return_value = events
            self.assertEqual(r._session(), verdict)
        r.audit.read_text.return_value = "login\npair\nparty_read"
        r._sql.return_value = "2"
        self.assertFalse(r._session()[0])
        r.audit.read_text.return_value = ""
        with self.assertRaises(ValueError):
            r._session()

    def test_no_missing_guards(self):
        r = reader()
        guards = dict.fromkeys(g._REQUIRED, True)
        r._sql = Mock(return_value=json.dumps(guards))
        self.assertEqual(r._scope(), sorted(guards))
        guards["party_contact_mechanism"] = False
        r._sql.return_value = json.dumps(guards)
        with self.assertRaises(ValueError):
            r._scope()
        del guards["party_contact_mechanism"]
        r._sql.return_value = json.dumps(guards)
        with self.assertRaises(ValueError):
            r._scope()

    def test_acl_and_rolled_back_writes(self):
        r = reader()
        r.users["front"] = 4
        for fields in ("t|t|t", "f|t|t", "t|f|t", "t|t|f", "", "t||t"):
            r._sql = Mock(return_value=fields)
            self.assertEqual(r._readonly(), fields == "t|t|t")
        guards = g._install(r.rows)
        self.assertIn("BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE", guards)
        self.assertIn("party_party(code,ref,name", guards)
        self.assertIn("SELECT code,code,name", guards)
        self.assertIn("nextval('s017_attempts')", guards)

    def test_display_parsing(self):
        row = reader().rows[0]
        tel = row["telephone"]
        values = [row["code"], tel[:3] + " " + tel[3:],
                  g.date.fromisoformat(row["birthDate"]).strftime("%d/%m/%Y")]
        out = {}
        g._collect(out, values, "%d/%m/%Y")
        self.assertEqual(out, {k: row[k] for k in ("code", "birthDate", "telephone")})
        with self.assertRaisesRegex(g.EpisodeError, "gnu_conflicting_visible_code"):
            g._collect(out, [reader().rows[1]["code"]], "%d/%m/%Y")

    def test_localized_dob(self):
        day = g.date.fromisoformat(reader().rows[0]["birthDate"])
        for fmt in ("%d %b %Y", "%B %d, %Y", "%Y/%m/%d", "%m-%d-%Y"):
            out = {}
            g._collect(out, [day.strftime(fmt)], "%m/%d/%Y")
            self.assertEqual(out, {"birthDate": day.isoformat()})

    @unittest.skipUnless(shutil.which("node"), "Node needed for synthetic widget checks")
    def test_composite_and_read_only_widgets(self):
        script = r"""
            const data=JSON.parse(require('fs').readFileSync(0,'utf8'));
            const document = {querySelectorAll(){return []}};
            const innerWidth=800, innerHeight=600;
            const root = {contains:()=>true, closest:()=>null,
                getBoundingClientRect:()=>({left:0,width:800,top:0,bottom:600})};
            const getComputedStyle = e => ({visibility:'visible', opacity:e.hidden?'0':'1',
                pointerEvents:e.readonly?'none':'auto'});
            const field=(text, i, options={})=>({
                value:text, innerText:text, parentElement:root, clientWidth:200, scrollWidth:200,
                contains(x){return x===this}, matches(){return !!this.readonly},
                getBoundingClientRect:()=>({left:0,right:200,width:200,height:20,top:i*30,bottom:i*30+20}),
                ...options
            });
            const fields=[
                field(data.row.name + ' [' + data.row.code + ']',0),
                field(data.row.birthDate,1,{readonly:true}),
                field(data.row.telephone,2),
                field(data.decoy.code,3,{hidden:true}),
                field(data.decoy.birthDate,4,{scrollWidth:400}),
                field(data.decoy.telephone,5),
            ];
            document.elementFromPoint=(x,y)=> {
                if(x>=200 || y>=180) return root;
                const el=fields[Math.floor(y/30)];
                return el.readonly || el===fields[5] ? root : el;
            };
            document.querySelector=()=>root;
            root.querySelectorAll=()=>fields;
            const display = function() {
        """ + g._VISIBLE + """
            };
            const ui = display('form', data.row.name);
            process.stdout.write(JSON.stringify(ui.values));
        """
        row, decoy = reader().rows[:2]
        result = subprocess.run(["node", "-e", script], text=True, capture_output=True, check=True,
                                input=json.dumps(dict(row=row, decoy=decoy)))
        self.assertEqual(set(json.loads(result.stdout)), {row[k] for k in ("code","birthDate","telephone")})

    @patch.object(g.time, "sleep")
    def test_form_gate_lists_missing_only(self, _):
        r = reader()
        r.date_format = "%m/%d/%Y"
        tab = {"kind":"person", "slot":0, "click":{"type":"click","x":10,"y":5}}
        r._visible = Mock(return_value={"values":[r.rows[0]["telephone"]], "birthDate":[tab],
                          "code":[], "telephone":[], "flags":["tabs","nested","private"], "move":None})
        actions = []
        with self.assertRaises(g.EpisodeError) as error:
            r._form(actions.append, {}, {"first","switch"})
        self.assertEqual(actions, [tab["click"]])
        self.assertEqual(str(error.exception), "gnu_missing_code_birthDate_first_switch_person_tabs_rows")
        self.assertTrue(re.fullmatch(r"gnu_[a-zA-Z_ ()-]{1,110}", str(error.exception)))

    @patch.object(g.time, "sleep")
    def test_optional_column_gui_only(self, _):
        r = reader()
        r.date_format = "%m/%d/%Y"
        r._await = Mock(return_value=[{"values":[]}]*2)
        click = {"type":"click","x":10,"y":8}
        r._visible = Mock(side_effect=[click, {"code":click}, None])
        actions = []
        self.assertTrue(r._columns(actions.append))
        self.assertEqual(actions,[click,click,{"type":"press","key":"Escape"}])

    @patch.object(g.time, "sleep")
    def test_reference_uses_only_visible_facts(self, _):
        r = reader(2, 3)
        r.date_format = "%m/%d/%Y"
        r._sql = Mock(side_effect=AssertionError("SQL during reference"))
        visible = g._readback(readback(reader(3, 4).rows), reader(3, 4).rows)
        click = {"type": "click", "x": 20, "y": 50}
        rows = [dict(click=click, values=[x["code"]]) for x in visible]
        r._await = lambda what: {"rows": rows, "queue": True, "opened": True, "switch": click}[what]
        forms = iter([{"values": [x["birthDate"], x["telephone"]]} for x in visible])
        r._visible = lambda what: next(forms) if what == "form" else None if what == "chooser" else click
        actions = []
        self.assertEqual(r.reference(actions.append), visible)
        self.assertEqual(len(actions), 5)
        r._sql.assert_not_called()

    def test_state_and_action_boundary(self):
        r = reader()
        with self.assertRaises(ValueError):
            r.observe()
        with self.assertRaises(ValueError):
            r.verify()
        r.gui, r.screen = Mock(), (640, 480)
        r.gui.script.return_value = True
        with self.assertRaises(ValueError):
            r.observe()
        with self.assertRaises(InvalidAction):
            r.act({"type": "click", "x": 640, "y": 0})
        r.gui.act.assert_not_called()

    def test_verify_independent_gates(self):
        r = reader()
        r.initial = r.baseline = "baseline"
        r.role = "front"
        r.tables = sorted(g._REQUIRED)
        r._scope = Mock(return_value=r.tables)
        r._session = Mock(return_value=(True, True))
        r._records = Mock(return_value=(g._readback(readback(r.rows), r.rows), None))
        r._snapshot = Mock(return_value="changed")
        r._readonly = Mock(return_value=True)
        result = r.verify()
        self.assertFalse(result["preserved"])
        self.assertTrue(result["read_only"])
        r._session.return_value = (True, False)
        r._snapshot.return_value = "baseline"
        result = r.verify()
        self.assertTrue(result["preserved"])
        self.assertFalse(result["read_only"])
