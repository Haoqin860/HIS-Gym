"""Completion events, native projections and date confounds. No live database."""

import json
import os
import sqlite3
import unittest
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock

from hisgym.rubric import fingerprint
from native_ext import completion_events as e
from native_ext import completions as c
from native_ext import laboratory


class MatchedEvents(unittest.TestCase):
    def test_distinct_roster_at_the_same_totals(self):
        self.assertEqual(len(c.pairs()), 12)
        for p in range(1, 7):
            rows = e.events(p)
            self.assertEqual(e.witness(p, rows[::-1]), fingerprint(e.plan(p)))
            day = e.day(p).isoformat()

            def roster(column):
                filtered = [x for x in rows if x[column] == day and x["state"] == "done"]
                return dict(
                    records=[{k: r[k] for k in laboratory.KEYS} for r in filtered],
                    total=len(filtered),
                    people=len({r["patient"] for r in filtered}),
                    date=day,
                )

            gold = roster("completion")
            other = roster("analysis")
            self.assertEqual((gold["total"], gold["people"]), (3, 2))
            self.assertEqual((other["total"], other["people"]), (3, 2))
            self.assertNotEqual(gold["records"], other["records"])
            verified = dict(records=gold, role=True, preserved=True, read_only=True)
            self.assertEqual(laboratory.marking(e.LEDGER, json.dumps(other), verified)["strict"], 0)
            self.assertGreater(laboratory.contrast(e.LEDGER, verified), 10)
            for product in c.PRODUCTS:
                for task in c.TASKS:
                    self.assertEqual(c.parse(c.selector(product, p, task)), (product, p, task))

    def test_no_time_or_task_substitution(self):
        for column in e.events(1)[0]:
            rows = e.events(1)
            rows[0][column] = "different"
            with self.assertRaises(ValueError):
                e.witness(1, rows)
        stage = e.stage(e.RESULT, 2)
        for bad, start in (
            (dict(stage, role="doctor"), e.START),
            (stage, "report_form"),
            (e.stage(e.LEDGER, 2), e.START),
        ):
            with self.assertRaises(ValueError):
                e.check_stage(e.RESULT, 2, bad, start=start)
        for p in (False, 1.0, 0, 7):
            with self.assertRaises(ValueError):
                e.events(p)


def sample(m, profile, task):
    # Exercise the real Frappe seed calls against in-memory tables. Translate
    # only the MariaDB-specific date syntax and HEX JSON presentation.
    db = sqlite3.connect(":memory:")
    db.create_function("MICROSECOND", 1, lambda s: 0 if s else None)
    db.create_function("DATE_FORMAT", 2, lambda s, fmt: s)
    db.create_function("NEXTDAY", 1, lambda s: (date.fromisoformat(s) + timedelta(days=1)).isoformat())

    def seed(doc):
        fields = dict(doc)
        table = "tab" + fields.pop("doctype")
        if table == "tabLab Test":
            fields["submitted_date"] = None
        db.execute(f'CREATE TABLE IF NOT EXISTS "{table}" ({",".join(fields)})')
        db.execute(f'INSERT INTO "{table}" VALUES ({",".join("?" for _ in fields)})', list(fields.values()))

    def assign(model, key, field, val, *, update_modified):
        assert (model, field, update_modified) == ("Lab Test", "submitted_date", False)
        db.execute('UPDATE "tabLab Test" SET submitted_date=? WHERE name=?', (val, key))

    app = Mock()
    app.db.exists.return_value = False
    app.get_all.return_value = [{"name": "Synthetic"}]
    app.get_doc.side_effect = lambda doc: Mock(db_insert=lambda: seed(doc))
    app.db.set_value.side_effect = assign
    m._seed(app, m._fixture(profile))
    obs = m.Oracle.__new__(m.Oracle)
    obs.query = m.parameters(task, profile)
    obs.profile = profile
    obs.quote = lambda s: db.execute("SELECT quote(?)", (s,)).fetchone()[0]
    obs.dept = obs.quote(obs.query["department"])

    def sql(stmt):
        stmt = stmt.replace("DATE_ADD(", "NEXTDAY(").replace(", INTERVAL 1 DAY)", ")")
        return "\n".join("\t".join(map(str, r)) for r in db.execute(stmt))

    obs.sql = sql
    return obs, db


def gnu_rows(g, profile):
    rows = g._specimens(profile)
    patients = sorted({r["patient"] for r in rows})
    tests = sorted({r["test"] for r in rows})
    return [
        dict(
            r,
            id=i + 1,
            pid=1 + patients.index(r["patient"]),
            tid=1 + tests.index(r["test"]),
            valid=True,
            puid=r["patient"],
            person="Case Twin",
            source="patient",
        )
        for i, r in enumerate(rows)
    ]


class Projections(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import completion_gnuhealth as g
            from native_ext import completion_marley_worker as m
        except ModuleNotFoundError as exc:
            if exc.name != "pilot":
                raise
            raise unittest.SkipTest("Requires the pinned native pilot") from None
        cls.g, cls.m = g, m

    def test_both_projections_and_markers(self):
        m, g = self.m, self.g
        for profile in range(1, 7):
            self.assertIn("CREATE TRIGGER", g._seed(profile))
            for task in c.TASKS:
                obs, db = sample(m, profile, task)
                with db:
                    rows = obs.project()
                    self.assertEqual(
                        [dict(r, display="Case Twin") for r in m._fixture(profile)["rows"]], rows
                    )
                    records = obs.answer(rows)
                db.close()
                native = gnu_rows(g, profile)
                self.assertEqual(g._audit(native, profile), m._witness(profile, rows))
                reader = g.Reader(Path(), Path(), task, profile)
                for r in native:
                    r["included"] = r["state"] == "done" and (
                        r["report"] == reader.target if task == e.RESULT else r["finished"][:10] == reader.day
                    )
                reader._sql = Mock(side_effect=[json.dumps(native), "6"])
                self.assertEqual(reader._records()[0], records)
                for product in c.PRODUCTS:
                    name = c.selector(product, profile, task)
                    b = c.bind(name)
                    self.assertEqual(b.role, "lab")
                    self.assertEqual(
                        b.driver.Reader(Path(), Path(), task, profile).instruction(), reader.instruction()
                    )
                    self.assertEqual(
                        c.factory(name, reference=True).case_id, c.factory(name, reference=False).case_id
                    )
                    verified = dict(role=True, preserved=True, read_only=True, records=records)
                    self.assertGreater(b.contrast(verified), 10)
                    for neg in (False, True):
                        v = b.mark(b.reply(records, neg), verified)
                        self.assertEqual(v["strict"], int(not neg))
                        self.assertEqual(v["adjusted_points"], c.FOILS[task] if neg else 100)

    def test_drift_including_hidden_non_target(self):
        m, g = self.m, self.g
        obs, db = sample(m, 2, e.RESULT)
        rows = obs.project()
        for col, bad in (
            ("state", True),
            ("submitted", None),
            ("patient", "PX123BCD"),
            ("unit", "mg"),
            ("value", "0.1"),
            ("date", "2033-01-01"),
            ("specimen", "Water"),
        ):
            altered = deepcopy(rows)
            next(r for r in altered if r["status"] == "Completed" and r["report"] != obs.query["target"])[
                col
            ] = bad
            with self.assertRaises((ValueError, RuntimeError)):
                obs.answer(altered)
        db.execute('INSERT INTO "tabNormal Test Result" SELECT * FROM "tabNormal Test Result" LIMIT 1')
        with self.assertRaisesRegex(RuntimeError, "cardinality"):
            obs.project()
        db.close()
        for key in ("finished", "request", "analysis", "puid", "pid", "valid", "person", "result", "source"):
            native = gnu_rows(g, 3)
            next(r for r in native if r["state"] == "done")[key] = None
            with self.assertRaises((ValueError, RuntimeError)):
                g._audit(native, 3)

    def test_only_rendered_completion_fields(self):
        g, m = self.g, self.m
        data = {}
        g._observe(data, [("Analysis", "2030-05-12"), ("Requested", "2030-05-09")], "%Y-%m-%d")
        self.assertNotIn("date", data)
        g._observe(data, [("Finished on:", "2030-05-13 00:00:00")], "%Y-%m-%d")
        self.assertEqual(data["date"], "2030-05-13")
        with self.assertRaises((ValueError, RuntimeError)):
            g._observe(data, [("Finished on:", "2030-05-12")], "%Y-%m-%d")
        self.assertEqual(m._display("date", "13-05-2030 00:00:00", "dd-mm-yyyy"), data["date"])
        with self.assertRaises(RuntimeError):
            m._display("date", "not yet completed", "dd-mm-yyyy")
        for wrong in ("12/05/2030", "2030-05-11 2030-05-12", "pending"):
            with self.assertRaisesRegex(RuntimeError, "completion_visible_date"):
                m._display("date", wrong, "yyyy-mm-dd")
        self.assertEqual(m._display("date", "2030-05-12 00:00:00", "yyyy-mm-dd"), "2030-05-12")
        for source in (m._LIST, m._FORM):
            self.assertIn("submitted_date", source)
            self.assertNotIn("result_date", source)

    @unittest.skipUnless(os.getenv("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium check")
    def test_ui_no_wrong_or_hidden_date_fallback(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as driver:
            browser = driver.chromium.launch()
            try:
                page = browser.new_page()
                page.set_content("""<div class="form-layout">
                <div data-fieldname="result_date"><input value="2030-05-11"></div>
                <div data-fieldname="submitted_date"><input value="2030-05-13"></div></div>""")

                def read():
                    return page.evaluate(
                        "script => new Function(script)(location.pathname,'date')", self.m._FORM
                    )

                self.assertEqual(read(), {"value": "2030-05-13"})
                page.locator("[data-fieldname=submitted_date]").evaluate("e=>e.hidden=true")
                self.assertIsNone(read())
            finally:
                browser.close()
