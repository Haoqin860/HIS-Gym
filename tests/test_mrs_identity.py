"""Test paired controls, native response shapes and receipt binding without patient data."""

import unittest
import uuid
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from pilot import api_mrs_identity as bank
from pilot import mrs_identity_worker as w


def uid(i):
    return str(uuid.UUID(int=i))


def detail(key, row):
    code, title, birth, phone, state, _ = row
    given, family = title.split()
    return {
        "uuid": key,
        "voided": state != "Active",
        "identifiers": [
            {
                "preferred": True,
                "voided": False,
                "identifierType": {"name": w.CHART},
                "identifier": code,
            }
        ],
        "person": {
            "uuid": key,
            "voided": False,
            "preferredName": {"givenName": given, "familyName": family},
            "birthdate": birth + "T00:00:00.000+0000",
            "birthdateEstimated": False,
            "attributes": [
                {
                    "attributeType": {"uuid": uid(50), "name": w.PHONE},
                    "value": phone,
                    "voided": False,
                }
            ],
        },
    }


class Identity(unittest.TestCase):
    def setUp(self):
        self.groups = w.groups(w.SITE)
        self.records = {
            uid(i + 1): r
            for i, r in enumerate(r for group in self.groups for r in group)
        }

    def test_all_five_native_search_shapes_and_matched_scorer(self):
        answers = []
        for group in self.groups:
            title = group[0][1]
            items = [(k, r) for k, r in self.records.items() if r[1] == title]

            def get(path, view=None, *, title=title, items=items):
                if view:
                    self.assertEqual(view, w.DETAIL)
                    key = path.removeprefix("patient/")
                    return detail(key, self.records[key])
                request = urlsplit(path)
                self.assertEqual(request.path, "patient")
                self.assertEqual(
                    parse_qs(request.query),
                    {"q": [title], "limit": ["5"], "v": ["custom:(uuid,voided)"]},
                )
                return {
                    "results": [
                        {"uuid": k, "voided": False} for k, _ in reversed(items[:2])
                    ]
                }

            hits = w.search(get, title)
            observed = [(k, w.read_chart(get, k, title, uid(50))) for k in hits]
            answers.append(w.compare(observed, items))
        results = w.controls(answers)
        self.assertEqual(results, w.COUNTS)
        self.assertEqual(sum(results.values()), 50)
        self.assertEqual(results["equal_suffix_distinct_full_phone"], 1)
        with self.assertRaises(ValueError):
            w.controls(answers[:-1])

    def test_missing_third_duplicate_or_nonterminal_search(self):
        a, b, c = ({"uuid": uid(i), "voided": i == 3} for i in range(1, 4))
        for rows, links in [
            ([a], []),
            ([a, b, c], []),
            ([a, a], []),
            ([a, c], []),
            ([a, b], [{"rel": "next"}]),
        ]:
            with self.assertRaises(ValueError):
                w.search(
                    lambda path, rows=rows, links=links: {
                        "results": rows,
                        "links": links,
                    },
                    self.groups[0][0][1],
                )

    def test_reject_invalid_identity_fields_and_cross_chart_swaps(self):
        first = self.groups[0][0]
        for issue in (
            "leading_zero",
            "estimated",
            "duplicate",
            "type",
            "missing",
            "suffix",
            "void",
            "alias",
        ):
            row = detail(uid(1), first)
            person = row["person"]
            if issue == "leading_zero":
                row["identifiers"][0]["identifier"] = "0" + first[0]
            if issue == "estimated":
                person["birthdateEstimated"] = True
            if issue == "duplicate":
                person["attributes"] *= 2
            if issue == "type":
                person["attributes"][0]["attributeType"]["uuid"] = uid(51)
            if issue == "missing":
                person["attributes"] = []
            if issue == "suffix":
                person["attributes"][0]["value"] = first[3][-4:]
            if issue == "void":
                row["voided"] = True
            if issue == "alias":
                person["uuid"] = uid(2)
            with self.subTest(issue=issue), self.assertRaises(ValueError):
                w.read_chart(lambda *_, row=row: row, uid(1), first[1], uid(50))
        a, b, c = list(self.records.items())[:3]
        for found in [[a, c], [(a[0], b[1]), (b[0], a[1])], [a, a]]:
            with self.assertRaises(ValueError):
                w.compare(found, [a, b, c])

    def test_setup_names_and_legacy_projection(self):
        names = []
        statements = []

        def post(path, **kwargs):
            self.assertEqual(
                (kwargs["method"], path), ("POST", w.common.BASE + "person")
            )
            names.append(kwargs["body"]["names"])
            return 201, {"uuid": uid(len(names))}

        def query(text):
            statements.append(text)
            return "0"

        with patch.object(w, "mark"):
            w.prepare(query, post, w.SITE, self.groups, (1, 2, 3, uid(50)))
        self.assertEqual(len(names), 15)
        self.assertEqual(statements[-1].count("INSERT INTO patient_identifier("), 15)
        self.assertEqual(statements[-1].count("INSERT INTO person_attribute("), 15)
        values = [
            "\t".join([k, *r[:4], str(int(r[4] == "Disabled"))])
            for k, r in self.records.items()
        ]
        groups = iter(["\n".join(values[i : i + 3]) for i in range(0, 15, 3)])
        self.assertEqual(len(w.oracle(lambda _: next(groups), self.groups)), 5)
        with self.assertRaises(ValueError):
            w.oracle(lambda _: "\n".join(values[:2]), self.groups)
        with self.assertRaises(ValueError):
            w.groups("H30-OZONE-P02")

    def test_control_counts_and_unauthorized_grants(self):
        row = {
            "checks": dict.fromkeys(bank.CHECKS, True),
            "native_actor_verified": True,
            "read_only_role_verified": True,
            "direct_grants": list(w.PRIVILEGES),
            "protected_tables": 221,
            "changed_technical_tables": [],
            "control_counts": dict(w.COUNTS),
        }
        raw = dict.fromkeys(
            (
                "native_database_restored",
                "database_identity_verified",
                "native_login",
                "business_identity",
                "reset",
                "files_reset",
                "services_closed",
            ),
            True,
        )
        raw.update(status="PASS", tables=226, baseline_sha256="f" * 64, trials=[row])
        self.assertEqual(bank.launch.validate(raw, bank)["control_counts"], w.COUNTS)
        for value in [True, 0, 2]:
            row["control_counts"]["equal_suffix_distinct_full_phone"] = value
            with self.assertRaises(ValueError):
                bank.launch.validate(raw, bank)
        row["control_counts"] = dict(w.COUNTS)
        row["direct_grants"].append("Get Users")
        with self.assertRaises(ValueError):
            bank.launch.validate(raw, bank)
