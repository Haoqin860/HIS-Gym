"""Synthetic fixtures exercise the same REST/SQL separation used by the lab worker."""

import json
import unittest
from pathlib import Path

from test_marley_sites import Double, Failure

from pilot import api_marley_catalog as c


class Lab(Double):
    def __init__(self):
        super().__init__()
        self.verified_actors = {"lab": "lab-only"}

    clean = True
    omit_detail_nulls = False
    omit_list_nulls = False

    def get_all(self, model, **kw):
        if model != "Item Group":
            raise AssertionError(model)
        return [{"name": "Laboratory"}]

    def request(self, role, path):
        if role != "lab" or not path.startswith("/api/resource/"):
            raise AssertionError(path)
        result = super().request(role, path)
        data = result["data"]
        if isinstance(data, list):
            if self.omit_list_nulls:
                for row in data:
                    if row.get(c.RANGE) is None:
                        row.pop(c.RANGE, None)
        elif self.omit_detail_nulls and data.get(c.RANGE) is None:
            data.pop(c.RANGE, None)
        return result

    def unchanged(self):
        return self.clean


class Catalogue(unittest.TestCase):
    def prepare(self, n=1):
        api = Lab()
        self.addCleanup(api.conn.close)
        c.seed_matrix(api, f"H30-MARLEY-P{n:02}")
        api.freeze()
        return api

    def score(self, api):
        return c.measure(api, c.RULES, {"lab": "lab-only"}, repr, Failure)

    def test_six_cold_profiles_independent_fixtures(self):
        self.assertEqual(
            c.RULES,
            json.loads((Path(c.__file__).parent / "data" / c.SCOPE).read_text()),
        )
        self.assertEqual(
            len({c.setup_digest(f"H30-MARLEY-P{i:02}") for i in range(1, 7)}), 6
        )
        for i in range(1, 7):
            with self.subTest(profile=i):
                api = self.prepare(i)
                api.omit_detail_nulls = True
                rows = self.score(api)
                self.assertEqual([r["task"] for r in rows], list(c.RULES))
                for r in rows:
                    self.assertEqual(r["status"], "api_pass", r)
                    self.assertTrue(r["independent_sql"] and r["native_actor_verified"])
                    self.assertTrue(r["checks"]["protected_before_and_after"])
                    self.assertEqual(
                        sum(k.endswith("_rejected") for k in r["checks"]), 4
                    )
                    self.assertEqual(r["review_rule_sha256"], c.RULES[r["task"]])
                self.assertEqual(
                    rows[1]["checks"]["units_and_specimen_match_setup"], True
                )

    def test_mismatches_in_readback(self):
        for index, model, key, field, bad in [
            (0, c.TEST, c.PRIOR, "disabled", 0),
            (0, c.TEST, c.CURRENT, c.GROUP, "Unrelated"),
            (0, c.TEST, c.PRIOR, c.CODE, "newcode"),
            (1, c.UOM, "AU", "uom_description", "confusable"),
            (1, c.TEST, c.CURRENT, c.RESULT, "Catalog-P01-VOL"),
            (1, c.SAMPLE, "Serum", c.VOLUME, "Catalog-P01-AU"),
            (2, c.TEST, c.BLANK, c.RANGE, "copied"),
            (2, c.TEST, c.CURRENT, c.RANGE, None),
            (2, c.TEST, c.SECOND, c.KIND, "Grouped"),
        ]:
            with self.subTest(key=key, field=field):
                api = self.prepare()
                api.served[model][c.common.PREFIX + key][field] = bad
                self.assertEqual(self.score(api)[index]["status"], "api_mismatch")

    def test_null_column_must_be_explicit_in_list(self):
        api = self.prepare()
        api.omit_list_nulls = True
        self.assertEqual(self.score(api)[2]["status"], "api_error")

    def test_actor_rule_and_protection_required(self):
        api = self.prepare()
        api.clean = False
        self.assertEqual([r["status"] for r in self.score(api)], ["api_mismatch"] * 3)
        with self.assertRaises(Failure):
            c.measure(
                api, {**c.RULES, c.UNIT: "wrong"}, api.verified_actors, repr, Failure
            )
        api.verified_actors = {"lab": "different"}
        with self.assertRaises(Failure):
            self.score(api)

    def test_even_identical_bad_seed_and_response_are_rejected(self):
        api = self.prepare()
        lookup = c.common.PREFIX + c.CURRENT
        api.served[c.TEST][lookup][c.RANGE] = "unexpected"
        api.conn.execute(
            'UPDATE "tabLab Test Template" SET lab_test_normal_range=? WHERE name=?',
            ("unexpected", lookup),
        )
        self.assertEqual(self.score(api)[2]["status"], "api_mismatch")
