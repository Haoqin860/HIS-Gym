"""Synthetic transport tests, never counted as native API evidence."""

import unittest
from copy import deepcopy
from unittest.mock import patch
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
            return {"data": {k: v for k, v in data.items() if v is not None}}
        if unquote(url.path) == "/api/resource/Vital Signs":
            assert role == "nurse"
            return {"data": data[::-1]}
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
    # Keep the parent controls covered locally. The field audit uses only WORK.
    both = {**window.WORK, window.PREVIEW: ("schedule", window.preview)}
    return window.common.measure(
        api,
        both,
        {},
        repr,
        Failure,
        work=both,
        roles={**window.EXTRA_ROLES, "schedule": ("Physician",)},
    )


class Windows(unittest.TestCase):
    def test_explicit_null_is_required_and_scoped_to_the_vital_case(self):
        api = Paged()
        self.addCleanup(api.conn.close)
        window.seed_matrix(api, "H30-MARLEY-P01")
        api.freeze()

        def run():
            return window.measure(api, window.WORK, {}, repr, Failure)

        gold = run()
        self.assertEqual([r["task"] for r in gold], [window.VITAL])
        self.assertEqual(gold[0]["status"], "api_pass")
        self.assertEqual(api.offsets, [])
        self.assertEqual(set(window.EXTRA_ROLES), {"nurse"})
        original = api.request
        for kind in (
            "missing",
            "blank",
            "zero",
            "duplicated",
            "unknown",
            "wrong_detail",
            "omitted_zero",
        ):

            def changed(role, path, kind=kind):
                response = original(role, path)
                row = response["data"]
                if isinstance(row, list):
                    target = next(r for r in row if r["name"] == window.name("M0"))
                    if kind == "missing":
                        del target["pulse"]
                    if kind == "blank":
                        target["pulse"] = ""
                    if kind == "zero":
                        target["pulse"] = "0 bpm"
                    if kind == "duplicated":
                        row[0] = row[1].copy()
                    if kind == "unknown":
                        target["name"] = "outside"
                elif row["name"] == window.name("M0"):
                    if kind == "wrong_detail":
                        row["pulse"] = "75 bpm"
                    if kind == "omitted_zero":
                        del row["respiratory_rate"]
                return response

            with self.subTest(kind=kind), patch.object(api, "request", changed):
                self.assertNotEqual(run()[0]["status"], "api_pass")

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
