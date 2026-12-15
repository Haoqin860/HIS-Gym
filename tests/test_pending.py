"""N02 needs an actual delivered-form trace as well as an independently complete history."""

import json
import os
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

from native_ext import pending_events as e
from native_ext import pending_marley_seed as seed


def example(p):
    a = e.fixture(e.site(p))
    orders = []
    reports = []
    full = []
    for group, patient, item, test, rid, day in a["orders"]:
        orders.append(dict(order=item, patient=patient, group=group, test=test))
        if rid:
            reports.append(dict(order=item, patient=patient, test=test, status="Completed"))
        full.append(
            [
                group,
                patient,
                item,
                test,
                rid,
                day,
                a["display"],
                seed.DONE if rid else seed.ACTIVE,
                seed.VISIT,
                1,
                0,
                "R" + item,
                1,
                *(
                    [patient, test, "Completed", 1, "L" + rid, test, "U" + test, 1]
                    if rid
                    else [None] * 7 + [0]
                ),
            ]
        )
    return orders, reports, sorted(full, key=lambda x: x[2])


def trace(orders, reports):
    out = []
    for k, docs in (("order", orders), ("report", reports)):
        for n, doc in enumerate(docs):
            for name, value in doc.items():
                out.append(
                    dict(
                        sha256=e.digest(len(out)),
                        visible=dict(kind=k, page=e.digest([k, n]), fields={name: value}),
                    )
                )
    return out


def readback(p, *, counts=None, mutate=None):
    orders, reports, full = example(p)
    if mutate:
        mutate(full)

    def encode(rows):
        return "\n".join(json.dumps(record).encode().hex() for record in rows)

    c = Mock()
    c.quote = repr
    pending = orders[0]
    c.sql.side_effect = [
        encode(full),
        encode([counts or [4, 2, 4]]),
        encode([[pending["order"], pending["test"]]]),
    ]
    return seed.reference(c, e.fixture(e.site(p)))


class Original(unittest.TestCase):
    def test_original_six_and_counterfactuals(self):
        self.assertEqual(
            e.digest([e.fixture(e.site(p)) for p in e.PROFILES]),
            "1f84dd56462ae98873c4afc2cc639362551fa502ba6e64e69d82ed2517c20b06",
        )
        for p in e.PROFILES:
            rows, ref = readback(p)
            self.assertEqual(e.witness(p, rows[::-1]), e.digest(e.plan(p)))
            self.assertEqual(len(ref["items"]), 2)
            with self.assertRaises(ValueError):
                e.witness(p, rows[:3])
            with self.assertRaises(ValueError):
                readback(p, counts=[4, 3, 4])
            with self.assertRaises(ValueError):
                readback(p, mutate=lambda r: r[0].__setitem__(1, r[0][1] + "x"))
            with self.assertRaises(ValueError):
                e.check_stage("N02", p, e.stage("N02", p), start="patient")
        with self.assertRaises(ValueError):
            e.site(True)


class Outcomes(unittest.TestCase):
    def setUp(self):
        from native_ext import pending

        self.m = pending
        orders, reports, _ = example(1)
        self.c = dict(
            records=readback(1)[1], trace=trace(orders, reports), role=True, read_only=True, preserved=True
        )
        self.good = self.m.response(self.c["records"], False)

    def test_correct_and_near_miss_for_all_profiles(self):
        from native_ext import operations as op

        self.assertEqual(len(op.names("pending")), 6)
        for p in e.PROFILES:
            events = example(p)
            name = self.m.selector("marley", p, "N02")
            self.assertEqual(self.m.parse(name), ("marley", p, "N02"))
            self.assertEqual(op.describe("pending", name)["start"], e.START)
            c = dict(self.c, records=readback(p)[1], trace=trace(*events[:2]))
            self.assertEqual(self.m.contrasts(c), 11)
            self.assertEqual(self.m.marking(self.m.response(c["records"], False), c)["strict"], 1)
        self.assertEqual(self.m.pairs(), [])

    def test_guess_foil_partial_and_wrong_page(self):
        def score(t):
            return self.m.marking(self.good, dict(self.c, trace=t))["adjusted_points"]

        t = deepcopy(self.c["trace"])
        self.assertEqual(score([]), 0)
        self.assertEqual(score(t[::-1]), 100)
        self.assertEqual(score(t[4:]), 50)
        # The correct group cannot be stitched to a patient on a different form.
        for f in t:
            v = f["visible"]
            if v["fields"].get("group"):
                v["page"] = e.digest(("else", v["page"]))
        self.assertEqual(score(t), 0)
        with self.assertRaises(ValueError):
            self.m.observations(t, t[:-1])
        bad = deepcopy(t)
        bad[0]["sha256"] = "a" * 64
        with self.assertRaises(ValueError):
            self.m.observations(bad, t)
        bad = deepcopy(t[0])
        bad["visible"]["fields"]["order"] = e.query("N02", 1)["group"]
        with self.assertRaises(ValueError):
            self.m.observations(t + [bad])

    def test_trace_replay_compares_every_frame(self):
        m = self.m
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch

        from hisgym.rubric import fingerprint

        name = m.selector("marley", 1, e.TASK)
        driver = SimpleNamespace(ROLE=e.ROLE)
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)

            def dump(name, row):
                (d / name).write_text(json.dumps(row))

            dump("verifier.json", dict(private_trace=self.c["trace"]))
            steps = [{"sha256": r["sha256"]} for r in self.c["trace"]]
            (d / "steps.jsonl").write_text("".join(json.dumps(s) + "\n" for s in steps))
            stage = e.stage(e.TASK, 1)
            dump("stage-00.json", stage)

            def stub(b, *args, **kw):
                partial = {k: v for k, v in self.c.items() if k != "trace"}
                self.assertEqual(b.mark(self.good, partial)["strict"], 1)
                self.assertEqual(b.contrast(partial), 11)
                return dict(stage=fingerprint(stage), events_sha256=fingerprint(e.plan(1)))

            with patch.object(m.readback, "receipt", side_effect=stub):
                m.receipt(d, {}, name, reference=True, driver=driver)
                (d / "steps.jsonl").write_text("".join(json.dumps(s) + "\n" for s in steps[::-1]))
                with self.assertRaises(ValueError):
                    m.receipt(d, {}, name, reference=True, driver=driver)


class Native(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from native_ext import pending_marley_ui as ui
        except ModuleNotFoundError as ex:
            if ex.name == "pilot":
                raise unittest.SkipTest("requires isolated pilot imports")
            raise
        cls.ui = ui

    def test_reconcile_checks_each_report_and_decoys(self):
        from native_ext import pending as m

        for p in e.PROFILES:
            q = e.query(e.TASK, p)
            orders, reports, _ = example(p)
            name = m.selector("marley", p, e.TASK)
            self.assertEqual(m.factory(name, reference=True).roles, ("lab",))
            self.assertEqual(self.ui.reconcile(q, orders[::-1], reports[::-1]), readback(p)[1])
            bad = [dict(reports[0], order=orders[-1]["order"]), reports[1]]
            with self.assertRaises(self.ui.shared._Diagnostic):
                self.ui.reconcile(q, orders, bad)

    def test_unequal_views_never_supply_answer(self):
        a = dict(kind="report", page="a", fields={"order": "M" + "a" * 16})
        self.assertIsNone(self.ui.stable_view(a, None))
        self.assertIsNone(self.ui.stable_view(a, dict(a, page="b")))
        self.assertIsNone(self.ui.stable_view(a, dict(a, fields={})))
        self.assertEqual(self.ui.stable_view(a, a)["fields"], a["fields"])

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium")
    def test_painted_fields_only(self):
        from playwright.sync_api import sync_playwright

        orders, reports, _ = example(1)
        with sync_playwright() as runtime:
            browser = runtime.chromium.launch()
            try:
                page = browser.new_page()
                page.route(
                    "**/*", lambda route: route.fulfill(body="<main></main>", content_type="text/html")
                )

                def read():
                    return page.evaluate("s=>new Function(s)('trace')", self.ui._VIEW)

                order = orders[0]
                page.goto("https://test.invalid/app/service-request/" + order["order"])

                def widget(key, v):
                    return f'<div class="frappe-control" data-fieldname="{key}"><div class="control-value">{v}</div></div>'

                content = (
                    widget("patient", order["patient"])
                    + widget("order_group", order["group"])
                    + widget("template_dn", order["test"])
                )
                page.set_content('<div class="form-layout">' + content + "</div>")
                self.assertNotIn("order", read()["fields"])
                page.set_content(
                    '<div class="page-head"><span>'
                    + order["order"]
                    + '</span></div><div class="form-layout">'
                    + content
                    + "</div>"
                )
                self.assertEqual(read()["fields"], order)
                page.add_style_tag(
                    content="[data-fieldname=patient]{opacity:0}[data-fieldname=order_group] .control-value{overflow:hidden;width:6px}"
                )
                self.assertEqual(read()["fields"], {k: order[k] for k in ("test", "order")})
                report = reports[0]
                page.goto("https://test.invalid/app/lab-test/M" + "1" * 16)
                content = "".join(
                    widget(k, report[n])
                    for k, n in (
                        ("patient", "patient"),
                        ("service_request", "order"),
                        ("template", "test"),
                        ("status", "status"),
                    )
                )
                page.set_content('<div class="form-layout">' + content + "</div>")
                self.assertEqual(read()["fields"], report)
                page.evaluate(
                    "document.body.insertAdjacentHTML('beforeend','<div class=modal>overlay</div>')"
                )
                self.assertIsNone(read())
            finally:
                browser.close()

    def test_sandbox_includes_frozen_observer_and_only_selected_task(self):
        from unittest.mock import patch

        from native_ext import lineage_marley as bridge
        from native_ext import pending_marley as reader
        from native_ext import pending_marley_worker as worker

        self.assertEqual(worker.data.events.GRANT, e.GRANT)
        self.assertEqual(worker.data.seed.MODELS, ("Service Request", "Lab Test"))
        with patch.object(bridge.ward, "_command", side_effect=lambda *a: ["--", "/ward_marley_worker.py"]):
            args = bridge._command(None, None, None, "pending")
            self.assertEqual(args[-1], "/pending_marley_worker.py")
            for name in (
                "lineage_marley_data",
                "lineage_marley_worker",
                "pending_marley_seed",
                "pending_events",
                "pending_marley_ui",
            ):
                self.assertIn("/" + name + ".py", args)
            self.assertFalse(any("reports_marley" in str(a) for a in args))
        o = reader.Reader(Path.cwd(), Path.cwd(), e.TASK, 1)
        self.assertEqual(o.roles, ("lab",))
        self.assertEqual(o.query, e.query(e.TASK, 1))
        self.assertEqual(o.instruction(), e.instruction(e.TASK, 1))

    def test_native_view_auditing_is_key_and_actor_limited(self):
        from native_ext import pending_marley_data as data

        o = data.base.Oracle.__new__(data.base.Oracle)
        o.actor = e.actor(e.TASK)
        o.all_keys = seed.seen_keys(e.TASK, readback(1)[0])
        for model, keys in o.all_keys.items():
            key = next(iter(keys))
            o.receipts = {(model, key): None}
            o.seen = lambda: {(model, key): json.dumps([o.actor])}
            self.assertTrue(o.seen_ok())
            o.seen = lambda: {(model, key): json.dumps(["other"])}
            self.assertFalse(o.seen_ok())
            o.receipts = {(model, "foreign"): None}
            o.seen = lambda: {(model, "foreign"): json.dumps([o.actor])}
            self.assertFalse(o.seen_ok())

    @unittest.skipUnless(os.environ.get("HISGYM_TEST_BROWSER") == "1", "opt-in Chromium")
    def test_only_auxiliary_status_dictionary_notices_can_be_closed(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()

                path = "/app/service-request/M" + "a" * 16
                page.route(
                    "https://example.test/**",
                    lambda r: r.fulfill(
                        content_type="text/html", body="<div class='form-layout'>current request</div>"
                    ),
                )
                page.goto("https://example.test" + path)

                def navigation(direction="next", url=path):
                    return page.evaluate(
                        "([s,p,d])=>new Function(s)('adjacent','order',p,d)", [self.ui._VIEW, url, direction]
                    )

                for way, char in (("next", "."), ("previous", ",")):
                    self.assertEqual(
                        navigation(way), {"action": {"type": "press", "key": "Control+Shift+" + char}}
                    )
                self.assertIsNone(navigation("other"))
                self.assertIsNone(navigation(url=path + "b"))
                page.set_content(
                    "<div class='form-layout'>current request</div><div class='modal'>forbidden</div>"
                )
                self.assertIsNone(navigation())
                page.set_content(
                    "<div class='form-layout'>current request</div><div class='page-head'>"
                    "<button title='Next Document' class='next-doc'>next</button></div>"
                )
                self.assertEqual(navigation()["action"]["type"], "click")

                def boundary(msg, match=path):
                    page.set_content(
                        "<div class='form-layout'>current request</div>"
                        "<div class='modal'><div class='modal-header'>Message"
                        "<button aria-label='Close'>×</button></div><div class='modal-body'>"
                        + msg
                        + "</div></div>"
                    )
                    return page.evaluate(
                        "([s,p])=>new Function(s)('reached','order',p,null)", [self.ui._VIEW, match]
                    )

                self.assertEqual(boundary("No further records")["boundary"]["type"], "click")
                self.assertIsNone(boundary("No further records", path + "b"))
                self.assertIsNone(boundary("No further records. Permission denied."))
                self.assertIsNone(boundary("Save or cancel?"))

                def try_close(msg, phase="list"):
                    page.set_content(
                        '<div class="modal"><div class="modal-header"><button aria-label="Close">X</button></div>'
                        + msg
                        + "</div>"
                    )
                    return page.evaluate(
                        "([s,phase])=>new Function(s)(phase,'order',null,null)", [self.ui._VIEW, phase]
                    )

                msg = "Not permitted for DocType Code Value"
                self.assertEqual(try_close(msg)["notice"]["type"], "click")
                self.assertIsNone(try_close(msg, "trace"))
                for denied in ("Service Request", "Patient", "Lab Test", "save", "write", "create"):
                    self.assertIsNone(try_close(msg + " " + denied))
                self.assertIsNone(try_close("You are not permitted for Service Request"))
            finally:
                browser.close()

    def test_native_form_walk_counts_distinct_documents_only(self):
        docs = example(1)[0]
        ui = self.ui
        paths = [ui.BASE["order"] + "/" + d["order"] for d in docs]
        for idx in range(4):
            desk = ui.Desk(None, e.query(e.TASK, 1))

            def adjacent(path, direction):
                p = paths.index(path) + (1 if direction == "next" else -1)
                yield {"action": {"type": "click", "x": 10, "y": 20}}
                return paths[p] if 0 <= p < len(paths) else None

            def field(kind, path, key):
                yield from ()
                return docs[paths.index(path)][key]

            desk.adjacent, desk.field = adjacent, field
            steps = desk.traverse(paths[idx])
            with self.assertRaises(StopIteration) as end:
                for _ in range(15):
                    next(steps)
            self.assertCountEqual(end.exception.value, docs)
        paths.pop()
        with self.assertRaisesRegex(ui.shared._Diagnostic, "incomplete_siblings_three"):
            list(desk.traverse(paths[1]))
