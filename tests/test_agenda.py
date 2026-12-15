"""Synthetic only. No database, GUI process, model, service or private fixture."""
from copy import deepcopy
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from native_ext import agenda as a


def pair_fixture(p):
    actors = {"front": "desk-test", "doctor": "witness-test"}
    cards, mapping = [], []
    for op in a.TASKS:
        dual = op == "check-in"
        identifier = a._key(p, op)
        prompt = "患者 81 前单 82 为 no_show，复诊预约 83 待签到。" if dual else "患者 81 未到。"
        steps = []
        for role in a.ROLES[op]:
            methods = ["common.db.login", "model.res.user.get_preferences"]
            if role == "front":
                methods.append(a.MODEL + ("check_in" if dual else "miss_out"))
            methods += [a.MODEL+"read", "common.db.logout"]
            for method in methods:
                steps.append(dict(role=role, account=actors[role], rpc_method=method,
                                  params=[[83 if dual else 82], {}]))
        cards.append(dict(task_id=identifier, site=a.PROFILES[p-1], learner_input=dict(initial_state=prompt),
                          api_workflow=dict(steps=steps)))
        mapping.append(dict(instance_key="dx24/"+identifier, source_card="dx24/"+identifier,
                            hospital_key=a.site("gnuhealth", p), task_id=a.TASKS[op],
                            source_line=len(cards), native_three_way_pass=True))
    return cards, mapping, actors


def encoded(records):
    return [json.dumps(r).encode() for r in records]


def start(dual):
    return dict(target=dict(id=83 if dual else 82, patient=81, state="confirmed", checked_in_date=None),
                prior=dict(id=82 if dual else 83, patient=81, state="no_show" if dual else "confirmed"),
                protected="p", appointments="a", patients="b", evaluations="c")


BEGIN = "2040-01-01 00:00:00"
END = "2040-01-01 01:00:00"


def example(op="check-in", negative=False):
    dual = op == "check-in"
    initial = start(dual)
    final = deepcopy(initial)
    action = "check_in" if dual != negative else "miss_out"
    state = a.STATES[action]
    final["target"].update(write_uid=3, state=state, checked_in_date=BEGIN if state == "checked_in" else None)
    adapter = SimpleNamespace(roles=a.ROLES[op], initial=initial, handoff=deepcopy(final), patient=81,
                              target=initial["target"]["id"], users={"front": 3, "doctor": 4},
                              front_started=BEGIN, task=a.TASKS[op])
    events = [dict(operation=action, uid=3, session="b"*64),
              dict(operation="read", state=state, uid=3, session="b"*64)]
    answers = {"front": ""}
    if dual:
        events.append(dict(operation="read", state=state, uid=4, session="c"*64))
        answers["doctor"] = "预约83 | 患者81 | " + ("No show" if negative else "Checked in")
    return adapter, final, events, answers, END


class AgendaTests(unittest.TestCase):
    def test_grid(self):
        names = {a.selector(p, op) for p in range(2, 7) for op in a.TASKS}
        self.assertEqual(len(names), 10)
        for name in names:
            p, op = a.parse(name)
            self.assertEqual(a.selector(p, op), name)
            self.assertEqual(a._identity(name)["task"], a.TASKS[op])
        for p in (False, 1, 7, 2.0):
            with self.assertRaises(ValueError):
                a.selector(p, "check-in")
        for text in ("gnuhealth", "agenda:gnuhealth-p02-confirm", "agenda:gnuhealth-p03-no-show "):
            with self.assertRaises(ValueError):
                a.parse(text)

    def test_site_bindings(self):
        for p in range(2, 7):
            cards, mapping, actors = pair_fixture(p)
            pair = a._pair(p, encoded(cards), mapping, actors)
            self.assertEqual((pair.patient, pair.prior, pair.followup), (81, 82, 83))
            self.assertNotIn("81", repr(pair).split(" at ")[0])

    def test_reject_changes(self):
        for patcher in (
            lambda c, m: m.append(m[0]),
            lambda c, m: m[0].update(source_line=2),
            lambda c, m: m[1].update(native_three_way_pass=1),
            lambda c, m: m[0].update(task_id=m[1]["task_id"]),
            lambda c, m: c[1].update(site="com"),
            lambda c, m: c[1]["learner_input"].update(initial_state="患者 80 未到"),
            lambda c, m: c[0]["learner_input"].update(initial_state="患者 81 前单 80 为 no_show，复诊预约 83"),
            lambda c, m: c[0]["api_workflow"]["steps"][-2].update(account="desk-test"),
            lambda c, m: c[1]["api_workflow"]["steps"][2].update(rpc_method=a.MODEL+"check_in"),
            lambda c, m: c[1]["api_workflow"]["steps"][3].update(params=[[83]]),
            lambda c, m: c[1]["api_workflow"]["steps"].pop(3),
        ):
            cards, mapping, actors = pair_fixture(2)
            patcher(cards, mapping)
            with self.assertRaises(ValueError):
                a._pair(2, encoded(cards), mapping, actors)

    def test_sealed_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cards, mapping, actors = pair_fixture(6)
            file = root / "benchmarks" / a.CARDS
            file.parent.mkdir(parents=True)
            file.write_bytes(b"\n".join(encoded(cards)))
            release = root / "benchmarks" / a.RELEASE
            origin = release / a.MAPPING
            origin.parent.mkdir(parents=True)
            origin.write_bytes(b"\n".join(encoded(mapping)))
            manifest = release / "SHA256SUMS"
            manifest.write_text(a.digest(origin) + "  " + a.MAPPING + "\n")
            with patch.object(a, "MANIFEST", a.digest(manifest)), patch.object(a, "CARD_SHA", a.digest(file)):
                self.assertEqual(a._source(root, 6, actors).prior, 82)
                for piece in (file, manifest, origin):
                    old = piece.read_bytes()
                    piece.write_bytes(old + b" ")
                    with self.assertRaises(ValueError):
                        a._source(root, 6, actors)
                    piece.write_bytes(old)

    def test_exact_reset_only(self):
        for dual in (True, False):
            after = dict(start(dual), reset_guard="g")
            before = deepcopy(after)
            before["target"].update(checked_in_date=BEGIN, state="checked_in")
            if dual:
                before["prior"]["state"] = "confirmed"
            args = (after["target"]["id"], 81, after["prior"]["id"], dual)
            a._reset_check(before, after, *args)
            for field in ("reset_guard", "patients", "evaluations", "target", "prior"):
                changed = deepcopy(after)
                if field in {"target", "prior"}:
                    changed[field]["patient"] = 82
                else:
                    changed[field] += "x"
                with self.assertRaises(ValueError):
                    a._reset_check(before, changed, *args)

    def test_opposite_requires_proof(self):
        for op in a.TASKS:
            for negative in (False, True):
                args = example(op, negative)
                result = a._evaluate(*args)
                self.assertEqual(result["score"], int(not negative))
                self.assertEqual(result["model_rubric"]["adjusted_points"], 35 if negative else 100)
                self.assertTrue(all(result["integrity"].values()))
                for idx in range(len(args[2])):
                    altered = deepcopy(args)
                    altered[2].pop(idx)
                    failed = a._evaluate(*altered)
                    self.assertFalse(all(failed["integrity"].values()))
                    self.assertEqual(failed["score"], 0)

    def test_witness_chain(self):
        for modify in (
            lambda s, f, e, t: e.insert(1, e[0]),
            lambda s, f, e, t: e[0].update(uid=4),
            lambda s, f, e, t: e[1].update(session="a"*64),
            lambda s, f, e, t: e[2].update(session="b"*64),
            lambda s, f, e, t: e[2].update(state="no_show"),
            lambda s, f, e, t: e.reverse(),
            lambda s, f, e, t: t.update(doctor=t["doctor"]+" extra"),
            lambda s, f, e, t: t.update(doctor=t["doctor"].replace("83", "82")),
            lambda s, f, e, t: f.update(protected="changed"),
            lambda s, f, e, t: s.handoff["target"].update(write_uid=4),
            lambda s, f, e, t: s.handoff["target"].update(checked_in_date="2041-01-01"),
        ):
            args = example()
            modify(*args[:4])
            self.assertEqual(a._evaluate(*args)["score"], 0)

    def test_no_show_mutations(self):
        for modify in (
            lambda f: f["target"].update(id=83),
            lambda f: f["target"].update(checked_in_date=BEGIN),
            lambda f: f.update(protected="different"),
            lambda f: f.update(patients="different"),
            lambda f: f.update(evaluations="different"),
            lambda f: f["prior"].update(state="other"),
        ):
            args = example("no-show")
            modify(args[1])
            self.assertEqual(a._evaluate(*args)["score"], 0)


@unittest.skipUnless(a.find_spec("pilot"), "Needs the pinned operator bootstrap")
class RunnerTests(unittest.TestCase):
    def test_scoped_restore(self):
        gh, reader, _, _ = a._bootstrap()
        for op in a.TASKS:
            dual = op == "check-in"
            factory = a.factory(a.selector(3, op))
            pair = a._Pair(81, 82, 83, "a"*64)
            with TemporaryDirectory() as tmp, patch.object(a, "_source", return_value=pair), \
                    patch.object(gh, "_cached_runtime"), patch.object(gh, "_browser_runtime", return_value=(0, 1)), \
                    patch.object(a, "_serve") as serve, patch.object(reader, "_restore") as restore:
                work = Path(tmp) / "work"
                work.mkdir(mode=0o700)
                station = factory(Path(tmp), work)
                driver = station._driver
                driver._assign = Mock()
                initial = start(dual)
                before = deepcopy(initial)
                before["target"].update(state="checked_in", checked_in_date=BEGIN)
                if dual:
                    before["prior"]["state"] = "other"
                values = [json.dumps(before), "b"*32, "2", "", "", "3", "4", json.dumps(initial), "b"*32]
                fingerprints = []
                try:
                    for _ in range(2):
                        driver._sql = Mock(side_effect=values)
                        station.reset()
                        fingerprints.append(station.fingerprint())
                        sql = driver._sql.call_args_list[3].args[0]
                        expected = ("UPDATE gnuhealth_appointment SET state='no_show' WHERE id=82; "
                                    if dual else "")
                        self.assertEqual(sql, expected + "UPDATE gnuhealth_appointment SET state='confirmed', "
                                         f"checked_in_date=NULL WHERE id={83 if dual else 82};")
                    self.assertEqual(fingerprints[0], fingerprints[1])
                    self.assertEqual((serve.call_count, restore.call_count), (2, 2))
                    driver._sql = Mock(side_effect=values[:-1]+["c"*32])
                    with self.assertRaisesRegex(ValueError, "agenda_reset_scope"):
                        station.reset()
                    self.assertEqual(serve.call_count, 2)
                finally:
                    station.close()
                self.assertFalse(driver.service.exists())
                self.assertEqual(work.stat().st_mode & 0o777, 0o700)

    def test_modes(self):
        for p in range(2, 7):
            for op in a.TASKS:
                for ref in (True, False):
                    station = a.factory(a.selector(p, op), ref)(Path(), Path())
                    self.assertEqual(station.roles, a.ROLES[op])
                    self.assertEqual(hasattr(station, "reference"), ref)
                    self.assertEqual(station._driver.dump.name, a.PROFILES[p-1]+".dump")
                    station.close()

    def simulate(self, folder, op, ref, negative):
        """Run the runner on a RAM double. No actual reset, enter, screenshot or action."""
        from pilot import runner
        name = a.selector(2, op)
        factory = a.factory(name, ref)
        state, final, events, answers, end = example(op, negative)
        station = factory(folder, folder)
        d = station._driver
        d.__dict__.update(vars(state))
        d.start, d.handoff_time = "e"*64, end
        d._snapshot, d._sql = Mock(return_value=final), Mock(return_value=end)
        d.audit = Mock()
        d.audit.read_bytes.return_value = b"\n".join(encoded(events))
        d.prompts = {r: d.instruction(r) for r in station.roles}
        d.provenance = dict(a._identity(name), adapter_sha256=a._bootstrap()[-1],
                            snapshot_sha256=d.pin, cards_sha256="d"*64)
        d.gui = Mock()
        d.gui.click_on.return_value = {"type":"click","x":0,"y":0}
        d.gui.visible.return_value = False
        station.enter = lambda role: setattr(d, "role", role)
        station.reset, station.close, station.act = Mock(), Mock(), Mock()
        station.observe = lambda: b"\x89PNG\r\n\x1a\n"+bytes(4)+b"IHDR"+struct.pack(">II", 10, 10)
        fake = Mock(return_value=station)
        fake.roles, fake.case_id = station.roles, station.case_id
        policy = None
        if not ref:
            policy = Mock(last_usage={})
            policy.choose.side_effect = lambda r, *_: {"type":"finish","answer":answers[r]}
        out = folder / "synthetic"
        report = runner.run_episode(fake, folder, folder/"work", out, max_steps=40, time_limit=10,
                                    reference=ref, negative=negative, policy=policy)
        receipt = a.receipt(out, report, name, reference=ref, negative=negative)
        self.assertEqual(receipt["score"], int(not negative))
        if ref:
            self.assertGreater(report["gui_actions"], 0)
        else:
            self.assertEqual(report["gui_actions"], 0)
        return out, report, name

    def test_synthetic_traces(self):
        for op in a.TASKS:
            for ref, negative in ((True, True), (True, False), (False, False)):
                with TemporaryDirectory() as tmp:
                    self.simulate(Path(tmp), op, ref, negative)

    def test_receipt_mismatch(self):
        with TemporaryDirectory() as tmp:
            out, report, name = self.simulate(Path(tmp), "check-in", True, True)
            for file in ("terminal-01.png", "frame-0001.png", "stage-01.json", "steps.jsonl",
                         "verifier.json", "episode.json"):
                target = out / file
                original = target.read_bytes()
                target.write_bytes(original+b"x")
                with self.assertRaises(ValueError):
                    a.receipt(out, report, name, reference=True, negative=True)
                target.write_bytes(original)
            record = a.decode((out/"verifier.json").read_bytes())
            record["integrity"]["doctor_distinct_native_read"] = False
            (out/"verifier.json").write_text(json.dumps(record))
            with self.assertRaises(ValueError):
                a.receipt(out, report, name, reference=True, negative=True)
