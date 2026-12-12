"""Synthetic transport tests, never counted as native API evidence."""

import unittest
from copy import deepcopy
from urllib.parse import parse_qs, unquote, urlparse

from test_marley_sites import Double, Failure

from pilot import api_marley_window as window


class Paged(Double):
    def __init__(self):
        super().__init__()
        self.offsets = []
        self.truncate = False

    def request(self, role, path):
        data = super().request(role, path)["data"]
        url = urlparse(path)
        if unquote(url.path).startswith("/api/resource/Vital Signs/"):
            assert role == "nurse"
            return {"data": data}
        assert role == "schedule" and unquote(url.path) == "/api/resource/Patient Appointment"
        q = parse_qs(url.query)
        assert q["order_by"] == ["appointment_time asc, name asc"] and q[
            "limit_page_length"
        ] == ["2"]
        page = int(q["limit_start"][0])
        self.offsets.append(page)
        data.sort(key=lambda r: (r["appointment_time"], r["name"]))
        return {"data": [] if self.truncate and page else data[page : page + 2]}


def measure(api):
    return window.measure(api, window.WORK, {}, repr, Failure)


class Windows(unittest.TestCase):
    def test_six_rosters_foils_and_omitted_page(self):
        dates = set()
        for i in range(1, 7):
            api = Paged()
            self.addCleanup(api.conn.close)
            window.seed_matrix(api, f"H30-MARLEY-P{i:02}")
            api.freeze()
            dates.add(window.day())
            result = measure(api)
            self.assertEqual([r["status"] for r in result], ["api_pass"] * 2, result)
            self.assertEqual(
                [len([k for k in r["checks"] if k.endswith("_rejected")]) for r in result],
                [5, 5],
            )
            self.assertEqual(api.offsets, [0, 2, 4, 6])
            api.truncate = True
            self.assertNotEqual(measure(api)[1]["status"], "api_pass")
            api.truncate = False
            for case, ref, field, value in [
                (0, "M0", "patient", window.name("B")),
                (0, "M0", "bp_systolic", "105 bpm"),
                (0, "M0", "respiratory_rate", None),
                (0, "M0", window.MEASURES[i % 2], "0 " + window.UNITS[i % 2]),
                (1, "Cancelled", "status", "Confirmed"),
                (1, "End", "practitioner", window.name("Doc2")),
                (1, "Within", "duration", 1),
                (1, "Within", "patient", window.name("E")),
                (1, "After", "appointment_time", window.clock(window.start() + 59)),
            ]:
                with self.subTest(site=i, ref=ref, field=field):
                    api.served = deepcopy(api.tabs)
                    kind = "Vital Signs" if case == 0 else window.APPOINTMENT
                    api.served[kind][window.name(ref)][field] = value
                    self.assertNotEqual(measure(api)[case]["status"], "api_pass")
            api.served = deepcopy(api.tabs)
            api.conn.execute('UPDATE "tabVital Signs" SET bp_diastolic="40 mmHg"')
            api.conn.execute('UPDATE "tabPatient Appointment" SET duration=1')
            self.assertTrue(all(r["status"] != "api_pass" for r in measure(api)))
        self.assertEqual(len(dates), 6)

    def test_grade_allows_alternatives_and_rejects_extra_rows(self):
        old = window.common.PREFIX
        self.addCleanup(setattr, window.common, "PREFIX", old)
        window.common.PREFIX = "WCheck-P02-"
        r = ("id", "patient")
        ctx = (
            window.name("Doc1"),
            window.day(),
            window.clock(window.start()),
            window.clock(window.start() + 60),
        )
        allowed = {"hold_for_review", "propose_new_slot"}
        ref = [(r[0], r, allowed)]
        for option in allowed:
            answer = [(r, option)]
            self.assertTrue(all(window.preview_grade(ctx, answer, ref).values()))
            self.assertFalse(all(window.preview_grade(ctx, answer * 2, ref).values()))
        self.assertFalse(all(window.preview_grade(ctx, [(r, "execute")], ref).values()))

    def test_time_precision(self):
        self.assertEqual(window.as_time("9:00:00.000000"), "09:00:00")
        for t in ["09:00:01", "24:00:00", "09:00:00.1", None]:
            with self.assertRaises(ValueError):
                window.as_time(t)
