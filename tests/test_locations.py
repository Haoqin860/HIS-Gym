"""Five dumps, two institutions per site. Same names must not collapse into one row."""

import hashlib
import os
import unittest
from copy import deepcopy

from native_ext import location_events as e
from native_ext import locations as m
from native_ext import operations


def directory(p):
    rows = []
    for i, r in enumerate(e.plan(p)["rows"]):
        rows.append(
            dict(
                r,
                institution=159 + i // 4,
                unit_id=201 + i // 2,
                ward_id=619 + i // 2,
                bed_id=700 + i,
                product_id=1430 + i,
            )
        )
    org = e.query(e.WARD, p)["org"]
    rev = [dict(ward_id=r["ward_id"], ward=r["ward"]) for r in rows[::2] if r["party"] == org]
    return rows, rev


class Locations(unittest.TestCase):
    def test_by_site_not_ordinal(self):
        names = operations.names("locations")
        self.assertEqual(len(names), 10)
        self.assertEqual(m.pairs(), [])
        names_by_profile = ["com", "sec", "ter", "tcm", "mch"]
        for p, n in enumerate((1, 4, 6, 5, 2), 1):
            self.assertEqual(e.prefix(p), f"HBF{n}-")
            self.assertEqual(e.plan(p)["site"], "dx24/gnuhealth/" + names_by_profile[p - 1])
            for t in e.TASKS:
                s = m.selector("gnuhealth", p, t)
                self.assertIn(s, names)
                self.assertEqual(m.parse(s), ("gnuhealth", p, t))
                self.assertEqual(operations.describe("locations", s)["start"], e.START)
                self.assertEqual(operations.foil_points("locations", s), 75)
                self.assertEqual(e.check_stage(t, p, e.stage(t, p), start=e.START), e._digest(e.stage(t, p)))
                with self.assertRaises(ValueError):
                    e.check_stage(t, p, e.stage(t, p) | {"role": "admin"}, start=e.START)
        for p in (0, 6, True):
            with self.assertRaises(ValueError):
                e.plan(p)
        for s in (
            "locations:gnuhealth-p06-wards",
            "locations:marley-p01-units",
            "locations:gnuhealth-p01-beds",
        ):
            with self.assertRaises(ValueError):
                m.parse(s)

    def test_point_dependencies_and_extra_disclosures(self):
        for t in e.TASKS:
            gold = dict(
                zip(
                    m.FIELDS[t],
                    (13, 14, "HBF1-A", 13) if t == e.WARD else (12, "HBF1-DQ2", 14, "HBF1-A"),
                    strict=True,
                )
            )
            checked = dict(records=gold, role=True, preserved=True, read_only=True)
            self.assertEqual(m.contrasts(t, checked), 29)
            for bad, n in ((True, 75), (False, 100)):
                self.assertEqual(m.marking(t, m.response(t, gold, bad), checked)["adjusted_points"], n)
        with self.assertRaises(ValueError):
            m.normalized(e.WARD, dict(ward_id=13, reverse_ward_id=14, institution=15, campus="HBF1-A"))


try:
    from native_ext import location_gnuhealth as g
except ModuleNotFoundError as exc:
    if exc.name != "pilot":
        raise
    g = None


@unittest.skipUnless(g, "Sealed pilot only")
class DirectoryProjection(unittest.TestCase):
    def test_exact_sql_and_only_read_grants(self):
        self.assertEqual(
            hashlib.sha256(g._ORIGINAL.encode()).hexdigest(),
            "eaaab37b31cb659aada70b35941329808ae9bbd8f1e1690217f8da2db097e14c",
        )
        for p in e.PROFILES:
            s = g._seed(p)
            self.assertNotIn("@", s)
            self.assertIn(g.base._LOCK, s)
            self.assertIn("TRUE,TRUE,FALSE,FALSE,FALSE FROM ir_model", s)
            self.assertIn("WHERE login='dxqa_front' AND active", s)
            self.assertNotIn('INSERT INTO "ir_ui_menu-res_group"', s)
            self.assertIn(e.prefix(p), s)
            self.assertEqual(s.count("COMMIT;"), 1)

    def test_keys_and_reverse_are_independent_of_sequence(self):
        for p in e.PROFILES:
            rows, reverse = directory(p)
            for task in m.TASKS:
                gold, digest = g._evidence(p, task, rows, reverse[::-1])
                self.assertEqual(digest, e._digest(e.plan(p)))
                self.assertEqual(m.normalized(task, gold), gold)
                self.assertEqual(
                    gold["campus"], next(k for k, v in e.campuses(p).items() if v == e.query(task, p)["org"])
                )
                self.assertEqual(
                    m.contrasts(task, dict(role=True, preserved=True, read_only=True, records=gold)), 29
                )
                bad = deepcopy(reverse)
                bad[1]["ward_id"] = bad[0]["ward_id"]
                for reverse_rows in (bad, reverse[:1], reverse + [reverse[0]]):
                    with self.assertRaises(ValueError):
                        g._evidence(p, task, rows, reverse_rows)
                for key in rows[0]:
                    malformed = deepcopy(rows)
                    malformed[0][key] = False
                    with self.assertRaises(ValueError):
                        g._evidence(p, task, malformed, reverse)
                for key, i in (
                    ("ward_id", 2),
                    ("institution", 4),
                    ("bed_id", 1),
                    ("unit_id", 2),
                    ("product_id", 1),
                ):
                    malformed = deepcopy(rows)
                    malformed[0][key] = malformed[i][key]
                    with self.assertRaises(ValueError):
                        g._evidence(p, task, malformed, reverse)

    def test_ids_must_be_visible_and_from_the_right_model(self):
        ui = g.ui
        record = dict(model="gnuhealth.hospital.unit", key="201")
        self.assertEqual(ui.visible_id(record, "units"), 201)
        self.assertIsNone(ui.visible_id(record, "wards"))
        for key in ("", None, "001", "-1", "0", "201x", "01-02", "2147483648"):
            self.assertIsNone(ui.visible_id(dict(record, key=key), "units"))
        rows, reverse = directory(1)
        variants = [dict(org=r["party"], label=r["ward"]) for r in rows[::2]]
        q = e.query(e.WARD, 1)
        self.assertEqual(ui.locate(variants, q["org"], q["label"], reverse=True)["org"], q["org"])
        for bad in (variants[:3], variants + variants[:1], variants[:2] * 2):
            with self.assertRaises(ui.EpisodeError):
                ui.locate(bad, q["org"], q["label"])


@unittest.skipUnless(g and os.environ.get("HISGYM_TEST_BROWSER"), "Local rendering check")
class Widgets(unittest.TestCase):
    def test_only_painted_log_fields(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as engine:
            browser = engine.chromium.launch()
            try:
                page = browser.new_page()
                page.set_content("""<div class="modal in"><h3 class="modal-title">Logs (Care)</h3>
                 <label id="m">Model:</label><input readonly style="width:280px" aria-labelledby="m" value="gnuhealth.hospital.unit">
                 <label id="i">ID:</label><input readonly aria-labelledby="i" value="201">
                 <input style="display:none" readonly aria-labelledby="i" value="999">
                 <button>Close</button></div>""")

                def probe(name):
                    return page.evaluate(
                        "args=>(function(){" + g.ui._VIEW + "})(...args)", [name, "HBF1-", "units"]
                    )

                self.assertEqual(g.ui.visible_id(probe("log"), "units"), 201)
                self.assertEqual(probe("close")["type"], "click")
                page.locator("input").nth(1).evaluate("e=>e.style.opacity=0")
                self.assertIsNone(g.ui.visible_id(probe("log"), "units"))
                page.set_content('<span class="global-search-text" hidden>Units</span>')
                self.assertIsNone(probe("menu"))
                self.assertEqual(probe("options"), "empty")
                page.set_content(
                    '<span class="global-search-text">Health / Institutions / Units [readonly]</span>'
                )
                self.assertEqual(probe("menu")["type"], "click")
                page.evaluate(
                    "()=>document.body.innerHTML+='<span class=global-search-text>Other / Unit</span>'"
                )
                self.assertEqual(probe("options"), "ambiguous")
                self.assertIsNone(probe("menu"))
            finally:
                browser.close()
