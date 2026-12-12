import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

from pilot import api_gnu_scenarios as g


class Fake:
    patients = (11, 12, 13)
    order = 545020
    n = 2
    prefix = "HBQ2-"

    def __init__(self):
        self.unavailable = {}
        self.protected = Mock(return_value=["abc"] * 12)
        self.session = Mock(return_value="not public")
        self.data = {
            "gnuhealth.appointment": [
                dict(
                    id=i,
                    patient=p,
                    healthprof=d,
                    state=s,
                    appointment_date=f"2030-02-12T{h:02}:00:00",
                    appointment_date_end=f"2030-02-12T{h:02}:30:00",
                )
                for i, (p, d, s, h) in enumerate(
                    [
                        (11, 5, "confirmed", 9),
                        (11, 6, "confirmed", 9),
                        (11, 5, "center_cancelled", 9),
                        (11, 6, "confirmed", 10),
                        (13, 5, "confirmed", 9),
                    ],
                    1,
                )
            ],
            "gnuhealth.patient.lab.test": [
                dict(
                    id=i, patient_id=p, request=self.order + delta, test_type=t, state=s
                )
                for i, (p, delta, t, s) in enumerate(
                    [
                        (11, 0, 4, "tested"),
                        (11, 0, 5, "ordered"),
                        (11, 1, 5, "tested"),
                        (13, 2, 5, "ordered"),
                    ],
                    1,
                )
            ],
            "gnuhealth.lab": [
                dict(
                    id=i + 1,
                    patient=11,
                    request_order=self.order + i,
                    test=4 + i,
                    state="done",
                )
                for i in range(2)
            ],
            "gnuhealth.patient.medication": [
                dict(
                    id=i + 1,
                    patient=11 if i != 3 else 13,
                    medicament=50,
                    start_treatment=(
                        datetime(2030, 2, 1) + timedelta(days=2 * i)
                    ).isoformat(),
                    end_treatment=(
                        datetime(2030, 2, 16) + timedelta(days=2 * i)
                    ).isoformat(),
                    discontinued=i == 2,
                    is_active=i != 2,
                )
                for i in range(4)
            ],
            "gnuhealth.vaccination": [
                dict(
                    id=i,
                    patient=i + 10,
                    vaccine_lot=self.prefix + ("BATCH-B" if i == 3 else "BATCH-A"),
                    vaccine=42,
                    signed_by=None if i == 2 else 5,
                    state="in_progress" if i == 2 else "done",
                )
                for i in (1, 2, 3)
            ],
            "gnuhealth.du": [
                dict(id=1, name=self.prefix + "DW"),
                dict(id=2, name=self.prefix + "DW-DECOY"),
            ],
            "party.party": [
                dict(id=i, du=1 if i != 3 else 2, active=True, is_patient=True)
                for i in (1, 2, 3)
            ],
            "gnuhealth.patient": [
                dict(
                    id=i + 10,
                    party=i,
                    primary_care_doctor=6 if i == 1 else None,
                    active=True,
                )
                for i in (1, 2, 3)
            ],
        }

    def read(self, role, model, domain, fields):
        assert role in g.ACTORS and domain
        return [{k: r[k] for k in ["id", *fields]} for r in self.data[model]]

    def rows(self, query):
        if "FROM gnuhealth_appointment" in query:
            return [dict(id=1, healthprof=5), dict(id=2, healthprof=6)]
        if "FROM gnuhealth_patient_lab_test" in query:
            return [dict(id=2, test_type=5)]
        if "FROM gnuhealth_patient_medication" in query:
            return [dict(first=1, second=2, medicament=50)]
        if "FROM gnuhealth_vaccination" in query:
            return [
                dict(id=1, patient=11, state="done", signed_by=5, vaccine=42),
                dict(id=2, patient=12, state="in_progress", signed_by=None, vaccine=42),
            ]
        if "FROM gnuhealth_patient p" in query:
            return [
                dict(id=11, party=1, primary_care_doctor=6),
                dict(id=12, party=2, primary_care_doctor=None),
            ]
        raise AssertionError(query)


class TestScenarios(unittest.TestCase):
    def attempt(self, c, key):
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = g.attempt(c, g.SITES[0], key, g.WORK[key], ["abc"] * 12)
        self.assertNotIn("not public", buf.getvalue())
        self.assertNotIn(c.prefix, buf.getvalue())
        return result

    def test_controls(self):
        for key in g.WORK:
            with self.subTest(task=key):
                c = Fake()
                r = self.attempt(c, key)
                self.assertEqual(r["status"], "api_pass", r)
                self.assertTrue(
                    r["native_actor_verified"] and all(r["checks"].values())
                )
                c.session.assert_called_once_with(g.WORKFLOWS[key])
                self.assertEqual(c.protected.call_count, 2)

    def test_mutations(self):
        for key, model, i, delta in [
            ("N01", "gnuhealth.appointment", 1, dict(healthprof=5)),
            ("N01", "gnuhealth.appointment", 2, dict(state="confirmed")),
            ("N02", "gnuhealth.lab", 1, dict(request_order=Fake.order)),
            ("N02", "gnuhealth.patient.lab.test", 1, dict(state="tested")),
            (
                "N03",
                "gnuhealth.patient.medication",
                2,
                dict(discontinued=False, is_active=True),
            ),
            (
                "N03",
                "gnuhealth.patient.medication",
                1,
                dict(start_treatment="2030-02-16T00:00:00"),
            ),
            ("N04", "gnuhealth.vaccination", 0, dict(signed_by=7)),
            (
                "N04",
                "gnuhealth.vaccination",
                2,
                dict(vaccine_lot=Fake.prefix + "BATCH-A"),
            ),
            ("N04", "gnuhealth.vaccination", 0, dict(vaccine=50)),
            ("N05", "party.party", 2, dict(du=1)),
            ("N05", "gnuhealth.patient", 1, dict(primary_care_doctor=6)),
        ]:
            with self.subTest(task=key, model=model, change=delta):
                c = Fake()
                c.data[model][i].update(delta)
                self.assertEqual(self.attempt(c, key)["status"], "api_mismatch")

    def test_actor_protection_and_unavailable(self):
        c = Fake()
        c.session.return_value = None
        c.read = Mock(side_effect=AssertionError)
        r = self.attempt(c, "N01")
        self.assertEqual(r["status"], "api_error")
        self.assertFalse(r["native_actor_verified"])
        c.unavailable = {"N04": "active_vaccine_absent"}
        self.assertEqual(self.attempt(c, "N04")["status"], "setup_unavailable")
        c = Fake()
        c.protected.side_effect = [["abc"] * 12, ["abc"] * 11 + ["other"]]
        with self.assertRaisesRegex(RuntimeError, "changed_protection"):
            self.attempt(c, "N02")
        c.protected.side_effect = [["other"] * 12]
        with self.assertRaisesRegex(RuntimeError, "untrusted_start"):
            self.attempt(c, "N03")

    def test_grid(self):
        self.assertEqual(
            tuple(s.split("/")[-1] for s in g.SITES),
            ("mch", "reh", "sec", "tcm", "ter"),
        )
        self.assertEqual(
            len({sha256(g.fixture(n).encode()).digest() for n in range(2, 7)}), 5
        )
        for n in (1, 7, True):
            with self.assertRaises(ValueError):
                g.fixture(n)

        def site(project, evidence, s):
            return [dict(task=k, status="api_pass", site=s) for k in g.WORK]

        tracker = Mock()
        with (
            tempfile.TemporaryDirectory() as td,
            patch.object(g, "one_site", site),
            redirect_stdout(io.StringIO()),
        ):
            path = Path(td)
            self.assertEqual(g.run(path, path, tracker), 0)
            result = json.loads((path / "summary.json").read_text())
            self.assertEqual(
                len({(r["site"], r["task"]) for r in result["receipts"]}), 25
            )
            self.assertEqual(result["all_five"], 5)
            self.assertEqual(
                tracker.call_args.kwargs["m"],
                dict(checked=25, api_passed=25, all_five=5),
            )
