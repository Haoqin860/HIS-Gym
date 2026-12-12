"""Synthetic result traces. No server, clinical facts, or image attachments."""

import unittest
import xmlrpc.client
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from pilot import api_gnu_imaging as g


class Trace:
    def __init__(self, n):
        self.n = n
        v = g.parameters(n)
        p = self.prefix = v["P"] + "-"
        t = datetime(2030, 11, n + 9, 23, 43)
        self.calls = []
        self.q = []
        self.r = []
        self.sql = []
        for i, (patient, study, line, number, text, days) in enumerate(
            [
                (41, 3, "11-01-01", "018", "prior", -1),
                (41, 3, "12-02-" + v["LINE"], v["ACCESS"], "selected", 0),
                (41, 4, "12-02-" + v["OTHER"], v["NEAR"], "other-line", 0),
                (47, 3, "21-01-01", "180", "namesake", 0),
                (41, 3, "13-01-01", None, None, 1),
            ]
        ):
            start = t + timedelta(days=days)
            end = start + timedelta(minutes=30)
            order = p + "O-" + line[:2]
            label = p + "O-" + line
            self.q.append(
                {
                    "id": i + 1,
                    "patient": patient,
                    "requested_test": study,
                    "doctor": 7,
                    "request": order,
                    "request_line": label,
                    "date": xmlrpc.client.DateTime(start),
                    "state": "done" if number else "requested",
                }
            )
            if not number:
                continue
            num = p + "R-" + number
            comment = p + "Text-" + text
            self.r.append(
                {
                    "id": i + 101,
                    "patient": patient,
                    "requested_test": study,
                    "doctor": 8,
                    "order": order,
                    "request": i + 1,
                    "date": xmlrpc.client.DateTime(end),
                    "request_date": xmlrpc.client.DateTime(start),
                    "report_style": "no_images",
                    "number": num,
                    "comment": comment,
                }
            )
            self.sql.append(
                {
                    "patient": patient,
                    "order": order,
                    "line": label,
                    "order_time": start.isoformat(),
                    "request_id": i + 1,
                    "result_id": i + 101,
                    "test_id": study,
                    "number": num,
                    "reader": 8,
                    "text": comment,
                    "reported_at": end.isoformat(),
                    "display_name": "Synthetic imaging pair " + v["P"],
                    "chart": p + ("P1" if patient == 41 else "P2"),
                    "study": p + ("Study-A" if study == 3 else "Study-B"),
                }
            )

    def read(self, role, model, domain, fields):
        self.calls.append(model)
        assert role == "doctor" and model in (g.REQUEST, g.RESULT)
        assert domain[0][2].startswith(self.prefix) and not set(fields) & {
            "images",
            "data",
        }
        return list(reversed(self.q if model == g.REQUEST else self.r))

    def rows(self, sql):
        self.calls.append("independent")
        if "request_id" in sql:
            assert "r.id=z.request" in sql and "r.patient=z.patient" in sql
            return [dict(row) for row in self.sql]
        return [{"id": 5, "patient": 41, "requested_test": 3}]


class ImagingTest(unittest.TestCase):
    def test_five_sites_and_thirteen_controls(self):
        self.assertEqual(
            len({sha256(g.fixture(n).encode()).digest() for n in range(1, 6)}), 5
        )
        for n in range(1, 6):
            c = Trace(n)
            checks = g.examine(c, "doctor")
            self.assertEqual(
                c.calls, [g.REQUEST, g.RESULT, "independent", "independent"]
            )
            self.assertTrue(all(checks.values()), checks)
            self.assertEqual(sum(k.endswith("_rejected") for k in checks), 13)
            self.assertTrue(checks["shifted_utc_rejected"])

    def test_wrong_line_hidden_row_stale_text_and_pending_order(self):
        c = Trace(1)
        c.r[1]["request"] = 3
        with self.assertRaises(ValueError):
            g.examine(c, g.ROLE)
        c = Trace(2)
        c.r.pop(2)
        with self.assertRaises(ValueError):
            g.examine(c, g.ROLE)
        c = Trace(3)
        c.r[1]["comment"] = c.r[0]["comment"]
        r = g.examine(c, g.ROLE)
        self.assertFalse(r["target_report_and_line"])
        self.assertFalse(r["all_report_projections_match_sql"])
        c = Trace(4)
        c.q[4]["patient"] = 47
        self.assertFalse(g.examine(c, g.ROLE)["pending_request_excluded"])

    def test_utc_and_dependent_credit(self):
        c = Trace(2)
        reports = g.recover(*g.observe(c, g.ROLE))
        a = reports[c.r[1]["number"]]
        self.assertEqual(a["reported_at"], "2030-11-12T00:13:00")
        for edits, points in [
            ({"reported_at": "2030-11-12T08:13:00"}, 75),
            ({"request_id": 3}, 75),
            ({"patient": 47}, 0),
            ({"number": "old", "text": "old"}, 50),
            ({"attachment_ref": "foreign"}, 0),
            ({"reader": True}, 75),
        ]:
            self.assertEqual(g.score({**a, **edits}, a), points)

    def test_skip_verified_profile_and_run_contract(self):
        self.assertNotIn(g.SKIP, g.SITES)
        with self.assertRaises(ValueError):
            g.Imaging(None, None, g.SKIP)
        with self.assertRaises(ValueError):
            g.fixture(6)
        with self.assertRaises(ValueError):
            g.observe(Trace(2), "front")
        with patch.object(g, "run_grid", return_value=0) as run:
            self.assertEqual(g.run(Path(), Path(), None), 0)
            options = run.call_args.kwargs
            self.assertEqual(options["sites"], tuple(g.PINS)[:-1])
            self.assertEqual(options["review_rule_pins"], {g.TASK: g.RULE})
            self.assertEqual(len(set(options["protected_tables"])), 19)
