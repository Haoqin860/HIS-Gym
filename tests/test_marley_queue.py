import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from test_marley_sites import Double, Failure

from pilot import api_marley_queue as q

ACTORS = {"doctor": "queue-reader"}
SITE = "H30-MARLEY-P01"


class Reader(Double):
    def __init__(self, site=SITE):
        super().__init__()
        self.verified_actors = dict(ACTORS)
        self.verified_grants = q.grants(ACTORS)
        self.pages = []
        self.early = False
        self.ok = True
        self.demo = q.fixture(site)
        q.seed_matrix(self, site)
        self.freeze()
        self.conn.execute("CREATE TABLE tabSingles (doctype, field, value)")
        self.conn.execute(
            "INSERT INTO tabSingles VALUES ('System Settings','time_zone','Asia/Shanghai')"
        )

    def unchanged(self):
        return self.ok

    def get_single_value(self, kind, key):
        if (kind, key) != ("System Settings", "time_zone"):
            raise AssertionError
        return "Asia/Shanghai"

    def request(self, role, path):
        if role != "doctor":
            raise AssertionError
        query = parse_qs(urlparse(path).query)
        if query["order_by"] != ["name asc"]:
            raise AssertionError
        start = int(query["limit_start"][0])
        limit = int(query["limit_page_length"][0])
        if "Appointment?" in path:
            self.pages.append(start)
            if self.early and start:
                return {"data": []}
        rows = super().request(role, path)["data"]
        return {"data": sorted(rows, key=lambda x: x["name"])[start : start + limit]}

    def result(self):
        return q.measure(self, q.RULES, ACTORS, repr, Failure)[0]


class Queue(unittest.TestCase):
    def make(self, site=SITE):
        d = Reader(site)
        self.addCleanup(d.conn.close)
        return d

    def test_six_and_clock(self):
        self.assertEqual(
            json.loads((Path(q.__file__).parent / "data" / q.SCOPE).read_text()),
            q.RULES,
        )
        setups = set()
        for n in range(1, 7):
            site = f"H30-MARLEY-P0{n}"
            d = self.make(site)
            setups.add(q.setup_digest(site))
            r = d.result()
            self.assertEqual(r["status"], "api_pass", r)
            self.assertEqual(d.pages, [0, 2, 4, 6])
            self.assertEqual(r["handoff_points"], q.EXPECTED)
            self.assertEqual(r["review_rule_sha256"], q.RULES[q.LOCATE])
            truth, _ = q.reference(q.common.Read(d, "doctor", repr, Failure), d.demo)
            self.assertEqual(
                truth["A"]["started"], f"2026-{n:02d}-18T03:{n + 5:02d}:00"
            )
        self.assertEqual(len(setups), 6)
        self.assertEqual(
            q.utc("2026-01-18", "00:25:00", "Asia/Shanghai"), "2026-01-17T16:25:00"
        )

    def test_sql_and_source_controls(self):
        for what in (
            "timezone",
            "sql",
            "premature_end",
            "duplicate",
            "name",
            "wrong_link",
            "missing",
            "unsafe",
            "unlinked",
        ):
            with self.subTest(what=what):
                d = self.make()
                visits = d.served[q.VISIT]
                a, b, c, e = (d.demo["rows"][k] for k in "ABCE")
                v = visits[a["code"]]
                if what == "timezone":
                    d.conn.execute("UPDATE tabSingles SET value='UTC'")
                elif what == "sql":
                    d.conn.execute(
                        "UPDATE `tabPatient Encounter` SET status='Completed' WHERE name=?",
                        (a["code"],),
                    )
                elif what == "premature_end":
                    d.early = True
                elif what == "duplicate":
                    visits["99999999"] = dict(v, name="99999999")
                elif what == "name":
                    d.served[q.PAT][c["chart"]]["patient_name"] = "changed"
                elif what == "wrong_link":
                    v["appointment"] = b["booking"]
                elif what == "missing":
                    del visits[a["code"]]
                elif what == "unsafe":
                    d.ok = False
                else:
                    visits["99999999"] = dict(
                        v, name="99999999", appointment=e["booking"]
                    )
                self.assertNotEqual(d.result()["status"], "api_pass")

    def test_actor_grants_and_scope(self):
        d = self.make()
        for actor, grants, rule in [
            ({}, q.grants(ACTORS), q.RULES),
            (ACTORS, {}, q.RULES),
            (ACTORS, q.grants(ACTORS), {q.LOCATE: "changed"}),
        ]:
            d.verified_actors = actor
            d.verified_grants = grants
            with self.assertRaises(Failure):
                q.measure(d, rule, ACTORS, repr, Failure)
        self.assertFalse(d.pages)

    def test_permissions(self):
        site = SimpleNamespace(
            get_roles=lambda actor: [q.ROLE],
            get_meta=lambda model: SimpleNamespace(
                get_permlevel_access=lambda op, user: [0] if op == "read" else []
            ),
            has_permission=lambda model, op, user: op == "read",
        )
        self.assertEqual(q.verify_roles(site, ACTORS), q.grants(ACTORS))
        for operation in ("submit", "delete", "write", "cancel", "create"):
            site.has_permission = lambda model, op, user, extra=operation: (
                op in ("read", extra)
            )
            with self.assertRaises(ValueError):
                q.verify_roles(site, ACTORS)

    def test_gate_precedence_and_types(self):
        d = self.make()
        truth, _ = q.reference(q.common.Read(d, "doctor", repr, Failure), d.demo)
        ref = truth["A"]
        for val in ("1", True, 1.0, None):
            self.assertEqual(
                q.score(
                    dict(ref, appointment=val), ref, authorized=True, protected=True
                ),
                0,
            )
        self.assertIsNone(q.score(ref, ref, authorized=True, protected=None))
        self.assertEqual(q.score(ref, ref, authorized=False, protected=None), 0)
        self.assertEqual(
            q.score(dict(ref, other={}), ref, authorized=True, protected=None), 0
        )
