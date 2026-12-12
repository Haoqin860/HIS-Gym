"""Interface/observer boundary tests for the disposable lab snapshots."""

import unittest
from copy import deepcopy
from urllib.parse import unquote, urlparse

from test_marley_sites import Double, Failure

from pilot import api_marley_lab as lab


class LabDouble(Double):
    def request(self, role, path):
        if role != "lab":
            raise AssertionError("Unexpected role")
        data = super().request(role, path)["data"]
        if unquote(urlparse(path).path).startswith("/api/resource/Lab Test/"):
            data["normal_test_items"] = [
                deepcopy(x)
                for x in self.served["Normal Test Result"].values()
                if x["parent"] == data["name"]
            ]
        return {"data": data}


class Labs(unittest.TestCase):
    def test_six_profiles(self):
        for i in range(1, 7):
            api = LabDouble()
            self.addCleanup(api.conn.close)
            lab.seed_matrix(api, f"H30-MARLEY-P{i:02}")
            api.freeze()

            def measure(api=api):
                return lab.measure(api, lab.WORK, {}, repr, Failure)

            normal = measure()
            self.assertEqual([r["status"] for r in normal], ["api_pass"] * 2, normal)
            self.assertTrue(
                all(all(v is True for v in r["checks"].values()) for r in normal)
            )
            self.assertEqual(len(lab.EXTRA_TABLES), 7)
            for i_case, model, ref, field, bad in [
                (0, "Normal Test Result", "ChildL1", "result_value", f"{i + 10}.2"),
                (0, "Normal Test Result", "ChildL1", "lab_test_uom", lab.name("UnitY")),
                (0, "Lab Test", "L1", "patient", lab.name("B")),
                (0, "Lab Test", "L1", "sample", lab.name("SampleL2")),
                (0, "Lab Test", "L1", "sample", "Unrelated"),
                (0, "Lab Test Sample", "MaterialX", "sample", "Serum"),
                (0, "Lab Test UOM", "UnitX", "lab_test_uom", "AU/L"),
                (1, "Lab Test", "L1", "result_date", lab.local_day(-1)),
                (1, "Lab Test", "L5", "result_date", lab.local_day()),
                (1, "Lab Test", "L3", "patient", lab.name("A")),
                (1, "Lab Test", "L6", "status", "Completed"),
            ]:
                with self.subTest(site=i, model=model, field=field):
                    api.served = deepcopy(api.tabs)
                    api.served[model][lab.name(ref)][field] = bad
                    self.assertNotEqual(measure()[i_case]["status"], "api_pass")
            api.served = deepcopy(api.tabs)
            api.conn.execute('UPDATE "tabNormal Test Result" SET result_value="stale"')
            self.assertEqual(measure()[0]["status"], "api_mismatch")

    def test_wrong_rows_with_equal_totals(self):
        rows = [("a", "P1"), ("b", "P1"), ("c", "P2")]
        result = lab.grade_ledger([*rows[:2], ("d", "P2")], rows, [3, 2])
        self.assertFalse(result["exact_ledger_rows"])
        self.assertTrue(result["count_without_duplicates"])
        self.assertTrue(result["patients_by_key_not_name"])
        self.assertTrue(
            all(lab.grade_ledger(list(reversed(rows)), rows, [3, 2]).values())
        )
        self.assertFalse(
            lab.grade_ledger([rows[0], *rows[0:1], rows[2]], rows, [3, 2])[
                "count_without_duplicates"
            ]
        )
