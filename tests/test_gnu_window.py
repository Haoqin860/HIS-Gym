"""Exercise native paging and the independent SQL predicates on synthetic rows."""

import sqlite3
import unittest
from datetime import datetime
from xmlrpc.client import DateTime

from pilot import api_gnu_window as w


class Reader:
    institution = 18
    doctor, other = 55, 56
    patients = (1, 2)

    def __init__(self, n):
        self.prefix = f"HBS{n}-"
        self.start = w.window(n)
        self.day = self.start.replace(hour=0, minute=0) - w.LOCAL
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.create_function(
            "to_char",
            2,
            lambda val, fmt: datetime.fromisoformat(val).strftime("%Y%m%d %H:%M:%S"),
        )
        self.db.execute(
            "CREATE TABLE gnuhealth_appointment (id INTEGER, name TEXT, patient INT, healthprof INT, institution INT, appointment_date TEXT, appointment_date_end TEXT, state TEXT)"
        )
        self.api = {}
        for i, (pat, doctor, lo, hi, state) in enumerate(
            [
                (1, 55, 10, 30, "confirmed"),
                (2, 55, 30, 45, "center_cancelled"),
                (3, 55, -45, -10, "confirmed"),
                (4, 55, -10, 10, "confirmed"),
                (5, 55, 30, 60, "checked_in"),
                (6, 55, 60, 75, "confirmed"),
                (2, 55, 100, 120, "confirmed"),
                (8, 56, 10, 30, "confirmed"),
                (7, 55, -1430, -1410, "confirmed"),
                (5, 55, -90, -70, "confirmed"),
            ],
            1,
        ):
            raw = [
                i,
                self.prefix + "A" + str(i),
                pat,
                doctor,
                18,
                self.start + w.MINUTE * lo,
                self.start + w.MINUTE * hi,
                state,
            ]
            self.db.execute(
                "INSERT INTO gnuhealth_appointment VALUES (?,?,?,?,?,?,?,?)",
                [str(v) if isinstance(v, datetime) else v for v in raw],
            )
            self.api[i] = dict(
                zip(
                    ["id", *w.FIELDS],
                    [DateTime(v) if isinstance(v, datetime) else v for v in raw],
                    strict=True,
                )
            )
        self.ids = [1, 2, 3, 4, 5, 6, 7, 10]
        self.offsets = []

    def observe(self, sql):
        assert sql.startswith("SELECT")
        return [dict(r) for r in self.db.execute(sql.replace("TIMESTAMP '", "'"))]

    def session(self, role):
        assert role == "front"
        return "test"

    def rpc(self, method, args, token):
        assert token == "test"
        if method == "model.gnuhealth.appointment.search":
            domain, offset, limit, order, _ = args
            assert domain == [
                ["healthprof", "=", 55],
                ["institution", "=", 18],
                ["appointment_date", ">=", self.day],
                ["appointment_date", "<", self.day + w.DAY],
            ]
            assert limit == 2 and order == [["id", "ASC"]]
            self.offsets.append(offset)
            return self.ids[offset : offset + limit]
        assert method == "model.gnuhealth.appointment.read"
        return [self.api[i] for i in reversed(args[0])]

    def read(self, role, model, domain, fields):
        assert role == "front" and model == w.MODEL and fields == w.FIELDS
        assert domain == [["name", "in", [self.prefix + "A1", self.prefix + "A2"]]]
        return [self.api[2], self.api[1]]


class Windows(unittest.TestCase):
    def fresh(self, n=1):
        c = Reader(n)
        self.addCleanup(c.db.close)
        return c

    def test_profiles_differ_and_both_tasks_require_four_pages_and_empty(self):
        self.assertEqual(len({w.fixture(n) for n in range(1, 7)}), 6)
        self.assertEqual(len(w.Schedule.protected_tables), 13)
        for n in range(1, 7):
            for check in w.WORK.values():
                c = self.fresh(n)
                result = check(c, "front")
                self.assertTrue(all(v is True for v in result.values()), result)
                self.assertGreaterEqual(len(result), 11)
                self.assertEqual(c.offsets, [0, 2, 4, 6, 8])

    def test_missing_duplicate_excess(self):
        for change in (
            lambda ids: ids.pop(),
            lambda ids: ids.__setitem__(3, 3),
            lambda ids: ids.extend([11, 12]),
        ):
            c = self.fresh()
            change(c.ids)
            with self.assertRaises(ValueError):
                w.read_day(c, "front")

    def test_untrusted_native_and_protected_oracle_mismatch(self):
        for check in w.WORK.values():
            c = self.fresh()
            c.api[2]["state"] = "confirmed"
            self.assertFalse(all(check(c, "front").values()))
            c = self.fresh()
            c.db.execute("UPDATE gnuhealth_appointment SET healthprof=56 WHERE id=5")
            self.assertFalse(all(check(c, "front").values()))

    def test_same_count_replacement_and_two_valid_actions(self):
        c = self.fresh()
        r = w.decode(c.api[1])
        original = (c.institution, c.doctor, c.start, c.start + w.MINUTE * 60)
        for action in ("propose_new_slot", "contact_for_review"):
            self.assertTrue(w.valid_preview(original, [(r, action)], [r], original))
        for item in ((r, "desk_handoff"), (w.decode(c.api[4]), "propose_new_slot")):
            self.assertFalse(w.valid_preview(original, [item], [r], original))
