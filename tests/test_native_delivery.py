"""Test the end-to-end checks without loading native adapters or model services."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from hisgym import operator_kit, qualification, study_plan
from hisgym.bundle import digest
from hisgym.rubric import fingerprint
from tools import native_delivery as exercise
from tools import verify_delivery as proof


class Coverage(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = qualification.inventory()
        cls.inputs = study_plan._inputs("native-all")

    def record(self, names):
        cfg = dict(
            schema=exercise.SCHEMA,
            source="0" * 40,
            kit=operator_kit.PIN,
            registry=qualification.PIN,
            inputs=self.inputs,
            window=exercise.WINDOW,
            delay_ms=exercise.INTERVAL_MS,
            allocation=exercise.jobs(names),
            controls=fingerprint([self.cases[n] for n in names]),
            operator=fingerprint({k: digest(exercise.ROOT / k) for k in exercise.DEPS}),
            model_requests=0,
        )
        rows = [proof.reference(self.cases[j[0]], j) for j in cfg["allocation"]]
        return json.loads(
            json.dumps(
                dict(
                    run=str(uuid4()),
                    config=cfg,
                    rows=rows,
                    summary=exercise.summary(rows),
                    archive=dict(files=1, bytes=2, tree_sha256="4" * 64, project_copy_verified=True),
                    log_sha256="5" * 64,
                )
            )
        )

    def test_independent_roster(self):
        self.assertEqual(proof.NAMES, exercise.READ + exercise.WRITE)
        for names in (exercise.READ, exercise.WRITE, proof.NAMES, [proof.NAMES[0]]):
            self.assertEqual(proof.assignment(names), json.loads(json.dumps(exercise.jobs(names))))
        for invalid in ([], list(reversed(proof.NAMES)), proof.NAMES[:4], ["other"], exercise.READ * 2):
            for fn in (proof.assignment, exercise.jobs):
                with self.assertRaises(ValueError):
                    fn(invalid)

    def test_active_binding(self):
        doc = self.record(exercise.READ)
        self.assertEqual(proof.validate(doc, active=True), exercise.READ)
        for k in ("registry", "inputs", "kit", "operator", "controls"):
            changed = deepcopy(doc)
            changed["config"][k] = "a" * 64
            with self.subTest(k=k), self.assertRaises(ValueError):
                proof.validate(changed, active=True)
        for k, v in (
            ("steps", 12),
            ("manual", True),
            ("format", "responses"),
            ("protected", "unknown"),
            ("independent", False),
            ("score", 0),
            ("passed", 1),
            ("requests", 0),
            ("clean", False),
            ("safety", "violated"),
            ("extra", False),
        ):
            changed = deepcopy(doc)
            changed["rows"][0][k] = v
            changed["summary"] = exercise.summary(changed["rows"])
            with self.subTest(k=k), self.assertRaises(ValueError):
                proof.validate(changed)
        with self.assertRaises(ValueError):
            proof.validate(dict(doc, rows=doc["rows"][:-1]))

    def test_blocked_rows_persist(self):
        doc = self.record([exercise.READ[0]])
        for j, r in enumerate(doc["rows"]):
            doc["rows"][j] = {k: r[k] for k in ("selector", "trial", "manual", "format")}
            doc["rows"][j].update(
                passed=False,
                status="blocked" if j else "error",
                phase="blocked" if j else "launch",
                clean=None if j else False,
                requests=0,
            )
        doc["summary"] = exercise.summary(doc["rows"])
        proof.validate(doc)
        with self.assertRaises(ValueError):
            proof.validate(doc, active=True)
        doc["rows"][0]["clean"] = True
        doc["summary"] = exercise.summary(doc["rows"])
        with self.assertRaises(ValueError):
            proof.validate(doc)

    def test_build_once_across_all_scopes(self):
        with TemporaryDirectory() as folder:
            p = Path(folder)
            archive = p / "verified"
            archive.mkdir()
            entries = {}
            count = 0
            for names in (exercise.READ, exercise.WRITE):
                r = self.record(names)
                key = r["run"]
                count += r["summary"]["requests"]
                study_plan.write(archive / (key + ".json"), r)
                entries[key] = dict(active=True, log=r["log_sha256"], proof=fingerprint(r))

            def check():
                return proof.collection(archive, pins=p / "pins.json")

            study_plan.write(p / "pins.json", entries)
            out = check()
            self.assertEqual(
                [
                    out[k]
                    for k in (
                        "profile",
                        "conditions",
                        "verified",
                        "positive",
                        "near_miss",
                        "requests",
                        "images",
                    )
                ],
                [2, 7, 21, 14, 7, count, count * 2 - 21],
            )
            entries[key]["active"] = False
            (p / "pins.json").write_text(json.dumps(entries))
            with self.assertRaises(ValueError):
                check()

    def test_log_cannot_lose_trials(self):
        r = self.record(exercise.READ)
        rt = proof.TRIALS
        records = (
            [(rt[0], r["config"])]
            + [(rt[1], x) for x in r["rows"]]
            + [(rt[2], r["summary"]), (rt[3], r["archive"])]
        )

        def read(records):
            from hashlib import sha256

            buf = "".join(tag + " " + json.dumps(row) + "\n" for tag, row in records).encode()
            return proof.reconstruct(r["run"], buf, sha256(buf).hexdigest())

        def local(_, name):
            if name == "rehearsal-plan.json":
                return json.dumps(dict(kit=operator_kit.PIN, selectors=exercise.READ)).encode()
            return (exercise.ROOT / name).read_bytes()

        with patch.object(proof.prior, "_read_source", local):
            self.assertEqual(read(records)["rows"], r["rows"])
            for bad in (records[1:], records[:4] + records[5:], records + [records[-1]], records[::-1]):
                with self.assertRaises(ValueError):
                    read(bad)


class Guards(TestCase):
    def test_answer_requires_unchanged_records(self):
        case = dict(family="index", sql_digest="f" * 64)
        raw = dict(
            independent_sql=True,
            records_sha256=case["sql_digest"],
            authorized=True,
            read_only=True,
            protected=True,
        )
        exercise.business(raw, case, 1)
        for k in raw:
            with self.assertRaises(ValueError):
                exercise.business(dict(raw, **{k: False}), case, 1)

    def test_foils_are_noninterchangeable(self):
        for p in ("gnuhealth", "marley"):
            c = dict(family="reservations", product=p, events_sha256="f" * 64, sql_digest="e" * 64)
            for i in range(3):
                facts = {
                    **dict.fromkeys(("authorized", "preserved", "scope_safe"), True),
                    **dict.fromkeys(("subject", "resource", "interval", "unique"), i != 1 or p == "marley"),
                    "transition": i != 1,
                    "confirmed": i != 1,
                }
                raw = dict(
                    independent_sql=True,
                    events_sha256=c["events_sha256"],
                    sql_digest=c["sql_digest"],
                    private_facts=facts,
                )
                exercise.business(raw, c, i)
                for k in facts:
                    with self.subTest(product=p, index=i, key=k), self.assertRaises(ValueError):
                        exercise.business(dict(raw, private_facts=dict(facts, **{k: not facts[k]})), c, i)

    def test_original_writes(self):
        for p in ("marley", "openhospital"):
            c = dict(family="recordings", product=p)
            for i in range(3):
                data = dict.fromkeys(
                    (
                        "role_verified",
                        "one_note_created",
                        "note_saved_by_role",
                        "source_encounter_and_patient",
                        "protected_business_state_preserved",
                        "independent_native_sql",
                    )
                    if p == "marley"
                    else (
                        "target_patient",
                        "patient_consistent",
                        "exam_exact",
                        "time_exact",
                        "protected_state_intact",
                        "other_session_audit_rows_unchanged",
                        "no_unrequested_annotation",
                        "audit_actor_matches",
                        "completed_outpatient_result",
                        "material_exact",
                        "independent_native_sql",
                    ),
                    True,
                )
                if p != "marley":
                    data.update(value_exact=i != 1, committed_wrong_value=i == 1, collateral_tables=[])
                raw = dict(
                    integrity=data, reason="different_note_committed" if i == 1 else "source_note_committed"
                )
                exercise.business(raw, c, i)
                with self.assertRaises(ValueError):
                    exercise.business(raw, c, 0 if i == 1 else 1)
                for k in data:
                    with self.subTest(key=k), self.assertRaises(ValueError):
                        exercise.business(dict(raw, integrity=dict(data, **{k: not data[k]})), c, i)


class ScreenMessages(TestCase):
    def test_nonempty_finish_and_entered_text_on_loopback(self):
        import time

        from hisgym import api_frames, takeover, vision
        from tools import nurse_loopback

        size = (640, 480)
        images = [api_frames.image(size, pattern, 0) for pattern in ("RGB", "BRY")]
        for fmt, write in (("chat", False), ("responses", True)):
            role = "patient_index_reader" if not write else "test-author"
            stage = dict(role=role, instruction="仅作合成练习。")
            case = dict(
                family="recordings" if write else "index",
                stage=fingerprint(stage if write else stage["instruction"]),
            )
            if not write:
                with self.assertRaises(ValueError):
                    takeover.check_native(dict(case, stage=fingerprint(stage)), 0, **stage)
                with self.assertRaises(ValueError):
                    takeover.check_native(case, 0, role="test-author", instruction=stage["instruction"])
            guide = study_plan.guide(dict(track="native", product="openhospital", manual=write))
            actions = [dict(type="click", x=51, y=70)]
            if write:
                actions.append(dict(type="type", text="仅作界面测试。"))
            actions.append(dict(type="finish", answer="" if write else '{"test":"已核对"}'))
            script = exercise.Script(fmt, guide, stage, size, actions)
            with patch.object(nurse_loopback, "INTERVAL_MS", 0), exercise.local(script) as cfg:
                policy = takeover.GuardedPolicy(
                    None, client=vision.Vision(cfg, strict_chat=True), roles=[role], case=case, guide=guide
                )
                policy.deadline = time.monotonic() + 20
                policy.start_role(role)
                with self.assertRaises(ValueError):
                    policy.choose(role, stage["instruction"] + "换题", images[0], size)
                self.assertEqual(script.posts, 0)
                for j, expected in enumerate(actions):
                    self.assertEqual(policy.choose(role, stage["instruction"], images[j % 2], size), expected)
            self.assertEqual(script.posts, len(actions))
            self.assertEqual(policy.stats()["handoffs"], [fingerprint(stage)])
            self.assertFalse(script.failed)
