"""Offline checks with synthetic SQLite rows and fake Swing controls only."""

import base64
import re
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

try:
    from native_ext import openhospital as adapter
    from native_ext.common import grade, reply
except ModuleNotFoundError as exc:
    if exc.name != "pilot":
        raise
    raise unittest.SkipTest("Needs the pinned native worker archive") from None


oh = adapter.oh
identity = adapter.identity


def reader(profile=1, pattern=1):
    return adapter.Reader(Path(), Path(), profile, pattern)


def sql_fixture(r, db, *, authors=False):
    """SQLite stands in only for the seed DML, never for native service evidence."""
    cols = [*r.rows[0], *adapter._TEMPLATE, *adapter._NULLS]
    assert len(set(cols)) == len(cols) == 35
    r.fields = {"oh_patient": cols, "oh_session_audit": ["SEA_US_ID_A"],
                "oh_user": ["US_ID_A", "US_LAST_LOGIN", "US_ACTIVE"]}
    r.fields.update({f"t{i}": ["id"] for i in range(61)})
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("CREATE TABLE oh_user(US_ID_A TEXT PRIMARY KEY)")
    db.execute("CREATE TABLE oh_patient (" + ",".join(c + " TEXT" for c in cols)
               + ", PRIMARY KEY(PAT_ID), FOREIGN KEY(PAT_CREATED_BY) REFERENCES oh_user(US_ID_A),"
                 " FOREIGN KEY(PAT_LAST_MODIFIED_BY) REFERENCES oh_user(US_ID_A))")
    db.execute("INSERT INTO oh_user VALUES ('bootstrap')")
    author = "bootstrap" if authors else None
    db.execute("INSERT INTO oh_patient(PAT_ID,PAT_ACTIVE,PAT_DELETED,PAT_MOTH,PAT_FATH,PAT_ESTA,PAT_PTOGE,"
               "PAT_CREATED_BY,PAT_LAST_MODIFIED_BY,PAT_NOTE,PAT_TAXCODE,PAT_MOTH_NAME,PAT_ALLERGIES,"
               "PAT_PROFESSION,PAT_MAR_STAT) VALUES ('1','1','N','Y','N','N','N',?,?,"
               "'exclude','exclude','exclude','exclude','example','category')", (author, author))

    def snapshot():
        tables = {name: [] for name in r.fields}
        tables["oh_patient"] = sorted(
            (tuple(adapter._hex(v) if v is not None else None for v in row)
             for row in db.execute("SELECT * FROM oh_patient")), key=repr,
        )
        return tables

    def execute(sql):
        db.executescript(sql.replace("START TRANSACTION", "BEGIN TRANSACTION"))

    src = snapshot()
    r.source_fingerprint = oh.digest(r.fixture_sha.encode() + oh.projection_bytes(src))
    r._sql = execute
    r._snapshot = snapshot
    r._database_role_is_read_only = Mock(return_value=True)
    r._verified_role = Mock(return_value=True)

    def bootstrap():
        r._card()
        r.initial = r._derive_initial(src)
        r._target_profile(r._stored_profiles(r.initial))

    with patch.object(oh.Adapter, "reset", side_effect=bootstrap):
        r.reset()
    r.baseline = snapshot()
    r._ready = True
    return src


def component(kind, label, x=5, window=identity.VIEW):
    return oh.Component(window, kind, label, x, 5, 4, 6)


class OpenHospitalReader(unittest.TestCase):
    def test_pinned_helpers_and_sites(self):
        adapter._check_pins()
        sites = [reader(profile) for profile in range(1, 7)]
        self.assertEqual(len({r.fixture_sha for r in sites}), 6)
        self.assertEqual(len({r.source_fingerprint for r in sites}), 6)
        self.assertEqual(sites[0].restore_prefix, b"")
        self.assertTrue(all(r.restore_prefix == oh.SEALED_FIXTURE_UTC_PREFIX for r in sites[1:]))
        with patch.dict(adapter._PINS, {"openhospital.py": "0" * 64}):
            with self.assertRaisesRegex(ValueError, "oh_helper_pin"):
                adapter._check_pins()

    def test_all_sites_patterns_restore_and_sql_readback(self):
        bindings = set()
        for site in range(1, 7):
            for pattern in range(1, 6):
                seen = []
                for _ in range(2):
                    r = reader(site, pattern)
                    db = sqlite3.connect(":memory:")
                    try:
                        sql_fixture(r, db)
                        seen.append(r.fingerprint())
                        result = r.verify()
                        self.assertEqual(result["tables"], 64)
                        self.assertTrue(result["preserved"] and result["role"] and result["read_only"])
                        self.assertEqual(db.execute(
                            "SELECT PAT_ACTIVE,PAT_DELETED,COUNT(*) FROM oh_patient GROUP BY 1,2 ORDER BY 1"
                        ).fetchall(), [("0", "Y", 2), ("1", "N", 2)])
                        self.assertTrue({p["code"] for p in result["records"]}
                                        == {p["PAT_ID"] for p in r.rows[:2]})
                        # Reducer wiring only. A real reference must read the two Swing forms.
                        for negative in (False, True):
                            answer = reply(result["records"], negative=negative)
                            self.assertEqual(grade(answer, result, site, pattern)["strict"], int(not negative))
                    finally:
                        db.close()
                self.assertEqual(seen[0], seen[1])
                self.assertRegex(seen[0], r"^[0-9a-f]{64}$")
                bindings.add(seen[0])
        self.assertEqual(len(bindings), 30)

    def test_wrong_cold_pin_fails_before_writes(self):
        r = reader()
        r._sql = Mock()
        with self.assertRaisesRegex(ValueError, "oh_cold_pin"):
            r._derive_initial({f"t{i}": [] for i in range(64)})
        r._sql.assert_not_called()

    def test_native_template_preserves_categories_and_valid_authors_only(self):
        r = reader(1, 4)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        source = sql_fixture(r, db, authors=True)
        self.assertEqual(db.execute(
            "SELECT COUNT(*) FROM oh_patient WHERE PAT_ID != '1' AND PAT_CREATED_BY='bootstrap' "
            "AND PAT_LAST_MODIFIED_BY='bootstrap' AND PAT_MOTH='Y' AND PAT_PROFESSION='example' "
            "AND PAT_MAR_STAT='category' AND PAT_NOTE='' AND PAT_TAXCODE='' AND PAT_MOTH_NAME='' "
            "AND PAT_ALLERGIES IS NULL"
        ).fetchone(), (3,))
        # Even an unexpected change to a non-scored column invalidates setup.
        db.execute("UPDATE oh_patient SET PAT_PROFESSION='changed' WHERE PAT_ACTIVE='1'")
        r._sql = Mock()
        with self.assertRaisesRegex(ValueError, "oh_setup_readback"):
            r._derive_initial(source)

    def test_template_missing_or_code_collision_stops_before_insert(self):
        r = reader()
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        source = sql_fixture(r, db)
        r._sql = Mock()
        for key, value, gate in (("PAT_ACTIVE", "0", "oh_template_missing"),
                                 ("PAT_ID", r.rows[0]["PAT_ID"], "oh_seed_collision")):
            row = list(source["oh_patient"][0])
            row[r.fields["oh_patient"].index(key)] = adapter._hex(value)
            changed = {**source, "oh_patient": [tuple(row)]}
            r.source_fingerprint = oh.digest(r.fixture_sha.encode() + oh.projection_bytes(changed))
            with self.assertRaisesRegex(ValueError, gate):
                r._derive_initial(changed)
        r._sql.assert_not_called()

    def test_compact_codes_do_not_encode_contrast(self):
        for site in range(1, 7):
            codes = {tuple(row["PAT_ID"] for row in adapter._seed(site, p)) for p in range(1, 6)}
            self.assertEqual(len(codes), 1)
            triple = codes.pop()
            self.assertTrue(len(set(triple)) == 3 and all(re.fullmatch("[1-9][0-9]", c) for c in triple))

    def test_unexpected_setup_mutation_rejected(self):
        r = reader()
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        source = sql_fixture(r, db)
        r._sql = Mock()
        r._snapshot = Mock(return_value={**r.initial, "t1": [("1",)]})
        with self.assertRaisesRegex(ValueError, "oh_setup_collateral"):
            r._derive_initial(source)

    def test_state_including_disabled_and_other_audits(self):
        r = reader()
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        sql_fixture(r, db)
        after = r._snapshot()
        r._snapshot = lambda: after
        after["oh_session_audit"].append((adapter._hex(oh.ACTOR),))
        self.assertTrue(r.verify()["preserved"])
        after["oh_session_audit"].append((adapter._hex("someone_else"),))
        self.assertFalse(r.verify()["preserved"])
        after["oh_session_audit"].clear()
        after["oh_patient"].clear()
        self.assertFalse(r.verify()["preserved"])
        del after["t1"]
        with self.assertRaises(adapter.EpisodeError):
            r.verify()

    def test_actor_stamp_only_on_login(self):
        r = reader()
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        sql_fixture(r, db)
        actor = adapter._hex(oh.ACTOR)
        r._before_login["oh_user"] = [(actor, None, "31")]
        r.baseline["oh_user"] = [(actor, "31", "31")]
        self.assertTrue(r._login_preserved())
        r.baseline["oh_user"] = [(actor, "31", "30")]
        self.assertFalse(r._login_preserved())
        r.baseline["oh_user"] = [(actor, None, "31")]
        with self.assertRaisesRegex(ValueError, "oh_login_stamp"):
            r._login_preserved()

    def test_read_only_grants(self):
        r = reader()
        grants = ["GRANT USAGE ON *.*"] + [f"GRANT {right} ON {scope}" for right, scope in identity.GRANTS]
        r._sql = Mock(return_value="\n".join(grants).encode())
        self.assertTrue(r._database_role_is_read_only())
        r._sql.return_value += b"\nGRANT UPDATE ON oh_patient"
        self.assertFalse(r._database_role_is_read_only())

    def test_role_requires_exact_permissions_and_observer(self):
        r = reader()
        menus = "\n".join(oh.MENUS).encode()
        allowed = "\n".join(identity.PERMISSIONS).encode()
        for permissions in (allowed, allowed + b"\npatients.update"):
            r._sql = Mock(side_effect=[b"1", menus, permissions])
            self.assertIs(r._verified_role(), permissions == allowed)
            self.assertTrue(all(call.kwargs == {"readonly": True} for call in r._sql.call_args_list))

    def test_retry_only_once_on_unchanged_login_stamp(self):
        for stamp, retries in (("initial", 1), ("advanced", 0)):
            r = reader()
            r._view = Mock(return_value=[component("field", "", window="Login"),
                                         component("password", "", window="Login")])
            r._wait = lambda probe, *args, **kw: [probe(), probe()]
            r._last_login_stamp = Mock(return_value=stamp)
            r._submit_login = Mock()
            with patch.object(oh, "time") as clock:
                clock.monotonic.side_effect = [0, 10, 11]
                r._login_handoff("initial")
            self.assertEqual(r._submit_login.call_count, retries)

    def test_local_failure_is_redacted(self):
        with patch.object(oh.Adapter, "_view", side_effect=OSError("private diagnostic")):
            with self.assertRaisesRegex(adapter.EpisodeError, "^oh_swing_io$"):
                reader()._view()

    def test_entry_and_login_screenshot_guard(self):
        r = reader()
        r._binding = "test"
        pair = [component("code", p["PAT_ID"]) for p in r.rows[:2]]
        r._view = Mock(return_value=pair)
        r._button = Mock(return_value=component("button", "Admission/Patient", window="MainMenu"))
        r._login_preserved = Mock(return_value=True)
        r.act = Mock()
        with patch.object(identity.Adapter, "enter") as login:
            r.enter()
            login.assert_called_once_with(identity.ROLE)
        r.act.assert_called_once_with(r._button.return_value.click())
        r._view.return_value = pair + [component("code", r.rows[-1]["PAT_ID"])]
        self.assertIsNone(r._candidates())
        r._view.return_value = pair + [component("window", "", window=identity.EDITOR)]
        self.assertIsNone(r._candidates())
        r._view.return_value = pair + [component("password", "", window="Login")]
        with self.assertRaisesRegex(ValueError, "oh_login_screen"):
            r.observe()

    @patch.object(adapter.time, "sleep", lambda _: None)
    def test_reference_uses_only_visible_controls_and_checks_modal(self):
        r = reader()
        r._ready = True
        pair = [component("code", str(i), i) for i in (8, 9)]
        win = oh.Component(identity.VIEW, "window", "Browser", 0, 0, 100, 100)
        browser = pair + [component("button", "Edit", 20), win]
        editor = [component("window", "", window=identity.EDITOR),
                  component("button", "Cancel", 30, identity.EDITOR)]
        r._view = Mock(return_value=browser)
        r.xinput = Mock()
        r.xinput.window_origin.side_effect = {"Edit Patient": (40, 50), "Browser": (3, 11)}.__getitem__
        r._sql = Mock(side_effect=AssertionError("no SQL in reference"))
        visible = [{"code": int(c.label), "birthDate": row["birthDate"], "telephone": row["telephone"]}
                   for c, row in zip(pair, adapter.fixture(2, 4))]
        r._visible_profile = Mock(side_effect=visible)
        actions = []

        def perform(action):
            actions.append(action)
            r._view.return_value = editor if action["x"] == 25 else browser

        result = r.reference(perform)
        self.assertTrue(result == [{**row, "code": str(row["code"])} for row in visible])
        self.assertEqual([a["x"] for a in actions], [13, 25, 72, 14, 25, 72])
        self.assertEqual([a["y"] for a in actions], [19, 19, 58] * 2)
        r._visible_profile = Mock(return_value=visible[-1])
        with self.assertRaisesRegex(adapter.EpisodeError, "oh_wrong_modal"):
            r.reference(perform)

    def test_browser_click_checks_peer_and_stable_layout(self):
        r = reader()
        r._browser_shifted = False
        r._wait = lambda probe, *args, **kw: probe() or probe() or probe()
        win = oh.Component(identity.VIEW, "window", "Browser", 5, 5, 100, 100)
        frame = [win, component("button", "Edit", 20)]
        r._view = Mock(return_value=frame)
        r.xinput = Mock()
        r.xinput.window_origin.side_effect = [(0, 0), (5, 5), (5, 5)]
        self.assertEqual(r._browser_click("button", "Edit"), frame[1].click())
        self.assertFalse(r._browser_shifted)
        r.xinput.window_origin.side_effect = adapter.EpisodeError("private")
        with self.assertRaisesRegex(adapter.EpisodeError, "^oh_browser_origin$"):
            r._browser_click("button", "Edit")
        r.xinput.window_origin.side_effect = None
        r.xinput.window_origin.return_value = (oh.SIZE[0], 0)
        with self.assertRaisesRegex(adapter.EpisodeError, "^oh_browser_bounds$"):
            r._browser_click("button", "Edit")
        r._view.return_value = [*frame, component("window", "", window="JDialog")]
        with self.assertRaisesRegex(adapter.EpisodeError, "^oh_edit_button$"):
            r._browser_click("button", "Edit")

    def test_visible_target_fields_without_unrelated_demographics(self):
        r = reader(1, 4)
        r._sql = Mock(side_effect=AssertionError("No SQL in the reference"))
        row = r.rows[0]
        display = {"code": row["PAT_ID"], "birthDate": "/".join(reversed(row["PAT_BDATE"].split("-"))),
                   "telephone": row["PAT_TELE"], "address": "", "city": ""}
        packet = "".join(f"{k}\t{base64.b64encode(v.encode()).decode()}\n" for k, v in display.items())
        r.session = Mock()
        response, request = Mock(), Mock()
        r.session.__truediv__ = Mock(side_effect=[request, response])
        r._view = Mock(return_value=[component("window", "", window=identity.EDITOR),
                                     component("button", "Cancel", window=identity.EDITOR)])
        r.xinput = Mock()
        response.is_file.return_value = True
        response.read_text.return_value = packet
        result = r._visible_profile()
        r.xinput.window_origin.assert_called_once_with("Edit Patient")
        self.assertTrue(result == {"code": row["PAT_ID"], "birthDate": row["PAT_BDATE"],
                                   "telephone": row["PAT_TELE"]})
        request.touch.assert_called_once_with(mode=0o600)
        self.assertEqual(response.unlink.call_count, 2)
        for name in ("code", "birthDate", "telephone"):
            filtered = "\n".join(line for line in packet.splitlines() if not line.startswith(name + "\t"))
            result, diagnostic = adapter._read_form(filtered)
            self.assertIsNone(result)
            self.assertRegex(diagnostic, "^oh_profile_missing_(code|date|phone)$")
        with self.assertRaisesRegex(adapter.EpisodeError, "oh_profile_schema"):
            adapter._read_form(packet + packet)
        with self.assertRaisesRegex(adapter.EpisodeError, "oh_profile_encoding"):
            adapter._read_form("code\t!")

    def test_sanitized_stage_diagnostics(self):
        r = reader()
        r._wait = lambda probe, *args, **kw: probe()
        for windows, reason in [([], "no_window"), ([identity.VIEW], "browser_only"),
                                (["JDialog"], "other_dialog"), (["PatientInsert"], "basic"),
                                ([identity.EDITOR] * 2, "ambiguous"), (["Login"], "login")]:
            r._view = Mock(return_value=[component("window", "redact", window=w) for w in windows])
            with self.assertRaises(adapter.EpisodeError) as caught:
                r._visible_profile()
            self.assertEqual(str(caught.exception), "oh_editor_" + reason)
            self.assertTrue(re.fullmatch(r"oh_[a-zA-Z_ ()-]{1,110}", str(caught.exception)))
        with patch.object(oh.Adapter, "_wait", side_effect=adapter.EpisodeError(
                "OpenHospital did not reach the Cancel button (redact)")):
            with self.assertRaisesRegex(adapter.EpisodeError, "^oh_cancel_button$"):
                reader()._button("Cancel", identity.EDITOR)

    def test_teardown_guards_unowned_session_and_checks_process_group(self):
        r = reader()
        r.session = r.work / "unrelated"
        with patch.object(oh.shutil, "rmtree") as remove, patch.object(adapter.os.path, "lexists", return_value=True):
            with self.assertRaises(adapter.OpenHospitalSessionRemaining):
                r.close()
            remove.assert_not_called()
        for state in (ProcessLookupError, PermissionError):
            process = Mock()
            process.poll.return_value = 0
            r.services = [("mock", process)]
            with patch.object(adapter.os, "killpg", side_effect=state) as probe:
                if state is ProcessLookupError:
                    r.close()
                else:
                    with self.assertRaises(adapter.OpenHospitalCleanupError):
                        r.close()
                probe.assert_called_once_with(process.pid, 0)

    def test_teardown_waits_for_group_disappearance(self):
        r = reader()
        proc = Mock(pid=123)
        proc.poll.return_value = 0
        r.services = [("mock", proc)]
        with patch.object(adapter.os, "killpg", side_effect=[None, ProcessLookupError]) as probe, \
                patch.object(adapter.time, "sleep") as sleep:
            r.close()
            sleep.assert_called_once()
            self.assertEqual([a.args for a in probe.call_args_list], [(proc.pid, 0)] * 2)

    def test_teardown_lingering_groups_never_pass(self):
        proc = Mock(pid=123)
        proc.poll.return_value = 0
        for states, expected in ((None, adapter.OpenHospitalGroupUnknown),
                                 (set(), adapter.OpenHospitalGroupUnknown),
                                 ({b"Z"}, adapter.OpenHospitalZombieGroup),
                                 ({b"Z", b"S"}, adapter.OpenHospitalProcessRemaining)):
            with patch.object(adapter.os, "killpg"), patch.object(adapter, "_group_states", return_value=states), \
                    patch.object(adapter.time, "monotonic", side_effect=[0, 4]):
                with self.assertRaises(expected) as caught:
                    adapter._check_service(proc)
                self.assertIs(type(caught.exception), expected)

    def test_group_diagnostic_uses_pgrp_and_handles_unusual_names(self):
        root = Mock()
        processes = [Mock() for _ in range(3)]
        for i, p in enumerate(processes):
            p.name = str(i + 1)
            p.__truediv__ = Mock(return_value=Mock())
        root.iterdir.return_value = processes
        (processes[0] / "stat").read_bytes.return_value = b"1 (other) S 123 456 123"
        (processes[1] / "stat").read_bytes.return_value = b"2 (helper ) name) Z 1 123 123"
        (processes[2] / "stat").read_bytes.side_effect = FileNotFoundError
        self.assertEqual(adapter._group_states(123, root), {b"Z"})
        (processes[2] / "stat").read_bytes.side_effect = PermissionError
        self.assertIsNone(adapter._group_states(123, root))

    def test_teardown_detects_live_process(self):
        r = reader()
        process = Mock()
        process.poll.return_value = None
        r.services = [("mock", process)]
        with patch.object(oh.Adapter, "close", side_effect=r.services.clear):
            with self.assertRaises(adapter.OpenHospitalProcessRemaining):
                r.close()
        self.assertFalse(r._ready)

    def test_audit_foreign_keys_active_without_fabricated_authors(self):
        r = reader(1, 4)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        sql_fixture(r, db)
        for field in ("PAT_CREATED_BY", "PAT_LAST_MODIFIED_BY"):
            self.assertTrue(all(field not in row for row in r.rows))
            self.assertEqual(db.execute(f"SELECT COUNT({field}) FROM oh_patient").fetchone(), (0,))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f"UPDATE oh_patient SET {field}='unprovisioned'")

    def test_sql_error_phase_and_reason_never_report_statement(self):
        r = reader()
        r.env = {}
        r.db_socket = Mock()
        r.session = Mock()
        with patch.object(adapter.subprocess, "run") as run:
            run.return_value.returncode = 1
            for query, message, gate in [
                ("START TRANSACTION; UPDATE oh_patient SET", b"ERROR 1452 (23000)", "seed_foreign_key"),
                ("INSERT INTO oh_usergroup", b"ERROR 1062 (23000)", "actor_duplicate"),
                ("SHOW GRANTS", b"ERROR 1142 (42000)", "grant_check_permission"),
                ("START TRANSACTION WITH CONSISTENT SNAPSHOT", b"ERROR 1054 (42S22)", "snapshot_unknown_column"),
                ("SET TIME_ZONE", b"unknown error", "cold_restore_client_failure"),
            ]:
                run.return_value.stderr = b"redacted\n" + message + b" redacted"
                with self.assertRaises(adapter.EpisodeError) as caught:
                    r._sql(query)
                self.assertEqual(str(caught.exception), "oh_sql_" + gate)
                self.assertTrue(re.fullmatch("oh_[a-z_]{1,110}", str(caught.exception)))

    def test_editor_verification_rejects_overlay_and_missing_peer(self):
        r = reader()
        r._wait = lambda probe, *args, **kw: probe()
        editor = [component("window", "", window=identity.EDITOR)]
        cancel = [component("button", "Cancel", window=identity.EDITOR)]
        r._view = Mock(return_value=editor)
        r.xinput = Mock()
        r.xinput.window_origin.side_effect = adapter.EpisodeError("redacted")
        with self.assertRaisesRegex(adapter.EpisodeError, "^oh_editor_cancel_unavailable$"):
            r._visible_profile()
        r._view.return_value = editor + cancel + [component("window", "", window="JDialog")]
        with self.assertRaisesRegex(adapter.EpisodeError, "^oh_editor_other_dialog$"):
            r._visible_profile()
        r._view.return_value = editor + cancel
        with self.assertRaisesRegex(adapter.EpisodeError, "^oh_editor_origin$"):
            r._visible_profile()

    def test_native_exception_is_only_a_diagnostic_category(self):
        r = reader()
        r._editor_gate = "oh_editor_browser_only"
        r.session = Mock()
        logfile = Mock()
        r.session.__truediv__ = Mock(return_value=logfile)
        handle = Mock()
        logfile.open.return_value = Mock(__enter__=Mock(return_value=handle), __exit__=Mock(return_value=False))
        with patch.object(adapter.os, "fstat", return_value=Mock(st_size=200)):
            handle.read.return_value = b"NullPointerException redacted\n at org.isf.patient.gui.PatientInsertExtended.init"
            self.assertEqual(r._editor_failure(), "oh_editor_browser_only_trace_null")
            handle.read.return_value = b"NullPointerException redacted\n at unrelated.init"
            self.assertEqual(r._editor_failure(), "oh_editor_browser_only")
