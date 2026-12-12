"""Separation of role diagnostics from benchmark acceptance."""

import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from pilot import api_gnu_visit_roles as v


class Checks(unittest.TestCase):
    def site(self):
        c = object.__new__(v.VisitRoles)
        c.protected = Mock(return_value=["unchanged"])
        c.session = Mock(side_effect=lambda role: role + "-auth")
        c.prefix = "Synthetic"
        return c

    def test_model_read_permission_uses_native_session(self):
        c = self.site()
        for value in (0, 1, False, True):
            with patch.object(v.Clone, "rpc", return_value={v.EVALUATION: {"read": value}}) as call:
                self.assertIs(c.may_read("front"), bool(value))
                call.assert_called_once_with(
                    c, "model.ir.model.access.get_access", [[v.EVALUATION], {}], "front-auth"
                )
        for value in ("false", 2, None):
            with (
                patch.object(v.Clone, "rpc", return_value={v.EVALUATION: {"read": value}}),
                self.assertRaises(ValueError),
            ):
                c.may_read("doctor")

    def test_separate_failures(self):
        for perm, operation, status in [
            (0, "search", "read_disabled_and_fault"),
            (False, "read", "read_disabled_and_fault"),
            (1, "search", "unresolved"),
        ]:
            c = self.site()

            def respond(clone, method, args, session, perm=perm, operation=operation):
                self.assertEqual(session, "front-auth")
                if method.endswith(".get_access"):
                    return {v.EVALUATION: {"read": perm}}
                if method.endswith("." + operation):
                    raise v.RPCFailure("native_fault")
                return [1, 2, 3]

            with patch.object(v.Clone, "rpc", autospec=True, side_effect=respond):
                result = v.observe(c, "front", ["unchanged"])
            self.assertEqual(result["outcome"], status)
            self.assertEqual(result["stage"], "evaluation_" + operation)
            self.assertNotIn("front-auth", json.dumps(result))
            self.assertNotIn("checks", result)
        c = self.site()
        with patch.object(v.Clone, "rpc", side_effect=v.RPCFailure("native_fault")):
            result = v.observe(c, "front", ["unchanged"])
        self.assertEqual(result["outcome"], "unresolved")
        self.assertEqual(result["stage"], "model_access")

    def test_doctor_is_only_a_control(self):
        c = self.site()
        for perm, ok, outcome in [
            (True, True, "sql_verified"),
            (False, True, "permission_inconsistent"),
            (True, False, "mismatch"),
        ]:
            c.may_read = Mock(return_value=perm)
            guards = dict.fromkeys(v.CHECKS, True)
            guards["invented_end_rejected"] = ok
            with patch.object(v, "visit_history", return_value=guards) as call:
                result = v.observe(c, "doctor", ["unchanged"])
                call.assert_called_once_with(c, "doctor")
            self.assertEqual(result["outcome"], outcome)
            self.assertTrue(result["diagnostic_only"])
        for method in ("write", "delete", "create", "set_access"):
            with self.assertRaises(RuntimeError):
                c.rpc("model.gnuhealth.patient.evaluation." + method, [])
        with self.assertRaises(RuntimeError):
            v.observe(c, "admin", ["unchanged"])
        c.protected.side_effect = [[1], [2]]
        with (
            patch.object(v, "visit_history", return_value=guards),
            self.assertRaisesRegex(RuntimeError, "changed_protection"),
        ):
            v.observe(c, "front", [1])

    def test_six_diagnostic_pairs(self):
        events = []
        for front, expected in [
            ("read_disabled_and_fault", 0),
            ("sql_verified", 0),
            ("unresolved", 1),
        ]:
            answers = [{"outcome": front}, {"outcome": "sql_verified"}]
            with (
                tempfile.TemporaryDirectory() as path,
                redirect_stdout(StringIO()),
                patch.object(v, "paired", return_value=answers),
            ):
                self.assertEqual(
                    v.run(None, Path(path), lambda **event: events.append(event)), expected
                )
                result = json.loads((Path(path) / "summary.json").read_text())
                self.assertFalse(result["benchmark_credit"])
                self.assertEqual(result["doctor_sql_verified"], 6)
                self.assertEqual(
                    result["matched_role_contrasts"], 6 if front == "read_disabled_and_fault" else 0
                )
                self.assertEqual(result["front_sql_verified"], 6 if front == "sql_verified" else 0)
                self.assertEqual(events[-1]["phase"], "export")
                self.assertEqual(events[-1]["m"]["checked_sites"], 6)
