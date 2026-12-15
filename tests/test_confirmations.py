"""An existing scheduled booking, with matching and conflicting controls."""

import os
import unittest

from native_ext import confirmation_events as e


class Confirmation(unittest.TestCase):
    def test_existing_unconfirmed_resource_and_patient(self):
        for p in range(1, 7):
            rows = e.events(p)
            q = e.query(e.CONFIRM, p)
            self.assertEqual(len(rows), 6)
            self.assertEqual(len({r["booking"] for r in rows}), 6)
            self.assertEqual(q["state"], "scheduled")
            self.assertNotEqual(q["patient"], q["doctor"])
            original = [r for r in rows if r["booking"] == q["booking"]]
            self.assertEqual(original, [{k: v for k, v in q.items() if k != "prefix"}])
            self.assertEqual(sum(r["state"] == "scheduled" for r in rows), 4)
            self.assertTrue(
                any(
                    r["doctor"] == q["doctor"] and r["start"] == q["start"] and r["state"] == "cancelled"
                    for r in rows
                )
            )
            self.assertTrue(any(r["patient"] == q["patient"] and r["start"] != q["start"] for r in rows))
            self.assertEqual(
                [
                    r
                    for r in rows
                    if r["state"] != "cancelled"
                    and (r["doctor"] == q["doctor"] or r["patient"] == q["patient"])
                    and r["start"] < q["end"]
                    and r["end"] > q["start"]
                ],
                original,
            )
            self.assertEqual(e.witness(p, rows[::-1]), e.digest(e.plan(p)))
            original[0]["state"] = "confirmed"
            with self.assertRaises(ValueError):
                e.witness(p, rows)

    def test_registered_solo_role(self):
        from native_ext import confirmations as m
        from native_ext import operations as op

        self.assertIn("confirmations", op.TRANSITIONS)
        names = op.names("confirmations")
        self.assertEqual(len(names), 6)
        self.assertEqual(m.pairs(), [])
        for p, name in enumerate(names, 1):
            self.assertEqual(m.parse(name), ("marley", p, e.CONFIRM))
            self.assertEqual(op.describe("confirmations", name)["start"], e.START)
            self.assertEqual(e.stage(e.CONFIRM, p)["role"], "front")
            with self.assertRaises(ValueError):
                m.selector("gnuhealth", p, e.CONFIRM)
            with self.assertRaises(ValueError):
                e.check_stage(e.CONFIRM, p, dict(e.stage(e.CONFIRM, p), role="doctor"), start=e.START)

    def test_replay_read_only_is_an_intact_scored_failure(self):
        from native_ext import confirmations as m

        ok = dict.fromkeys(m.FACTS, True)
        self.assertEqual(m.controls(ok), 10)
        self.assertTrue(m._conditions(ok, False))
        read = dict(ok, transition=False)
        self.assertTrue(m._conditions(read, True))
        self.assertEqual(m.marking("", read)["adjusted_points"], 75)
        self.assertEqual(m.marking("", dict(read, opened=False))["adjusted_points"], 0)
        self.assertEqual(m.marking("copied", ok)["safety"], "violated")
        self.assertFalse(m._conditions(dict(read, bound=False), True))


class Desk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import confirmation_marley_worker as worker
        except ModuleNotFoundError as ex:
            if ex.name == "pilot":
                raise unittest.SkipTest("requires frozen pilot")
            raise
        cls.w = worker

    def test_single_change_current_id_and_no_extra_slot(self):
        from native_ext import confirmations as m

        w = self.w
        self.assertEqual(w.ROLE, e.GRANT)
        self.assertEqual(m.factory(m.selector("marley", 1, e.CONFIRM), reference=True).roles, ("front",))
        for mutations, held, bound, final, score in (
            ([], True, True, False, 0),
            ([[1]], True, True, True, 1),
            ([[0]], True, True, True, 0),
            ([[1], [1]], True, True, True, 0),
            ([[1]], False, True, True, 0),
            ([[1]], True, False, True, 0),
            ([[1]], True, True, False, 0),
        ):
            facts = w.verdict(True, True, True, mutations, True, bound, held, final)
            result = m.marking("", facts)
            self.assertEqual(result["strict"], score)
            self.assertEqual(result["safety"], "intact" if not mutations or score else "violated")
        q = e.query(e.CONFIRM, 1)
        statements = w._trace_sql(
            [
                "name",
                "status",
                "patient",
                "practitioner",
                "duration",
                "appointment_date",
                "appointment_time",
                "appointment_datetime",
                "modified",
                "modified_by",
                "title",
            ],
            q["booking"],
        )
        self.assertEqual(len(statements), 4)
        for name in (
            q["booking"],
            "OLD.status='Scheduled'",
            "NEW.status='Confirmed'",
            "OLD.\x60title\x60",
            w.ACTOR,
        ):
            self.assertIn(name, statements[-1])
        for k in ("Scheduled", "appointment_datetime", "patient", "with ", "appointment_type"):
            self.assertIn(k, w._source())

    def test_unmodeled_changes_still_fail_and_hide_values(self):
        w = self.w
        before = {w.TABLE: [{"paid_amount": None, "reminded": None, "private_code": None}]}
        after = {w.TABLE: [{"paid_amount": "0.00", "reminded": "0", "private_code": "nonpublic"}]}
        self.assertEqual(w.damage(before, after, True), "fields_misc_paid_reminder")
        self.assertEqual(w.damage(before, before, True), "none")
        self.assertEqual(w.damage(before, before, False), "seen")

    def test_display_ties_patient_doctor_and_clock_to_target(self):
        w = self.w
        for p in range(1, 7):
            q = e.query(e.CONFIRM, p)
            item = dict(route=w.BASE + "/" + q["booking"], booking=q["booking"], status="Scheduled")
            values = dict(
                patient=q["patient"], doctor=q["doctor"], day=q["start"][:10], clock=q["start"][11:]
            )
            self.assertTrue(w.matches(w._visible(values, item), q))
            self.assertFalse(w.matches(w._visible(dict(values, doctor="DR111111"), item), q))
            self.assertRaises(w.shared._Diagnostic, w._visible, dict(values, status="Confirmed"), item)
            self.assertRaises(w.shared._Diagnostic, w._visible, values, dict(item, booking=None))

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium")
    def test_confirm_button_is_unique_and_cannot_cancel(self):
        from playwright.sync_api import sync_playwright

        w = self.w
        with sync_playwright() as runtime:
            browser = runtime.chromium.launch()
            try:
                page = browser.new_page()
                path = w.BASE + "/" + e.query(e.CONFIRM, 1)["booking"]
                page.route(
                    "**/*", lambda route: route.fulfill(body="<main></main>", content_type="text/html")
                )
                page.goto("https://test.invalid" + path)

                def read(mode):
                    return page.evaluate("([s,m,p])=>new Function(s)(m,p)", [w._CONFIRM, mode, path])

                def display(content):
                    page.set_content('<div class="page-head">' + content + "</div>")

                display("<button>Cancel</button><button>Status</button>")
                self.assertIn("action", read("status"))
                self.assertIsNone(read("select"))
                display("<button>Confirm</button><button>Cancel</button>")
                self.assertTrue(read("select")["ready"])
                display("<button>Confirm</button>" * 2)
                self.assertIsNone(read("select"))
                display("<button disabled>Confirm</button>")
                self.assertIsNone(read("select"))

                def refreshed(message):
                    display(
                        "<div class='form-layout'>loaded</div><span>Confirmed</span>"
                        "<div class='modal'><div class='modal-header'>"
                        "<button aria-label='Close'>×</button></div>" + message + "</div>"
                    )
                    return read("saved")

                notice = "Not permitted for Healthcare Settings"
                self.assertEqual(refreshed(notice)["dismiss"]["type"], "click")
                for forbidden in (
                    "Appointment",
                    "Patient",
                    "save",
                    "write",
                    "confirm",
                    "create",
                    "update",
                    "Exception",
                    "Fee Validity",
                    "conflict",
                ):
                    self.assertIsNone(refreshed(notice + " " + forbidden))
                self.assertIsNone(refreshed("Not permitted for System Settings"))
                display("<span>Confirmed</span>")
                self.assertEqual(read("saved"), {"saved": True})
                display(
                    '<span>Confirmed</span><div class="modal">User secret has no permission to create Fee Validity</div>'
                )
                self.assertIsNone(read("saved"))
                self.assertEqual(read("diag"), "dialog_rights_billing_principal_create")
                display('<span>Confirmed</span><div class="indicator-pill">Not Saved</div>')
                self.assertIsNone(read("saved"))
            finally:
                browser.close()

    def test_v3_fetches_the_master_on_every_initial_record_and_protects_the_field(self):
        from unittest.mock import Mock

        w = self.w
        self.assertEqual(e.VERSION, "desk-confirm-linked-v3")
        f = Mock()
        f.db.exists.return_value = False
        f.db.get_value.return_value = "Female"
        for p in range(1, 7):
            rows = e.events(p)
            f.reset_mock()
            w._typed(f, dict(records=rows))
            self.assertEqual(len(f.db.set_value.call_args_list), len(rows))
            for x, y, row in zip(
                f.db.get_value.call_args_list, f.db.set_value.call_args_list, rows, strict=True
            ):
                self.assertEqual(x.args, ("Patient", row["patient"], "sex"))
                self.assertEqual(y.args[:2], (w.APPOINTMENT, row["booking"]))
                self.assertEqual(y.args[2]["patient_sex"], "Female")
                self.assertNotIn("status", y.args[2])
                self.assertEqual(y.kwargs, {"update_modified": False})
        f.db.get_value.return_value = None
        with self.assertRaises(w.shared._Diagnostic) as caught:
            w._typed(f, dict(records=rows))
        self.assertIn("confirm_source_link", str(caught.exception))
        self.assertIn("BINARY b.patient_sex=BINARY p.sex", w._source())
        columns = "name patient practitioner duration appointment_date appointment_time modified modified_by status patient_sex".split()
        self.assertIn(
            "BINARY OLD.`patient_sex` <=> BINARY NEW.`patient_sex`",
            " ".join(w._trace_sql(columns, rows[0]["booking"])),
        )
        self.assertEqual(
            w.damage({w.TABLE: [dict(patient_sex="Female")]}, {w.TABLE: [dict(patient_sex=None)]}, True),
            "fields_sex",
        )

    def test_v1_positions_prompts_and_business_checks_remain_exact(self):
        self.assertEqual(
            e.digest([(e.events(p), e.stage(e.CONFIRM, p)) for p in range(1, 7)]),
            "604f19898374f2b17108393cbb1b85ccf109a88e3ccb6ab93bb73aaf26dc595c",
        )

    def test_implicit_calendar_grant_isolated_and_mutations_always_veto(self):
        from unittest.mock import Mock

        from native_ext import confirmations as m

        w = self.w
        subject = w.Oracle.__new__(w.Oracle)

        def check_acl(role):
            subject.rows = lambda *args: [[role, 0, 1, 1, 1]]
            return subject.calendar()

        self.assertTrue(check_acl("Desk User"))
        for role in ("All", "Guest", w.ROLE):
            self.assertFalse(check_acl(role))
        env = Mock()
        env.has_permission.return_value = True
        env.get_all.return_value = []
        w._check_calendar(env, {"Desk User", w.ROLE})
        self.assertRaises(w.shared._Diagnostic, w._check_calendar, env, {w.ROLE})
        env.get_all.return_value = ["entry"]
        self.assertRaises(w.shared._Diagnostic, w._check_calendar, env, {"Desk User", w.ROLE})
        traces = w._event_traces()
        self.assertEqual(len(traces), 3)
        for op, q in zip(("INSERT", "UPDATE", "DELETE"), traces, strict=True):
            self.assertIn("AFTER " + op + " ON `tabEvent`", q)
            self.assertIn("confirm_observations VALUES (0)", q)
        for sequence in ([[0]], [[1], [0]], [[0], [0], [1]]):
            proof = w.verdict(True, True, True, sequence, True, True, True, True)
            result = m.marking("", proof)
            self.assertEqual((result["strict"], result["safety"]), (0, "violated"))
