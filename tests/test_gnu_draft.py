"""Role, origin, typed status, text and clock boundaries for two independent tasks."""

import unittest
import xmlrpc.client
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from pilot import api_gnu_draft as g


class Trace:
    def __init__(self, n):
        self.n = n
        cfg = g.parameters(n)
        p = self.prefix = cfg["P"] + "-"
        base = datetime(2031, 1, n + 8, 23, 50)
        self.calls = []
        self.sql = []
        self.rows_by_model = {
            g.APPT: [],
            g.EVALUATION: [],
            "gnuhealth.patient": [
                {"id": k, "party": k + 100, "active": True} for k in (1, 2)
            ],
            "party.party": [
                {
                    "id": k + 100,
                    "code": p + "P" + str(k),
                    "active": True,
                    "is_patient": True,
                }
                for k in (1, 2)
            ],
        }
        for i, (slot, tag, offset, person, staff) in enumerate(
            [
                ("A", "X", -55, 1, 1),
                ("B", "Y", 0, 1, 2),
                ("C", "Z", 0, 2, 1),
                ("D", "W", -1440, 1, 2),
                ("E", None, -35, 2, 2),
                ("F", None, 1440, 1, 1),
            ]
        ):
            t = base + timedelta(minutes=offset)
            edit = t + timedelta(minutes=15)
            arrived = None if slot == "F" else t - timedelta(minutes=9)
            booked = t - timedelta(minutes=5)
            booking = p + "A" + cfg[slot]
            queue = {"F": "confirmed", "D": "done"}.get(slot, "checked_in")
            appt = {
                "id": i + 13,
                "name": booking,
                "state": queue,
                "patient": person,
                "healthprof": staff,
                "institution": 3,
                "appointment_type": "outpatient",
                "appointment_date": xmlrpc.client.DateTime(booked),
                "checked_in_date": xmlrpc.client.DateTime(arrived) if arrived else None,
            }
            self.rows_by_model[g.APPT].append(appt)
            sql = {
                "appointment": i + 13,
                "booking": booking,
                "queue": queue,
                "patient": person,
                "chart": p + "P" + str(person),
                "display": "Synthetic outpatient " + cfg["P"],
                "clinician": staff,
                "scheduled": booked.isoformat(),
                "arrived": arrived.isoformat() if arrived else None,
                "evaluation": None,
            }
            if tag:
                text = {
                    field: title + " " + cfg["P"] + " " + cfg[tag]
                    for field, title in zip(
                        g.SECTIONS,
                        ["模拟主诉", "模拟现病史", "模拟查体", "模拟计划"],
                        strict=True,
                    )
                }
                doc = dict(
                    id=i + 30,
                    code=p + "V" + cfg[tag],
                    appointment=i + 13,
                    patient=person,
                    healthprof=staff,
                    institution=3,
                    state="done" if slot == "D" else "in_progress",
                    evaluation_type="outpatient",
                    evaluation_start=xmlrpc.client.DateTime(t),
                    evaluation_endtime=xmlrpc.client.DateTime(edit)
                    if slot == "D"
                    else None,
                    signed_by=staff if slot == "D" else None,
                    **text,
                )
                self.rows_by_model[g.EVALUATION].append(doc)
                sql.update(
                    evaluation=i + 30,
                    code=doc["code"],
                    linked_booking=i + 13,
                    state=doc["state"],
                    signed_by=doc["signed_by"],
                    unsigned_payload=True,
                    started=t.isoformat(),
                    last_edit=edit.isoformat(),
                    evaluation_endtime=edit.isoformat() if slot == "D" else None,
                    **text,
                )
            self.sql.append(sql)

    def read(self, role, model, domain, fields):
        self.calls.append((role, model, domain, fields))
        return [
            {k: r[k] for k in ("id", *fields)}
            for r in reversed(self.rows_by_model[model])
            if all(op == "=" and r[k] == v for k, op, v in domain)
        ]

    def rows(self, query):
        if "v.appointment" not in query:
            raise AssertionError("missing appointment")
        return list(reversed(self.sql))


class Draft(unittest.TestCase):
    def test_bound_sites_and_guards(self):
        with patch.object(g, "run_grid", return_value=0) as grid:
            self.assertEqual(g.run(Path(), Path(), None), 0)
            cfg = grid.call_args.kwargs
            self.assertEqual(cfg["sites"], tuple(g.PINS))
            self.assertEqual(cfg["review_rule_pins"], g.RULES)
            self.assertEqual(len(set(cfg["protected_tables"])), 14)
        self.assertEqual(len({g.fixture(i) for i in range(1, 7)}), 6)
        for n in (0, True, 7):
            with self.assertRaises(ValueError):
                g.fixture(n)

    def test_exact_booking_query_and_minimal_read(self):
        for n in range(1, 7):
            for task, count in [(g.LOCATE, 10), (g.DRAFT, 16)]:
                c = Trace(n)
                checks = g.WORK[task](c, "doctor")
                self.assertTrue(all(checks.values()))
                self.assertEqual(sum(k.endswith("_rejected") for k in checks), count)
                self.assertEqual(
                    [q[1] for q in c.calls],
                    [g.APPT, "gnuhealth.patient", "party.party", g.EVALUATION],
                )
                self.assertEqual(
                    c.calls[-1][2],
                    [["appointment", "=", 13 if task == g.LOCATE else 14]],
                )
                self.assertEqual(
                    len(set(c.calls[-1][3]) & set(g.SECTIONS)),
                    0 if task == g.LOCATE else 4,
                )

    def test_wrong_actor_ambiguous_or_wrong_chart(self):
        with self.assertRaises(ValueError):
            g.observe(Trace(2), "front", "B")
        for edit in (
            lambda notes: notes.append(notes[1].copy()),
            lambda notes: notes[1].update(patient=2),
            lambda notes: notes[1].update(signed_by=1),
            lambda notes: notes[1].update(evaluation_endtime="invalid"),
            lambda notes: notes[1].update(state="done"),
        ):
            c = Trace(4)
            edit(c.rows_by_model[g.EVALUATION])
            with self.assertRaises(ValueError):
                g.WORK[g.DRAFT](c, "doctor")

    def test_sql_is_independent(self):
        c = Trace(6)
        c.rows_by_model[g.EVALUATION][1]["present_illness"] += " "
        self.assertFalse(g.WORK[g.DRAFT](c, "doctor")["native_projection_matches_sql"])
        for edit in (
            {"unsigned_payload": False},
            {"last_edit": None},
            {"display": "Other"},
            {"signed_by": 1},
        ):
            c = Trace(1)
            c.sql[1].update(edit)
            with self.assertRaises(ValueError):
                g.WORK[g.DRAFT](c, "doctor")

    def test_partial_credit_requires_explicit_null_and_exact_types(self):
        c = Trace(2)
        a = g.observe(c, "doctor", "A")
        b = g.observe(c, "doctor", "B")
        self.assertEqual(g.score(g.LOCATE, dict(a, patient=True), a), 15)
        self.assertEqual(g.score(g.LOCATE, dict(a, code=b["code"]), a), 40)
        self.assertEqual(g.score(g.DRAFT, dict(b, patient=True), b), 0)
        self.assertEqual(g.score(g.DRAFT, dict(b, plan_proves_execution=0), b), 75)
        self.assertEqual(g.score(g.DRAFT, dict(b, extra=True), b), 0)
        self.assertEqual(
            g.score(g.DRAFT, {k: v for k, v in b.items() if v is not None}, b), 75
        )
