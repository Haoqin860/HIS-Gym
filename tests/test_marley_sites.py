"""Local contract tests. The fixture double is deliberately separate from native receipts."""

import json
import sqlite3
import unittest
from collections import defaultdict
from copy import deepcopy
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlparse

from pilot import api_marley_sites as grid


class Failure(RuntimeError):
    pass


class Double:
    def __init__(self):
        self.db = self
        self.tabs = defaultdict(dict)
        self.conn = sqlite3.connect(":memory:")
        self.conn.create_function("JSON_ARRAY", -1, lambda *vals: json.dumps(list(vals)))

    def exists(self, kind, key):
        return key in self.tabs[kind]

    def set_value(self, kind, key, field, value, **kwargs):
        self.tabs[kind][key][field] = value

    def get_value(self, *args):
        return "Demonstration"

    def get_doc(self, doc):
        def put():
            self.tabs[doc["doctype"]][doc["name"]] = doc

        return SimpleNamespace(db_insert=put)

    def freeze(self):
        for model, table in self.tabs.items():
            first = next(iter(table.values()))
            self.conn.execute(
                f'CREATE TABLE "tab{model}" (' + ",".join('"' + k + '"' for k in first) + ")"
            )
            for row in table.values():
                self.conn.execute(
                    f'INSERT INTO "tab{model}" VALUES (' + ",".join("?" * len(first)) + ")",
                    [row.get(k) for k in first],
                )
        self.conn.commit()
        self.served = deepcopy(self.tabs)

    def sql(self, q):
        return "\n".join(row[0] for row in self.conn.execute(q))

    def request(self, role, path):
        parsed = urlparse(path)
        model, *key = unquote(parsed.path).split("/")[3:]
        if key:
            value = deepcopy(self.served[model][key[0]])
            for kind in ["Sales Invoice Item", "Payment Entry Reference"]:
                for child in self.served[kind].values():
                    if child["parent"] == key[0]:
                        value.setdefault(child["parentfield"], []).append(child)
            return {"data": value}
        query = parse_qs(parsed.query)
        fields = json.loads(query["fields"][0])
        rows = list(self.served[model].values())
        for col, op, target in json.loads(query["filters"][0]):
            if op == "like":
                rows = [r for r in rows if r[col].startswith(target[:-1])]
            elif op == "=":
                rows = [r for r in rows if r[col] == target]
            elif op == "<":
                rows = [r for r in rows if r[col] < target]
            elif op == ">=":
                rows = [r for r in rows if r[col] >= target]
            else:
                raise AssertionError(op)
        return {"data": [{f: r[f] for f in fields} for r in rows]}


class Sites(unittest.TestCase):
    def test_unchanged_and_mutated(self):
        for i in range(1, 7):
            d = Double()
            self.addCleanup(d.conn.close)
            grid.seed_matrix(d, "H30-MARLEY-P0" + str(i))
            d.freeze()

            def scores(d=d):
                return [r["status"] for r in grid.measure(d, grid.WORK, {}, repr, Failure)]

            self.assertEqual(scores(), ["api_pass"] * 6)
            for j, (kind, key, field, value) in enumerate(
                [
                    ("Patient Encounter", "Original", "patient", grid.PREFIX + "B"),
                    ("Patient Appointment", "Void", "status", "Confirmed"),
                    ("Patient", "A", "sex", "Male"),
                    ("Patient Encounter", "Again", "encounter_date", "2026-12-20"),
                    ("Sales Invoice", "Bill", "outstanding_amount", 0),
                    ("Sales Invoice Item", "BillLine", "qty", 4),
                ]
            ):
                with self.subTest(site=i, task=list(grid.WORK)[j]):
                    d.served = deepcopy(d.tabs)
                    d.served[kind][grid.PREFIX + key][field] = value
                    self.assertEqual(scores()[j], "api_mismatch")
            # A missing response field is an observation error and cannot earn a pass.
            d.served = deepcopy(d.tabs)
            del d.served["Patient Encounter"][grid.PREFIX + "Original"]["patient"]
            self.assertEqual(scores()[0], "api_error")


class Periods(unittest.TestCase):
    def test_periods_and_join_controls(self):
        from pilot import api_marley_period as period

        for i in range(1, 7):
            d = Double()
            self.addCleanup(d.conn.close)
            period.seed_matrix(d, "H30-MARLEY-P0" + str(i))
            d.freeze()

            def score(d=d):
                return period.measure(d, period.WORK, {}, repr, Failure)

            self.assertEqual([x["status"] for x in score()], ["api_pass"] * 4)
            for j, kind, k, field, value in [
                (0, "Payment Entry", "OldHere", "posting_date", period.BEFORE),
                (0, "Payment Entry", "After", "posting_date", period.DAY),
                (0, "Payment Entry", "Back", "docstatus", 2),
                (1, "Sales Invoice Item", "Consult1", "uom", period.name("Each")),
                (1, "Sales Invoice Item", "Consult1", "income_account", period.name("RevenueFee")),
                (1, "Account", "RevenueService", "root_type", "Expense"),
                (2, "Patient Appointment", "Reg", "status", "Cancelled"),
                (2, "Patient Appointment", "Near", "paid_amount", period.fee()),
                (2, "Payment Entry", "FailedReg", "docstatus", 1),
                (3, "Patient Encounter", "Visit", "encounter_date", period.DAY),
                (3, "Sales Invoice Item", "Consult2", "reference_dn", period.name("Foreign")),
                (3, "Sales Invoice", "VoidBill", "docstatus", 1),
            ]:
                with self.subTest(site=i, field=field, control=k):
                    d.served = deepcopy(d.tabs)
                    d.served[kind][period.name(k)][field] = value
                    row = score()[j]
                    self.assertEqual(row["status"], "api_mismatch", row)
