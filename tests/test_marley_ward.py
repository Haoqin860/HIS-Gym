"""REST doubles and a separately frozen SQL observer, never native benchmark credit."""

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlparse

from test_marley_census import SITE, Census
from test_marley_sites import Double, Failure

from pilot import api_gnu_ward as gnu
from pilot import api_marley_ward as w

ACTORS = {"nurse": "nursing", "census": "statistics"}


class Ward(Census):
    def __init__(self, site=SITE):
        Double.__init__(self)
        self.verified_actors = ACTORS.copy()
        self.verified_grants = w.grants(ACTORS)
        self.clean = True
        self.page_missing = False
        self.lose_beds = False
        self.pages = []
        self.bed_pages = []
        self.requests = []
        self.site = site
        w.seed_matrix(self, site)
        self.freeze()

    def request(self, role, path):
        url = urlparse(path)
        model, *keys = unquote(url.path).split("/")[3:]
        self.requests.append((role, model, len(keys)))
        if role == "nurse":
            assert model == w.STAY and keys == [
                w.fixture(self.site)["scenario"]["stay"]
            ]
        else:
            assert role == "census"
        if keys or model == w.STAY:
            return super().request("census", path)
        assert model == w.BED
        q = parse_qs(url.query)
        offset = int(q["limit_start"][0])
        size = int(q["limit_page_length"][0])
        assert q["order_by"] == ["name asc"]
        self.bed_pages.append(offset)
        rows = sorted(Double.request(self, role, path)["data"], key=lambda b: b["name"])
        if self.lose_beds and offset > 0:
            return {"data": []}
        return {"data": rows[offset : offset + size]}

    def run_bank(self):
        return w.measure(self, w.RULES, ACTORS, repr, Failure)


class WardTest(unittest.TestCase):
    def mock_site(self, site=SITE):
        api = Ward(site)
        self.addCleanup(api.conn.close)
        return api

    def test_paired_scenarios_and_all_scores(self):
        self.assertEqual(
            w.RULES,
            json.loads((Path(w.__file__).parent / "data" / w.SCOPE).read_text()),
        )
        digests = set()
        for n in range(1, 7):
            site = gnu.base.partner(n)
            s = gnu.scenario(n)
            s.pop("type")
            self.assertEqual(w.fixture(site)["scenario"], s)
            digests.add(w.setup_digest(site))
            api = self.mock_site(site)
            results = api.run_bank()
            self.assertEqual([r["task"] for r in results], list(w.RULES))
            for row in results:
                self.assertEqual(row["status"], "api_pass", row)
                self.assertTrue(
                    row["independent_sql"]
                    and row["read_only_grants_verified"]
                    and row["native_actor_verified"]
                )
                self.assertEqual(row["review_rule_sha256"], w.RULES[row["task"]])
                pts = row["handoff_points"]
                self.assertEqual(pts["target"], 100)
                self.assertEqual(pts["extra_field_rejected"], 0)
                self.assertTrue(
                    all(v < 100 for k, v in pts.items() if k.endswith("_rejected"))
                )
                self.assertNotIn(s["stay"], json.dumps(row))
            hist, beds = [r["handoff_points"] for r in results]
            self.assertEqual(hist["skip_short_bed_rejected"], 45)
            self.assertEqual(hist["shifted_event_rejected"], 75)
            self.assertEqual(hist["foreign_interval_rejected"], 0)
            self.assertEqual(beds["missing_free_bed_rejected"], 0)
            self.assertEqual(beds["vacant_as_occupied_rejected"], 45)
            self.assertEqual(beds["swapped_occupants_rejected"], 45)
            self.assertEqual(beds["unreported_issue_rejected"], 75)
            self.assertEqual(beds["reverse_order_accepted"], 100)
            self.assertNotIn("cleaning_as_free_rejected", beds)
            self.assertGreaterEqual(len(api.bed_pages), 3)
            self.assertEqual(
                [r for r in api.requests if r[0] == "nurse"], [("nurse", w.STAY, 1)]
            )
        self.assertEqual(len(digests), 6)

    def test_stopped_pagination_and_wrong_ward(self):
        for attr in ("lose_beds", "page_missing"):
            api = self.mock_site()
            setattr(api, attr, True)
            self.assertEqual(
                [r["status"] for r in api.run_bank()], ["api_pass", "api_error"]
            )
        api = self.mock_site()
        s = w.fixture(SITE)["scenario"]
        api.served[w.BED][s["beds"][-1][0]]["parent_healthcare_service_unit"] = "other"
        self.assertNotEqual(api.run_bank()[1]["status"], "api_pass")

    def test_history_shift_visible_and_sql_only(self):
        demo = w.fixture(SITE)
        s = demo["scenario"]
        move = next(r for r in demo["records"] if r["name"] == s["stay"])["moves"][1]
        api = self.mock_site()
        api.served[w.base.MOVEMENT][move["name"]]["check_in"] = move["check_out"]
        self.assertEqual(api.run_bank()[0]["status"], "api_error")
        api = self.mock_site()
        api.conn.execute(
            "UPDATE `tabInpatient Occupancy` SET name='wrong' WHERE name=?",
            (move["name"],),
        )
        self.assertEqual(api.run_bank()[0]["status"], "api_error")
        api = self.mock_site()
        api.served[w.base.MOVEMENT][move["name"]]["name"] = "wrong"
        self.assertEqual(api.run_bank()[0]["status"], "api_mismatch")

    def test_orphan_disappears_or_state_differs(self):
        s = w.fixture(SITE)["scenario"]
        bed = s["beds"][-1][0]
        api = self.mock_site()
        api.conn.execute(
            "DELETE FROM `tabHealthcare Service Unit` WHERE name=?", (bed,)
        )
        self.assertEqual(api.run_bank()[1]["status"], "api_error")
        api = self.mock_site()
        api.served[w.BED][bed]["occupancy_status"] = "Vacant"
        self.assertEqual(api.run_bank()[1]["status"], "api_mismatch")

    def test_protection_actor_scope_and_type(self):
        api = self.mock_site()
        api.clean = False
        for row in api.run_bank():
            self.assertEqual(row["status"], "api_mismatch")
            self.assertEqual(row["handoff_points"]["target"], 0)
        api = self.mock_site()
        with self.assertRaises(Failure):
            w.measure(api, {w.BEDS: "invented"}, ACTORS, repr, Failure)
        api.verified_grants["nurse_reader"] = "statistics"
        with self.assertRaises(Failure):
            api.run_bank()
        api = self.mock_site()
        api.verified_actors["nurse"] = "statistics"
        with self.assertRaises(Failure):
            api.run_bank()
        with self.assertRaises(ValueError):
            w.grants({"nurse": "duplicate", "census": "duplicate"})
        for wrong in (False, True, 1.0, "", None, " ", 0, -1):
            self.assertFalse(w.scoring.valid_id(wrong))

    def test_grants_reject_cross_role_or_writable(self):
        class Meta:
            def __init__(self, model):
                self.model = model

            def get_permlevel_access(self, op, user):
                return (
                    ({0, 2} if self.model == w.STAY else {0}) if op == "read" else set()
                )

        roles = {actor: set(w.EXTRA_ROLES[role]) for role, actor in ACTORS.items()}
        fake = SimpleNamespace(
            get_roles=roles.get,
            get_meta=Meta,
            has_permission=lambda model, op, user: op == "read",
        )
        self.assertEqual(w.verify_roles(fake, ACTORS), w.grants(ACTORS))
        roles["nursing"].add(w.base.ROLE)
        with self.assertRaises(ValueError):
            w.verify_roles(fake, ACTORS)
        roles["nursing"].remove(w.base.ROLE)
        fake.has_permission = lambda model, op, user: op == "read" or op == "write"
        with self.assertRaises(ValueError):
            w.verify_roles(fake, ACTORS)
