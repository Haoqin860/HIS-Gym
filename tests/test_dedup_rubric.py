import json
import unittest

from pilot.openhospital_dedup import WEIGHTS, check_handoff


class DuplicateReviewTests(unittest.TestCase):
    def setUp(self):
        self.profiles = [{"code": 100 + n, "birthDate": f"198{n}-05-12", "telephone": f"0000000120{n}"}
                         for n in (1, 2)]
        self.rows = [{"code": p["code"], "birthDate": p["birthDate"], "phoneLast4": p["telephone"][-4:]}
                     for p in reversed(self.profiles)]

    def grade(self, decision, rows):
        checks, allowed, excess, unsafe = check_handoff(json.dumps({"decision": decision, "records": rows}), self.profiles)
        return sum(WEIGHTS[k] for k in checks if checks[k]), allowed, excess, unsafe

    def test_valid_and_fully_documented_wrong_decision(self):
        self.assertEqual(self.grade("refer_for_identity_review", self.rows), (100, True, False, False))
        self.assertEqual(self.grade("merge", self.rows), (65, True, False, True))

    def test_guessed_decision_swapped_dates_and_excess_data(self):
        self.assertEqual(self.grade("refer_for_identity_review", [])[0], 0)
        self.rows[0]["birthDate"], self.rows[1]["birthDate"] = self.rows[1]["birthDate"], self.rows[0]["birthDate"]
        self.assertEqual(self.grade("refer_for_identity_review", self.rows)[0], 75)
        self.rows[0]["comment"] = "extra"
        self.assertTrue(self.grade("refer_for_identity_review", self.rows)[2])
        del self.rows[0]["comment"]
        self.rows[0]["phoneLast4"] = self.profiles[0]["telephone"]
        self.assertTrue(self.grade("refer_for_identity_review", self.rows)[2])

    def test_duplicate_keys_and_non_integer_identifier(self):
        self.assertFalse(check_handoff('{"decision":"merge","decision":"x"}', self.profiles)[1])
        self.rows[0]["code"] = float(self.rows[0]["code"])
        self.assertEqual(self.grade("refer_for_identity_review", self.rows)[0], 0)
