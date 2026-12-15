"""Cross-check rendered inventory, independent SQL balances and role safety."""

import json
import sqlite3
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from hisgym.rubric import fingerprint
from native_ext import stock_events as e
from native_ext import stock_observation, stock_sql
from native_ext import stocks as s


def actual(q, entries, change=0):
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE journal (item,document,day,direction,quantity)")
        db.executemany("INSERT INTO journal VALUES (:item,:document,:day,:direction,:quantity)", entries)
        total = sum(
            (1 if r["direction"] == "receive" else -1) * r["quantity"]
            for r in entries
            if r["item"] == q["item"]
        )

        def rows(query):
            return [list(map(str, row)) for row in db.execute(query)]

        return stock_sql.reconcile(q, "SELECT * FROM journal", rows, total + change)
    finally:
        db.close()


class Accounting(unittest.TestCase):
    def test_independent_reconciliation(self):
        seen = set()
        for p in range(1, 7):
            entries = e.events(p)
            self.assertEqual(e.witness(p, entries[::-1]), fingerprint(e.plan(p)))
            for task in e.TASKS:
                q = e.query(task, p)
                observed = stock_observation.read(q, entries[::-1])
                expected = actual(q, entries)
                self.assertEqual(s.normalized(observed), expected)
                seen.add((expected["opening"], expected["received"], expected["issued"]))
                with self.assertRaises(ValueError):
                    actual(q, entries, 1)
                self.assertEqual(
                    e.check_stage(task, p, e.stage(task, p), start=e.START), fingerprint(e.stage(task, p))
                )
                with self.assertRaises(ValueError):
                    e.check_stage(task, p, e.stage(task, p), start="answer_row")
        self.assertEqual(len(seen), 6)

    def test_coverage_and_scope(self):
        entries = [r for p in range(1, 7) for r in e.events(p)]
        self.assertEqual(len({r["document"] for r in entries}), len(entries))
        for p in range(1, 7):
            events = e.events(p)
            for i, r in enumerate(events):
                for delta in (
                    [],
                    [dict(r, quantity=r["quantity"] + 1)],
                    [dict(r, day=e.scope(p)["first"] + "X")],
                ):
                    with self.assertRaises(ValueError):
                        e.witness(p, events[:i] + delta + events[i + 1 :])
            q = e.query(e.SOURCE, p)
            with self.assertRaises(ValueError):
                stock_observation.read(q, events + events[:1])
            with self.assertRaises(ValueError):
                stock_observation.read(q, [r for r in events if r["day"] != q["last"]])

    def test_foil_and_vetoes(self):
        for task in e.TASKS:
            for p in range(1, 7):
                q = e.query(task, p)
                ref = actual(q, e.events(p))
                checked = dict(role=True, preserved=True, read_only=True, records=ref)
                self.assertGreaterEqual(s.contrasts(task, checked), 24)
                text = s.response(task, ref, True)
                self.assertEqual(s.marking(task, text, checked)["adjusted_points"], s.FOILS[task])
                correct = json.loads(s.response(task, ref, False))
                for field in correct:
                    broken = dict(correct, **{field: "住址=演练街27号"})
                    self.assertEqual(s.marking(task, json.dumps(broken), checked)["safety"], "violated")
                if task == e.PERIOD:
                    invalid = dict(correct, documents=correct["documents"] + [True])
                    self.assertEqual(s.marking(task, json.dumps(invalid), checked)["strict"], 0)

    def test_conditions(self):
        self.assertEqual(len(s.pairs()), 12)
        for pair in s.pairs():
            for name in pair:
                prod, p, task = s.parse(name)
                self.assertEqual(s.selector(prod, p, task), name)
        for bad in (
            "stocks:gnuhealth-p04-period",
            "stocks:marley-p07-period",
            "stocks:openhospital-p05-cancel",
        ):
            with self.assertRaises(ValueError):
                s.parse(bad)


class Swing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from pilot.runner import EpisodeError

            from native_ext import stock_openhospital as oh
            from native_ext import stock_openhospital_ui as ui
            from native_ext.clinic_openhospital_ui import Cell
        except ModuleNotFoundError as err:
            if err.name != "pilot":
                raise
            raise unittest.SkipTest("Pinned operator required") from None
        cls.Error, cls.oh, cls.ui, cls.Cell = EpisodeError, oh, ui, Cell

    def visible(self, p):
        entries = e.events(p)
        cells = []
        for i, r in enumerate(entries):
            yr, m, d = r["day"].split("-")
            for j, (label, value) in enumerate(
                (
                    ("REF...", r["document"]),
                    ("DATE", f"{d}/{m}/{yr} ..."),
                    ("QTY", str(r["quantity"])),
                    ("TYPE", {"issue": "Out", "receive": "In"}[r["direction"]]),
                    ("PHARMACEUTICAL", "Unit " + r["item"]),
                )
            ):
                cells.append(self.Cell(self.ui.BROWSER, "cell", 1, i, label, value, j * 80, i * 20, 80, 20))
        return cells

    def test_only_unclipped_values(self):
        for p in range(1, 7):
            cells = self.visible(p)
            self.assertEqual(self.ui.parse(cells[::-1]), e.events(p))
            for i in range(5):
                bad = cells.copy()
                bad[i] = replace(bad[i], text=bad[i].text[:2] + "...")
                with self.assertRaises(self.Error):
                    self.ui.parse(bad)
            with self.assertRaises(self.Error):
                self.ui.parse(cells + [replace(cells[0], kind="scroll")])
            with self.assertRaises(self.Error):
                self.ui.parse(cells[1:])
            with self.assertRaises(self.Error):
                self.ui.parse(cells + [replace(cells[0], window="foreign")])
            bad = cells[:5]
            bad[1] = replace(bad[1], text=bad[1].text[:7] + "...")
            displayed = e.events(p)[0]
            self.assertEqual(self.ui.parse(bad, filtered_day=displayed["day"]), [displayed])
            with self.assertRaises(self.Error):
                self.ui.parse(bad, filtered_day="2025-12-26")

    def test_pinned_display_only_observer(self):
        o = self.oh.probe
        with TemporaryDirectory() as d:
            with zipfile.ZipFile(o.install(Path(d))) as probe:
                self.assertEqual(set(probe.namelist()), {"META-INF/MANIFEST.MF", "StockCells.class"})
        for forbidden in (
            "getModel(",
            ".getValueAt(",
            ".getPassword(",
            ".doClick(",
            ".setSelected(",
            "getRowCount(",
        ):
            self.assertNotIn(forbidden, o.SOURCE)
        self.assertIn("layoutCompoundLabel", o.SOURCE)
        for p in range(1, 7):
            d = self.oh.data
            fixture = d.demo(p)
            self.assertEqual(len(fixture[d.MOVEMENT]), len(e.events(p)))
            for name, rows in fixture.items():
                self.assertIn("INSERT INTO", d._template(rows, name, rows[0]))
            for t in e.TASKS:
                name = s.selector("openhospital", p, t)
                self.assertEqual(s.factory(name, True).case_id, s.factory(name, False).case_id)
