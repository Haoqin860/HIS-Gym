"""SQLite tests exercise the observer, never stand in for native business reads."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from pilot import api_gnu_catalog as g
from pilot.api_gnu_scenarios import attempt


class Fixture:
    def __init__(self, n):
        self.n = n
        self.prefix = g.paired.prefix(g.partner(n))
        self.unavailable = {}
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE gnuhealth_lab_test_type(id INTEGER PRIMARY KEY,name TEXT UNIQUE,code TEXT,active BOOLEAN,
          category TEXT,product_id INTEGER NOT NULL,report_style TEXT);
        INSERT INTO gnuhealth_lab_test_type VALUES (41,'other','other',TRUE,'other',51,'other');
        CREATE TABLE gnuhealth_lab_test_units(id INTEGER PRIMARY KEY,code TEXT,name TEXT UNIQUE);
        CREATE TABLE gnuhealth_lab_test_critearea(id INTEGER PRIMARY KEY,test_type_id INTEGER,units INTEGER,
          name TEXT,code TEXT,normal_range TEXT,sequence INTEGER,excluded BOOLEAN,gnuhealth_lab_id INTEGER);
        """)
        self.db.executescript(g.fixture(n))
        self.db.execute("UPDATE gnuhealth_lab_test_critearea SET id=id+91")
        self.api = {
            model: self.rows("SELECT * FROM " + model.replace(".", "_"))
            for model in (g.TYPE, g.FIELD, g.UOM)
        }

    def close(self):
        self.db.close()

    def session(self, role):
        return role == "lab"

    def protected(self):
        return self.db.total_changes

    def rows(self, sql):
        rows = [dict(r) for r in self.db.execute(sql)]
        for r in rows:
            if "active" in r:
                r["active"] = bool(r["active"])
        return rows

    def read(self, role, model, domain, fields):
        assert role == "lab"
        return [
            {k: r[k] for k in ("id", *fields)}
            for r in reversed(self.api[model])
            if all(r[key] == v if op == "=" else r[key] in v for key, op, v in domain)
        ]


class Contract(unittest.TestCase):
    def test_observer_against_fixture_and_four_foils(self):
        self.assertEqual(len(set(g.DirectorySite.protected_tables)), 15)
        self.assertEqual(len({g.fixture(n) for n in range(1, 7)}), 6)
        self.assertEqual(
            [g.partner(n)[-3:] for n in range(1, 7)],
            ["P01", "P05", "P06", "P02", "P04", "P03"],
        )
        for n in range(1, 7):
            with closing(Fixture(n)) as c:
                self.assertTrue(g.matches_setup(g.sql_rows(c, g.paired.KEYS), n))
                for fn in g.WORK.values():
                    result = fn(c, "lab")
                    self.assertEqual(sum(k.endswith("_rejected") for k in result), 4)
                    self.assertTrue(all(v is True for v in result.values()), result)

    def test_incomplete_and_wrong_answers(self):
        for task, mutate in [
            (g.DIRECTORY, lambda r: r[g.TYPE][2].update(active=True)),
            (g.DIRECTORY, lambda r: r[g.TYPE].pop(2)),
            (g.UNIT, lambda r: r[g.FIELD][0].update(units=r[g.FIELD][2]["units"])),
            (g.UNIT, lambda r: r[g.UOM][0].update(name="wrong")),
            (g.REFERENCE, lambda r: r[g.FIELD][-1].pop("normal_range")),
            (g.REFERENCE, lambda r: r[g.FIELD][-1].update(normal_range="assumed")),
            (g.REFERENCE, lambda r: r[g.FIELD].append(r[g.FIELD][0])),
        ]:
            with closing(Fixture(1)) as c, redirect_stdout(StringIO()):
                mutate(c.api)
                rec = attempt(
                    c, "site", task, g.WORK[task], c.protected(), roles=g.ACTORS
                )
                self.assertNotEqual(rec["status"], "api_pass")
                self.assertIs(rec["checks"]["protected_scope_unchanged"], True)

    def test_wrong_seed_and_protection(self):
        with closing(Fixture(2)) as c, redirect_stdout(StringIO()):
            before = c.protected()
            c.db.execute("UPDATE gnuhealth_lab_test_critearea SET normal_range='wrong'")
            self.assertFalse(g.matches_setup(g.sql_rows(c, g.paired.KEYS), 2))
            with self.assertRaisesRegex(RuntimeError, "untrusted_start"):
                attempt(c, "site", g.UNIT, g.unit, before, roles=g.ACTORS)

    def test_contract_keeps_recovered_cells_out(self):
        excluded = {("com", g.DIRECTORY), ("reh", g.UNIT), ("sec", g.REFERENCE)}
        calls = []

        def fake(root, evidence, site, **kwargs):
            keys = list(kwargs["work"])
            calls.extend((site.split("/")[-1], task) for task in keys)
            return [{"task": k, "site": site, "status": "api_pass"} for k in keys]

        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(g, "one_site", fake),
            redirect_stdout(StringIO()),
        ):
            out = Path(d)
            events = []
            self.assertEqual(g.run(None, out, lambda **kw: events.append(kw)), 0)
            self.assertEqual(
                events[-1]["m"], {"checked": 15, "api_passed": 15, "all_five": 3}
            )
            self.assertEqual(len(calls), 15)
            self.assertEqual(
                set(calls),
                {(s.split("/")[-1], k) for s in g.PINS for k in g.WORK} - excluded,
            )
            self.assertEqual(
                json.loads((out / "summary.json").read_text())["per_task"],
                dict.fromkeys(g.WORK, 5),
            )
        with (
            patch.object(g, "one_site", return_value=[]),
            redirect_stdout(StringIO()),
            self.assertRaisesRegex(RuntimeError, "unexpected_grid"),
        ):
            g.run(None, None, lambda **kw: None)

    def test_no_unverified_partner_archive(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            output = root / "copy"
            output.mkdir(mode=0o700)
            self.assertFalse(
                g.retry_partner_copy(root, output)["project_copy_verified"]
            )
            pending = root / "b3ada3f1-96d8-45b9-abc9-27a53f4a48f7"
            pending.mkdir(mode=0o700)
            (pending / "summary.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "digest"):
                g.retry_partner_copy(root, output)
            self.assertFalse(list(output.iterdir()))
