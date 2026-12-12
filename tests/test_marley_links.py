import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import unquote

from pilot import api_marley_links as links
from pilot import marley


class Rehearsal:
    """Separate synthetic SQL history and REST payloads for divergence checks."""

    def __init__(self):
        self.verified_actors = {"clinical": "first", "lab": "second"}
        self.verified_grants = {
            k + "_reader": v for k, v in self.verified_actors.items()
        }
        self.intact = True
        self.calls = []
        self.db = sqlite3.connect(":memory:")
        self.docs = {}
        fields = {
            **links.FIELDS,
            links.TEST: ("name", "disabled"),
            links.COMPONENT: (
                "name",
                "parent",
                "parenttype",
                "parentfield",
                "lab_test_event",
                "lab_test_uom",
            ),
        }
        for model, cols in fields.items():
            names = ",".join(f"`{field}`" for field in cols)
            self.db.execute(f"CREATE TABLE `tab{model}` ({names})")
        for model, name, values in links.fixture():
            if model not in fields:
                continue
            row = {"name": name, **values}
            params = [row[f] for f in fields[model]]
            slots = ",".join("?" for _ in params)
            self.db.execute(f"INSERT INTO `tab{model}` VALUES({slots})", params)
            self.docs[name] = row
            if model in (links.RESULT, links.MOVE):
                self.docs[row["parent"]].setdefault(row["parentfield"], []).append(row)

    def request(self, role, path):
        model, ident = unquote(path.removeprefix("/api/resource/")).split("/")
        assert model in links.READ[role]
        self.calls.append((role, model))
        return {"data": self.docs[ident]}

    def sql(self, sql):
        return "\n".join(r[0] for r in self.db.execute(sql))

    def unchanged(self):
        return self.intact


def run_checks(api):
    return links.measure(
        api, links.RULES, api.verified_actors, lambda s: "'" + s + "'", RuntimeError
    )


class TestLinks(unittest.TestCase):
    def setUp(self):
        self.prior = links.common.PREFIX
        links.common.PREFIX = links.PREFIX
        self.addCleanup(setattr, links.common, "PREFIX", self.prior)
        self.api = Rehearsal()
        self.addCleanup(self.api.db.close)

    def test_bindings_and_controls(self):
        self.assertEqual(
            json.loads(
                (Path(links.__file__).parent / "data" / links.SCOPE).read_text()
            ),
            links.RULES,
        )
        answers = run_checks(self.api)
        self.assertEqual([r["status"] for r in answers], ["api_pass"] * 2, answers)
        self.assertEqual(
            [sum(k.endswith("_rejected") for k in r["checks"]) for r in answers],
            [14, 11],
        )
        self.assertEqual(
            self.api.calls,
            [("lab", k) for k in (links.LAB, links.ORDER, links.UNIT, links.UNIT)]
            + [
                ("clinical", k)
                for k in (links.PERSON, links.STAY, links.VISIT, links.BED)
            ],
        )
        self.assertNotIn(links.PREFIX, json.dumps(answers))
        self.assertTrue(answers[0]["checks"]["reversed_components_accepted"])
        self.assertTrue(answers[1]["checks"]["transfer_at_clock"])
        self.assertEqual(len(links.setup_digest(links.SITE)), 64)
        with self.assertRaises(ValueError):
            links.setup_digest("H30-MARLEY-P02")

    def test_rest_wrong_request_and_previous_stay(self):
        self.api.docs[links.key("rnow")]["service_request"] = links.key("oold")
        self.api.docs[links.key("a")]["inpatient_record"] = links.key("sold")
        self.assertTrue(all(r["status"] == "api_error" for r in run_checks(self.api)))

    def test_tampered_sql_even_if_api_retains_correct_answers(self):
        self.api.db.execute(
            "UPDATE `tabNormal Test Template` SET lab_test_event='replaced'"
        )
        self.api.db.execute(
            "UPDATE `tabInpatient Occupancy` SET `left`=1 WHERE name=?",
            (links.key("mnow2"),),
        )
        self.assertTrue(all(r["status"] == "api_error" for r in run_checks(self.api)))

    def test_control_data_and_read_protection(self):
        self.api.db.execute(
            "DELETE FROM `tabService Request` WHERE name=?", (links.key("oold"),)
        )
        self.api.intact = False
        first, second = run_checks(self.api)
        self.assertEqual(first["status"], "api_error")
        self.assertEqual(second["status"], "api_mismatch")
        self.assertFalse(second["checks"]["protected_before_and_after"])
        self.api.verified_grants = {}
        with self.assertRaises(RuntimeError):
            run_checks(self.api)

    def test_instant_and_order_ambiguity(self):
        self.api.docs[links.key("mnow1")]["check_out"] = None
        self.api.docs[links.key("rnow")]["normal_test_items"].append(
            self.api.docs[links.key("nnow2")]
        )
        self.assertTrue(all(r["status"] == "api_error" for r in run_checks(self.api)))

    def test_cross_role_read_and_write_rejected(self):
        frappe = Mock()
        users = self.api.verified_actors
        role = {v: k for k, v in users.items()}
        frappe.get_roles.side_effect = lambda actor: links.EXTRA_ROLES[role[actor]]

        def meta(m):
            obj = Mock()
            obj.get_permlevel_access.side_effect = lambda perm, user: (
                ([0, 2] if m == links.STAY else [0]) if perm == "read" else []
            )
            return obj

        frappe.get_meta.side_effect = meta
        normal = lambda m, perm, user: perm == "read" and m in links.READ[role[user]]
        frappe.has_permission.side_effect = normal
        self.assertEqual(links.verify_roles(frappe, users), self.api.verified_grants)
        for op in ["read", "write", "submit"]:
            frappe.has_permission.side_effect = lambda m, perm, user, op=op: (
                normal(m, perm, user) or (m == links.LAB and perm == op)
            )
            with self.assertRaises(ValueError):
                links.verify_roles(frappe, users)

    def test_one_site_only_and_no_duplicate_receipt_credit(self):
        binding = marley._CONTACT_CASES["p01-contact"]
        calls = []
        results = run_checks(self.api)

        def fake(project, folder, tracking, scope, business, site_key):
            calls.append(site_key)
            (folder / "summary.json").write_text("{}")
            for r in results:
                r["site"] = "h30/" + binding.hospital
                r["checks"]["protected_scope_unchanged"] = True
            return {
                "fixture_sha256": binding.fixture_sha256,
                "cleanup": True,
                "setup_sha256": links.setup_digest(binding.hospital),
                "receipts": results,
                "site": "h30/" + binding.hospital,
                "api_passed": 2,
            }

        signals = []
        with (
            patch("pilot.api_marley.run", side_effect=fake),
            redirect_stdout(StringIO()),
        ):
            with tempfile.TemporaryDirectory() as folder:
                self.assertEqual(
                    links.run(None, Path(folder), lambda **d: signals.append(d)), 0
                )
                self.assertEqual(calls, ["p01-contact"])
                self.assertEqual(signals[0]["m"]["planned_cells"], 2)
                self.assertEqual(
                    signals[-1]["m"], {"checked": 2, "api_passed": 2, "all_planned": 2}
                )
            results[1] = results[0]
            with (
                tempfile.TemporaryDirectory() as folder,
                self.assertRaises(RuntimeError),
            ):
                links.run(None, Path(folder), lambda **d: None)
