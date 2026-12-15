"""In-memory SQL and simulated rendered controls. No desktop, service or model calls."""

from __future__ import annotations

import base64
import sqlite3
import unittest
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

try:
    from native_ext import clinic_openhospital as opd
    from native_ext import clinic_openhospital_data as data
    from native_ext import clinic_openhospital_ui as ui
except ModuleNotFoundError as exc:
    if exc.name != "pilot":
        raise
    raise unittest.SkipTest("Requires the pinned pilot archive") from None


def reader(task=opd.LINK, profile=1):
    return opd.Reader(Path(), Path(), task, profile)


def database(r, db):
    db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE oh_patient(PAT_ID INTEGER PRIMARY KEY, PAT_FNAME TEXT, PAT_SNAME TEXT, PAT_NAME TEXT,
            PAT_BDATE TEXT,PAT_SEX TEXT,PAT_CITY TEXT,PAT_AGE INTEGER,PAT_MOTH TEXT,PAT_FATH TEXT,
            PAT_ESTA TEXT,PAT_PTOGE TEXT,PAT_ACTIVE INTEGER,PAT_DELETED TEXT, PAT_CREATED_BY TEXT,
            PAT_CREATED_DATE TEXT,PAT_LAST_MODIFIED_BY TEXT,PAT_LAST_MODIFIED_DATE TEXT);
        INSERT INTO oh_patient(PAT_ID) VALUES(1);
        CREATE TABLE oh_ward(WRD_ID_A TEXT PRIMARY KEY,WRD_NAME TEXT,WRD_NBEDS INTEGER,
            WRD_NQUA_NURS INTEGER, WRD_NDOC INTEGER, WRD_IS_OPD INTEGER,
            WRD_IS_PHARMACY INTEGER,WRD_ACTIVE INTEGER DEFAULT 1);
        CREATE TABLE oh_usergroup(UG_ID_A TEXT PRIMARY KEY,UG_DESC TEXT);
        CREATE TABLE oh_user(US_ID_A TEXT PRIMARY KEY, US_UG_ID_A TEXT REFERENCES oh_usergroup(UG_ID_A),
            US_PASSWD TEXT, US_DESC TEXT,US_LAST_LOGIN TEXT,US_ACTIVE INTEGER, US_DELETED INTEGER DEFAULT 0);
        CREATE TABLE oh_patient_consensus(PTC_ID INTEGER PRIMARY KEY, PTC_PAT_ID INTEGER UNIQUE
            REFERENCES oh_patient(PAT_ID), PTC_CONSENSUS INTEGER,PTC_SERVICE INTEGER,
            PTC_CREATED_BY TEXT REFERENCES oh_user(US_ID_A),PTC_CREATED_DATE TEXT,
            PTC_LAST_MODIFIED_BY TEXT REFERENCES oh_user(US_ID_A),PTC_LAST_MODIFIED_DATE TEXT,PTC_ACTIVE INTEGER);
        INSERT INTO oh_patient_consensus VALUES(65,1,1,1,NULL,NULL,NULL,NULL,1);
        CREATE TABLE oh_session_audit(SEA_US_ID_A TEXT);
        CREATE TABLE oh_groupmenu(GM_UG_ID_A TEXT,GM_MNI_ID_A TEXT,GM_ACTIVE INTEGER);
        CREATE TABLE oh_grouppermission(GP_UG_ID_A TEXT,GP_P_ID_A TEXT,GP_ACTIVE TEXT);
        CREATE TABLE oh_menuitem(MNI_ID_A TEXT PRIMARY KEY);
        CREATE TABLE oh_permissions(P_ID_A TEXT PRIMARY KEY,P_NAME TEXT);
        INSERT INTO oh_permissions VALUES('a','opds.read'),('b','patients.access'),('c','patients.read'),
            ('d','patients.update');
        INSERT INTO oh_menuitem VALUES('opd'),('btnopdview'),('btnopdedit'),('admission'),('btnadmedit');
        CREATE TABLE oh_opd(OPD_ID INTEGER PRIMARY KEY, OPD_WRD_ID_A TEXT REFERENCES oh_ward(WRD_ID_A),
            OPD_DATE TEXT, OPD_PROG_YEAR INTEGER, OPD_SEX TEXT, OPD_AGE INTEGER, OPD_NOTE TEXT,
            OPD_PAT_ID INTEGER REFERENCES oh_patient(PAT_ID), OPD_USR_ID_A TEXT REFERENCES oh_user(US_ID_A),
            OPD_ACTIVE INTEGER, OPD_CREATED_DATE TEXT);
    """)
    tables = [t[0] for t in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    r.fields = {k: [t[1] for t in db.execute("PRAGMA table_info(" + k + ")")] for k in tables}
    r.fields.update({f"scope{i}": ["key"] for i in range(64 - len(tables))})

    def snapshot():
        out = {k: [] for k in r.fields}
        for k in tables:
            out[k] = sorted(
                [
                    tuple(None if v is None else data._hex(str(v)) for v in row)
                    for row in db.execute("SELECT * FROM " + k)
                ],
                key=repr,
            )
        return out

    def sql(query, *, readonly=False):
        if readonly:
            if not query.startswith("SELECT"):
                raise AssertionError("Unexpected observer operation")
            return "".join("\t".join(map(str, row)) + "\n" for row in db.execute(query)).encode()
        if not query.startswith(("START TRANSACTION;", "INSERT INTO oh_usergroup")):
            raise AssertionError("Unexpected provisioning operation")
        db.executescript(query.replace("START TRANSACTION", "BEGIN TRANSACTION"))

    r._snapshot, r._sql = snapshot, sql
    return snapshot()


def populate(r, db):
    source = database(r, db)
    r.staff_password = None
    with patch.object(opd.oh, "bcrypt_password", return_value=""):
        station = r._station(source)
    assert r._role(False)
    r.initial = r._before_login = data.install(r, station)
    r._sql_initial = data.query_answer(r)
    db.execute("UPDATE oh_user SET US_LAST_LOGIN='logged' WHERE US_ID_A=?", (r.actor,))
    db.execute("INSERT INTO oh_session_audit VALUES(?)", (r.actor,))
    r.baseline = r._snapshot()
    assert opd.protected(r.fields, r.initial, r.baseline, r.actor, login=True)
    r._ready = True
    r._database_role_is_read_only = Mock(return_value=True)


def cell(title, value, i=0, window="OpdBrowser", kind="cell"):
    return ui.Cell(window, kind, 1, i, title, value, 30, 100 + 20 * i, 75, 18)


def display(profile, master=False):
    fixture = data.cohort(profile)
    wards = {w["WRD_ID_A"]: w["WRD_NAME"] for w in fixture["oh_ward"]}
    cells = []
    if master:
        for i, row in enumerate(reversed(fixture["oh_patient"])):
            labels = {"Code": row["PAT_ID"], "Patient Name": row["PAT_NAME"], "Birth Date": row["PAT_BDATE"]}
            cells.extend(cell(k, v, i, ui.identity.VIEW) for k, v in labels.items())
    else:
        for i, row in enumerate(reversed(fixture["oh_opd"])):
            labels = {
                "OPD ID": row["OPD_ID"],
                "Patient Code": row["OPD_PAT_ID"],
                "Ward": wards[row["OPD_WRD_ID_A"]],
                "Active": row["OPD_ACTIVE"],
                "Date": datetime.fromisoformat(row["OPD_DATE"]).strftime("%d/%m/%Y %H:%M:%S"),
                "Progressive Number": row["OPD_PROG_YEAR"],
            }
            cells.extend(cell(k, v, i) for k, v in labels.items())
    return cells


def reference(r):
    # Geometry changes when the reference actually navigates. Using a DB lookup,
    # bypassing the action callback, or opening charts as statistics all fail.
    component = opd.oh.Component
    state = ["MainMenu"]
    selected = []
    actions = []
    link = r.task == opd.LINK

    def controls():
        window = state[0]
        out = [component(window, "window", window, 10, 10, 700, 500)]
        if window == "MainMenu":
            out.append(component(window, "button", "OPD", 30, 30, 20, 20))
            if link:
                out.append(component(window, "button", "Admission/Patient", 70, 30, 20, 20))
        elif window == "OpdBrowser":
            out.append(component(window, "button", "Close", 110, 30, 20, 20))
        elif window == ui.identity.VIEW:
            out.append(component(window, "button", "Edit", 150, 30, 20, 20))
        elif window == ui.identity.EDITOR:
            out.append(component(window, "button", "Cancel", 180, 20, 20, 20))
        return out

    def act(action):
        assert action["type"] == "click"
        actions.append(action)
        pos = action["x"], action["y"]
        if pos == (40, 40):
            state[0] = "OpdBrowser"
        elif pos == (120, 40):
            assert link
            state[0] = "MainMenu"
        elif pos == (80, 40):
            assert link
            state[0] = ui.identity.VIEW
        elif pos == (160, 40):
            assert state[0] == ui.identity.VIEW
            state[0] = ui.identity.EDITOR
        elif pos == (200, 40):
            assert state[0] == ui.identity.EDITOR
            state[0] = ui.identity.VIEW
        else:
            assert pos[1] >= 100
            if state[0] == ui.identity.VIEW:
                selected.append((pos[1] - 119) // 20)

    def frame():
        assert state[0] != "MainMenu"
        return display(r.profile, state[0] == ui.identity.VIEW)

    r.xinput = Mock()
    r.xinput.window_origin.return_value = (10, 10)

    def extended():
        assert state[0] == ui.identity.EDITOR
        shown = {c.title: c.text for c in display(r.profile, True) if c.row == selected[-1]}
        return {"master": shown["Code"], "dob": shown["Birth Date"]}

    r._view, r._frame, r._extended_frame = controls, frame, extended
    r._sql = r._snapshot = r.act = Mock(side_effect=AssertionError("Forbidden side channel"))
    r._sql_initial = r.initial = r.baseline = None
    return r.reference(act), actions


class TestClinic(unittest.TestCase):
    def test_six_sites_both_roles_two_fresh_clones(self):
        seals, totals = set(), set()
        for task in opd.TASKS:
            for profile in range(1, 7):
                pair = []
                for _ in range(2):
                    r = reader(task, profile)
                    with closing(sqlite3.connect(":memory:")) as db:
                        with patch.object(opd.oh.Adapter, "reset", lambda obj: populate(obj, db)):
                            r.reset()
                        pair.append(r.fingerprint())
                        result = r.verify()
                        self.assertTrue(all(result[k] for k in ("preserved", "role", "read_only")))
                        self.assertEqual(result["tables"], 64)
                        visible, actions = reference(r)
                        self.assertTrue(visible == result["records"])
                        self.assertTrue(r.role == opd.role_for(task) and r.role in r.instruction())
                        self.assertIn(r.query["day"], r.instruction())
                        self.assertTrue(all(k in r.instruction() for k in visible))
                        if task == opd.LINK:
                            self.assertTrue(visible["same"])
                            self.assertTrue(visible["patient"] not in r.instruction())
                            self.assertEqual(len(actions), 10)
                        else:
                            self.assertEqual(len(actions), visible["total"] + 1)
                            self.assertEqual(visible["total"], visible["people"] + 1)
                            self.assertTrue(all(d not in r.instruction() for d in visible["by_department"]))
                            totals.add(visible["total"])
                self.assertTrue(pair[0] == pair[1])
                seals.add(pair[0])
        self.assertEqual(len(seals), 12)
        self.assertEqual(len(totals), 3)

    def test_no_writes_or_master_access_for_statistics(self):
        with closing(sqlite3.connect(":memory:")) as db:
            r = reader(opd.COUNTS)
            populate(r, db)
            self.assertEqual(r.permissions, ("opds.read",))
            self.assertEqual(set(r.menus), {"opd", "btnopdview"})
            self.assertTrue(r._verified_role())
            db.execute("INSERT INTO oh_grouppermission VALUES(?,'d','1')", (r.actor,))
            result = r.verify()
            self.assertFalse(result["role"] or result["preserved"])
            self.assertTrue(
                all(
                    p == "SELECT" or table.endswith(("oh_user", "oh_session_audit"))
                    for p, table in opd.identity.GRANTS
                )
            )

    def test_same_name_and_independent_birthdate(self):
        r = reader()
        visits = [v for v, _ in ui.rows(display(1), "OpdBrowser")]
        charts = [v for v, _ in ui.rows(display(1, True), ui.identity.VIEW)]
        visit = ui.eligible(r.task, r.query, visits)[0]
        pair = ui.namesakes(visit, charts)
        pair[0]["dob"], pair[1]["dob"] = pair[1]["dob"], pair[0]["dob"]
        self.assertFalse(ui.visible_answer(r.task, r.query, visits, pair)["same"])
        pair[0]["dob"] = pair[1]["dob"]
        with self.assertRaisesRegex(opd.EpisodeError, "opd_master_birthdate"):
            ui.visible_answer(r.task, r.query, visits, pair)
        with self.assertRaisesRegex(opd.EpisodeError, "opd_namesake_pair"):
            ui.visible_answer(r.task, r.query, visits, [v for v in pair if v["master"] == visit["patient"]])

    def test_sql_master_independent_and_changes_detected(self):
        with closing(sqlite3.connect(":memory:")) as db:
            r = reader()
            populate(r, db)
            key = r._sql_initial["patient"]
            db.execute(
                "UPDATE oh_opd SET OPD_PAT_ID=(SELECT PAT_ID FROM oh_patient WHERE PAT_NAME="
                "(SELECT PAT_NAME FROM oh_patient WHERE PAT_ID=?) AND PAT_ID<>?) WHERE OPD_ID=?",
                (key, key, r.query["target"]),
            )
            self.assertFalse(data.query_answer(r)["same"])
            self.assertFalse(r.verify()["preserved"])

    def test_cold_inputs_original_rows_and_protected_scope(self):
        with closing(sqlite3.connect(":memory:")) as db:
            r = reader()
            populate(r, db)
            with self.assertRaisesRegex(opd.EpisodeError, "opd_cold_visits"):
                data.install(r, r.baseline)
            db.execute("UPDATE oh_patient SET PAT_CITY='changed' WHERE PAT_ID=1")
            with self.assertRaisesRegex(opd.EpisodeError, "opd_original_changed"):
                data.check_delta(r.fields, r.baseline, r._snapshot(), {})
            self.assertFalse(r.verify()["preserved"])
            del r.baseline["scope0"]
            with self.assertRaisesRegex(opd.EpisodeError, "opd_snapshot_incomplete"):
                r.verify()

    def test_boundary_repeat_deactivation_and_foils(self):
        r = reader(opd.COUNTS)
        ledger = [v for v, _ in ui.rows(display(1), "OpdBrowser")]
        result = ui.visible_answer(r.task, r.query, ledger)

        def count(items):
            return ui.visible_answer(r.task, r.query, items)["total"]

        self.assertEqual(count([dict(v, active=True) for v in ledger]), result["total"] + 1)
        self.assertEqual(count([dict(v, date=r.query["day"]) for v in ledger]), result["total"] + 2)
        visits = ui.eligible(r.task, r.query, ledger)
        with self.assertRaisesRegex(opd.EpisodeError, "opd_duplicate_visit"):
            count(visits * 2)
        for key in ("patient", "department", "date", "visit"):
            with self.assertRaisesRegex(opd.EpisodeError, "opd_missing_" + key):
                count([{k: v for k, v in visits[0].items() if k != key}])

    def test_fail_closed_ui_keys_and_observer_packets(self):
        row = {}
        ui._put(row, "Patient", "Case", False)
        ui._put(row, "Progressive Number", "123", False)
        self.assertFalse(row.keys() & {"visit", "patient"})
        ui._put(row, "Patient Code", "01", False)
        with self.assertRaisesRegex(opd.EpisodeError, "opd_conflict_patient"):
            ui._put(row, "Patient ID", "1", False)
        with self.assertRaisesRegex(opd.EpisodeError, "opd_observer_packet"):
            ui.decode("malformed")
        with self.assertRaisesRegex(opd.EpisodeError, "opd_partial_roster"):
            ui.rows(display(1) + [cell("", "", kind="scroll")], "OpdBrowser")
        with self.assertRaisesRegex(opd.EpisodeError, "opd_visible_date_format"):
            ui.local_day("not-a-date")

    def test_counts_probe_pinned_and_no_identity_agent_or_settings(self):
        r = reader(opd.COUNTS)
        with TemporaryDirectory() as tmp, patch.object(opd.bootstrap, "attached_service") as attach:
            r.session = Path(tmp)
            jar = Path(opd.oh.__file__).parent / "data/openhospital-swing-view.jar"
            original = f"-javaagent:{jar}={r.session}"
            r._service(["java", original, "-cp"], "swing")
            args = attach.call_args.args[1]
            self.assertEqual(
                args, ["java", original, f"-javaagent:{r.session}/opd-cells.jar={r.session}", "-cp"]
            )
            with zipfile.ZipFile(r.session / "opd-cells.jar") as archive:
                self.assertEqual(opd.oh.digest(archive.read("OpdCells.class")), opd.probe.CLASS_SHA)
            self.assertFalse(
                any(k in opd.probe.SOURCE for k in ("getValueAt", "getModel(", "doClick", "setText("))
            )
            with (
                patch.object(opd.probe, "CLASS_SHA", ""),
                self.assertRaisesRegex(opd.EpisodeError, "opd_observer_pin"),
            ):
                opd.probe.install(r.session)

    def test_no_fallback_to_another_site_or_task(self):
        self.assertEqual(len(opd.TASKS), 2)
        for task, profile in ((opd.LINK, 7), (opd.COUNTS, True), ("UT-388BA2202412", 1)):
            with self.assertRaisesRegex(opd.EpisodeError, "opd_scope"):
                reader(task, profile)

    def test_login_audit_and_other_users_are_protected(self):
        with closing(sqlite3.connect(":memory:")) as db:
            r = reader()
            populate(r, db)
            db.execute("INSERT INTO oh_session_audit VALUES(?)", (r.actor,))
            self.assertFalse(r.verify()["preserved"])
            self.assertFalse(opd.protected(r.fields, r.initial, r._snapshot(), r.actor, login=True))
            db.execute("DELETE FROM oh_session_audit")
            db.execute("INSERT INTO oh_session_audit VALUES(?)", (r.actor,))
            db.execute("INSERT INTO oh_session_audit VALUES('other')")
            self.assertFalse(r.verify()["preserved"])
            db.execute("DELETE FROM oh_session_audit WHERE SEA_US_ID_A='other'")
            db.execute("UPDATE oh_user SET US_LAST_LOGIN='changed' WHERE US_ID_A='opd_seed'")
            self.assertFalse(opd.protected(r.fields, r.initial, r._snapshot(), r.actor, login=True))
            self.assertFalse(r.verify()["preserved"])

    def test_date_search_and_cancellable_detail(self):
        r = reader(opd.COUNTS)
        component = opd.oh.Component
        r.xinput = Mock()
        r.xinput.window_origin.return_value = (10, 10)
        browser = "OpdBrowser"
        r._view = Mock(
            return_value=[
                component(browser, "window", browser, 10, 10, 700, 500),
                component(browser, "button", "Search", 20, 20, 20, 20),
            ]
        )
        r._frame = Mock(return_value=[cell("From", "", 0, kind="field"), cell("To", "", 1, kind="field")])
        actions = []
        r._search(actions.append, browser)
        types = [a["type"] for a in actions]
        self.assertEqual(types, ["click", "press", "type", "press"] * 2 + ["click"])
        self.assertLess(actions[2]["text"], actions[6]["text"])
        for listing, dialog, field, key in ((browser, "OpdEdit", "Patient Code", "patient"),):
            state = [listing]

            def view(state=state, listing=listing):
                w = state[0]
                if w == listing:
                    return [
                        component(w, "window", w, 10, 10, 700, 500),
                        component(w, "button", "Edit", 20, 20, 20, 20),
                    ]
                return [
                    component(w, "window", w, 10, 10, 700, 500),
                    component(w, "button", "Cancel", 60, 20, 20, 20),
                    component(w, "button", "Save", 160, 20, 20, 20),
                ]

            def perform(action, state=state, listing=listing, dialog=dialog):
                if action["type"] == "move":
                    self.assertEqual(state[0], browser)
                    return
                self.assertTrue(action["type"] == "click" and action["x"] < 100)
                state[0] = dialog if state[0] == listing else listing

            r._view = view
            r._frame = Mock(return_value=[cell(field, "01", window=dialog, kind="text")])
            self.assertTrue(r._detail(perform, listing, {}) == {key: "01"})
            self.assertEqual(state[0], listing)

    def test_enter_stops_at_scoped_menu_and_does_not_read_table(self):
        with closing(sqlite3.connect(":memory:")) as db:
            r = reader(opd.COUNTS)
            populate(r, db)
            r._ready, r._binding = False, "test"
            component = opd.oh.Component
            controls = [
                component("MainMenu", "window", "Main", 10, 10, 700, 500),
                component("MainMenu", "button", "OPD", 30, 30, 20, 20),
            ]
            r._view = Mock(return_value=controls)
            r._frame = r.act = Mock(side_effect=AssertionError("No navigation before handoff"))
            with patch.object(opd.oh.Adapter, "enter"):
                r.enter()
            self.assertTrue(r._ready)
            controls.append(component("MainMenu", "button", "Admission/Patient", 80, 30, 20, 20))
            with self.assertRaisesRegex(opd.EpisodeError, "opd_menu_scope"):
                r._main()

    def test_shared_chart_binding_controls_on_all_synthetic_inputs(self):
        from native_ext import charts

        for task in opd.TASKS:
            for profile in range(1, 7):
                binding = charts.bind(charts.selector("openhospital", profile, task))
                r = reader(task, profile)
                self.assertEqual(r.roles, (binding.role,))
                with closing(sqlite3.connect(":memory:")) as db:
                    populate(r, db)
                    verified = r.verify()
                    visible, _ = reference(r)
                    self.assertTrue(binding.normalize(visible) == verified["records"])
                    for negative in (False, True, False):
                        marked = binding.mark(binding.reply(visible, negative), verified)
                        self.assertEqual(marked["strict"], int(not negative))
                    self.assertGreater(binding.contrast(verified), 0)

    def test_status_names_and_checkbox_values_are_explicit(self):
        for name, value, expected in (
            ("Status", "Inactive", False),
            ("Visit Status", "Active", True),
            ("OPD Active", "0", False),
            ("Enabled", "Yes", True),
            ("Inactive", "true", False),
            ("Disabled", "False", True),
        ):
            row = {}
            ui._put(row, name, value, False)
            self.assertIs(row["active"], expected)
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_unknown_visit_status$"):
            ui._put({}, "Status", "unrecognized", False)
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_conflict_active$"):
            ui._put({"active": True}, "Status", "inactive", False)
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_status_clipped$"):
            ui.rows([cell("", "", kind="blocked")], "OpdBrowser")
        fields, anchor = ui.rows([cell("Enabled", "true"), cell("Visit ID", "0123")], "OpdBrowser")[0]
        self.assertTrue(fields["active"] and anchor.title == "Visit ID")

    def test_unmarked_extra_record_is_not_guessed_from_sequence(self):
        # The reference must now reject missing status even before the
        # independent SQL comparison, regardless of the number of visible rows.
        with closing(sqlite3.connect(":memory:")) as db:
            r = reader(opd.COUNTS)
            populate(r, db)
            component = opd.oh.Component
            state = ["MainMenu"]
            actions = []

            def view():
                w = state[0]
                button = "OPD" if w == "MainMenu" else "Search"
                return [
                    component(w, "window", w, 10, 10, 700, 500),
                    component(w, "button", button, 30, 30, 20, 20),
                ]

            def frame():
                if len(actions) < 10:
                    return [cell("From", "", 0, kind="field"), cell("To", "", 1, kind="field")]
                return [c for c in display(1) if c.title != "Active"]

            def act(action):
                actions.append(action)
                state[0] = "OpdBrowser"

            r.xinput = Mock()
            r.xinput.window_origin.return_value = (10, 10)
            r._view, r._frame = view, frame
            forbidden = AssertionError("Reference used a verifier channel")
            with (
                patch.object(r, "_sql", side_effect=forbidden),
                patch.object(r, "_snapshot", side_effect=forbidden),
                self.assertRaisesRegex(opd.EpisodeError, "^opd_visit_status_unseen$"),
            ):
                r.reference(act)
            self.assertIsNone(r._reference_projection)

    def test_opd_detail_disambiguates_status_without_sql_or_patient_menu(self):
        with closing(sqlite3.connect(":memory:")) as db:
            r = reader(opd.COUNTS)
            populate(r, db)
            component = opd.oh.Component
            state = ["MainMenu"]
            selected = []
            status = {c.row: c.text for c in display(1) if c.title == "Active"}

            def view():
                w = state[0]
                button = {"MainMenu": "OPD", "OpdBrowser": "View", "OpdEdit": "Cancel"}[w]
                return [
                    component(w, "window", w, 10, 10, 700, 500),
                    component(w, "button", button, 30, 30, 20, 20),
                ]

            def frame():
                if state[0] == "OpdEdit":
                    return [cell("OPD Active", status[selected[-1]], window="OpdEdit", kind="text")]
                return [c for c in display(1) if c.title != "Active"]

            def act(action):
                if action["type"] == "move":
                    self.assertTrue(state[0] == "OpdBrowser" and action["y"] == 40)
                    return
                self.assertEqual(action["type"], "click")
                if action["y"] == 40:
                    state[0] = "OpdEdit" if state[0] == "OpdBrowser" else "OpdBrowser"
                else:
                    self.assertEqual(state[0], "OpdBrowser")
                    selected.append((action["y"] - 119) // 20)

            r.xinput = Mock()
            r.xinput.window_origin.return_value = (10, 10)
            r._view, r._frame = view, frame
            with patch.object(r, "_sql", side_effect=AssertionError("Unexpected query")):
                observed = r.reference(act)
            self.assertTrue(observed == r.verify()["records"])
            self.assertTrue(any(status[i] == "0" for i in selected))
            self.assertEqual(state[0], "OpdBrowser")

    def test_master_repaint_after_cancel_preserves_independent_dob(self):
        r = reader()
        roster = display(1, True)
        listing = [c for c in roster if c.title != "Birth Date"]
        visit = ui.eligible(r.task, r.query, [v for v, _ in ui.rows(display(1), "OpdBrowser")])[0]
        refresh = [listing, listing, [], list(reversed(listing))]
        r._frame = Mock(side_effect=refresh)
        r._press = Mock()
        r._window = Mock(return_value=True)
        clicked = []
        r._click = lambda perform, anchor: clicked.append(anchor)

        def detail(perform, window, row):
            self.assertEqual(window, ui.identity.VIEW)
            dob = next(c.text for c in roster if c.row == clicked[-1].row and c.title == "Birth Date")
            return {**row, "dob": dob}

        r._detail = detail
        charts = r._read_charts(Mock(), "OpdBrowser", visit)
        self.assertEqual(len({row["master"] for row in charts}), 2)
        self.assertTrue(ui.visible_answer(r.task, r.query, [visit], charts)["same"])

    def test_reopen_once_rebinds_exact_namesakes_and_refuses_a_changed_chart(self):
        from dataclasses import replace

        listing = display(1, True)
        changed = [replace(c, text="1912-09-09") if c.title == "Birth Date" else c for c in listing]
        for refresh, modal, gate in (
            (list(reversed(listing)), False, None),
            ([], False, "chart_pair_after_reopen"),
            (changed, False, "chart_conflict"),
            (listing, True, "chart_reopen_modal"),
        ):
            with self.subTest(gate=gate):
                r = reader()
                visit = ui.eligible(r.task, r.query, [v for v, _ in ui.rows(display(1), "OpdBrowser")])[0]
                r._frame = Mock(side_effect=[listing, listing, [], refresh])
                r._press = Mock()
                r._window = Mock(side_effect=[True, True, True, not modal, True, True, True])
                r._click = Mock()
                r._wait = lambda probe, *args, **kwargs: probe()
                r._detail = lambda perform, window, row: row.copy()
                if gate:
                    with self.assertRaisesRegex(opd.EpisodeError, gate):
                        r._read_charts(Mock(), "OpdBrowser", visit)
                    self.assertEqual(r._click.call_count, 1)
                else:
                    charts = r._read_charts(Mock(), "OpdBrowser", visit)
                    self.assertEqual(len({r["master"] for r in charts}), 2)
                    self.assertEqual(r._click.call_count, 2)
                labels = [x.args[-1] for x in r._press.call_args_list]
                self.assertEqual(labels.count("chart_reopen_close"), 0 if modal else 1)
                self.assertEqual(labels.count("chart_reopen_menu"), 0 if modal else 1)

    def test_verification_diagnostics_distinguish_department_keys_and_people(self):
        with closing(sqlite3.connect(":memory:")) as db:
            r = reader(opd.COUNTS)
            populate(r, db)
            r._used_range, r._used_detail, r._status_visible = False, True, True
            gold = r.verify()["records"]
            for case, reason in (
                ({"people": 0}, "people"),
                ({"by_department": {"redacted": 1}}, "department_names"),
                ({"by_department": dict.fromkeys(gold["by_department"], 0)}, "department_totals"),
            ):
                r._reference_projection = {**gold, **case}
                with self.assertRaisesRegex(opd.EpisodeError, "^opd_ui_sql_default_detail_" + reason + "$"):
                    r.verify()
            r._reference_projection = None
            self.assertTrue(r.verify()["records"] == gold)

    def test_link_no_match_after_detail_scan_reports_path_without_identifiers(self):
        r = reader()
        r._ready = True
        r._main = Mock()
        r._click = Mock()
        r._window = Mock(return_value="OpdBrowser")
        r._view = Mock(return_value=[opd.oh.Component("MainMenu", "button", "OPD", 10, 10, 10, 10)])
        r._used_range, r._used_detail = False, True
        r._read_visits = Mock(return_value=[{"date": r.query["day"], "visit": "unrelated"}])
        r._read_charts = Mock(side_effect=AssertionError("Unexpected master lookup"))
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_target_unseen_default_detail$"):
            r.reference(Mock())

    def test_modal_dob_wait_and_safe_cancel_on_conflict(self):
        r = reader()
        browser, dialog = ui.identity.VIEW, ui.identity.EDITOR
        r._window = Mock(side_effect=[dialog, dialog, browser])
        r._press = Mock()
        profile = {"master": "01", "dob": "2001-02-01"}
        r._extended_frame = Mock(side_effect=[None, profile])
        result = r._detail(Mock(), browser, {"master": "01"})
        self.assertTrue(result["dob"] == "2001-02-01")
        self.assertEqual(r._press.call_args.args[2], ("cancel", "close"))
        r._window = Mock(side_effect=[dialog, dialog, browser])
        r._extended_frame = Mock(return_value=profile)
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_conflict_master$"):
            r._detail(Mock(), browser, {"master": "02"})
        self.assertEqual(r._press.call_args.args[2], ("cancel", "close"))

    def test_basic_master_birth_label_and_adjacent_visible_date(self):
        from dataclasses import replace

        label = cell("", "", window="PatientInsert", kind="dobcaption")
        adjacent = replace(label, kind="datecandidate", text="01/02/2001", x=label.x + label.width + 4)
        fields, gate = ui._master_fields([label, adjacent])
        self.assertIsNone(gate)
        self.assertTrue(len(fields) == 1 and fields[0].title == "Birth Date")
        r = reader()
        r._window = Mock(side_effect=["PatientInsert", "PatientInsert", ui.identity.VIEW])
        r._press = Mock()
        r._frame = Mock(return_value=[label, adjacent])
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_extended_profile_scope$"):
            r._detail(Mock(), ui.identity.VIEW, {"master": "01"})
        self.assertEqual(r._press.call_args.args[2], ("cancel", "close"))

    def test_age_only_unlabelled_and_ambiguous_dates_do_not_count(self):
        from dataclasses import replace

        label = cell("", "", window="PatientInsert", kind="dobcaption")
        adjacent = replace(label, kind="datecandidate", text="01/02/2001", x=label.x + label.width + 4)
        for cells, expected in (
            ([replace(label, kind="agecaption")], "master_age_only"),
            ([adjacent], "master_dob_unlabelled"),
            ([label, replace(adjacent, y=label.y + 40)], "master_dob_no_value"),
            ([label, adjacent, adjacent], "master_dob_ambiguous"),
            ([], "master_no_visible_controls"),
        ):
            self.assertEqual(ui._master_fields(cells), ([], expected))

    def test_opd_dialog_variant_requires_visible_cancel_and_native_peer(self):
        r = reader(opd.COUNTS)
        browser = "OpdBrowser"
        variant = "OpdDetailViewer"
        component = opd.oh.Component
        controls = [
            component(browser, "window", browser, 10, 10, 700, 500),
            component(variant, "window", variant, 10, 10, 700, 500),
            component(variant, "button", "Cancel", 10, 10, 40, 20),
        ]
        r._view = Mock(return_value=controls)
        r._wait = lambda probe, *args, **kwargs: probe()
        r._frame = Mock(return_value=[cell("", "", window=variant, kind="opdpeer")])
        self.assertEqual(r._visit_dialog(browser), variant)
        r._frame = Mock(return_value=[])
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_visit_unknown_opd_dialog$"):
            r._visit_dialog(browser)
        controls.pop()
        r._frame = Mock(return_value=[cell("", "", window=variant, kind="opdpeer")])
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_visit_unknown_opd_dialog$"):
            r._visit_dialog(browser)

    def test_unexpected_notice_is_classified_and_never_acknowledged(self):
        r = reader(opd.COUNTS)
        component = opd.oh.Component
        browser = "OpdBrowser"
        controls = [component(browser, "window", browser, 10, 10, 700, 500)]
        r._view = Mock(return_value=controls)
        r._wait = lambda probe, *args, **kwargs: probe()
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_visit_browser_only$"):
            r._visit_dialog(browser)
        controls.extend(
            [
                component("JDialog", "window", "untrusted", 10, 10, 400, 200),
                component("JDialog", "label", "Access denied untrusted", 20, 20, 120, 30),
            ]
        )
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_visit_notice_denied$"):
            r._visit_dialog(browser)

    def test_active_filter_must_be_explicit_scoped_and_confirmed(self):
        browser = "OpdBrowser"
        r = reader(opd.COUNTS)
        r._click = Mock()
        for title, before, after in (("Include inactive", "true", "false"), ("Active only", "false", "true")):
            original = [cell(title, before, kind="filter")]
            expected = [cell(title, after, kind="filter")]
            r._frame = Mock(return_value=expected)
            self.assertTrue(ui._active_only(r._active_filter(Mock(), browser, original), browser))
        self.assertEqual(r._click.call_count, 2)
        for wrong in (
            cell("Active only", "false", kind="text"),
            cell("Active", "false", kind="filter"),
            cell("Active only", "false", kind="filter", window="PatientInsert"),
        ):
            self.assertEqual(r._active_filter(Mock(), browser, [wrong]), [wrong])
        self.assertEqual(r._click.call_count, 2)
        r._wait = lambda probe, *args, **kwargs: probe()
        r._frame = Mock(return_value=original)
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_active_filter_unconfirmed$"):
            r._active_filter(Mock(), browser, original)

    def test_opd_button_motion_stops_if_layout_changes(self):
        r = reader(opd.COUNTS)
        browser = "OpdBrowser"
        component = opd.oh.Component
        win = component(browser, "window", browser, 10, 10, 700, 500)
        r.xinput = Mock()
        r.xinput.window_origin.return_value = (10, 10)
        r._view = Mock(
            side_effect=[
                [win, component(browser, "button", "Edit", 10, 10, 40, 20)],
                [win, component(browser, "button", "Edit", 90, 10, 40, 20)],
            ]
        )
        actions = []
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_visit_button_moved$"):
            r._press(actions.append, browser, ("view", "edit"), "visit_detail_button")
        self.assertEqual([a["type"] for a in actions], ["move"])

    def test_link_private_extended_setup_and_duplicate_or_linked_settings_rejected(self):
        with TemporaryDirectory() as tmp, patch.object(opd.bootstrap, "attached_service") as attach:
            r = reader()
            r.session = Path(tmp)
            settings = r.session / "rsc/settings.properties"
            settings.parent.mkdir()
            settings.write_text("MODE=CLIENT\nPATIENTEXTENDED=no\n")
            settings.chmod(0o600)
            jar = Path(opd.oh.__file__).parent / "data/openhospital-swing-view.jar"
            original = f"-javaagent:{jar}={r.session}"
            r._service(["java", original, "-cp"], "swing")
            self.assertEqual(settings.read_text(), "MODE=CLIENT\nPATIENTEXTENDED=yes\n")
            self.assertEqual(settings.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(original, attach.call_args.args[1])
            self.assertIn("openhospital_identity-swing-view.jar", attach.call_args.args[1][1])
            self.assertIn("opd-cells.jar", attach.call_args.args[1][2])
            settings.write_text("PATIENTEXTENDED=no\n PATIENTEXTENDED = no\n")
            with self.assertRaisesRegex(opd.EpisodeError, "opd_extended_settings_source"):
                opd._extended_settings(r.session)
            sibling = r.session / "original"
            settings.rename(sibling)
            settings.symlink_to(sibling)
            with self.assertRaisesRegex(opd.EpisodeError, "opd_extended_settings_path"):
                opd._extended_settings(r.session)
            self.assertNotIn("yes", sibling.read_text())

    def test_link_consensus_only_new_and_always_off(self):
        for task in opd.TASKS:
            with closing(sqlite3.connect(":memory:")) as db:
                r = reader(task)
                populate(r, db)
                self.assertTrue(r.version == (opd.LINK_VERSION if task == opd.LINK else opd.VERSION))
                self.assertTrue(
                    db.execute(
                        "SELECT PTC_CONSENSUS,PTC_SERVICE FROM oh_patient_consensus WHERE PTC_PAT_ID=1"
                    ).fetchall()
                    == [(1, 1)]
                )
                flags = db.execute(
                    "SELECT PTC_CONSENSUS,PTC_SERVICE,PTC_ACTIVE FROM oh_patient_consensus "
                    "WHERE PTC_PAT_ID<>1"
                ).fetchall()
                if task == opd.COUNTS:
                    self.assertFalse(flags)
                    continue
                self.assertEqual(len(flags), len(data.cohort(1)["oh_patient"]))
                self.assertTrue(set(flags) == {(0, 0, 1)})
                db.execute("UPDATE oh_patient_consensus SET PTC_SERVICE=1 WHERE PTC_PAT_ID<>1")
                self.assertFalse(r.verify()["preserved"])

    def test_link_seed_rejects_consensus_collateral_before_login(self):
        with closing(sqlite3.connect(":memory:")) as db:
            r = reader()
            original = database(r, db)
            r.staff_password = None
            with patch.object(opd.oh, "bcrypt_password", return_value=""):
                station = r._station(original)
            db.execute(
                "CREATE TRIGGER changed AFTER INSERT ON oh_patient_consensus BEGIN "
                "UPDATE oh_patient_consensus SET PTC_CONSENSUS=0 WHERE PTC_PAT_ID=1; END"
            )
            with self.assertRaisesRegex(opd.EpisodeError, "^opd_consensus_readback$"):
                data.install(r, station)

    def test_link_fingerprint_includes_form_and_pinned_observer(self):
        for task in opd.TASKS:
            bindings = []
            for setting in (data.LINK_SETTING, "PATIENTEXTENDED=no"):
                with closing(sqlite3.connect(":memory:")) as db, patch.object(opd, "LINK_SETTING", setting):
                    r = reader(task)
                    with patch.object(opd.oh.Adapter, "reset", lambda obj, db=db: populate(obj, db)):
                        r.reset()
                    bindings.append(r.fingerprint())
            self.assertEqual(bindings[0] != bindings[1], task == opd.LINK)
        self.assertNotEqual(opd.LINK_VERSION, opd.VERSION)
        self.assertTrue(opd._EXTENDED_JAR in opd.bootstrap._PINS)

    def test_extended_packet_demands_independent_master_and_dob(self):
        def encoded(field, value):
            return field + "\t" + base64.b64encode(value.encode()).decode() + "\n"

        code = encoded("code", "001")
        dob = encoded("birthDate", "01/02/2001")
        self.assertIsNone(ui._extended_profile(code))
        self.assertIsNone(ui._extended_profile(dob))
        profile = ui._extended_profile(code + dob + encoded("firstName", "ignore"))
        self.assertTrue(profile == {"master": "001", "dob": "2001-02-01"})
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_extended_profile_schema$"):
            ui._extended_profile(code + dob + dob)
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_extended_profile_dob$"):
            ui._extended_profile(code + encoded("birthDate", "Age only"))
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_extended_profile_scope$"):
            reader(opd.COUNTS)._extended_frame()

    def test_counts_retries_only_focus_painted_detail_button(self):
        r = reader(opd.COUNTS)
        browser = "OpdBrowser"
        component = opd.oh.Component
        controls = [
            component(browser, "window", browser, 10, 10, 700, 500),
            component(browser, "button", "Edit", 40, 110, 75, 18),
        ]
        r._view = Mock(return_value=controls)
        r._window = Mock(return_value=browser)
        r.xinput = Mock()
        r.xinput.window_origin.return_value = (10, 10)
        cells = display(1)
        row = ui.rows(cells, browser)[0][0]
        r._frame = Mock(return_value=cells)
        r._wait = Mock(return_value=None)
        actions = []
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_visit_browser_only$"):
            r._visit_dialog(browser, actions.append, row)
        self.assertFalse(actions)
        r._wait = Mock(side_effect=[None, "OpdEdit"])
        r._frame = Mock(return_value=[*cells, cell("Edit", "", kind="focused")])
        self.assertEqual(r._visit_dialog(browser, actions.append, row), "OpdEdit")
        self.assertEqual(actions, [{"type": "press", "key": "Space"}])
        r._wait = Mock(return_value=None)
        controls.append(component(browser, "button", "View", 45, 110, 75, 18))
        with self.assertRaisesRegex(opd.EpisodeError, "^opd_visit_retry_focus$"):
            r._visit_dialog(browser, actions.append, row)
        self.assertEqual(len(actions), 1)
