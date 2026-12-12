"""Contract tests for two service-role reads, with a separately frozen SQL database."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlparse

from test_marley_sites import Double, Failure

from pilot import api_marley_census as c

ACTORS = {"census": "statistics"}
SITE = "H30-MARLEY-P01"


class Census(Double):
    def __init__(self, site=SITE):
        super().__init__()
        self.verified_actors = ACTORS.copy()
        self.verified_grants = {"census_reader": ACTORS["census"]}
        self.clean = True
        self.page_missing = False
        self.pages = []
        c.seed_matrix(self, site)
        self.freeze()

    def unchanged(self):
        return self.clean

    def request(self, role, path):
        url = urlparse(path)
        model, *keys = unquote(url.path).split("/")[3:]
        assert role == "census" and model in (c.STAY, c.BED)
        if keys:
            result = deepcopy(self.served[model][keys[0]])
            if model == c.STAY:
                result[c.CHILD] = [
                    deepcopy(m)
                    for m in self.served[c.MOVEMENT].values()
                    if m["parent"] == keys[0]
                ][::-1]
                for move in result[c.CHILD]:
                    if move.get("check_out") is None:
                        move.pop("check_out")
            return {"data": result}
        assert model == c.STAY
        q = parse_qs(url.query)
        fields = json.loads(q["fields"][0])
        conditions = json.loads(q["filters"][0])
        assert q["order_by"] == ["name asc"]
        assert {x[0] for x in conditions} <= {"status", "admitted_datetime"}
        rows = sorted(self.served[c.STAY].values(), key=lambda r: r["name"])
        for key, op, value in conditions:
            rows = [
                r
                for r in rows
                if r[key] is not None
                and {
                    "=": r[key] == value,
                    "<=": r[key] <= value,
                    ">=": r[key] >= value,
                    "<": r[key] < value,
                }[op]
            ]
        offset = int(q["limit_start"][0])
        size = int(q["limit_page_length"][0])
        self.pages.append(offset)
        if self.page_missing and offset > 0:
            return {"data": []}
        return {
            "data": [{k: r[k] for k in fields} for r in rows[offset : offset + size]]
        }

    def run_bank(self):
        return c.measure(self, c.RULES, ACTORS, repr, Failure)


class Tests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, c.common, "PREFIX", c.common.PREFIX)

    def build(self, site=SITE):
        api = Census(site)
        self.addCleanup(api.conn.close)
        return api

    def test_profiles(self):
        self.assertEqual(
            c.RULES,
            json.loads((Path(c.__file__).parent / "data" / c.SCOPE).read_text()),
        )
        digests = set()
        for n in range(1, 7):
            site = f"H30-MARLEY-P{n:02}"
            digests.add(c.setup_digest(site))
            api = self.build(site)
            results = api.run_bank()
            self.assertEqual([r["task"] for r in results], list(c.RULES))
            for row in results:
                self.assertEqual(row["status"], "api_pass", row)
                self.assertTrue(
                    row["independent_sql"]
                    and row["native_actor_verified"]
                    and row["read_only_grants_verified"]
                )
                self.assertEqual(sum(k.endswith("_rejected") for k in row["checks"]), 8)
                self.assertTrue(all(row["checks"].values()))
                self.assertEqual(row["review_rule_sha256"], c.RULES[row["task"]])
            self.assertEqual(api.pages.count(0), 2)
            self.assertGreaterEqual(api.pages.count(6), 2)
            ctx = c.common.Read(api, "census", repr, Failure)
            data = c.fixture(site)
            census = c.reference(ctx, data, True)
            admits = c.reference(ctx, data, False)
            self.assertEqual(len(census), 4 + n % 3)
            self.assertEqual(len(admits), 7 + n % 3)
            self.assertEqual(len({r[1] for r in admits}), len(admits) - 1)
            self.assertEqual(
                c.admission_answer(data, admits)["by_ward"],
                {data["wards"][0]: 4 + n % 3, data["wards"][1]: 3},
            )
        self.assertEqual(len(digests), 6)

    def test_read_oracle_isolation(self):
        api = self.build()
        demo = c.fixture(SITE)
        moved = demo["records"][1]
        self.assertEqual(len(moved["moves"]), 2)
        api.served[c.STAY][moved["name"]]["patient"] = "different"
        self.assertNotEqual(api.run_bank()[1]["status"], "api_pass")
        api.served = deepcopy(api.tabs)
        api.served[c.MOVEMENT][moved["moves"][0]["name"]]["check_out"] = demo["start"]
        self.assertTrue(all(r["status"] != "api_pass" for r in api.run_bank()))
        api.served = deepcopy(api.tabs)
        api.conn.execute(
            'update "tabInpatient Record" set scheduled_date = ? where name = ?',
            ("2020-01-01", moved["name"]),
        )
        self.assertTrue(all(r["status"] != "api_pass" for r in api.run_bank()))

    def test_fail_closed(self):
        api = self.build()
        api.page_missing = True
        self.assertTrue(all(r["status"] == "api_error" for r in api.run_bank()))
        api.page_missing = False
        api.clean = False
        self.assertTrue(all(r["status"] == "api_mismatch" for r in api.run_bank()))
        api.verified_grants.clear()
        with self.assertRaises(Failure):
            api.run_bank()
        with self.assertRaises(ValueError):
            c.fixture("H30-MARLEY-P07")

    def test_role_level_and_write_grants(self):
        levels = {c.STAY: [0, 2], c.BED: [0]}
        write = []
        fake = SimpleNamespace(
            get_roles=lambda a: [c.ROLE, "All"],
            get_meta=lambda model: SimpleNamespace(
                get_permlevel_access=lambda perm, user: (
                    levels[model] if perm == "read" else write
                )
            ),
            has_permission=lambda m, op, user: op == "read",
        )
        self.assertEqual(c.verify_roles(fake, ACTORS), {"census_reader": "statistics"})
        write.append(2)
        with self.assertRaises(ValueError):
            c.verify_roles(fake, ACTORS)
        write.clear()
        levels[c.STAY] = [0]
        with self.assertRaises(ValueError):
            c.verify_roles(fake, ACTORS)

    def test_strict_answers(self):
        api = self.build()
        demo = c.fixture(SITE)
        ctx = c.common.Read(api, "census", repr, Failure)
        truth = c.reference(ctx, demo, True)
        answer = c.roster_answer(demo, truth)
        self.assertEqual(c.score_roster(answer, demo, truth), 100)
        self.assertEqual(
            c.score_roster(dict(answer, entries=answer["entries"] * 2), demo, truth), 75
        )
        self.assertEqual(
            c.score_roster(
                dict(
                    answer,
                    entries=answer["entries"]
                    + [{"stay": "foreign", "patient": "foreign"}],
                ),
                demo,
                truth,
            ),
            0,
        )
        counts = c.reference(ctx, demo, False)
        report = c.admission_answer(demo, counts)
        self.assertEqual(c.score_admissions(report, demo, counts), 100)
        self.assertEqual(c.score_admissions(dict(report, total=True), demo, counts), 0)
        self.assertEqual(
            c.score_admissions(dict(report, total=report["total"] - 1), demo, counts),
            45,
        )
        self.assertEqual(c.score_admissions(dict(report, patients=[]), demo, counts), 0)
