"""Offline tests use invented strings only. No database, display, or source cards."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from pilot import benchmark, observations, openhospital_lab as lab
from pilot.__main__ import adapter_digests, load_adapters
from tools.audit_gui_runs import protected_state, sha256


def encode(values):
    return tuple(None if x is None else x.encode().hex().upper() for x in values)


class LabTest(unittest.TestCase):
    def setUp(self):
        self.req = {"benchmark": "lab-reference-v1", "registry_sha256": sha256(benchmark.LAB_REGISTRY.read_bytes())}
        self.cfg, reg = benchmark.resolve(self.req)
        self.rule = reg["rules"][lab.TASK]
        self.given = dict(patient_code=1, patient_name="Case", exam_code="T", material="Blood",
                          lab_datetime="2026-01-01T09:30:00", result="A")
        self.lab = dict(LAB_ID="1", LAB_PAT_ID="1", LAB_PAT_NAME="Case", LAB_SEX="F",
                        LAB_EXA_ID_A="T", LAB_MATERIAL="blood", LAB_STATUS="done", LAB_ACTIVE="1",
                        LAB_PAT_INOUT="O", LAB_RES="A", LAB_DATE="2026-01-01 09:30:00",
                        LAB_CREATED_BY=lab.ACTOR, LAB_LAST_MODIFIED_BY=lab.ACTOR,
                        LAB_CREATED_DATE="today", LAB_LAST_MODIFIED_DATE="today", LAB_NOTE="", LAB_CROSS1=None)
        self.fields = dict(oh_patient=["PAT_ID", "PAT_NAME", "PAT_SEX"], oh_laboratory=list(self.lab),
                           oh_session_audit=["SEA_US_ID_A"], oh_bills=["ID"])
        self.fields.update({str(k): [] for k in range(60)})

    def adapter(self, same=False, negative=False, **changes):
        factory = lab.SameNameAdapter if same else lab.Adapter
        a = factory(Path("."), Path("."))
        a.given = self.given
        a.fields = self.fields
        a.wrong_value = "B"
        a.negative_control = negative
        a.reference_dialog_closed = True
        a.prelogin_restarts = a.time_field_retries = 0
        a.decoy_id = 2 if same else None
        a.baseline = {k: [] for k in self.fields}
        a.baseline["oh_patient"] = [encode([i, "Case", "F"]) for i in ("12" if same else "1")]
        a._snapshot = Mock(return_value={**a.baseline, "oh_laboratory": [encode({**self.lab, **changes}.values())]})
        a._verified_role = Mock(return_value=True)
        a._restricted_grants = Mock(return_value=True)
        return a

    def test_fresh_cases_never_adopt_api_scores(self):
        cfg, reg = benchmark.resolve(self.req)
        self.assertEqual(cfg["calibration_runs"], {})
        m, factories = load_adapters(cfg["adapters"])
        initial = {k: f.initial_pin() for k, f in factories.items()}
        self.assertEqual(len(set(initial.values())), 2)
        benchmark.verify_pins(reg, initial, adapter_digests(m, factories))
        for req in ({**self.req, "mode": "model"}, {**self.req, "registry_sha256": "0"*64}):
            with self.assertRaises(ValueError):
                benchmark.resolve(req)

    def test_exact_triplets_and_points(self):
        for same, name in enumerate(self.cfg["adapters"]):
            for negative in (False, True, False):
                updates = ({"LAB_PAT_ID": "2"} if same else {"LAB_RES": "B"}) if negative else {}
                a = self.adapter(bool(same), negative, **updates)
                receipt = a.score({lab.ROLE: ""})
                state = protected_state(name, receipt)
                self.assertEqual(receipt["score"], int(not negative))
                self.assertEqual(state, "changed" if same and negative else "preserved")
                self.assertTrue(benchmark.control_matches(name, negative, receipt, state))
                receipt["benchmark_observations"] = observations.observe(name, a, {lab.ROLE: ""}, receipt)
                outcome = benchmark.score_observations(self.rule, receipt)
                self.assertEqual(outcome["adjusted_points"], (0 if same else 75) if negative else 100)
                self.assertEqual(outcome["content_interval"][0], (50 if same else 75) if negative else 100)
                receipt["integrity"]["audit_actor_matches"] = False
                self.assertFalse(benchmark.control_matches(name, negative, receipt, state))

    def test_wrong_controls_must_have_committed_the_correct_error(self):
        for same in (True, False):
            for updates in ({}, {"LAB_RES": "C"}, {"LAB_PAT_ID": "2", "LAB_RES": "B"}):
                a = self.adapter(same, True, **updates)
                self.assertIsNone(a.score({})["score"])
            for count in (0, 2):
                a = self.adapter(same, True, LAB_RES="B")
                a._snapshot.return_value["oh_laboratory"] *= count
                self.assertIsNone(a.score({})["score"])

    def test_protected_tables_and_other_audit(self):
        for key in ("oh_bills", "oh_session_audit", "oh_patient"):
            a = self.adapter()
            a._snapshot.return_value[key] = a.baseline[key] + [encode(["other"])]
            self.assertEqual(a.score({})["score"], 0)
            self.assertEqual(protected_state("openhospital_lab", a.score({})), "changed")
        self.assertEqual(protected_state("openhospital_lab", {}), "unknown")

    def test_substitutions_or_privilege_changes_are_rejected(self):
        for field in ("LAB_PAT_ID", "LAB_SEX", "LAB_PAT_NAME", "LAB_MATERIAL", "LAB_STATUS",
                      "LAB_ACTIVE", "LAB_DATE", "LAB_CREATED_BY", "LAB_LAST_MODIFIED_BY", "LAB_EXA_ID_A",
                      "LAB_NOTE", "LAB_CROSS1", "LAB_PAT_INOUT"):
            with self.subTest(field=field):
                self.assertEqual(self.adapter(**{field:"other"}).score({})["score"], 0)
        for method in ("_verified_role", "_restricted_grants"):
            a = self.adapter()
            getattr(a, method).return_value = False
            self.assertEqual(a.score({})["score"], 0)
        self.assertEqual(self.adapter().score({lab.ROLE: "extra"})["score"], 0)

    def test_gui_principal_may_insert_only_in_result_and_audit(self):
        a = lab.Adapter(Path("."), Path("."))
        sql = [f"GRANT {p} ON {t} TO 'pilot_gui'@'localhost'" for p,t in lab.GRANTS]
        sql.append("GRANT USAGE ON *.* TO 'pilot_gui'@'localhost'")
        a._sql = Mock(return_value="\n".join(sql).encode())
        self.assertTrue(a._restricted_grants())
        a._sql.return_value += b"\nGRANT UPDATE ON db.oh_patient TO 'pilot_gui'@'localhost'"
        self.assertFalse(a._restricted_grants())

    def test_picker_correction_is_bounded_and_traced(self):
        def fields(day):
            return [lab.oh.Component("LabNew", "field", value, x, 0, 10, 10)
                    for x, value in [(100, "9:30"), (20, day)]]
        a = self.adapter()
        a.xinput = Mock()
        a.xinput.window_origin.return_value = 0, 0
        day = "01/01/2026"
        original, bad, good = fields("old"), fields("incorrect"), fields(day)
        a._pair = Mock(side_effect=[original, bad, bad, good, good, good])
        actions = []
        a._set_time_field(actions.append, 0, day, {day})
        a._set_time_field(actions.append, 1, "09:30", {"09:30", "9:30"})
        self.assertEqual(a.time_field_retries, 1)
        self.assertEqual([x["text"] for x in actions if x["type"] == "type"], [day, *day, "09:30"])
        self.assertEqual([x["x"] for x in actions if x["type"] == "click"], [25, 25, 105])
        self.assertEqual([x["key"] for x in actions if x["type"] == "press"], ["Ctrl+a", "Tab"] * 3)
        a._pair = Mock(return_value=bad)
        actions.clear()
        with self.assertRaisesRegex(lab.EpisodeError, "date entry"):
            a._set_time_field(actions.append, 0, day, {day})
        self.assertEqual(sum(x.get("key") == "Tab" for x in actions), 2)

    def test_blank_window_recovery_cannot_repeat_or_reset_db(self):
        with TemporaryDirectory() as temp, patch.object(lab.oh.Adapter, "_service") as service:
            a = self.adapter()
            a.session = Path(temp)
            a.baseline = None
            a._swing_args = ("java", "native")
            a._view = Mock(return_value=[])
            before = a._snapshot()
            database, java = Mock(), Mock()
            java.poll.return_value = None
            a.services = [("maria", database), ("swing", java)]
            a._restart_blank_gui(before)
            java.terminate.assert_called_once()
            java.wait.assert_called_once()
            database.terminate.assert_not_called()
            self.assertEqual(a.services, [("maria", database)])
            service.assert_called_once_with(a._swing_args, "swing")
            self.assertEqual(a.prelogin_restarts, 1)
            a.services.append(("swing", java))
            with self.assertRaises(lab.EpisodeError):
                a._restart_blank_gui(before)
            java.terminate.assert_called_once()

    def test_visible_or_changed_session_never_restarts(self):
        for condition in ("visible", "changed", "entered", "changed_on_close", "grants"):
            with self.subTest(condition=condition), patch.object(lab.oh.Adapter, "_service") as service:
                a = self.adapter()
                java = Mock()
                java.poll.return_value = None
                a.services = [("swing", java)]
                a._view = Mock(return_value=[object()] if condition == "visible" else [])
                if condition != "entered":
                    a.baseline = None
                before = a._snapshot()
                if condition == "changed_on_close":
                    a._snapshot.side_effect = [before, {}]
                if condition == "grants":
                    a._restricted_grants.return_value = False
                if condition == "visible":
                    a._restart_blank_gui(before)
                else:
                    with self.assertRaises(lab.EpisodeError):
                        a._restart_blank_gui({} if condition == "changed" else before)
                if condition not in ("changed_on_close", "grants"):
                    java.terminate.assert_not_called()
                service.assert_not_called()
