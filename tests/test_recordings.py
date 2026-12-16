"""Original records only. The source identifiers and records in these tests are invented."""

import json
import struct
import unittest
from copy import deepcopy
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from hisgym.rubric import fingerprint
from native_ext import entry_environment as env
from native_ext import entry_notes as worker
from native_ext import profile_material as pm
from native_ext import recordings as rec


def synthetic(p, i):
    site = f"H30-{p.upper()}-P{i:02d}"
    return env.Instance(
        p,
        i,
        site,
        site + "-demo-only",
        "a" * 64,
        "b" * 64,
        "c" * 64,
        Path("unused"),
        dict(patient_id="dummy", practitioner="example", source_encounter="visit-91", note_text="演练。"),
    )


class Inputs(unittest.TestCase):
    def test_selectors(self):
        for p in pm.TASKS:
            for i in rec.SOURCES[p]:
                if i < 2:
                    continue
                self.assertEqual(rec.parse(rec.selector(i, p)), (i, p))
                self.assertEqual(len(rec.SOURCES[p][i]), 4)
                self.assertTrue(all(len(x) == 64 for x in rec.SOURCES[p][i]))
        for bad in (
            "recordings:marley-p01",
            "recordings:openhospital-p07",
            "recordings:marley-p2",
            "recordings:gnuhealth-p02",
            "recordings:marley-p02\n",
        ):
            with self.assertRaises(ValueError):
                rec.parse(bad)

    def test_namespaces(self):
        for i in range(2, 7):
            item = synthetic(pm.M, i)
            arg = dict(
                profile=i, source=item.source, baseline="e" * 64, card=item.card_sha, cold=item.cold_sha
            )
            m = SimpleNamespace(_require=rec.require)
            worker.bind(m, arg)
            self.assertEqual(m.ACTOR, item.actor())
            self.assertEqual(m.HOSPITAL, item.hospital)
            self.assertEqual(item.note()["reference_name"], "visit-91")
            for k, v in (
                ("profile", 1),
                ("profile", False),
                ("source", "H30-MARLEY-P01-demo"),
                ("cold", "xyz"),
                ("login", True),
            ):
                with self.assertRaises(ValueError):
                    worker.bind(m, dict(arg, **{k: v}))


@unittest.skipUnless(find_spec("pilot"), "needs original pilot sources")
class Verification(unittest.TestCase):
    def test_p01_unchanged(self):
        from pilot import openhospital_lab as lab

        item = env.Instance(
            pm.O,
            1,
            "H30-OPENHOSPITAL-P01",
            lab.SOURCE.split("/")[1],
            lab.CARD,
            lab.DUMP,
            "",
            Path("none"),
            {},
        )
        self.assertEqual(env.witness(item, lab.ORIGINAL)[0], lab.Adapter.initial_pin())
        for i in range(2, 7):
            temp = synthetic(pm.O, i)
            module = env.lab_module(temp, "e" * 64)
            self.assertNotEqual(module.Adapter.initial_pin(), lab.Adapter.initial_pin())
            self.assertEqual(module.Adapter.derivation, "unchanged")
            self.assertEqual(module.Adapter.source_case_id, "h30/" + temp.source)
            self.assertIsNot(module.Adapter, lab.Adapter)
            self.assertNotEqual(module.SOURCE, lab.SOURCE)
            self.assertEqual(lab.Adapter.fixture_sha, item.cold_sha)

    def build(self, p, i, negative=False):
        from pilot import marley_note, openhospital

        item = synthetic(p, i)
        baseline = "d" * 64
        initial, witness = env.witness(item, baseline)
        name = rec.selector(i, p)
        meta = rec.metadata(name, "3" * 64)
        meta.update(initial_sha256=initial, baseline=baseline, witness=witness)
        answers = {rec.ROLE[p]: ""}
        source = "h30/" + item.source
        flags = dict(
            independent_native_sql=True, source_card_sha256=item.card_sha, source_fixture_sha256=item.cold_sha
        )
        if p == pm.M:
            reason = "different_note_committed" if negative else "source_note_committed"
            flags.update(
                role_verified=True,
                one_note_created=True,
                note_saved_by_role=True,
                source_encounter_and_patient=True,
                protected_business_state_preserved=True,
                staged_cjk_font_sha256=marley_note.CJK_FONT_SHA,
            )
        else:
            reason = "result or protected state differs" if negative else "correct result committed"
            flags.update(
                source_case_id=source,
                derivation="unchanged",
                staged_cjk_font_sha256=openhospital.CJK_FONT_SHA,
                native_tables_checked=64,
                initial_sha256=initial,
                derived_projection_sha256=baseline,
                source_projection_sha256=baseline,
                committed_wrong_patient=False,
                collateral_tables=[],
                staff_role_verified=True,
                restricted_grants=True,
                one_new_row=True,
                target_patient=True,
                patient_consistent=True,
                exam_exact=True,
                material_exact=True,
                completed_outpatient_result=True,
                value_exact=not negative,
                time_exact=True,
                audit_actor_matches=True,
                no_unrequested_annotation=True,
                other_session_audit_rows_unchanged=True,
                protected_state_intact=True,
                committed_wrong_value=negative,
                correct=not negative,
                checks=dict(criterion_1=True, criterion_2=not negative, criterion_3=True, criterion_4=True),
            )
            source += "-gui-value-v1"
        row = dict(
            score=int(not negative),
            reason=reason,
            integrity=flags,
            source_case=source,
            provenance=meta,
            answers_sha256=fingerprint(answers),
        )
        row["model_rubric"] = rec._points(p, answers, row)
        return row, answers, meta

    def cases(self):
        for p in pm.TASKS:
            for i in rec.SOURCES[p]:
                if i > 1:
                    yield p, i

    def test_controls(self):
        for p, i in self.cases():
            for negative in (True, False):
                r, a, m = self.build(p, i, negative)
                rec._verify_native(p, r, a, m, True, negative)
                rec._verify_native(p, r, a, m, False, False)
                self.assertEqual(r["model_rubric"]["adjusted_points"], rec.FOILS[p] if negative else 100)
                with self.assertRaises(ValueError):
                    rec._verify_native(p, r, a, m, True, not negative)
                for k, v in r["integrity"].items():
                    if type(v) is not bool:
                        continue
                    if p == pm.O and k == "committed_wrong_patient":
                        continue
                    changed = deepcopy(r)
                    changed["integrity"][k] = not v
                    with self.subTest(product=p, key=k), self.assertRaises(ValueError):
                        rec._verify_native(p, changed, a, m, True, negative)
                for k in ("source_card_sha256", "source_fixture_sha256", "staged_cjk_font_sha256"):
                    bad = deepcopy(r)
                    bad["integrity"][k] = "0" * 64
                    with self.assertRaises(ValueError):
                        rec._verify_native(p, bad, a, m, True, negative)

    def test_receipt_and_trace(self):
        for p, i in self.cases():
            r, a, m = self.build(p, i, True)
            with (
                TemporaryDirectory() as d,
                patch.object(rec, "bootstrap", return_value=m["adapter_sha256"]),
                patch.object(rec, "metadata", return_value=m),
            ):
                folder = Path(d)
                png = b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", 80, 60)
                checksum = sha256(png).hexdigest()
                (folder / "terminal-00.png").write_bytes(png)
                (folder / "stage-00.json").write_text(
                    json.dumps(dict(role=rec.ROLE[p], instruction="Synthetic"))
                )
                steps = []
                for s, act in enumerate([dict(type="click", x=20, y=20), dict(type="finish")]):
                    frame = f"frame-{s:04d}.png"
                    (folder / frame).write_bytes(png)
                    steps.append(
                        dict(stage=0, step=s, screenshot=frame, role=rec.ROLE[p], sha256=checksum, action=act)
                    )
                steps[-1]["answer"] = ""
                (folder / "steps.jsonl").write_text("\n".join(map(json.dumps, steps)))
                (folder / "verifier.json").write_text(json.dumps(r))
                report = dict(
                    mode="reference",
                    negative_control=True,
                    case_id=m["selector"],
                    cleanup_complete=True,
                    status="scored",
                    gui_actions=1,
                    steps=2,
                    initial_sha256=m["initial_sha256"],
                    score=0,
                    terminal_sha256={"terminal-00.png": checksum},
                )
                (folder / "episode.json").write_text(json.dumps(report))
                self.assertEqual(rec.receipt(folder, report, m["selector"], reference=True, negative=True), r)
                (folder / "frame-0001.png").write_bytes(png + b"x")
                with self.assertRaises(ValueError):
                    rec.receipt(folder, report, m["selector"], reference=True, negative=True)


@unittest.skipUnless(find_spec("pilot"), "needs original pilot sources")
class Materials(unittest.TestCase):
    def test_rebind_within_profile_only(self):
        demo = synthetic(pm.M, 3)
        h, k = demo.hospital, demo.source
        raw = b"\x1f\x8bSynthetic header check only"
        file_sha = sha256(raw).hexdigest()
        blob = json.dumps(
            dict(
                task_id=k,
                hospital_id=h,
                learner_input=dict(public_instruction=dict(given=demo.given)),
                api_workflow=dict(
                    steps=[dict(method="POST", path="/api/resource/Clinical%20Note", body=demo.note())]
                ),
            )
        ).encode()
        mapping = dict(source_card="h30/" + k, instance_key="h30/" + k, source_line=1)
        lines = [blob]
        sources = ({(pm.M, 3): (mapping, file_sha, {})}, {pm.M: (sha256(blob).hexdigest(), lines)})
        with TemporaryDirectory() as tmp:
            base = Path(tmp) / "project"
            fixtures = base.parent / "yangwang" / pm.FROZEN / "runtime/marley-w5/operator-private/fixtures"

            def path(site, group):
                out = fixtures / site / group / "native.sql.gz"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(raw)
                return out

            path("H30-MARLEY-P01", "g03-demo")
            self.assertIsNone(pm.match(base, pm.M, 3, sources)[2])
            good = path(h, "g13-other")
            _, stamp, found, _ = pm.match(base, pm.M, 3, sources)
            self.assertEqual(found, good)
            self.assertEqual(env.original(base, pm.M, 3, stamp, sources).note(), demo.note())
            with self.assertRaises(ValueError):
                env.original(base, pm.M, 3, "1" * 64, sources)
            second = path(h, "g35-copy")
            with self.assertRaises(ValueError):
                env.original(base, pm.M, 3, stamp, sources)
            second.write_bytes(b"other exercise")
            lines.append(blob)
            with self.assertRaises(ValueError):
                pm.match(base, pm.M, 3, sources)
            lines.pop()
            good.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                env.original(base, pm.M, 3, stamp, sources)
