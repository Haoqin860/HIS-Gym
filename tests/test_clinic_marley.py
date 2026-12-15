"""Local synthetic calibration only. Includes optional Chromium with all requests intercepted."""

import json
import os
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from hisgym.vitals import assess, check_reference

try:
    from pilot.runner import checked_action

    from native_ext import clinic_marley as adapter
    from native_ext import clinic_marley_worker as w
except ModuleNotFoundError as exc:
    if exc.name != "pilot":
        raise
    raise unittest.SkipTest("Requires the pinned native pilot") from None


def memory_site(task, profile):
    db = sqlite3.connect(":memory:")
    db.create_function("SHA2", 2, lambda text, bits: w.marley._sha(text.encode()))
    cohort = w._fixture(task, profile)

    def insert(doc):
        columns = dict(doc, modified="stamp", modified_by="source", _seen=None)
        name = "tab" + columns.pop("doctype")
        db.execute(
            f'CREATE TABLE IF NOT EXISTS "{name}" ('
            + ",".join(f'"{c}"' for c in columns)
            + ")"
        )
        db.execute(
            f'INSERT INTO "{name}" VALUES (' + ",".join("?" * len(columns)) + ")",
            list(columns.values()),
        )

    frappe = Mock()
    frappe.db.exists.return_value = False
    frappe.get_all.return_value = [{"name": "Synthetic"}]
    frappe.get_doc.side_effect = lambda doc: Mock(db_insert=lambda: insert(doc))
    w._seed(frappe, task, cohort)
    role = w.role_for(task)
    insert(
        {"doctype": "User", "name": "tester", "enabled": 1, "user_type": "System User"}
    )
    insert(
        {
            "doctype": "Has Role",
            "name": "A",
            "parenttype": "User",
            "parent": "tester",
            "role": role,
        }
    )
    insert({"doctype": "Sessions", "name": "A", "user": "tester", "sid": "bound"})
    for i, name in enumerate((w.ENCOUNTER, w.SIGNS, "Patient")):
        insert(
            dict(
                doctype="DocPerm",
                name=str(i),
                parent=name,
                role=role,
                read=1,
                **dict.fromkeys(w.RESTRICT, 0),
            )
        )
        db.execute(
            f'CREATE TABLE IF NOT EXISTS "tab{name}" (name,modified,modified_by,_seen)'
        )
    db.execute('CREATE TABLE "tabCustom DocPerm" AS SELECT * FROM tabDocPerm WHERE 0')

    def sql(stmt):
        if stmt.startswith("CHECKSUM TABLE"):
            return "\n".join(
                name + "\t123"
                for name in w.shared.TABLES
                if name != "tab" + w.ENCOUNTER
            )
        if stmt.startswith("SHOW COLUMNS"):
            table = stmt.removeprefix("SHOW COLUMNS FROM ")
            return "\n".join(
                row[1] for row in db.execute(f"PRAGMA table_info({table})")
            )
        return "\n".join("\t".join(map(str, row)) for row in db.execute(stmt))

    class Oracle(w.Oracle):
        @staticmethod
        def quote(x):
            return db.execute("SELECT quote(?)", (x,)).fetchone()[0]

    observer = Oracle(sql, "tester", task, w.parameters(task, profile), 480, cohort)
    return db, observer


def click(x):
    return {"type": "click", "x": x, "y": 15}


class Widgets:
    """Simulate the outputs of visible-control probes and require every GUI transition."""

    def __init__(self, task, profile):
        self.cohort = w._fixture(task, profile)
        self.task, self.profile = task, profile
        self.rows = self.cohort["rows"][::-1]
        self.actions = []
        self.calls = []
        self.route = None
        self.overrides = {}
        self.base = "/app/vital-signs" if task == w.VITAL else "/app/patient-encounter"

    def open(self, path):
        assert path == self.base
        self.calls.append(path)

    def perform(self, action):
        checked_action(action, 100, 100)
        self.actions.append(action)
        assert action["type"] == "click"
        if action["x"] == 81:
            assert self.route.startswith(self.base + "/")
            self.route = None
        elif action["x"] == 82:
            assert self.route == "/app/patient"
            self.current = next(
                row for row in self.rows if row["patient"] != self.current["patient"]
            )
            self.route = "/app/patient/" + self.current["patient"]
        elif action["x"] == 91:
            assert self.route.startswith("/app/patient/")
            self.route = "/app/patient"
        elif action["x"] == 90:
            self.route = "/app/patient/" + self.current["patient"]
        else:
            assert self.route is None
            self.current = self.rows[action["x"]]
            self.route = self.base + "/" + self.current["code"]

    def evaluate(self, script, *args):
        if script == w._BREADCRUMB:
            assert self.route.startswith(args[0] + "/")
            return click(91 if args[0] == "/app/patient" else 81)
        if script == w._LIST:
            assert self.route is None
            assert args == (self.base,)
            return [
                {
                    "action": click(i),
                    "route": self.base + "/" + row["code"],
                    "visit": None,
                    "state": None,
                }
                for i, row in enumerate(self.rows)
            ]
        if script == w._MASTER_ROW:
            assert self.route == "/app/patient"
            if args[1]:
                other = next(
                    row
                    for row in self.rows
                    if row["patient"] != self.current["patient"]
                )
                assert args[0] == "/app/patient/" + other["patient"]
                return self.overrides.get(
                    "other", {"follow": click(82), "value": other["patient"]}
                )
            assert args[0] == "/app/patient/" + self.current["patient"]
            return self.overrides.get("index", {"value": self.current["patient"]})
        assert script == w._FORM
        route, key, field = args
        assert route == self.route
        if key == "opened":
            return True
        if key in self.overrides:
            return self.overrides[key]
        if key == "link":
            return {
                "follow": click(90),
                "route": "/app/patient/" + self.current["patient"],
            }
        if key in ("display", "master", "dob"):
            assert self.route.startswith("/app/patient/")
            patient = self.current["patient"]
            value = {
                "display": self.cohort["display"],
                "master": patient,
                "dob": self.cohort["birthdays"][patient],
            }[key]
        elif key == "state":
            value = ["Draft", "Submitted", "Cancelled"][self.current["state"]]
        elif key == "visit":
            value = self.current["code"]
        else:
            value = self.current[key]
        if key == "day":
            value = "-".join(reversed(value.split("-")))
        if key in w.MEASURES:
            assert field == w.MEASURES[key]
        return {"blank": True} if value is None else {"value": value}

    def replay(self):
        reader = adapter.Reader(Path(), Path(), self.task, self.profile)
        desk = w.Desk(self, self.task, reader.query, "yyyy-mm-dd", 480)
        reader._call = lambda op: next(desk.steps) if op == "next" else None
        with patch.object(w.marley.time, "sleep"):
            desk.open(len(self.rows))
            assert not self.actions
            result = reader.reference(self.perform)
        assert self.actions and self.calls == [self.base]
        return result


class ClinicMarley(unittest.TestCase):
    def site(self, task, profile=1):
        db, obs = memory_site(task, profile)
        self.addCleanup(db.close)
        return db, obs

    def test_sql_and_visible_across_six_profiles(self):
        decisions = []
        for profile in range(1, 7):
            for task in adapter.TASKS:
                _, obs = self.site(task, profile)
                receipt = obs.verify("bound", "bound")
                self.assertTrue(
                    receipt["role"] and receipt["read_only"] and receipt["preserved"]
                )
                self.assertEqual(receipt["tables"], len(w.shared.TABLES) + 3)
                ui = Widgets(task, profile)
                ref = ui.replay()
                self.assertTrue(ref == receipt["records"])
                if task == w.VITAL:
                    check_reference(ref, scale=adapter.SCALE)
                    self.assertTrue(
                        len(ref["missing"]) == 1
                        and ref["values"]["respiratory_rate"]["value"] == "0"
                    )
                elif task == w.LINK:
                    decisions.append(ref["same"])
                    self.assertEqual(ui.actions.count(click(90)), 1)
                    self.assertEqual(ui.actions.count(click(82)), 1)
                    self.assertEqual(ui.actions.count(click(91)), 1)
                    self.assertEqual(ref["same"], ref["patient"] == ref["master"])
                else:
                    self.assertGreater(ref["total"], ref["people"])
                    self.assertTrue(
                        len(ref["by_department"]) == 2
                        and sum(ref["by_department"].values()) == ref["total"]
                    )
        self.assertEqual(set(decisions), {True, False})

    def test_filters_and_edges(self):
        db, obs = self.site(w.COUNTS)
        rows = obs.original["rows"]
        day = obs.query["day"]
        self.assertTrue(
            {(r["day"], r["clock"]) for r in rows if r["state"] == 1}
            >= {(day, "00:00:00"), (day, "23:59:59")}
        )
        self.assertTrue({r["state"] for r in rows} == {0, 1, 2})
        self.assertEqual(len([r for r in rows if r["day"] != day]), 2)
        db.execute('UPDATE "tabPatient Encounter" SET docstatus=1 WHERE docstatus=2')
        receipt = obs.verify("bound", "bound")
        self.assertFalse(receipt["preserved"] or receipt["read_only"])
        self.assertGreater(
            receipt["records"]["total"], obs.answer(obs.project())["people"]
        )

    def test_default_filter_and_redraw_back_to_complete_queue(self):
        class DefaultFilter(Widgets):
            filtered = True
            before = 0

            def evaluate(self, script, *args):
                if script == w._CLEAR:
                    assert self.filtered and self.route is None
                    return click(85)
                rows = super().evaluate(script, *args)
                if script == w._LIST and self.filtered:
                    return [
                        r
                        for r, original in zip(rows, self.rows, strict=True)
                        if original["state"] != 2
                    ]
                return rows

            def act(self, action):
                assert action == click(85)
                self.before += 1
                self.filtered = False

            def perform(self, action):
                if action == click(85):
                    assert self.filtered and self.route is None
                    self.actions.append(action)
                    self.filtered = False
                    return
                super().perform(action)
                if action == click(81):
                    self.filtered = True

        for profile in range(1, 7):
            ui = DefaultFilter(w.COUNTS, profile)
            self.assertTrue(ui.replay() == Widgets(w.COUNTS, profile).replay())
            self.assertEqual(ui.before, 1)
            self.assertEqual(ui.actions.count(click(85)), len(ui.rows) - 1)

    def test_all_states_start_holds_full_queue_requirement(self):
        class NoClear(Widgets):
            short = False

            def open(self, path):
                if self.calls:
                    assert (
                        path
                        == self.base
                        + "/view/list?docstatus=%5B%22in%22%2C%5B0%2C1%2C2%5D%5D"
                    )
                    self.calls.append(path)
                else:
                    super().open(path)

            def evaluate(self, script, *args):
                if script == w._CLEAR:
                    return None
                rows = super().evaluate(script, *args)
                if script == w._LIST and (len(self.calls) == 1 or self.short):
                    return rows[:-1]
                return rows

        with patch.object(w.marley.time, "sleep"):
            for short in (True, False):
                ui = NoClear(w.COUNTS, 1)
                ui.short = short
                desk = w.Desk(ui, w.COUNTS, w.parameters(w.COUNTS, 1), "yyyy-mm-dd", 0)
                if short:
                    with self.assertRaisesRegex(RuntimeError, "queue_short"):
                        desk.open(len(ui.rows))
                else:
                    desk.open(len(ui.rows))
                    self.assertEqual(len(desk.routes), len(ui.rows))
                self.assertEqual(len(ui.calls), 2)

    def test_patient_index_rejects_other_key_and_missing_row(self):
        for other, reason in (
            ({"value": "P0000000", "follow": click(82)}, "patient_row_mismatch"),
            ({"problem": "no_row"}, "patient_selection"),
        ):
            ui = Widgets(w.LINK, 1)
            ui.overrides["other"] = other
            with self.assertRaisesRegex(RuntimeError, reason):
                ui.replay()

    def test_aggregate_readback_rejects_skew(self):
        _, obs = self.site(w.COUNTS)
        sql = obs.sql
        for prefix, result, issue in (
            ("SELECT HEX(medical_department)", "bad", "group_format"),
            ("SELECT HEX(medical_department)", "", "department_counts"),
            ("SELECT COUNT(DISTINCT name)", "9\t9", "sql_totals"),
            (
                "SELECT HEX(JSON_ARRAY(name,patient,medical_department))",
                "",
                "day_membership",
            ),
        ):
            obs.sql = lambda stmt, p=prefix, v=result: (
                v if stmt.startswith(p) else sql(stmt)
            )
            with self.assertRaisesRegex(RuntimeError, issue):
                obs.answer(obs.original)

    def test_visible_patient_list_when_header_omits_key(self):
        for profile in range(1, 7):
            ui = Widgets(w.LINK, profile)
            ui.overrides["master"] = {"index": click(91)}
            self.assertTrue(ui.replay() == Widgets(w.LINK, profile).replay())
            self.assertEqual(ui.actions.count(click(91)), 2)
        for result, issue in (
            ({"problem": "no_id"}, "index_no_id"),
            ({"problem": "ambiguous"}, "index_ambiguous"),
            ({"value": "P0000000"}, "master_mismatch"),
            ({"problem": "private"}, "master_unknown"),
        ):
            ui = Widgets(w.LINK, 1)
            ui.overrides.update(master={"index": click(91)}, index=result)
            with self.assertRaisesRegex(RuntimeError, issue):
                ui.replay()

    def test_hidden_vital_needs_visible_native_filter_and_matching_document(self):
        class Filtered(Widgets):
            condition = True
            correct_row = True
            stages = None
            add_needed = False
            native_select = False
            badge = False

            def evaluate(self, script, *args):
                if script != w._VITAL_FILTER:
                    return super().evaluate(script, *args)
                assert self.route is None
                stage, field = args
                assert field in self.overrides
                if not self.stages:
                    self.stages = []
                self.stages.append(stage)
                if stage == "field":
                    if self.add_needed:
                        return {"add": click(94)}
                    return {"focus": click(93)}
                if stage == "added":
                    if self.stages.count("added") <= 3:
                        return None
                    return {"focus": click(93), "select": self.native_select}
                if stage == "selected_field":
                    return {"matched": self.stages.count(stage) > 2}
                if stage == "focused":
                    return True
                if stage == "review":
                    return {"applied": self.condition}
                if stage == "result":
                    if self.badge:
                        return {"reopen": click(91), "value": self.current["code"] if self.correct_row else "wrong"}
                    return {
                        "applied": self.condition,
                        "value": self.current["code"] if self.correct_row else "wrong",
                    }
                return click(92)

            def perform(self, action):
                if self.stages:
                    checked_action(action, 100, 100)
                    self.actions.append(action)
                else:
                    super().perform(action)

        for profile in range(1, 7):
            _, obs = self.site(w.VITAL, profile)
            expected = obs.answer(obs.original)
            key = expected["missing"][0]
            ui = Filtered(w.VITAL, profile)
            ui.overrides[key] = {"problem": "hidden"}
            self.assertTrue(ui.replay() == expected)
            self.assertTrue("apply" in ui.stages and "result" in ui.stages)
            for select in (False, True):
                ui = Filtered(w.VITAL, profile)
                ui.add_needed = True
                ui.native_select = select
                ui.overrides[key] = {"problem": "hidden"}
                self.assertTrue(ui.replay() == expected)
                self.assertEqual(ui.actions.count(click(94)), 1)
                self.assertEqual(ui.actions.count(click(93)), 1)
                self.assertEqual(
                    any(a["type"] == "type" for a in ui.actions), not select
                )
                self.assertEqual("selected_field" in ui.stages, select)
            for attr in ("condition", "correct_row", None):
                ui = Filtered(w.VITAL, profile)
                ui.badge = True
                ui.overrides[key] = {"problem": "hidden"}
                if attr is None:
                    self.assertEqual(ui.replay(), expected)
                    self.assertIn("review", ui.stages)
                    self.assertEqual(ui.actions.count(click(91)), 1)
                else:
                    setattr(ui, attr, False)
                    with self.assertRaisesRegex(RuntimeError, "null_unconfirmed"):
                        ui.replay()
            for attr in ("condition", "correct_row"):
                ui = Filtered(w.VITAL, profile)
                ui.overrides[key] = {"problem": "hidden"}
                setattr(ui, attr, False)
                with self.assertRaisesRegex(RuntimeError, "null_unconfirmed"):
                    ui.replay()

    def test_query_scope_role_and_prompt(self):
        for profile in range(1, 7):
            for task in w.TASKS:
                reader = adapter.Reader(Path(), Path(), task, profile)
                reader.offset = 480
                self.assertTrue(reader.case.hospital.endswith(f"{profile:02}"))
                self.assertEqual(
                    reader.role, "Nursing User" if task == w.VITAL else "Physician"
                )
                prompt = reader.instruction()
                self.assertTrue(
                    all(value in prompt for value in reader.query.values())
                    and reader.role in prompt
                )
                for row in w._fixture(task, profile)["rows"]:
                    self.assertNotIn(row["patient"], prompt)
                    for key in ("department", *w.MEASURES):
                        if row.get(key):
                            self.assertNotIn(row[key], prompt)
        for task, profile in (
            ("invalid", 1),
            (w.LINK, 0),
            (w.COUNTS, True),
            (w.VITAL, 7),
        ):
            with self.assertRaisesRegex(RuntimeError, "bad_scope"):
                w.parameters(task, profile)

    def test_master_independent_of_visit(self):
        ui = Widgets(w.LINK, 1)
        before = ui.replay()
        ui = Widgets(w.LINK, 1)
        birthdays = ui.cohort["birthdays"]
        ui.cohort["birthdays"] = dict(
            zip(birthdays, reversed(list(birthdays.values())))
        )
        after = ui.replay()
        self.assertTrue(
            before["patient"] == after["patient"]
            and before["master"] != after["master"]
            and before["same"] != after["same"]
        )
        for key, value in (
            ("master", "P0000000"),
            ("dob", "1983-12-25"),
            ("display", "wrong"),
            ("patient", ""),
            ("visit", "E0000000"),
        ):
            ui = Widgets(w.LINK, 1)
            ui.overrides[key] = {"value": value}
            with self.assertRaisesRegex(RuntimeError, "clinic_"):
                ui.replay()

    def test_no_implicit_zero_or_foreign_group(self):
        _, obs = self.site(w.VITAL)
        truth = obs.answer(obs.original)
        omitted = truth["missing"][0]
        for field, text in (
            (omitted, "0 " + w.UNITS[omitted]),
            ("respiratory_rate", "19 breaths/min"),
        ):
            ui = Widgets(w.VITAL, 1)
            ui.overrides[field] = {"value": text}
            checks, _ = assess(ui.replay(), truth, scale=adapter.SCALE)
            self.assertFalse(checks["basis"])
        ui = Widgets(w.VITAL, 1)
        ui.overrides[omitted] = {"value": ""}
        with self.assertRaisesRegex(RuntimeError, "empty_visible"):
            ui.replay()
        ui = Widgets(w.VITAL, 1)
        ui.overrides["temperature"] = {"value": "98.2 °F"}
        with self.assertRaisesRegex(RuntimeError, "clinic_measurement"):
            ui.replay()
        ui = Widgets(w.VITAL, 1)
        ui.overrides[omitted] = None

        def two_polls(probe, *args, **kwargs):
            result = probe() or probe()
            if not result:
                raise TimeoutError
            return result

        with (
            patch.object(w.marley, "_wait", side_effect=two_polls),
            self.assertRaisesRegex(RuntimeError, "missing_visible"),
        ):
            ui.replay()

    def test_clock_and_offset(self):
        q = {"day": "2030-05-18", "clock": "00:01:00"}
        self.assertEqual(w._offset("Asia/Shanghai", q), 480)
        self.assertEqual(w._utc(q["day"], q["clock"], 480), "2030-05-17 16:01")
        self.assertEqual(w._clock("12:05 AM"), "00:05:00")
        self.assertEqual(w._clock("9:15:00.000000"), "09:15:00")
        self.assertEqual(w._clock("1:05 PM"), "13:05:00")
        with self.assertRaisesRegex(RuntimeError, "ambiguous_clock"):
            w._offset("America/New_York", {"day": "2026-11-01", "clock": "01:15:00"})
        for t in ("24:00", "13:05 PM", "09:30:00.2", "Yesterday"):
            with self.assertRaisesRegex(RuntimeError, "invalid_clock"):
                w._clock(t)

    def test_identity_grants_and_seen_receipts(self):
        db, obs = self.site(w.LINK)
        self.assertFalse(obs.verify("bound", "other")["role"])
        self.assertFalse(obs.verify("unbound", "unbound")["role"])
        db.execute("UPDATE tabPatient SET _seen=?", (json.dumps(["tester"]),))
        self.assertTrue(obs.verify("bound", "bound")["preserved"])
        db.execute("UPDATE tabPatient SET _seen=?", (json.dumps(["other"]),))
        self.assertFalse(obs.verify("bound", "bound")["preserved"])
        db.execute("UPDATE tabPatient SET _seen=NULL,modified_by='other'")
        self.assertFalse(obs.verify("bound", "bound")["preserved"])
        for grant in w.RESTRICT:
            db.execute(f'UPDATE tabDocPerm SET "{grant}"=1')
            self.assertFalse(obs.restricted())
            db.execute(f'UPDATE tabDocPerm SET "{grant}"=0')
        db.execute('UPDATE "tabHas Role" SET role="other"')
        self.assertFalse(obs.principal())

    def test_sql_rejects_broken_masters_and_duplicate_joins(self):
        for mutation in (
            'UPDATE "tabPatient Encounter" SET patient="wrong"',
            'UPDATE "tabHealthcare Practitioner" SET status="retired"',
            "INSERT INTO tabPatient SELECT * FROM tabPatient LIMIT 1",
            "UPDATE tabPatient SET dob=NULL",
        ):
            db, obs = self.site(w.LINK)
            db.execute(mutation)
            with self.assertRaisesRegex(RuntimeError, "clinic_"):
                obs.project()

    def test_isolation_and_diagnostics(self):
        cmd = [
            "wrapper",
            "--unshare-net",
            "--ro-bind",
            "shared",
            "/reader.py",
            "--",
            "py",
            "/reader.py",
        ]
        with patch.object(adapter.bootstrap, "_command", return_value=cmd):
            produced = adapter._command(Path(), Mock(), Path())
        self.assertEqual(produced[-1], "/clinic_marley_worker.py")
        self.assertEqual(
            produced[:6],
            [
                "wrapper",
                "--unshare-net",
                "--ro-bind",
                "shared",
                "/reader.py",
                "--ro-bind",
            ],
        )
        self.assertTrue(Path(produced[6]).is_file())
        self.assertEqual(produced[7], produced[-1])
        with self.assertRaisesRegex(w.shared._Diagnostic, "^clinic_sql_projection$"):
            w._guard("clinic_sql_projection", Mock(side_effect=ValueError("private")))
        with self.assertRaisesRegex(w.shared._Diagnostic, "^clinic_unknown_state$"):
            w._guard("clinic_navigation_failed", w._submitted, "unknown")

    def test_stable_distinct_restore_bindings(self):
        stamps = set()
        with (
            patch.object(adapter.bootstrap.marley, "_check_work_directory"),
            patch.object(adapter.tempfile, "TemporaryDirectory") as scratch,
            patch.object(adapter, "_command"),
            patch.object(adapter.subprocess, "Popen") as launcher,
        ):
            scratch.return_value.name = "unused-synthetic-clinic-scratch"
            launcher.return_value.returncode = 0
            for profile in range(1, 7):
                for task in adapter.TASKS:
                    reader = adapter.Reader(Path(), Path(), task, profile)
                    receipt = {
                        "role": reader.role,
                        "baseline": reader.case.baseline_sha256,
                        "cohort": adapter.fingerprint(w._fixture(task, profile)),
                        "offset": 480,
                    }
                    reader._call = Mock(side_effect=[receipt, True, receipt, True])
                    reader.reset()
                    stamp = reader.fingerprint()
                    reader.reset()
                    self.assertEqual(stamp, reader.fingerprint())
                    reader.close()
                    stamps.add(stamp)
        self.assertEqual(len(stamps), 18)

    def test_separate_task_and_site_keys(self):
        prior = set()
        for task in adapter.TASKS:
            for profile in range(1, 7):
                rows = w._fixture(task, profile)["rows"]
                keys = {r["patient"] for r in rows} | {r["code"] for r in rows}
                self.assertEqual(len(keys), len(rows) + 2)
                self.assertTrue(prior.isdisjoint(keys))
                prior.update(keys)


@unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "local synthetic Chromium only")
class SelectVitalField(unittest.TestCase):
    def test_require_one_unobscured_suggestion_and_revalidate_filter(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as runtime:
            browser = runtime.chromium.launch()
            page = browser.new_page()
            page.route("**/*", lambda route: route.fulfill(content_type="text/html", body="<body></body>"))
            page.goto("http://demo.local/app/vital-signs")

            def probe(stage, key="systolic_bp"):
                return page.evaluate(
                    "(args)=>(function(){" + w._VITAL_FILTER + "\n})(...args)", [stage, key]
                )

            form = """<section class="filter-edit-area"><div class="awesomplete">
                <input value="Blood Pressure (systolic)">
                <ul><li role="option" class="filter-field-select"><p>Blood Pressure (systolic)</p></li>
                <li class="filter-field-select"><p>Blood Pressure (diastolic)</p></li></ul>
                </div><button>Apply</button></section>"""
            # The field selector and value selector are both autocompletes
            # when the default is a document identifier. The value picker
            # must never supply the field name, even with a matching option.
            page.set_content("""
                <div class=filter-edit-area>
                <div class=fieldname-select-area><div class=awesomplete>
                    <input id=measure value="Blood Pressure (systolic)">
                    <ul><li class=filter-field-select>Blood Pressure (systolic)</li></ul>
                </div></div>
                <select class=condition><option selected>Is</option></select>
                <div class=filter-field><div class=awesomplete>
                    <input id=value value="another document">
                    <ul><li role=option>Blood Pressure (systolic)</li></ul>
                </div></div>
                <button>Apply</button></div>""")
            def points_to(action):
                return page.evaluate("a=>document.elementFromPoint(a.x,a.y).id", action)
            self.assertEqual(points_to(probe("field")["focus"]), "measure")
            page.locator("#measure").focus()
            self.assertTrue(probe("diagnostic")["named"])
            self.assertIsNotNone(probe("suggestion"))
            page.locator(".filter-field-select").evaluate("e=>e.style.display='none'")
            self.assertIsNone(probe("suggestion"))
            page.locator(".filter-field").evaluate(
                """e=>e.innerHTML='<select id=option><option>Set</option><option>Not Set</option></select>'"""
            )
            self.assertEqual(points_to(probe("unset")), "option")
            page.locator("#option").select_option(label="Not Set")
            self.assertEqual(probe("unset"), {"selected": True})
            self.assertEqual(probe("apply")["type"],"click")
            self.assertIsNone(probe("apply","diastolic_bp"))
            badge = '<button id=applied class=filter-button>Filters <span class=filter-label>1</span></button>'
            page.evaluate("html=>document.body.insertAdjacentHTML('afterbegin',html)", badge)
            self.assertEqual(probe("review"), {"applied": True})
            self.assertIsNone(probe("review", "diastolic_bp"))
            page.locator("#option").select_option(label="Set")
            self.assertIsNone(probe("review"))
            page.locator("#option").select_option(label="Not Set")
            page.locator(".filter-label").evaluate("e=>e.innerText='2'")
            self.assertIsNone(probe("review"))
            page.locator(".fieldname-select-area").evaluate("e=>e.remove()")
            self.assertIsNone(probe("field"))
            page.set_content(form)
            page.locator("input").focus()
            self.assertTrue(probe("diagnostic")["focused"])
            self.assertTrue(probe("diagnostic")["typed"])
            first = probe("suggestion")
            self.assertEqual(first["type"], "click")
            self.assertLess(first["y"], probe("suggestion", "diastolic_bp")["y"])
            self.assertIsNone(probe("suggestion", "temperature"))
            page.set_content(form.replace("Blood Pressure (systolic)", "Body Temperature"))
            self.assertEqual(probe("suggestion", "temperature")["type"], "click")
            self.assertIsNone(probe("suggestion", "systolic_bp"))
            page.locator("li").first.evaluate("e=>e.innerText='Ambient Temperature'")
            self.assertIsNone(probe("suggestion", "temperature"))
            page.set_content(form)
            page.locator("input").focus()
            page.locator("li").first.evaluate("e=>e.after(e.cloneNode(true))")
            self.assertTrue(probe("diagnostic")["ambiguous"])
            self.assertIsNone(probe("suggestion"))
            page.locator("li").first.evaluate("e=>e.style.visibility='hidden'")
            self.assertIsNotNone(probe("suggestion"))
            chip = '<div class="filter-tag">Blood Pressure (systolic) Is Not Set</div>'
            row = '<div class="list-row"><a href="/app/vital-signs/M1234567">M1234567</a></div>'
            page.set_content(chip.replace("Blood Pressure (systolic)", "Body Temperature") + row)
            self.assertEqual(probe("result", "temperature"), {"value": "M1234567", "applied": True})
            self.assertIsNone(probe("result", "diastolic_bp"))
            page.set_content(chip + row)
            self.assertEqual(probe("result"), {"value": "M1234567", "applied": True})
            self.assertIsNone(probe("result", "diastolic_bp"))
            page.set_content(badge + row)
            self.assertEqual(points_to(probe("result")["reopen"]), "applied")
            self.assertNotIn("applied", probe("result"))
            self.assertTrue(probe("result_state")["link"])
            for html in (badge + row * 2, badge.replace(">1<", ">2<") + row,
                         badge + row + chip.replace("Not Set", "Set"),
                         chip + row * 2, row, chip + row.replace("4567", "4568", 1),
                         chip.replace("Not Set", "Set") + row, chip + row.replace(">M1", ">")):
                page.set_content(html)
                self.assertIsNone(probe("result"))
            browser.close()
