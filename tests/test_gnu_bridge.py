import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch
from xmlrpc.client import DateTime

from pilot import api_gnu_bridge as g


def at(s):
    return DateTime(datetime.fromisoformat("2030-04-" + s))


class Fake:
    n = 1
    patients = (11, 12)
    prefix = "HBR1-"
    start = datetime(2030, 4, 12, 16)

    def __init__(self):
        samples = [
            (11, 41, "12 15:59", "12 13:59", "11.30 AU/mL"),
            (11, 41, "12 16:00", "12 14:00", "11.20 AU/mL"),
            (11, 42, "12 17:00", "12 15:00", "11.20 AU/L"),
            (12, 41, "12 17:30", "12 15:30", "11.10 AU/mL"),
            (11, 41, "13 16:00", "13 14:00", "11.40 AU/mL"),
        ]
        self.lab = [
            dict(
                id=i + 20,
                patient=p,
                test=test,
                name=self.prefix + "L" + str(i),
                source_type="patient",
                state="done",
                date_analysis=at(when),
                date_requested=at(req),
                specimen_type="plasma" if i != 2 else "serum",
                results=answer,
            )
            for i, (p, test, when, req, answer) in enumerate(samples)
        ]
        self.med = [
            dict(
                id=i + 5,
                patient=p,
                medicament=51,
                prescription=None,
                start_treatment=at("13 01:00") if i else DateTime("20300324T01:00:00"),
                end_treatment=at("20 01:00") if i else at("03 01:00"),
                is_active=bool(i),
                course_completed=i == 0,
                discontinued=False,
                frequency=freq,
                frequency_unit="hours",
                frequency_prn=False,
            )
            for i, (p, freq) in enumerate([(11, 24), (11, 6), (12, 12)])
        ]

    def read(self, role, model, domain, fields):
        assert domain == [["patient", "in", [11, 12]]]
        expected, records = {
            "gnuhealth.lab": ("lab", self.lab),
            "gnuhealth.patient.medication": ("doctor", self.med),
        }[model]
        assert expected == role
        return [{key: r[key] for key in ["id", *fields]} for r in reversed(records)]

    def rows(self, query):
        if "WITH matched" in query:
            return [
                dict(
                    id=i,
                    patient=pid,
                    test=test,
                    name="HBR1-L" + str(i - 20),
                    analysed="20300412 " + time,
                    entries=3,
                    people=2,
                )
                for i, pid, test, time in [
                    (21, 11, 41, "16:00:00"),
                    (22, 11, 42, "17:00:00"),
                    (23, 12, 41, "17:30:00"),
                ]
            ]
        if "FROM gnuhealth_lab l" in query:
            return [
                dict(
                    id=21,
                    patient=11,
                    test=41,
                    analysed="20300412 16:00:00",
                    specimen_type="plasma",
                    results="11.20 AU/mL",
                )
            ]
        if "FROM gnuhealth_patient_medication" in query:
            return [
                dict(
                    id=6,
                    patient=11,
                    medicament=51,
                    begins="20300413 01:00:00",
                    ends="20300420 01:00:00",
                    frequency=6,
                    frequency_unit="hours",
                )
            ]
        raise AssertionError(query)


class CrossProduct(unittest.TestCase):
    def test_positive_and_missing_observer(self):
        for key, fn in g.WORK.items():
            with self.subTest(key=key):
                c = Fake()
                self.assertTrue(all(fn(c, g.ACTORS[key]).values()))
                c.rows = lambda _: []
                self.assertFalse(all(fn(c, g.ACTORS[key]).values()))

    def test_clinically_distinct_records(self):
        for key, i, changes in (
            (g.RESULT, 1, dict(patient=12)),
            (g.RESULT, 1, dict(specimen_type="serum")),
            (g.RESULT, 1, dict(results="11.20 AU/L")),
            (g.RESULT, 1, dict(results="11.2 AU/mL")),
            (g.LEDGER, 1, dict(date_analysis=at("12 15:59"))),
            (g.LEDGER, 4, dict(date_analysis=at("13 15:59"))),
            (g.LEDGER, 3, dict(patient=11)),
            (g.LEDGER, 3, dict(id=21)),
            (g.PLAN, 1, dict(prescription=100)),
            (g.PLAN, 1, dict(medicament=52)),
            (g.PLAN, 1, dict(end_treatment=at("03 01:00"))),
            (g.PLAN, 1, dict(frequency_unit="days")),
            (g.PLAN, 1, dict(frequency_prn=True)),
        ):
            with self.subTest(task=key, field=changes):
                c = Fake()
                records = c.med if key == g.PLAN else c.lab
                records[i].update(changes)
                self.assertFalse(all(g.WORK[key](c, g.ACTORS[key]).values()))

    def test_site_bindings(self):
        self.assertEqual(len({g.fixture(n) for n in range(1, 7)}), 6)
        self.assertTrue(all("@" not in g.fixture(n) for n in range(1, 7)))
        for n in (0, 7, True):
            with self.assertRaises(ValueError):
                g.fixture(n)
        self.assertEqual(
            set(g.Bridge.protected_tables) - set(g.TABLES), {"gnuhealth_lab_test_type"}
        )
        tracker = Mock()

        def fake_site(project, evidence, site, **options):
            self.assertIs(options["factory"], g.Bridge)
            self.assertEqual(options["mode"], g.MODE)
            self.assertEqual(list(options["roles"].values()), ["lab", "lab", "doctor"])
            self.assertIs(options["setup"], g.fixture)
            return [dict(site=site, task=k, status="api_pass") for k in options["work"]]

        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(g, "one_site", fake_site),
            redirect_stdout(io.StringIO()),
        ):
            p = Path(d)
            self.assertEqual(g.run(p, p, tracker), 0)
            receipt = json.loads((p / "summary.json").read_text())
            self.assertEqual(
                len({(r["task"], r["site"]) for r in receipt["receipts"]}), 18
            )
            self.assertEqual(
                tracker.call_args.kwargs["m"],
                dict(api_passed=18, checked=18, all_six=3),
            )
