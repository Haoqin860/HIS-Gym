"""Synthetic contact tests. Optional pinned-runner tests stub all application I/O."""

import json
import struct
import tempfile
import unittest
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from hisgym import matched
from native_ext import contact as c


def synthetic_card(root, profile=1):
    base = root.parent / "yangwang/five-his-six-profiles-expansion-20261125"
    hospital = f"H30-MARLEY-P{profile:02}"
    cards = base / "exports/api-training-cards-compact-20261128T122944Z" / c.CARD_FILE
    cold = (base / "runtime/marley-w2/operator-private/fixtures" / hospital
            / "g01-existing-blank-uid-native-v2/native.sql.gz")
    for path in (cards, cold):
        path.parent.mkdir(parents=True, exist_ok=True)
    cold.write_bytes(b"synthetic")
    given = dict(patient_id="dummy", new_mobile=str(10000000 + profile))
    step = dict(method="PUT", path="/api/resource/Patient/dummy", body=dict(mobile=given["new_mobile"]))
    card = dict(task_id="test", hospital_id=hospital, api_workflow=dict(steps=[step]),
                learner_input=dict(public_instruction=dict(given=given)))
    line = json.dumps(card).encode()
    cards.write_bytes(b"{}\n" + line + b"\r\n")
    order = SimpleNamespace(source_line=2, source_id="test", hospital=hospital,
                            card_sha256=sha256(line).hexdigest(), fixture_sha256=c.digest(cold))
    return order, cards, cold, card


class ContactTests(unittest.TestCase):
    def test_distinct_grid(self):
        names = {name for pair in c.pairs() for name in pair}
        self.assertEqual(len(names), 12)
        self.assertFalse(names.intersection(matched.inventory()))
        self.assertNotEqual(c.VERSION, matched.VERSION)
        for n, pair in enumerate(c.pairs(), 1):
            for name, product in zip(pair, matched.APPS, strict=True):
                self.assertEqual(c.parse(name), (product, n))
        for name in ("contact_uniform:marley-p07", "contact_uniform:marley-p1", *matched.pairs()[0]):
            with self.assertRaises(ValueError):
                c.parse(name)
        with self.assertRaises(ValueError):
            c.selector("openhospital", True)

    def test_original_card_checked_first_and_target_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            order, _, _, card = synthetic_card(root)

            class Driver:
                def _card(self):
                    return 42, "20000001"

            class Chart:
                factory = Driver

            variant = c._swing(Chart, order).factory
            driver = variant()
            driver.root = root
            self.assertEqual(driver._card(), (42, card["api_workflow"]["steps"][0]["body"]["mobile"]))
            self.assertIs(Chart.factory, Driver)
            with patch.object(Driver, "_card", return_value=(42, "invalid")), patch.object(c, "_mobile") as read:
                with self.assertRaises(ValueError):
                    driver._card()
                read.assert_not_called()

    def test_source_line_and_fixture_pins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            order, cards, cold, _ = synthetic_card(root)
            for path in (cards, cold):
                before = path.read_bytes()
                path.write_bytes(b"invalid")
                with self.assertRaises(ValueError):
                    c._mobile(root, order)
                path.write_bytes(before)

    def test_semantic_mismatch_even_if_pinned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            for change in (dict(method="POST"), dict(path="/api/resource/Patient/another"),
                           dict(body={"mobile": "00000000"})):
                order, cards, _, card = synthetic_card(root)
                card["api_workflow"]["steps"][0].update(change)
                line = json.dumps(card).encode()
                order.card_sha256 = sha256(line).hexdigest()
                cards.write_bytes(b"{}\n" + line)
                with self.assertRaises(ValueError):
                    c._mobile(root, order)

    def test_setup_rejects_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            frame = folder / "setup-00.png"
            frame.write_bytes(PNG)
            pin = dict(source_selector="marley", source_case_id="test")
            step = dict(screenshot=frame.name, sha256=c.digest(frame), action=dict(type="scroll", dx=0, dy=1))
            nav = dict(**pin, provenance=pin, surface=matched.START, steps=[step])
            c._setup(folder, nav, pin)
            step["action"] = dict(type="click", x=1, y=1)
            with self.assertRaises(ValueError):
                c._setup(folder, nav, pin)

    def test_controls_require_same_stage_and_full_reset(self):
        a, b = c.pairs()[0]
        def trials(name):
            return [dict(selector=name, negative_control=n, reference=True, score=int(not n),
                         condition=c.VERSION, stage_sha256="same", instruction_sha256="same",
                         initial_sha256=name, adapter_sha256="version") for n in (False, True, False)]
        self.assertEqual(c.verify_pair(trials(a), trials(b)), "same")
        for key in ("stage_sha256", "initial_sha256", "instruction_sha256", "selector", "negative_control"):
            other = trials(b)
            other[-1][key] = "changed"
            with self.assertRaises(ValueError):
                c.verify_pair(trials(a), other)
        with self.assertRaises(ValueError):
            c.verify_pair(trials(a), trials(b)[:-1])


PNG = b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", 16, 16)


def stub_driver(chart, pin, value):
    """Keep chart navigation and reference code. Replace the complete native driver."""
    class Stub:
        def __init__(self, root, work):
            self.root = root
            self.case_id = pin["source_case_id"]
            self.reference_dialog_closed = None
            self.expected = value
            self.entered = False
            self.baseline = {"oh_patient": [0]}
            self.xinput = SimpleNamespace(window_origin=lambda label: (0, 0))
            self.written = None

        def _card(self):
            return 42, "20000001"

        def reset(self):
            if chart.swing:
                self.patient_code, self.phone = self._card()

        def fingerprint(self):
            return pin["initial_sha256"]

        def enter(self, role):
            assert role == pin["native_role"]
            self.entered = True

        def observe(self):
            return PNG

        def act(self, action):
            if action["type"] == "type":
                self.written = action["text"]

        def _one(self, *args):
            return SimpleNamespace(click=lambda: dict(type="click", x=1, y=1))

        _button = _one
        _target = _one

        def _snapshot(self):
            return self.baseline

        def _verified_role(self):
            return True

        def _reference_contact(self, negative):
            return self.patient_code, "30000001" if negative else self.phone

        def _wait(self, *args, **kw):
            return True

        def _call(self, event, **kw):
            if event in {"field", "save"}:
                return 1, 1, 0
            assert event == "confirm_reference" and kw["written"] == self.written

        def _check_role(self, role):
            assert role == pin["native_role"]

        def score(self, answers):
            assert answers == {pin["native_role"]: ""}
            ok = self.written == self.expected
            if chart.swing:
                info = dict(readback="independent MariaDB read-only snapshot", staff_role_verified=True,
                            derived_initial_sha256=self.fingerprint(), native_tables_checked=64,
                            target_is_unique=True, telephone_changed=True, telephone_matches=ok,
                            patient_audit_actor_matches=True, collateral_fields=[], collateral_tables=[],
                            other_patient_rows_unchanged=True, reference_save_dialog_closed=self.reference_dialog_closed,
                            source_case_id=self.source_case_id, source_fixture_sha256=self.fixture_sha,
                            source_card_sha256=self.source_card_sha, source_initial_sha256=self.source_fingerprint)
            else:
                info = dict(independent_native_sql=True, role_verified=True, target_changed=True,
                            target_saved_by_role=True, target_immutable_fields_preserved=True,
                            linked_contact_and_phone_history_preserved=True, protected_business_state_preserved=True,
                            source_card_sha256=pin["value_card_sha256"], source_fixture_sha256=pin["value_fixture_sha256"])
            return dict(score=int(ok), reason="contact_corrected" if ok else "different_mobile_committed",
                        integrity=info)

        def close(self):
            pass

    if chart.swing:
        for key in ("source_case_id", "fixture_sha", "source_card_sha", "source_fingerprint"):
            setattr(Stub, key, getattr(chart.factory, key))
    else:
        Stub.reference = chart.factory.reference
    return Stub


@unittest.skipUnless(find_spec("pilot"), "requires private adapter source on PYTHONPATH")
class PinnedRunnerTests(unittest.TestCase):
    def _trial(self, base, name, *, negative=False, model=False, separate=False):
        chart, _, pin, prompt, observe = c._binding(name)
        from pilot.runner import bounded_episode
        root = base / "project"
        order, _, _, _ = synthetic_card(root, c.parse(name)[1])
        pin.update(value_card_sha256=order.card_sha256, value_fixture_sha256=order.fixture_sha256)
        value = c._mobile(root, order)
        stub = stub_driver(chart, pin, value)

        class Synthetic(chart):
            factory = stub

        folder = base / "episode"
        binding = Synthetic, order, pin, prompt, observe
        with patch.object(c, "_binding", return_value=binding):
            cls = c.factory(name, reference=not model, folder=None if separate else folder)
            self.assertEqual(hasattr(cls, "reference"), not model)
            self.assertFalse(hasattr(cls, "prepare_chart"))
            self.assertEqual(cls.roles, (c.ROLE,))
            actions = iter([dict(type="type", text=value), dict(type="finish")])
            policy = SimpleNamespace(start_role=lambda role: self.assertEqual(role, c.ROLE),
                                     choose=lambda *args: next(actions))
            with patch("pilot.runner.signal"):
                result = bounded_episode(cls, root, base / "work", folder, reference=not model,
                                         negative=negative, policy=policy if model else None,
                                         max_steps=7, time_limit=20, expected_initial=cls.initial_sha256)
            self.assertEqual(result["status"], "scored", result.get("location"))
            self.assertEqual(result["score"], int(not negative))
            checked = c.receipt(folder, result, name, reference=not model, negative=negative,
                                setup_folder=base / "work" if separate else None)
            self.assertEqual(checked["navigation_actions"], 3 if chart.swing else 0)
            self.assertEqual(result["gui_actions"], 1 if model else (4 if chart.swing else 5))
            return checked, result, binding

    def test_all_profiles_real_runner_synthetic_controls(self):
        for pair in c.pairs():
            controls, models = [], []
            for name in pair:
                trials = []
                for i in range(4):
                    with tempfile.TemporaryDirectory() as tmp:
                        data, _, _ = self._trial(Path(tmp), name, negative=i == 1, model=i == 3, separate=i == 2)
                        if i == 3:
                            models.append(data["stage_sha256"])
                        else:
                            trials.append(data)
                controls.append(trials)
            self.assertEqual(models, [c.verify_pair(*controls)] * 2)

    def test_receipt_rejects_substitution(self):
        with tempfile.TemporaryDirectory() as tmp:
            name = c.pairs()[0][0]
            _, report, binding = self._trial(Path(tmp), name)
            folder = Path(tmp) / "episode"
            with patch.object(c, "_binding", return_value=binding):
                for file in ("setup-00.png", "frame-0000.png", "terminal-00.png", "stage-00.json", "navigation.json"):
                    path = folder / file
                    saved = path.read_bytes()
                    path.write_bytes(saved + b" ")
                    with self.assertRaises(ValueError):
                        c.receipt(folder, report, name, reference=True)
                    path.write_bytes(saved)
                path = folder / "verifier.json"
                doc = c.decode(path.read_bytes())
                doc["integrity"]["collateral_fields"] = ["changed"]
                path.write_text(json.dumps(doc))
                with self.assertRaises(ValueError):
                    c.receipt(folder, report, name, reference=True)
