"""The public transport rehearsal has no HTTP, native adapters, tokens or private inputs."""

import hashlib
import json
import os
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from hisgym import api_frames, native_stages, recheck
from hisgym.rubric import fingerprint
from tools import native_traffic as audit


def put(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False))


def example(root, *, legacy=False, size=(640, 480), noise=0, files=None):
    stages = [dict(role="reader", instruction='核对 "当前记录"。')]
    if legacy:
        stages.append(dict(role="second", instruction="完成下一步。"))
    steps = []
    seal = []
    for k in range(3):
        folder = root / str(k)
        folder.mkdir()
        end = {}
        records = []
        for j, stage in enumerate(stages):
            put(folder / f"stage-{j:02}.json", stage)
            for i in range(11 if not j else 2):
                n = len(records)
                png = (
                    files[n % len(files)]
                    if files
                    else api_frames.image(size, "RGB" if n % 2 else "YGB", noise)
                )
                name = f"frame-{n:04}.png"
                (folder / name).write_bytes(png)
                sha = hashlib.sha256(png).hexdigest()
                r = dict(step=n, stage=j, role=stage["role"], screenshot=name, sha256=sha)
                if (j == 0 and i == 10) or (j == 1 and i == 1):
                    r.update(action=dict(type="finish"), answer="假" if k == 1 else "真")
                else:
                    r.update(action=dict(type="click", x=i, y=i + 1))
                records.append(r)
            terminal = f"terminal-{j:02}.png"
            (folder / terminal).write_bytes(png)
            end[terminal] = sha
        score = int(k != 1)
        put(
            folder / "episode.json",
            dict(
                steps=len(records),
                gui_actions=len(records) - len(stages),
                terminal_sha256=end,
                mode="reference",
                status="scored",
                negative_control=k == 1,
                cleanup_complete=True,
                initial_sha256="0" * 64,
                score=score,
            ),
        )
        put(folder / "verifier.json", dict(score=score))
        (folder / "steps.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
        steps.append(len(records))
        seal.append(recheck.seal(folder))
    spec = dict(
        initial="0" * 64,
        product="marley",
        selector="example",
        run="offline",
        family="legacy" if legacy else "masters",
        stage=fingerprint(stages[0]),
    )
    if not legacy:
        spec.update(seals=seal, steps=steps, gui_actions=[s - 1 for s in steps])
    return spec, (spec["initial"], tuple(fingerprint(s) for s in stages))


class WireVolumes(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()

    def collect(self, legacy=False):
        c, stages = example(self.root, legacy=legacy)
        with (
            patch.dict(native_stages.STAGES, {"example": stages}),
            patch("socket.socket", side_effect=AssertionError("No connection")),
            patch.dict(os.environ, {"HISGYM_API_KEY": "not-in-request"}),
        ):
            rows = [audit.replay(self.root / str(k), c, k) for k in range(3)]
            result = audit.aggregate([rows])
            total = audit.check_products({"marley": result}, {"example": c})
            self.assertEqual(total["verified"], 1)
            self.assertEqual(total["requests"], sum(q["steps"] for q in rows) * 16)
            self.assertNotIn("not-in-request", json.dumps(result))
            self.assertNotIn("reader", json.dumps(result))
            self.assertNotIn("当前记录", json.dumps(result, ensure_ascii=False))
            return result, c

    def test_both_formats_all_windows_and_full_history(self):
        result, c = self.collect()
        self.assertEqual(result["back_eight"], 9)
        self.assertEqual(result["identical_observations"], 1)
        self.assertEqual(result["gui"], dict(click=30))
        self.assertEqual([a["images"] for a in result["arms"][:4]], [33, 63, 90, 114])
        self.assertEqual(result["identical_gui"], 1)
        self.assertEqual(result["foil_same_gui"], 1)
        for key, value in (("images", 1), ("frames", True), ("guide", 0), ("format", "other")):
            bad = deepcopy(result)
            bad["arms"][0][key] = value
            with self.assertRaises(ValueError):
                audit.check_products({"marley": bad}, {"example": c})
        for patcher in (
            lambda d: d["arms"][0]["bytes"].update(total=1),
            lambda d: d["arms"][4]["bytes"].update(maximum=10000),
            lambda d: d.update(controls=1),
            lambda d: d.update(gui=dict(type=True)),
            lambda d: d.update(identical_gui=2),
            lambda d: d["steps"]["positive"].update(p95=1),
        ):
            bad = deepcopy(result)
            patcher(bad)
            with self.assertRaises(ValueError):
                audit.check_products({"marley": bad}, {"example": c})

    def test_no_image_or_action_passes_to_next_role(self):
        result, _ = self.collect(legacy=True)
        self.assertEqual(result["role_entries"], 6)
        self.assertEqual(result["arms"][1]["images"], 72)
        self.assertEqual(result["arms"][3]["images"], 123)
        self.assertEqual(result["back_eight"], 9)

    def test_refuse_unregistered_actions_and_broken_receipts(self):
        c, _ = example(self.root)
        f = self.root / "0"
        path = f / "steps.jsonl"
        original = path.read_bytes()
        for key, value in (
            ("step", False),
            ("role", "nobody"),
            ("screenshot", "../frame.png"),
            ("action", dict(type="click", x=9000, y=320)),
            ("answer", "unexpected"),
            ("action", dict(type="click", x=False, y=3)),
            ("stage", 1),
        ):
            lines = original.splitlines()
            lines[0] = json.dumps({**json.loads(lines[0]), key: value}).encode()
            path.write_bytes(b"\n".join(lines))
            c["seals"][0] = recheck.seal(f)
            with self.assertRaises(ValueError):
                audit.replay(f, c, 0)
        path.write_bytes(original)
        with self.assertRaises(ValueError):
            audit.replay(f, c, 0)
        c["seals"][0] = recheck.seal(f)
        put(f / "verifier.json", dict(score=0))
        c["seals"][0] = recheck.seal(f)
        with self.assertRaises(ValueError):
            audit.replay(f, c, 0)
        with self.assertRaises(ValueError):
            audit.replay(f, c, 1)

    def test_missing_and_rewritten_handoffs(self):
        c, _ = example(self.root)
        f = self.root / "1"
        put(f / "stage-00.json", dict(role="reader", instruction="different"))
        c["seals"][1] = recheck.seal(f)
        with self.assertRaises(ValueError):
            audit.replay(f, c, 1)
        (f / "steps.jsonl").unlink()
        (f / "steps.jsonl").symlink_to(self.root / "2" / "steps.jsonl")
        with self.assertRaises(ValueError):
            audit.replay(f, c, 1)

    def test_wrong_image_or_protected_reply_does_not_advance(self):
        c, _ = example(self.root)
        from hisgym import vision

        old = vision.payload
        for field in ("frames", "stale", "role", "step", "history", "speaker"):

            def change(cfg, msg, frames):
                if field == "frames":
                    frames = frames + frames
                if field == "stale":
                    frames = frames[::-1]
                if field in ("step", "history", "role"):
                    msg = {**msg, field: None}
                data = old(cfg, msg, frames)
                if field == "speaker" and "messages" in data:
                    data["messages"][0]["role"] = "system"
                return data

            with patch.object(vision, "payload", change), self.assertRaises(ValueError):
                audit.replay(self.root / "0", c, 0)

    def test_distribution_rounding(self):
        for n in range(1, 111):
            v = [2 * i + 1 for i in range(n)]
            audit._quartiles(audit._dist(v), n, 1000)


class ArchiveLookup(unittest.TestCase):
    def test_strict_lookup_of_three_directory_formats(self):
        import shutil
        from types import SimpleNamespace

        from tools import archived_actions as op

        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        top = Path(home.name).resolve()
        store = SimpleNamespace(
            LOCAL=top / "local",
            ARCHIVE=top / "source",
            _run_path=lambda base, key: base / key,
            _private=lambda *a, **kw: None,
            _inventory=lambda root: {"tree_sha256": "f" * 64},
        )
        run = "23232323-dead-beef-babe-232323232323"
        folder = store.ARCHIVE / run
        folder.mkdir(parents=True)
        c = dict(selector="row", run=run, commit="e" * 40, family="agenda")
        with self.assertRaises(FileNotFoundError):
            op._locations(store, c, {})
        put(folder / "plan.json", dict(selectors=["other", "row"], commit=c["commit"]))
        self.assertEqual(op._locations(store, c, {}), [folder / f"case-01/trial-{i}" for i in range(3)])
        c["family"] = "index"
        put(folder / "plan.json", dict(names=["row", "other"], commit=c["commit"]))
        self.assertEqual(op._locations(store, c, {}), [folder / f"case-000/stage-{i}" for i in range(3)])
        put(folder / "plan.json", dict(names=["row", "row"], commit=c["commit"]))
        with self.assertRaises(ValueError):
            op._locations(store, c, {})
        c.update(family="legacy", reference_tree_sha256="e" * 64, selector="row:old")
        with self.assertRaises(ValueError):
            op._locations(store, c, {})
        c["reference_tree_sha256"] = "f" * 64
        self.assertEqual(op._locations(store, c, {}), [folder / f"row--old-0{i + 1}" for i in range(3)])
        shutil.move(str(store.ARCHIVE), str(store.LOCAL))
        self.assertEqual(op._locations(store, c, {})[0], store.LOCAL / run / "row--old-01")
        c["run"] = "../another"
        with self.assertRaises(ValueError):
            op._locations(store, c, {})

    def test_bad_or_missing_evidence_is_counted_without_private_details(self):
        from tools import archived_actions as op

        ready = dict(selector="task", family="index", product="marley")
        with (
            patch.object(op, "_locations", side_effect=PermissionError("private info")),
            patch.object(op, "_progress"),
        ):
            products, errors = op.evaluate(None, {"task": ready}, ["task"])
        self.assertEqual(products, {})
        self.assertEqual(audit.total(products, 1)["missing"], 1)
        self.assertEqual(errors[0]["error"], "PermissionError")
        self.assertNotIn("private info", str(errors))

    def test_denied_network_paths_and_project_scope(self):
        from tools import archived_actions as op

        for name in ("socket.getaddrinfo", "socket.connect", "subprocess.Popen"):
            with self.assertRaises(RuntimeError):
                op._no_network(name, [])
        op._no_network("open", [])
        c = dict(family="legacy", run="legacy-1", product="openhospital")
        inventory = dict(a=c, b=c, c=dict(c, run="legacy-2"), d=dict(c, family="charts"))
        self.assertEqual(audit.selected(inventory, "all"), ["a", "b", "c", "d"])
        self.assertEqual(audit.selected(inventory, "sample"), ["a", "c", "d"])
        with self.assertRaises(ValueError):
            audit.selected(inventory, "some")


class PublicProjection(unittest.TestCase):
    def setUp(self):
        from tools import verify_traffic as v

        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        c, _ = example(self.root)
        self.cases = {"example": c}
        self.v = v
        self.run = "00112233-4455-6677-abcd-001122334455"
        data = audit.aggregate([[audit.replay(self.root / str(i), c, i) for i in range(3)]])
        self.cfg = dict(
            schema=audit.SCHEMA,
            mode="all",
            source="a" * 40,
            scripts={n: v.digest(v.ROOT / n) for n in v.FILES},
            registry=v.qualification.PIN,
            inputs="b" * 64,
            roster=fingerprint(list(self.cases)),
            planned=1,
            arms=16,
        )
        self.products = {"marley": data}
        self.issues = []
        self.summary = audit.total(self.products, 1)
        for name, mock in (
            ("inventory", v.qualification),
            ("_inputs", v.study_plan),
            ("complete", audit),
            ("_cases", v),
        ):
            bound = patch.object(
                mock, name, return_value=self.cfg["inputs"] if name == "_inputs" else self.cases
            )
            bound.start()
            self.addCleanup(bound.stop)

    def _extract(self):
        v = self.v
        obj = dict(config=self.cfg, issues=self.issues, products=self.products, summary=self.summary)
        events = [("TRACE_CONFIG", self.cfg)]
        for product, r in self.products.items():
            events.append(
                ("TRACE_PRODUCT", dict(product=product, **{k: x for k, x in r.items() if k != "arms"}))
            )
            events.extend(("TRACE_VARIANT", dict(product=product, **z)) for z in r["arms"])
        events.extend(("TRACE_ISSUE", z) for z in self.issues)
        events.extend(
            [
                ("TRACE_SUMMARY", dict(self.summary, sha256=fingerprint(obj))),
                ("BENCHMARK_STORAGE", v._archive(obj)),
            ]
        )
        raw = "".join(label + " " + json.dumps(o, sort_keys=True) + "\n" for label, o in events).encode()
        return v.reconstruct(self.run, raw, v._digest(raw))

    def test_reproduce_aggregate_and_reject_omissions(self):
        v = self.v
        proof = self._extract()
        self.assertEqual(v.validate(proof, current=True), self.summary)
        for change in (
            lambda d: d["archive"].update(bytes=4),
            lambda d: d["config"].update(inputs="c" * 64),
            lambda d: d.update(issues=[{"error": "other"}]),
            lambda d: d["members"].pop(),
            lambda d: d["summary"].update(model_requests=1),
            lambda d: d["products"]["marley"]["arms"].pop(),
        ):
            w = deepcopy(proof)
            change(w)
            with self.assertRaises(ValueError):
                v.validate(w, current=True)
        f = self.root / "series"
        f.mkdir()
        put(f / (self.run + ".json"), proof)
        pins = self.root / "pins.json"
        p = {self.run: dict(full=True, log=proof["log_sha256"], proof=fingerprint(proof))}
        put(pins, p)
        self.assertEqual(v.collection(f, pins=pins), (proof, []))
        p[self.run]["full"] = False
        put(pins, p)
        with self.assertRaises(ValueError):
            v.collection(f, pins=pins)

    def test_unreadable_candidate_stays_in_the_denominator(self):
        self.products = {}
        self.issues = [dict(selector="example", error="ValueError", trial=1, location="native_traffic:1")]
        self.summary = audit.total({}, 1)
        proof = self._extract()
        self.assertEqual(self.v.validate(proof)["missing"], 1)
        with self.assertRaises(ValueError):
            self.v.validate(proof, current=True)
        self.issues[0]["location"] = "private-path"
        with self.assertRaises(ValueError):
            self._extract()


class DatedSample(unittest.TestCase):
    def test_historical_display_only_satisfies_the_exact_earlier_sampling_roster(self):
        from copy import deepcopy

        from tools import verify_traffic as v

        cfg = dict(mode="sample", registry="f5e0f86e27f389cad722839edf59b1411707ebadbebd2394d812774888902356")
        now = v.qualification.inventory()
        before = deepcopy(now)
        snapshot = v._historical_members(now, cfg, current=False)
        key = "index:marley-p01-c04"
        self.assertEqual([k for k in snapshot if snapshot[k] != now[k]], [key])
        self.assertEqual(snapshot[key]["run"], "4878a9e5-6c1a-4b5e-a0b7-13ddbba1d7a4")
        self.assertEqual(
            fingerprint(snapshot[key]), "946cee710481aea57d1f7b85b9fc7f1f130b9c1ca75a92d475d67cb22ac9eae3"
        )
        self.assertEqual(now, before)
        for mode, registry, current in (
            ("sample", cfg["registry"], True),
            ("all", cfg["registry"], False),
            ("sample", v.qualification.PIN, False),
        ):
            self.assertIs(
                v._historical_members(now, dict(mode=mode, registry=registry), current=current), now
            )
        now[key]["points"] = [100, 1, 100]
        with self.assertRaises(ValueError):
            v._historical_members(now, cfg, current=False)
        data = v.qualification.evidence()
        held = next(x for x in data["withheld"] if x["reason"] == "earlier_user_date_display")
        held["initial"] = "0" * 64
        with patch.object(v.qualification, "evidence", return_value=data), self.assertRaises(ValueError):
            v._historical_members(before, cfg, current=False)
