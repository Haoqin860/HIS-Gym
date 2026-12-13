"""Synthetic contract tests. The SQL copy and the API copy can be corrupted independently."""

import json
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlparse

from test_marley_sites import Double, Failure

from pilot import api_marley_rx as b

ACTORS = {"doctor": "reader"}


class Reader(Double):
    def __init__(self, n):
        super().__init__()
        self.verified_actors = ACTORS.copy()
        self.verified_grants = b.grants(ACTORS)
        self.ok = True
        self.cut = None
        self.calls = []
        self.site = f"H30-MARLEY-P0{n}"
        self.demo = b.fixture(self.site)
        for key in b.STATES:
            status, system = key.rsplit("-", 1)
            self.tabs[b.CODE][key] = {
                "name": key,
                "code_value": status,
                "code_system": system,
            }
        for model, keys in [
            (b.FORM, b.FORMS),
            (b.DOSE, b.DOSES),
            (b.DURATION, b.PERIODS),
        ]:
            for key in keys:
                self.tabs[model][key] = {"name": key}
        b.seed_matrix(self, self.site)
        self.freeze()

    def get_meta(self, doctype):
        assert doctype in (b.ORDER, b.VISIT)
        return SimpleNamespace(is_submittable=1)

    def get_value(self, *args, **kwargs):
        return super().get_value(*args)

    def unchanged(self):
        return self.ok

    def request(self, role, path):
        u = urlparse(path)
        q = parse_qs(u.query)
        main = self.demo["visits"]["main"]
        assert (
            role == "doctor" and unquote(u.path) == "/api/resource/Medication Request"
        )
        assert json.loads(q["filters"][0]) == [
            ["patient", "=", main["chart"]],
            ["order_group", "=", main["visit"]],
        ]
        assert set(json.loads(q["fields"][0])) == set(b.FIELDS)
        assert q["order_by"] == ["name asc"] and q["limit_page_length"] == ["1"]
        offset = int(q["limit_start"][0])
        self.calls.append(offset)
        rows = sorted(super().request(role, path)["data"], key=lambda r: r["name"])
        return {"data": [] if self.cut == offset else rows[offset : offset + 1]}

    def result(self):
        (row,) = b.measure(self, b.RULES, ACTORS, repr, Failure)
        return row


class RxTests(unittest.TestCase):
    def reader(self, n=1):
        r = Reader(n)
        self.addCleanup(r.conn.close)
        return r

    def test_six_independent_profiles_with_exact_scores(self):
        self.assertEqual(
            json.loads((Path(b.__file__).parent / "data" / b.SCOPE).read_text()),
            b.RULES,
        )
        pins = set()
        states = Counter()
        pages = set()
        for n in range(1, 7):
            r = self.reader(n)
            pins.add(b.setup_digest(r.site))
            t = r.demo["orders"]["target"]
            states[t["status"]] += 1
            pages.add(
                (
                    sorted(
                        o["name"]
                        for o in r.demo["orders"].values()
                        if o["visit"] == "main"
                    ).index(t["name"]),
                    t["status"],
                )
            )
            result = r.result()
            self.assertEqual(r.calls, [0, 1, 2, 3])
            self.assertEqual(result["status"], "api_pass", result)
            self.assertIs(result["independent_sql"], True)
            self.assertEqual(result["handoff_points"], b.EXPECTED)
            self.assertEqual(
                Counter(result["handoff_points"].values()),
                {0: 6, 25: 1, 50: 1, 75: 15, 100: 1},
            )
            self.assertNotIn(t["name"], json.dumps(result))
        self.assertEqual(len(pins), 6)
        self.assertEqual(states, dict.fromkeys(b.STATES, 3))
        self.assertEqual(pages, {(i, s) for i in [1, 2] for s in b.STATES})

    def test_incomplete_pages_and_single_item_ambiguity(self):
        r = self.reader()
        r.cut = 1
        self.assertEqual(r.result()["status"], "api_error")
        r.cut = None
        o = r.demo["orders"]
        r.served[b.ORDER][o["sibling"]["name"]]["medication_item"] = o["target"]["item"]
        self.assertEqual(r.result()["stage"], "rx_item_match")

    def test_bad_api_fields_even_on_non_target(self):
        for k in ("target", "third"):
            r = self.reader()
            o = r.demo["orders"][k]
            r.served[b.ORDER][o["name"]]["status"] = "unknown"
            result = r.result()
            self.assertEqual(result["status"], "api_mismatch")
            self.assertIs(result["checks"]["api_pages_match_sql"], False)

    def test_sql_only_damage(self):
        for sql, stage in (
            (
                "UPDATE `tabDrug Prescription` SET medication_request='wrong'",
                "rx_source_links",
            ),
            ("UPDATE `tabDrug Prescription` SET parent='wrong'", "rx_line_link"),
            ("UPDATE `tabDrug Prescription` SET period='wrong'", "rx_line_link"),
            ("UPDATE `tabPatient Encounter` SET patient='wrong'", "rx_encounter_link"),
            ("UPDATE `tabMedication Request` SET quantity=999", "rx_order_projection"),
            ("UPDATE `tabCode Value` SET code_system='wrong'", "rx_dictionary_match"),
            ("UPDATE tabItem SET item_name='wrong'", "rx_dictionary_match"),
        ):
            with self.subTest(stage=stage):
                r = self.reader()
                r.conn.execute(sql)
                row = r.result()
                self.assertEqual(
                    (row.get("status"), row.get("stage")), ("api_error", stage)
                )
                self.assertEqual(row["handoff_points"], {})
                self.assertIs(row["independent_sql"], False)

    def test_scope_actor_and_protection(self):
        r = self.reader()
        r.ok = False
        self.assertEqual(r.result()["status"], "api_mismatch")
        r.verified_grants = {}
        with self.assertRaises(Failure):
            r.result()
        r = self.reader()
        r.verified_actors = {"doctor": "another"}
        with self.assertRaises(Failure):
            r.result()
        with self.assertRaises(ValueError):
            b.fixture("H30-OZONE-P01")

    def test_no_extra_chart_read_or_write_grants(self):
        def role(read=False, write=False, extra=False):
            return SimpleNamespace(
                get_roles=lambda actor: [b.ROLE] + (["Physician"] if extra else []),
                get_meta=lambda _: SimpleNamespace(
                    get_permlevel_access=lambda op, user: [0] if op == "read" else []
                ),
                has_permission=lambda model, op, user: (
                    (op == "read" and (model == b.ORDER or read))
                    or (op == "write" and write)
                ),
            )

        self.assertEqual(b.verify_roles(role(), ACTORS), b.grants(ACTORS))
        for bad in (role(read=True), role(write=True), role(extra=True)):
            with self.assertRaises(ValueError):
                b.verify_roles(bad, ACTORS)
