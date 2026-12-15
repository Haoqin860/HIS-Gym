"""Synthetic-only v4 controls. No native startup or service access."""

import gzip
import json
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from native_ext import contact as v3, contact_v4 as c

if __package__:
    from .test_contact_uniform import stub_driver, synthetic_card
else:
    from test_contact_uniform import stub_driver, synthetic_card


def material(root, profile=1, contents=b"synthetic"):
    order, cards, cold, card = synthetic_card(root, profile)
    cold.write_bytes(gzip.compress(contents, mtime=0))
    order.fixture_sha256 = c.digest(cold)
    return order, cards, cold, card["api_workflow"]["steps"][0]["body"]["mobile"]


class UniformV4(unittest.TestCase):
    def test_separate_version_and_synthetic_space(self):
        self.assertEqual(c.digest(Path(v3.__file__)), c.SOURCE_V3)
        self.assertNotEqual(c.VERSION, v3.VERSION)
        values = set()
        for profile, pair in enumerate(c.pairs(), 1):
            for product, name in zip(("openhospital", "marley"), pair, strict=True):
                self.assertEqual(c.parse(name), (product, profile))
                with self.assertRaises(ValueError):
                    v3.parse(name)
                with self.assertRaises(ValueError):
                    c.parse(v3.selector(product, profile))
            value = c.proposed(profile)
            self.assertRegex(value, "^120255501[1-6]0$")
            values.update((int(value), int(value) + 1, int(value) + 2))
        self.assertEqual(len(values), 18)
        for invalid in (True, 0, 7, "1"):
            with self.assertRaises(ValueError):
                c.proposed(invalid)

    def test_card_and_cold_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            order, cards, cold, original = material(root)
            self.assertEqual(c._mobile(root, order), original)
            for path in (cards, cold):
                saved = path.read_bytes()
                path.write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    c._mobile(root, order)
                path.write_bytes(saved)

    def test_cold_collision_plain_hex_and_chunk_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            value = c.proposed(1).encode()
            for data in (value, value.hex().encode()):
                order, *_ = material(root, contents=b" " * (1024 * 1024 - 3) + data)
                with self.assertRaisesRegex(ValueError, "^marley_fixture_collision$"):
                    c._mobile(root, order)

    def test_swing_verifies_own_card_and_preserves_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            order, _, _, original_marley = material(root)

            class Swing:
                def _card(self):
                    return 7, "20000001"

                def reset(self):
                    self.patient_code, self.phone = self._card()

            class Chart:
                factory, swing = Swing, True

            driver = c._uniform(Chart, order, 1).factory()
            driver.root = root
            # Reproduce the v3 collision with an unchanged, synthetic starting row.
            driver.initial = {"oh_patient": [(original_marley.encode().hex(), None)]}
            driver.reset()
            self.assertEqual((driver.patient_code, driver.phone), (7, c.proposed(1)))
            self.assertEqual(Swing()._card(), (7, "20000001"))
            driver.initial["oh_patient"].append((driver.phone.encode().hex(),))
            with self.assertRaisesRegex(ValueError, "^oh_fixture_collision$"):
                driver.reset()
            with patch.object(Swing, "_card", side_effect=ValueError("rejected")), patch.object(c, "_mobile") as read:
                with self.assertRaisesRegex(ValueError, "^rejected$"):
                    driver.reset()
                read.assert_not_called()

    def test_desk_changes_only_verified_restore_expectation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            order, _, _, original = material(root)

            class Desk:
                def _call(self, operation, timeout=50, **data):
                    return operation, timeout, data

            class Chart:
                factory, swing = Desk, False

            driver = c._uniform(Chart, order, 1).factory()
            driver.case, driver.root, driver.case_key = order, root, "p01-contact"
            driver.target, driver.expected = "dummy", original
            data = dict(case_key=driver.case_key, target=driver.target, expected=original, other=True)
            for field in ("case_key", "target", "expected"):
                with self.assertRaises(ValueError):
                    driver._call("restore", **{**data, field: "invalid"})
                self.assertEqual(driver.expected, original)
            self.assertEqual(driver._call("restore", timeout=180, **data),
                             ("restore", 180, dict(data, expected=c.proposed(1))))
            self.assertEqual(driver.expected, c.proposed(1))
            self.assertEqual(driver._call("score"), ("score", 50, {}))
            with self.assertRaises(ValueError):
                driver._call("restore", **data)
            self.assertIs(Chart.factory, Desk)


@unittest.skipUnless(find_spec("pilot"), "requires private adapter source on PYTHONPATH")
class PinnedControls(unittest.TestCase):
    def trial(self, base, name, *, negative=False, model=False):
        chart, _, pin, prompt, observe = c._binding(name)
        from pilot.runner import bounded_episode
        root = base / "project"
        n = c.parse(name)[1]
        order, _, _, original = material(root, n)
        pin.update(marley_card_sha256=order.card_sha256, marley_fixture_sha256=order.fixture_sha256)
        # The legacy synthetic driver uses these keys only to emulate SQL evidence.
        legacy = dict(pin, value_card_sha256=order.card_sha256, value_fixture_sha256=order.fixture_sha256)
        value = c.proposed(n)

        class Stub(stub_driver(chart, legacy, value)):
            def reset(self):
                if chart.swing:
                    super().reset()
                    self.initial = {"oh_patient": [(original.encode().hex(),)]}
                else:
                    self.case, self.case_key = order, f"p{n:02}-contact"
                    self.target, self.expected = "dummy", original
                    self._call("restore", timeout=180, case_key=self.case_key,
                               target=self.target, expected=self.expected)

            def _call(self, operation, timeout=50, **data):
                if operation == "restore":
                    assert data == dict(case_key=self.case_key, target="dummy", expected=value)
                    return self.fingerprint()
                return super()._call(operation, **data)

        class Synthetic(chart):
            factory = Stub

        folder = base / "episode"
        binding = Synthetic, order, pin, prompt, observe
        with patch.object(c, "_binding", return_value=binding):
            cls = c.factory(name, reference=not model, folder=folder)
            self.assertEqual(hasattr(cls, "reference"), not model)
            self.assertFalse(hasattr(cls, "prepare_chart"))
            actions = iter([dict(type="type", text=value), dict(type="finish")])
            policy = SimpleNamespace(start_role=lambda role: self.assertEqual(role, c.ROLE),
                                     choose=lambda *args: next(actions))
            with patch("pilot.runner.signal"):
                result = bounded_episode(cls, root, base / "work", folder, reference=not model,
                                         negative=negative, policy=policy if model else None,
                                         max_steps=7, time_limit=20, expected_initial=cls.initial_sha256)
            self.assertEqual(result["status"], "scored", result.get("location"))
            self.assertEqual(result["score"], int(not negative))
            checked = c.receipt(folder, result, name, reference=not model, negative=negative)
            self.assertEqual(checked["navigation_actions"], 3 if chart.swing else 0)
            self.assertEqual(result["gui_actions"], 1 if model else (4 if chart.swing else 5))
            return checked, result, binding

    def test_all_pairs_controls_and_model(self):
        source = Path(find_spec("pilot").origin).resolve().parents[1]
        stamp = c.lock(source)
        self.assertNotEqual(stamp, v3.lock(source))
        for pair in c.pairs():
            controls, stages = [], []
            for name in pair:
                trials = []
                for i in range(4):
                    with tempfile.TemporaryDirectory() as tmp:
                        data, _, _ = self.trial(Path(tmp), name, negative=i == 1, model=i == 3)
                        self.assertEqual(data["adapter_sha256"], stamp)
                        if i == 3:
                            stages.append(data["stage_sha256"])
                        else:
                            trials.append(data)
                controls.append(trials)
            self.assertEqual(stages, [c.verify_pair(*controls)] * 2)
            controls[0][1]["condition"] = v3.VERSION
            with self.assertRaises(ValueError):
                c.verify_pair(*controls)

    def test_substituted_profile_and_collateral_damage_rejected(self):
        for name in c.pairs()[0]:
            with tempfile.TemporaryDirectory() as tmp:
                _, report, binding = self.trial(Path(tmp), name)
                folder = Path(tmp) / "episode"
                with patch.object(c, "_binding", return_value=binding):
                    with patch.object(c, "proposed", return_value=c.proposed(2)):
                        with self.assertRaises(ValueError):
                            c.receipt(folder, report, name, reference=True)
                    path = folder / "verifier.json"
                    record = c.decode(path.read_bytes())
                    if binding[0].swing:
                        record["integrity"]["collateral_tables"] = ["changed"]
                    else:
                        record["integrity"]["linked_contact_and_phone_history_preserved"] = False
                    path.write_text(json.dumps(record))
                    with self.assertRaises(ValueError):
                        c.receipt(folder, report, name, reference=True)
