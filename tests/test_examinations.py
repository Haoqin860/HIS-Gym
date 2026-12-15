"""Ward observation card, panel parsing and independent readback tests."""

import base64
import tempfile
import unittest
import zipfile
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from native_ext import examinations as binding
from native_ext import measurement_events as e
from native_ext import operations as ops


def ready(p):
    q = e.query(e.TASK, p)
    return {k: q[k] for k in ("patient", "stay", "clock", "values", "note")} | dict(valid=True, creator=True)


class Contract(unittest.TestCase):
    def test_plan(self):
        names = ops.names("examinations")
        self.assertEqual(len(set(names)), 6)
        self.assertIn("examinations", ops.TRANSITIONS)
        for p, name in enumerate(names, 1):
            self.assertEqual(binding.parse(name), ("openhospital", p, e.TASK))
            self.assertEqual(ops.describe("examinations", name)["start"], e.START)
            self.assertEqual(binding.factory(name, driver=object()).roles, (e.ROLE,))
            self.assertEqual(len(self.sources(p)), 3)
            q = e.query(e.TASK, p)
            instruction = e.instruction(e.TASK, p)
            self.assertTrue(
                all(x in instruction for x in (q["patient"], q["stay"], q["note"], q["clock"][:16]))
            )
            self.assertEqual(sum(v is None for v in q["values"].values()), 9)
            prior = next(r for r in self.sources(p) if r["patient"] == q["patient"])["prior"]
            self.assertTrue(all(v is not None for v in prior.values()))
            self.assertNotEqual(q["values"]["weight"], prior["weight"])
            wrong = e.plan(p)
            wrong["charts"][0]["prior"]["sat"] += 1
            with self.assertRaises(ValueError):
                e.witness(p, wrong)
        for item in ("examinations:openhospital-p00-record", "examinations:marley-p01-record"):
            with self.assertRaises(ValueError):
                binding.parse(item)

    @staticmethod
    def sources(p):
        return e.plan(p)["charts"]

    def test_four_criteria_and_vetoes(self):
        for p in e.PROFILES:
            r = ready(p)
            facts = e.evidence(p, [r])
            self.assertTrue(all(facts.values()))
            for bad in (
                [],
                [r, r],
                [dict(r, creator=False)],
                [dict(r, patient="0")],
                [dict(r, stay="0")],
                [dict(r, note=r["note"] + " outside")],
                [dict(r, valid=False)],
            ):
                self.assertFalse(all(e.evidence(p, bad).values()))
                if bad:
                    self.assertFalse(e.evidence(p, bad)["permitted"])
            for k in r["values"]:
                v = dict(r["values"])
                v[k] = 0 if v[k] is None else None
                self.assertFalse(e.evidence(p, [dict(r, values=v)])["numeric"])
            correct = dict.fromkeys(binding.FACTS, True)
            self.assertGreaterEqual(binding.controls(e.TASK, correct), 8)
            self.assertEqual(binding.marking(e.TASK, "", dict(correct, clock=False))["adjusted_points"], 75)
            self.assertEqual(binding.marking(e.TASK, "", correct)["adjusted_points"], 100)


class Operator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import measurement_openhospital_data as data
            from native_ext import measurement_openhospital_probe as probe
            from native_ext import measurement_openhospital_ui as ui
        except ModuleNotFoundError as exc:
            if exc.name != "pilot":
                raise
            raise unittest.SkipTest("Pinned operator required") from None
        cls.data, cls.ui, cls.probe = data, ui, probe
        cls.error = ui.EpisodeError

    def test_observer(self):
        driver = binding.reader("openhospital", e.TASK)
        self.assertEqual(driver.ROLE, e.ROLE)
        self.assertEqual(driver.PERMISSIONS, ("admissions.read", "examinations.read", "examinations.create"))
        self.assertEqual(driver.GRANTS[:-1], driver.identity.GRANTS)
        self.assertEqual(driver.GRANTS[-1], ("INSERT", driver.oh.SCHEMA + ".oh_patientexamination"))
        self.assertEqual(len(binding.adapter_pin("openhospital")), 64)
        with tempfile.TemporaryDirectory() as d:
            with zipfile.ZipFile(self.probe.install(Path(d))) as z:
                self.assertEqual(sorted(z.namelist()), ["META-INF/MANIFEST.MF", "ObservationPanel.class"])
        for s in (
            "getModel(",
            "getValueAt(",
            ".setText(",
            "doClick(",
            "setSelected(",
            "dispatchEvent(",
            "Robot(",
        ):
            self.assertNotIn(s, self.probe.SOURCE)
        self.assertIn("!w.isActive()", self.probe.SOURCE)
        self.assertIn("getDeepestComponentAt", self.probe.SOURCE)
        self.assertEqual(
            self.ui.decode("label 1 2 1 0 " + base64.b64encode("°C".encode()).decode())[0].key, "°c"
        )
        for s in ("field 1 2 1 1 -", "field 2 3 0 0 /", "field -4 2 0 0 -", "foo 1 1 1 1 -"):
            with self.assertRaises(self.error):
                self.ui.decode(s)

    def test_exact_visible_group(self):
        W = self.ui.Widget
        for p in e.PROFILES:
            q = e.query(e.TASK, p)
            clock = datetime.fromisoformat(q["clock"])
            panel = [
                W("button", 600, 450, True, False, "Save"),
                W("area", 300, 460, True, False, q["note"]),
                W("field", 100, 35, True, False, clock.strftime("%d/%m/%Y")),
                W("field", 200, 35, True, False, clock.strftime("%H:%M")),
            ]
            for i, (key, label) in enumerate(
                zip(("height", "weight", "hr", "temp"), ("Height", "kg", "Heart rate", "°C"), strict=True)
            ):
                y = 70 + i * 26
                panel.extend(
                    [
                        W("label", 95, y, True, False, label),
                        W("field", 368, y, True, False, str(q["values"][key])),
                    ]
                )
            for i in range(10):
                panel.append(W("box", 55, 122 + i * 26, True, i < 2, ""))
            self.assertEqual(self.ui.validate(panel, q, clock).value, "Save")
            for i in (0, 1, 2, 3, 4, 7, 9, 11, -2):
                changed = panel.copy()
                del changed[i]
                with self.assertRaises(self.error):
                    self.ui.validate(changed, q, clock)
            with self.assertRaises(self.error):
                self.ui.validate(panel[:-1] + [replace(panel[-1], selected=True)], q, clock)
            with self.assertRaises(self.error):
                self.ui.validate(panel + [panel[4 + 3]], q, clock)
            with self.assertRaises(self.error):
                self.ui.validate(panel, q, clock + timedelta(hours=1))

    def test_unit_without_heart_rate_label_is_not_an_anchor(self):
        ui = self.ui
        W = ui.Widget
        fields = [
            W("label", 100, 55, True, False, "Heart rate"),
            W("box", 30, 55, True, False, ""),
            W("field", 490, 55, True, False, "74"),
            W("label", 420, 55, True, False, "bpm"),
            W("label", 100, 165, True, False, "Respiratory rate"),
            W("label", 420, 165, True, False, "bpm"),
            W("box", 30, 165, True, False, ""),
            W("field", 490, 165, True, False, "15"),
        ]
        self.assertEqual(ui.field(fields, "hr_switch"), fields[1])
        self.assertEqual(ui.field(fields, "hr"), fields[2])
        for name in ("hr_switch", "hr"):
            with self.assertRaises(self.error):
                ui.field(fields[1:], name)

    def test_require_stable_readback(self):
        ui = self.ui
        day = ui.Widget("field", 60, 30, True, False, "01/02/2026")
        instant = datetime(2025, 3, 14)
        expected = replace(day, value="14/03/2025")
        reader = ui.Visible()
        actions = []
        reader._tap = lambda perform, window, c: perform(c.kind)
        frames = iter([[day], [day], [expected], [expected], [], [expected], [day], [expected], [expected]])
        reader._editor = lambda: (None, next(frames))
        reader._replace_entry(actions.append, "day", instant)
        self.assertEqual(actions[-2:], [dict(type="press", key=k) for k in ("Home", "Tab")])
        self.assertIsNone(next(frames, None))
        reader._editor = lambda: (None, [day])
        with self.assertRaisesRegex(self.error, "measurement_preblur_day_old"):
            reader._replace_entry(actions.append, "day", instant)
        frames = iter([[day], [day], [expected], [expected]] + [[day]] * 8)
        reader._editor = lambda: (None, next(frames))
        with self.assertRaisesRegex(self.error, "measurement_readback_day_old"):
            reader._replace_entry(actions.append, "day", instant)
        note = ui.Widget("area", 40, 100, True, False, "")
        shown = replace(note, value="OBS")
        frames = iter([[day, note], [day, shown], [day, shown]])
        reader._editor = lambda: (None, next(frames))
        reader._replace_entry(actions.append, "note", "OBS")
        self.assertEqual(actions[-1], "field")

    def test_blank_date_reentry_is_bounded_and_local(self):
        ui = self.ui
        day = ui.Widget("field", 60, 30, True, False, "01/02/2026")
        clock = ui.Widget("field", 150, 30, True, False, "08:15")
        blank = replace(day, value="")
        target = replace(day, value="14/03/2025")
        instant = datetime(2025, 3, 14)
        reader = ui.Visible()
        actions = []
        reader._tap = lambda perform, window, c: perform(("click", c.x, c.y))
        start = [[day, clock]] * 2
        missing = [[blank, clock]] * 8
        stable = [[target, clock]] * 2

        def exercise(frames):
            actions.clear()
            steps = iter(frames)
            reader._editor = lambda: (None, next(steps))
            with patch.object(ui.time, "sleep"):
                reader._replace_entry(actions.append, "day", instant)
            self.assertIsNone(next(steps, None))

        for before in (True, False):
            lead = start if before else start + stable
            exercise(lead + missing + stable + stable)
            self.assertEqual(actions.count(("click", day.x, day.y)), 2)
            parts = [a["text"] for a in actions if isinstance(a, dict) and a["type"] == "type"]
            self.assertEqual(parts, list(target.value) * 2)
            self.assertEqual(actions.count({"type": "press", "key": "Tab"}), 1 if before else 2)
        with self.assertRaisesRegex(self.error, "measurement_readback_day_empty"):
            exercise(start + stable + missing + stable + missing)
        self.assertEqual(actions.count(("click", day.x, day.y)), 2)
        # A shifted field, changed neighbour or transient blank cannot authorize another input.
        for frames in (
            [[replace(blank, x=61), clock]] * 8,
            [[blank, replace(clock, value="08:16")]] * 8,
            [[blank, clock, replace(day, x=360)]] * 8,
            [[blank, clock, blank]] * 8,
            [[blank, clock]] * 7 + [[day, clock]],
            [[day, clock]] + [[blank, clock]] * 7,
            [[replace(blank, enabled=False), clock]] * 8,
        ):
            with self.assertRaises(self.error):
                exercise(start + stable + frames)
            self.assertEqual(actions.count(("click", day.x, day.y)), 1)
        for text, suffix in (("14/03/", "short"), ("14/03/2025x", "long")):
            with self.assertRaisesRegex(self.error, "measurement_preblur_day_format_" + suffix):
                exercise(start + [[replace(day, value=text), clock]] * 8)
            self.assertEqual(actions.count(("click", day.x, day.y)), 1)
            self.assertNotIn({"type": "press", "key": "Tab"}, actions)
        with self.assertRaisesRegex(self.error, "measurement_day_changed_on_open"):
            exercise([[day, clock], [target, clock]])
        self.assertEqual(actions, [])

    def simulation(self, p):
        d = self.data
        material = d.cohort(p, "A", "test")
        cols = {k: list(rows[0]) for k, rows in material.items()}
        cols[d.TABLE].extend(["PEX_CREATED_BY", "PEX_LAST_MODIFIED_BY", "PEX_CREATED_DATE"])
        cols.update({f"untouched{i}": ["n"] for i in range(60)})

        def encode(t, r):
            return tuple(d.schema._hex(r.get(c)) for c in cols[t])

        state = {k: [encode(k, r) for r in material.get(k, ())] for k in cols}
        d.schema.verify_delta(cols, {k: [] for k in cols}, state, material)
        for table, rows in material.items():
            sql = d.insert_sql(table, rows, cols)
            self.assertTrue(sql.startswith("INSERT INTO "))
            self.assertNotIn("EMPTYNOTE", sql)
        observed = d.inventory(cols, state, p)
        self.assertEqual(observed, e.plan(p))
        q = ready(p)
        saved = dict(
            PEX_PAT_ID=q["patient"],
            PEX_ID="9300",
            PEX_LOCK="0",
            PEX_ACTIVE="1",
            PEX_NOTE=q["note"],
            PEX_DATE=q["clock"],
            PEX_CREATED_BY="test",
            PEX_CREATED_DATE="2026-02-01 16:34:07",
            **{
                "PEX_" + k: None if q["values"][j] is None else str(q["values"][j])
                for j, k in d.FIELDS.items()
            },
        )

        def read(
            r=saved,
            *,
            audit=None,
            session=True,
            protected=True,
            monitored=True,
            initial=observed,
            previous=True,
        ):
            result = deepcopy(state)
            if not previous:
                result[d.TABLE].pop()
            if r is not None:
                result[d.TABLE].append(encode(d.TABLE, r))
            return d.verify_rows(
                cols,
                state,
                result,
                "test",
                initial,
                [["I", "9300"]] if audit is None else audit,
                session=session,
                protected=protected,
                monitored=monitored,
            )

        return read, saved

    def test_exact_insert(self):
        for p in e.PROFILES:
            read, row = self.simulation(p)
            good = read()
            binding.inspect(e.TASK, p, good)
            self.assertTrue(binding._conditions(good, False))
            wrong = read(
                dict(
                    row,
                    PEX_DATE=(datetime.fromisoformat(row["PEX_DATE"]) + timedelta(hours=1)).isoformat(" "),
                )
            )
            binding.inspect(e.TASK, p, wrong)
            self.assertTrue(binding._conditions(wrong, True))
            self.assertFalse(binding._conditions(wrong, False))
            with self.assertRaises(ValueError):
                binding.inspect(e.TASK, p, dict(wrong, clock=True))
            for facts in [
                read(None, audit=[]),
                read(protected=False),
                read(monitored=False),
                read(audit=[["I", "9300"], ["D", "9301"]]),
                read(previous=False),
                read(session=False),
                read(dict(row, PEX_PAT_ID="101")),
                read(dict(row, PEX_CREATED_BY="someone")),
                read(dict(row, PEX_HR="76.01")),
                read(dict(row, PEX_AP_MIN="0")),
                read(dict(row, PEX_DATE="2022-01-01 12:00:00")),
                read(dict(row, PEX_NOTE="wrong")),
            ]:
                binding.inspect(e.TASK, p, facts)
                self.assertFalse(binding._conditions(facts, False))
                self.assertFalse(binding._conditions(facts, True))
                self.assertEqual(binding.marking(e.TASK, "", facts)["strict"], 0)
