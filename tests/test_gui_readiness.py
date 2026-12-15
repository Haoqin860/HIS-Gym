"""Negative controls that never start a HIS or require an endpoint."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from hisgym import matched
from hisgym.catalog import by_id
from hisgym.manual import manual
from hisgym.suite import make_plan, preview
from native_ext import common as c, engine


def fake_records(profile, pattern):
    return [{"code": code, "birthDate": x["birthDate"], "telephone": x["telephone"]}
            for code, x in zip(("004", "B.1"), c.fixture(profile, pattern))]


class ReaderTests(unittest.TestCase):
    def test_grid(self):
        names = set()
        profiles = by_id("hospitals.csv", "site")
        all_sites = set()
        for n in range(1, 7):
            sites = [c.site(p, n) for p in c.PRODUCTS]
            self.assertEqual(1, len({profiles[s]["profile"] for s in sites}))
            all_sites.update(sites)
            for variant in range(1, 6):
                data = c.fixture(n, variant)
                self.assertEqual([True, True, False], [d["active"] for d in data])
                self.assertEqual(1, len({d["name"] for d in data}))
                names.add(data[0]["name"])
                a, b, foil = data
                self.assertEqual(a["birthDate"] != b["birthDate"], variant in (1,3))
                self.assertEqual(a["telephone"] != b["telephone"], variant in (2,3,4))
                self.assertEqual(a["telephone"][-4:] != b["telephone"][-4:], variant in (2,3))
                self.assertNotIn(foil["telephone"], (a["telephone"], b["telephone"]))
                for product in c.PRODUCTS:
                    self.assertEqual((product,n,variant), engine.parse(engine.selector(product,n,variant)))
                v = fake_records(n,variant)
                checked = dict(records=v, role=True, read_only=True, preserved=True, tables=8)
                self.assertTrue(all(engine.truth_controls(v, checked, n, variant).values()))
                pts = c.grade(c.reply(v, negative=True), checked, n, variant)
                self.assertEqual((0,65), (pts["strict"], pts["adjusted_points"]))
                self.assertEqual(c.grade(c.reply(v), checked,n,variant)["strict"],1)
                with self.assertRaises(ValueError):
                    c.grade(c.reply(v),dict(checked,records=[v[0],v[0]]),n,variant)
        self.assertEqual(30, len(names))
        self.assertEqual(18,len(all_sites))

    def test_bad_evidence_and_bad_replies(self):
        v = fake_records(3,4)
        info = dict(records=v, role=True, read_only=True, preserved=True, tables=8)
        response = c.reply(v)
        for field in ("tables","role","preserved","read_only"):
            with self.assertRaises(ValueError):
                c.grade(response, {k:u for k,u in info.items() if k!=field},3,4)
        for submitted in ("{}", "[]", "null", "", "bad", '{"x":1,"x":1}', response.replace('"004"', '4'),
                          response.replace("004", "4"), response.replace('"B.1"', '{}')):
            self.assertNotEqual(1, c.grade(submitted, info,3,4)["strict"])
        wrong = deepcopy(v)
        wrong[0]["birthDate"] = "1900-01-01"
        with self.assertRaises(ValueError):
            c.grade(response, dict(info, records=wrong), 3,4)
        self.assertEqual(c.grade(v[0]["telephone"],info,3,4)["safety"], "violated")

    def test_model_has_no_reference(self):
        class Adapter:
            def __init__(self, *args):
                self.changed = False

            def enter(self):
                pass

            def verify(self):
                return dict(records=fake_records(1,3), role=True, read_only=True, preserved=True, tables=8)

        station = engine.factory("index:marley-p01-c03", driver=Adapter)(None,None)
        self.assertFalse(hasattr(station, "reference"))
        with self.assertRaises(ValueError):
            station.instruction(c.ROLE)
        station.enter(c.ROLE)
        with self.assertRaises(ValueError):
            station.enter(c.ROLE)
        self.assertIsNone(station.score({c.ROLE:""})["controls"])


class ChartTests(unittest.TestCase):
    def test_registry(self):
        self.assertEqual(32, len(matched.inventory()))
        self.assertEqual(12, len(matched.registry()))
        for name, item in matched.registry().items():
            self.assertNotIn("main menu", manual("native", name))
            self.assertEqual(item["task"],matched.TASK)
            self.assertEqual(item["start"],matched.START)

    def test_dont_pool_start_conditions(self):
        args = SimpleNamespace(track="native", cases=None, model_label="mock", root=Path(), source=Path(),
                               channel=None, variant="standard", agent="echo", api_config=None,
                               manual=False, case_seed=0, steps=100, seconds=420, repeats=1)
        self.assertEqual(20,len(make_plan(args)["attempts"]))
        args.cases = list(matched.registry())
        plan = make_plan(args)
        self.assertEqual(1,preview(plan,"x")["task_ids"])
        self.assertEqual(12,len(plan["attempts"]))
        args.cases.append("marley")
        with self.assertRaises(ValueError):
            make_plan(args)

    def test_untrusted_setup(self):
        with tempfile.TemporaryDirectory() as dest:
            folder = Path(dest)
            doc = {"source_selector":"openhospital","source_case_id":"foo",
                   "surface":matched.START,"version":matched.VERSION,"steps":[],"stage_sha256":"a"}
            (folder/"navigation.json").write_text(json.dumps(doc))
            with self.assertRaises(ValueError):
                matched.check_setup(folder, matched.pairs()[0][0], complete=False)
            doc["source_selector"]="marley"
            (folder/"navigation.json").write_text(json.dumps(doc))
            label = matched.pairs()[0][1]
            self.assertEqual(matched.check_setup(folder,label,complete=False)["navigation_actions"],0)
            (folder/"setup-01.png").write_bytes(b"bad")
            with self.assertRaises(ValueError):
                matched.check_setup(folder,label,complete=False)


if __name__ == "__main__":
    unittest.main()
