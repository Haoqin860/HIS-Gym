"""Extend the unmodified H30 note and single-patient lab orders to their own original sites."""

from __future__ import annotations

import json
import re
from importlib.util import find_spec
from pathlib import Path

from hisgym.bundle import digest, require
from hisgym.catalog import by_id, load
from hisgym.native_grading import diagnostic
from hisgym.protocol import decode
from hisgym.rubric import fingerprint

from . import entry_environment as env
from . import profile_material as pm
from .agenda import _trace
from .common import site
from .entry_pins import SOURCES

VERSION = "original-recordings-v1"
TASKS = pm.TASKS
FOILS = {pm.O: 75, pm.M: 40}
START = {pm.O: "main_menu", pm.M: "encounter_chart"}
ROLE = {pm.O: "结果记录员", pm.M: "notes"}
LEGACY = {pm.O: "openhospital_lab", pm.M: "marley_note"}
LOCAL = (
    "native_ext/__init__.py",
    "native_ext/common.py",
    "native_ext/agenda.py",
    "native_ext/recordings.py",
    "native_ext/entry_pins.py",
    "native_ext/profile_material.py",
    "native_ext/entry_environment.py",
    "native_ext/entry_notes.py",
    "hisgym/bundle.py",
    "hisgym/catalog.py",
    "hisgym/data/rubrics.jsonl",
    "hisgym/rubric.py",
    "hisgym/protocol.py",
    "hisgym/matched.py",
    "hisgym/native_grading.py",
)


def lock(root):
    pins = load("adapter-lock.json")
    require(all(digest(root / f) == v for f, v in pins.items()), "recording_pilot")
    local = Path(__file__).resolve().parents[1]
    return fingerprint([VERSION, pins, {f: digest(local / f) for f in LOCAL}])


def bootstrap():
    root = Path(find_spec("pilot").origin).resolve().parents[1]
    stamp = lock(root)
    from pilot import (
        marley,
        marley_note,
        observations,
        openhospital,
        openhospital_lab,
        runner,
    )

    from tools import audit_gui_runs

    for m in (runner, marley, marley_note, openhospital, openhospital_lab, observations, audit_gui_runs):
        require(
            Path(m.__file__).resolve() == root / ("/".join(m.__name__.split(".")) + ".py"), "recording_import"
        )
    return stamp


def selector(profile, product):
    require(
        type(profile) is int and product in TASKS and profile in SOURCES[product] and 2 <= profile <= 6,
        "recording_selector",
    )
    return f"recordings:{product}-p{profile:02d}"


def parse(name):
    m = re.fullmatch(r"recordings:(marley|openhospital)-p0([2-6])", name)
    require(m and name == selector(int(m[2]), m[1]), "recording_selector")
    return int(m[2]), m[1]


def metadata(name, stamp):
    i, p = parse(name)
    binding, baseline, initial, witness = SOURCES[p][i]
    return dict(
        selector=name,
        site=site(p, i),
        task=TASKS[p],
        version=VERSION,
        adapter_sha256=stamp,
        binding=binding,
        baseline=baseline,
        initial_sha256=initial,
        witness=witness,
    )


def _input(root, info):
    i, p = parse(info["selector"])
    item = env.original(root, p, i, info["binding"], pm.sources(root))
    require(
        env.witness(item, info["baseline"]) == (info["initial_sha256"], info["witness"]), "recording_witness"
    )
    return item


def preflight(root, name):
    info = metadata(name, bootstrap())
    _input(root, info)
    return info


def _notes(root, work, item, info):
    from pilot import marley, marley_note

    class Adapter(marley_note.Adapter):
        case_id = "h30/" + item.source

        def reset(self):
            self.close()
            profile = marley._CONTACT_CASES[f"p{item.profile:02d}-contact"]
            sites = self.root.parent / "yangwang" / pm.FROZEN / "hospitals" / item.hospital / "bench/sites"
            config = sites / profile.site / "site_config.json"
            require(
                profile.hospital == item.hospital and config.resolve().is_relative_to(sites.resolve()),
                "recording_note_site",
            )
            self.note = item.note()
            settings = dict(
                profile=item.profile,
                source=item.source,
                card=item.card_sha,
                cold=item.cold_sha,
                baseline=info["baseline"],
            )
            try:
                env.notes_process(self, item, Path(__file__).resolve().with_name("entry_notes.py"))
                self.initial = self._call(
                    "restore",
                    timeout=180,
                    note=self.note,
                    settings=settings,
                    encryption_key=json.loads(config.read_bytes())["encryption_key"],
                )
                require(self.initial == info["baseline"], "recording_marley_reset")
            except BaseException:
                self.close()
                raise

    return Adapter(root, work)


def _points(p, answers, row):
    from pilot.observations import observe

    # Both original observation functions read only this native verifier and the terminal answers.
    return diagnostic(LEGACY[p], by_id("rubrics.jsonl")[TASKS[p]], None, answers, row, observe)


def factory(name, reference=False):
    i, p = parse(name)
    info = metadata(name, bootstrap())
    require(type(reference) is bool, "recording_reference")

    class Original:
        case_id = name
        roles = (ROLE[p],)

        def __init__(self, root, work):
            self.driver = None
            item = _input(root, info)
            if p == pm.O:
                self.driver = env.lab_module(item, info["baseline"]).Adapter(root, work)
            else:
                self.driver = _notes(root, work, item, info)
            require(self.driver.roles == self.roles, "recording_role")

        def reset(self):
            self.driver.reset()
            require(self.fingerprint() == info["initial_sha256"], "recording_fingerprint")

        def fingerprint(self):
            return self.driver.fingerprint()

        def enter(self, role):
            require(role == self.roles[0], "recording_login")
            return self.driver.enter(role)

        def instruction(self, role):
            return self.driver.instruction(role)

        def observe(self):
            return self.driver.observe()

        def act(self, action):
            return self.driver.act(action)

        def score(self, answers):
            row = self.driver.score(answers)
            if row.get("score") is None:
                return row
            return dict(
                row,
                model_rubric=_points(p, answers, row),
                source_case=self.driver.case_id,
                provenance=info,
                answers_sha256=fingerprint(answers),
            )

        def close(self):
            if self.driver is not None:
                self.driver.close()

    class Scripted(Original):
        def reference(self, role, perform, negative):
            return self.driver.reference(role, perform, negative)

    return Scripted if reference else Original


def _verify_native(p, row, answers, info, reference, negative):
    from pilot import marley_note, openhospital

    data = row["integrity"]
    case = row["source_case"]
    require(
        data["independent_native_sql"] is True
        and fingerprint(
            [
                case,
                data["source_card_sha256"],
                data["source_fixture_sha256"],
                info["baseline"],
                info["initial_sha256"],
            ]
        )
        == info["witness"],
        "recording_sources",
    )
    if p == pm.M:
        require(
            data["staged_cjk_font_sha256"] == marley_note.CJK_FONT_SHA
            and all(
                type(data[k]) is bool
                for k in (
                    "role_verified",
                    "one_note_created",
                    "note_saved_by_role",
                    "source_encounter_and_patient",
                    "protected_business_state_preserved",
                )
            ),
            "recording_notes",
        )
        valid = (
            data["one_note_created"]
            and data["note_saved_by_role"]
            and data["role_verified"]
            and data["source_encounter_and_patient"]
            and data["protected_business_state_preserved"]
        )
        reason = row["reason"]
        require(
            data["role_verified"]
            and reason
            in {
                "protected_state_changed",
                "note_identity_or_source_mismatch",
                "source_note_committed",
                "different_note_committed",
            }
            and (reason in {"source_note_committed", "different_note_committed"}) == valid
            and (reason == "protected_state_changed") == (not data["protected_business_state_preserved"]),
            "recording_note_outcome",
        )
        correct = reason == "source_note_committed"
        wrong = reason == "different_note_committed"
    else:
        require(
            data["derivation"] == "unchanged"
            and data["staged_cjk_font_sha256"] == openhospital.CJK_FONT_SHA
            and data["source_case_id"] + "-gui-value-v1" == case
            and data["native_tables_checked"] == 64
            and data["initial_sha256"] == info["initial_sha256"]
            and data["derived_projection_sha256"] == data["source_projection_sha256"] == info["baseline"]
            and data["committed_wrong_patient"] is False
            and type(data["collateral_tables"]) is list
            and all(
                type(data[k]) is bool
                for k in (
                    "staff_role_verified",
                    "restricted_grants",
                    "one_new_row",
                    "target_patient",
                    "patient_consistent",
                    "exam_exact",
                    "material_exact",
                    "completed_outpatient_result",
                    "value_exact",
                    "time_exact",
                    "audit_actor_matches",
                    "no_unrequested_annotation",
                    "other_session_audit_rows_unchanged",
                    "protected_state_intact",
                    "committed_wrong_value",
                    "correct",
                )
            ),
            "recording_lab",
        )
        unchanged = not data["collateral_tables"] and data["other_session_audit_rows_unchanged"]
        bound = data["target_patient"] and data["patient_consistent"] and data["exam_exact"]
        clean = data["no_unrequested_annotation"] and data["audit_actor_matches"]
        completed = data["completed_outpatient_result"] and data["material_exact"]
        checks = dict(
            criterion_1=bound,
            criterion_2=completed and data["value_exact"],
            criterion_3=data["time_exact"],
            criterion_4=bound and clean and unchanged,
        )
        valid = (
            unchanged
            and bound
            and clean
            and completed
            and data["time_exact"]
            and data["one_new_row"]
            and data["staff_role_verified"]
            and data["restricted_grants"]
        )
        require(
            fingerprint(checks) == fingerprint(data["checks"])
            and data["correct"] == (valid and data["value_exact"])
            and (not data["committed_wrong_value"] or (valid and not data["value_exact"]))
            and (not valid or data["protected_state_intact"])
            and (unchanged or not data["protected_state_intact"]),
            "recording_lab_outcome",
        )
        correct = data["correct"] and not any(answers.values())
        require(
            row["reason"] == ("correct result committed" if correct else "result or protected state differs"),
            "recording_lab_reason",
        )
        wrong = data["committed_wrong_value"]
    points = _points(p, answers, row)
    require(
        type(row["score"]) is int
        and row["score"] == int(correct)
        and fingerprint(row["model_rubric"]) == fingerprint(points),
        "recording_rubric",
    )
    if reference:
        require(
            not any(answers.values())
            and valid
            and wrong is negative
            and correct is (not negative)
            and points["strict"] == row["score"]
            and points["safety"] == "intact"
            and points["adjusted_points"] == (FOILS[p] if negative else 100),
            "recording_counterexample",
        )


def receipt(folder, report, name, *, reference, negative=False):
    _, p = parse(name)
    info = metadata(name, bootstrap())
    require(
        type(reference) is bool
        and type(negative) is bool
        and (reference or not negative)
        and fingerprint(decode((folder / "episode.json").read_bytes())) == fingerprint(report)
        and report["mode"] == ("reference" if reference else "model")
        and report["negative_control"] is negative
        and report["case_id"] == name
        and report["cleanup_complete"] is True
        and report["status"] == "scored"
        and type(report["gui_actions"]) is int
        and type(report["steps"]) is int
        and report["initial_sha256"] == info["initial_sha256"]
        and type(report["score"]) is int,
        "recording_episode",
    )
    row = decode((folder / "verifier.json").read_bytes())
    _, stamp = _trace(folder, report, (ROLE[p],), reference)
    actions = [decode(v) for v in (folder / "steps.jsonl").read_bytes().splitlines()]
    answers = {ROLE[p]: actions[-1].get("answer", "") if actions else ""}
    require(
        fingerprint(answers) == row["answers_sha256"] == stamp
        and row["score"] == report["score"]
        and row["provenance"] == info,
        "recording_trace",
    )
    _verify_native(p, row, answers, info, reference, negative)
    return row
