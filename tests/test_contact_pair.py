"""Offline checks of setup boundaries, registry and evidence. No HIS is launched."""
from __future__ import annotations

import json
from pathlib import Path
import pickle
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from pilot import benchmark, contact_pair
from pilot.__main__ import adapter_digests, load_adapters
from pilot.runner import EpisodeError, run_episode
from tools.audit_gui_runs import native_selector, protected_state, read_json, sha256

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 100, 100)
CLICK = dict(type="click", x=10, y=10)


def resolve():
    names = ["contact_pair:marley-p01"]
    pins = adapter_digests(load_adapters(names)[0], names)
    return benchmark.resolve({"benchmark": "chart-pair-v1",
                              "registry_sha256": sha256(benchmark.REGISTRY.read_bytes()),
                              "chart_adapter_sha256": pins[names[0]]})


class ChartTests(unittest.TestCase):
    def test_source_separation(self):
        cfg, reg = resolve()
        modules, factories = load_adapters(cfg["adapters"])
        old = read_json(benchmark.REGISTRY)["cases"]
        self.assertEqual(len(factories), 12)
        self.assertEqual(len({x["site"] for x in reg["cases"].values()}), 12)
        self.assertEqual(len({x["task_id"] for x in reg["cases"].values()}), 1)
        self.assertNotIn("openhospital:patient-identity", map(native_selector, factories))
        source_states = {}
        for name, factory in factories.items():
            self.assertIs(pickle.loads(pickle.dumps(factory)), factory)
            parent = old[factory.source_selector]
            self.assertEqual(factory.factory.case_id, parent["case_id"])
            self.assertNotEqual(factory.case_id, parent["case_id"])
            self.assertEqual(native_selector(name), factory.source_selector)
            self.assertEqual(reg["cases"][name]["case_id"], factory.case_id)
            source_states[name] = parent["initial_sha256"]
        benchmark.verify_pins(reg, source_states, adapter_digests(modules, factories))

    def test_changed_population_is_ineligible(self):
        driver = Mock(baseline={"oh_patient": [1, 2]})
        with self.assertRaisesRegex(EpisodeError, "single-patient"):
            contact_pair._open_swing(driver, lambda action: self.fail())

    def test_marley_does_not_edit_in_setup(self):
        driver = Mock(entered=True)
        driver._call.side_effect = [(0, 0, 480), (10, 20, 0)]
        actions = []
        contact_pair._open_desk(driver, actions.append)
        self.assertEqual(actions, [dict(type="scroll", dx=0, dy=480)])
        driver.entered = False
        with self.assertRaises(EpisodeError):
            contact_pair._open_desk(driver, actions.append)

    def test_setup_cannot_type(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            obj = contact_pair.VARIANTS["openhospital-p01"](root, root)
            def unsafe(driver, nav):
                nav(dict(type="type", text="synthetic"))
            with patch.object(contact_pair, "_open_swing", unsafe), self.assertRaises(EpisodeError):
                obj.prepare_chart(root)
            self.assertFalse(obj.ready)

    def test_chart_setup_is_separate_from_reference_and_sealed(self):
        _, reg = resolve()
        for product in ("openhospital", "marley"):
            selector = f"contact_pair:{product}-p01"
            factory = contact_pair.VARIANTS[product + "-p01"]
            definition = reg["cases"][selector]
            swing = product == "openhospital"
            driver = Mock(case_id=factory.factory.case_id, phone="12345678", expected="12345678")
            driver.observe.return_value = PNG
            driver.fingerprint.return_value = definition["initial_sha256"]
            integrity = dict(staff_role_verified=True, target_is_unique=True, telephone_changed=True,
                             telephone_matches=True, patient_audit_actor_matches=True, native_tables_checked=64,
                             other_patient_rows_unchanged=True, collateral_fields=[], collateral_tables=[],
                             independent_native_sql=True, target_changed=True, target_saved_by_role=True,
                             target_immutable_fields_preserved=True, linked_contact_and_phone_history_preserved=True,
                             role_verified=True, protected_business_state_preserved=True)
            driver.score.return_value = dict(score=1, reason="contact_corrected", integrity=integrity)
            def actions(_, perform, negative):
                perform(CLICK)
                perform({"type": "type", "text": "12345678"})
                perform(CLICK)
            driver.reference.side_effect = actions
            def navigate(_, nav):
                for _ in range(3):
                    nav(CLICK)
            with TemporaryDirectory() as tmp, patch.object(factory, "factory", return_value=driver), \
                 patch.object(contact_pair, "_open_swing", navigate), \
                 patch.object(contact_pair, "_edit_swing", actions):
                root = Path(tmp)
                driver._call.return_value = (1, 1, 0)
                path = root / "case"
                ep = run_episode(factory, root, root / "work", path, reference=True, negative=False,
                                 max_steps=4, time_limit=10, benchmark_selector=selector)
                self.assertEqual(ep["status"], "scored", ep)
                self.assertEqual(ep["gui_actions"], 3)
                self.assertEqual(len(ep["chart_setup"]["steps"]), 3 if swing else 0)
                # Synthetic in-memory driver may take less than one ms.
                ep.update(chart_seconds=0.01, seconds=0.02)
                benchmark.verify_chart(path, ep, definition)
                receipt = read_json(path / "verifier.json")
                self.assertTrue(benchmark.control_matches(selector, False, receipt, protected_state(selector, receipt)))
                self.assertEqual(benchmark.score_observations(reg["rules"][contact_pair.TASK], receipt)["strict"], 1)
                if swing:
                    (path / "setup-00.png").write_bytes(b"tampered")
                else:
                    (path / "stage-00.json").write_text(json.dumps({"instruction": "changed"}))
                with self.assertRaises(ValueError):
                    benchmark.verify_chart(path, ep, definition)
