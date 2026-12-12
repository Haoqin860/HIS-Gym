"""Local synthetic checks only, not native site coverage."""

import json
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

from test_marley_sites import Double, Failure

from pilot import api_marley_identity as bank

ACTORS = {"identity": "reviewer"}


class Reviewer(Double):
    def __init__(self, site):
        super().__init__()
        bank.seed_matrix(self, site)
        self.freeze()
        self.verified_actors = ACTORS.copy()
        self.verified_grants = {"patient_reader": ACTORS["identity"]}
        self.names = set()
        self.intact = True

    def unchanged(self):
        return self.intact

    def request(self, role, path):
        url = urlparse(path)
        assert role == "identity" and url.path == "/api/resource/Patient"
        q = parse_qs(url.query)
        assert json.loads(q["fields"][0]) == bank.FIELDS
        first, second = json.loads(q["filters"][0])
        assert first[:2] == ["patient_name", "="] and second == [
            "status",
            "=",
            "Active",
        ]
        self.names.add(first[2])
        return {"data": super().request(role, path)["data"][::-1]}

    def run_task(self):
        return bank.measure(self, {"S017": "Patient"}, ACTORS, repr, Failure)[0]


class Identities(unittest.TestCase):
    def setUp(self):
        previous = bank.common.PREFIX
        self.addCleanup(setattr, bank.common, "PREFIX", previous)

    def reviewer(self, n=1):
        api = Reviewer(f"H30-MARLEY-P0{n}")
        self.addCleanup(api.conn.close)
        return api

    def test_six_unique_sets_and_disclosure(self):
        codes = set()
        for n in range(1, 7):
            api = self.reviewer(n)
            result = api.run_task()
            self.assertEqual(result["status"], "api_pass")
            self.assertEqual(len(api.names), 5)
            self.assertEqual(len(result["checks"]), 13)
            self.assertTrue(result["checks"]["equal_suffix_distinct_full_phone"])
            self.assertTrue(result["checks"]["inactive_chart_rejected"])
            for code, doc in api.served["Patient"].items():
                self.assertNotIn(code, codes)
                codes.add(code)
                for key in ("name", "patient_name", "mobile", "dob"):
                    self.assertNotIn(doc[key], json.dumps(result))
        self.assertEqual(len(codes), 90)

    def test_setup_pin_changes_with_site_or_input(self):
        pins = {bank.setup_digest(f"H30-MARLEY-P0{n}") for n in range(1, 7)}
        self.assertEqual(len(pins), 6)
        with patch.object(bank, "PATTERNS", bank.PATTERNS[:-1]):
            self.assertNotIn(bank.setup_digest("H30-MARLEY-P01"), pins)

    def test_suffix_shortcut_rejected(self):
        def shortcut(records):
            answer = actual(records)
            a, b = answer["records"]
            if a["birthDate"] == b["birthDate"] and a["phoneLast4"] == b["phoneLast4"]:
                answer["decision"] = bank.POSSIBLE
            return answer

        actual = bank.handoff
        with patch.object(bank, "handoff", shortcut):
            result = self.reviewer().run_task()
        self.assertEqual(result["status"], "api_mismatch")
        self.assertFalse(result["checks"]["equal_suffix_distinct_full_phone"])

    def test_sql_disagreement_and_missing_or_extra_rows(self):
        for change in ("replace_mobile", "include_disabled", "missing_active", "sql"):
            api = self.reviewer()
            rows = list(api.served["Patient"].values())
            if change == "replace_mobile":
                rows[0]["mobile"] = "1" + rows[0]["mobile"][1:]
            elif change == "include_disabled":
                rows[2]["status"] = "Active"
            elif change == "missing_active":
                rows[0]["status"] = "Disabled"
            else:
                api.conn.execute("DELETE FROM tabPatient WHERE status='Disabled'")
            result = api.run_task()
            self.assertEqual(result["status"], "api_error")
            self.assertFalse(result["independent_sql"])

    def test_grant_and_actor_binding(self):
        for op in ("write", "create", "delete", None):
            frappe = Mock()
            frappe.get_roles.return_value = [bank.ROLE]
            frappe.has_permission.side_effect = lambda model, action, user, op=op: (
                action in ("read", op)
            )
            if op:
                with self.assertRaises(ValueError):
                    bank.verify_roles(frappe, ACTORS)
            else:
                self.assertEqual(
                    bank.verify_roles(frappe, ACTORS), {"patient_reader": "reviewer"}
                )
        for attr in ("verified_actors", "verified_grants"):
            api = self.reviewer()
            setattr(api, attr, {})
            with self.assertRaises(Failure):
                api.run_task()
            self.assertFalse(api.names)
        api = self.reviewer()
        api.intact = False
        self.assertEqual(api.run_task()["status"], "api_mismatch")
