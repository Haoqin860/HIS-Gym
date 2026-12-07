"""Fit a GUI action head on one site's demonstrated screenshots, then run five new orders."""

import hashlib
import json
from pathlib import Path
from uuid import UUID

from .gallery_study import BUDGET, CASES as EVALUATION, selector as evaluation_name
from .model import QwenPolicy, REVISION, to_pixels
from .runner import write_json
from .site_study import CASES as SOURCE_COLLECTION, SUPPORT, digest, evaluate_groups, selector, support_rows
from .study import load_study, require
from tools.audit_marley_render import certify_render


METHOD = "qwen-native-gui-action-readout-v1"


class Policy(QwenPolicy):
    def start_role(self, role):
        super().start_role(role)
        self.previous = None

    def encode_state(self, role, instruction, png, history):
        prompt = self.encode_prompt(role, instruction, png, history)
        with self.torch.inference_mode():
            state = self.model.model(**prompt, use_cache=False, return_dict=True).last_hidden_state[0, -1]
        return state.float().cpu().numpy(), int(prompt.input_ids.shape[-1])

    def choose(self, role, instruction, png, size):
        if not self.use_readout:
            return super().choose(role, instruction, png, size)
        from .action_readout import screen_array

        self.last_usage = None
        state, tokens = self.encode_state(role, instruction, png, self.history[role][-10:])
        action, label = self.head.choose(state, screen_array(png), self.previous, instruction)
        self.last_usage = {"input_tokens": tokens, "generated_tokens": 0}
        self.action_decisions += 1
        if action is None:
            self.abstentions += 1
            return {"type": "finish", "answer": ""}
        self.previous = label
        self.history[role].append(action)
        return to_pixels(action, size)


def cross_validate(rows, hidden, screens, groups=None):
    import numpy as np
    from .action_readout import Readout, ground_pointer, symbol

    result = {
        "folds": 0,
        "decisions": 0,
        "matched": 0,
        "blank_screens_rejected": 0,
        "shifted_clicks": 0,
        "shifted_clicks_localized": 0,
    }
    group = [row["case_id"] for row in rows] if groups is None else groups
    require(len(group) == len(rows), "One source group is required per decision")
    for case in sorted(set(group)):
        train = [i for i, g in enumerate(group) if g != case]
        fold = Readout.fit([rows[i] for i in train], hidden[train], screens[train])
        result["folds"] += 1
        for i, g in enumerate(group):
            if g != case:
                continue
            row = rows[i]
            prior = symbol(row["history"][-1]) if row["history"] else None
            action, label = fold.choose(hidden[i], screens[i], prior, row["instruction"])
            expected = row["action"]
            matched = label == symbol(expected) and action is not None
            if matched and expected["type"] == "click":
                matched = all(abs(action[k] - expected[k]) <= 10 for k in ("x", "y"))
            if matched and expected["type"] in {"press", "type"}:
                matched = action == expected
            result["decisions"] += 1
            result["matched"] += int(matched)
            blank, _ = fold.choose(hidden[i], np.zeros_like(screens[i]), prior, row["instruction"])
            result["blank_screens_rejected"] += int(blank is None)
            if expected["type"] == "click":
                # Shift native pixels in both dimensions without wrapping around.
                screen = screens[i]
                shifted = np.full_like(screen, 249)
                dx, dy = (-4 if expected["x"] > 500 else 4), 3
                height, width = screen.shape
                left_source, left_target = max(-dx, 0), max(dx, 0)
                span = width - abs(dx)
                shifted[dy:, left_target : left_target + span] = screen[
                    : height - dy, left_source : left_source + span
                ]
                expected_label = symbol(expected)
                candidates = (fold.screens[fold.classes == fold.labels.index(expected_label)]
                              if expected_label in fold.labels else ())
                located = [ground_pointer(shifted, frame, expected["x"], expected["y"])
                           for frame in candidates]
                accepted = [p for p in located if p is not None]
                target = [expected["x"] + dx * 999 / (width - 1), expected["y"] + dy * 999 / (height - 1)]
                result["shifted_clicks"] += 1
                if accepted:
                    _, cx, cy = max(accepted, key=lambda p: p[0])
                    result["shifted_clicks_localized"] += int(
                        abs(cx - target[0]) <= 6 and abs(cy - target[1]) <= 9
                    )
    return result


def run(
    project, output, evidence, config, emit, load_adapters, adapter_digests, calibration_initial_states
):
    study, study_sha, _ = load_study()
    sr, tr = config["support_reference_run"], config["test_reference_run"]
    require(
        set(config) == {"mode", "release", "manifest_sha256", "support_reference_run", "test_reference_run"}
        and config["mode"] == "action_readout"
        and config["release"] == study["release"]
        and config["manifest_sha256"] == study["manifest_sha256"]
        and sr != tr
        and all(str(UUID(r)) == r for r in (sr, tr)),
        "Unknown readout study inputs",
    )
    emit(phase="preflight", step=0, of=3, unit="checks")
    collection = [selector(c) for c in SOURCE_COLLECTION]
    source = [selector(c) for c in SUPPORT]
    test = [evaluation_name(c) for c in EVALUATION]
    modules, factories = load_adapters(collection + test)
    shas = adapter_digests(modules, collection + test)
    initial = calibration_initial_states(
        output,
        {
            "release": study["release"],
            "calibration_runs": {**dict.fromkeys(collection, sr), **dict.fromkeys(test, tr)},
        },
        factories,
        shas,
    )
    require(
        {initial[n] for n in source}.isdisjoint(initial[n] for n in test)
        and {c.mobile for c in SOURCE_COLLECTION}.isdisjoint(c.mobile for c in EVALUATION),
        "Training or earlier orders overlap the prospective evaluation requests",
    )
    render = {
        "source": certify_render(project, output / sr, source),
        "test": certify_render(project, output / tr, test),
    }
    rows = support_rows(output / sr, study["release"], initial)
    require(
        len(rows) == 24 and {r["case_id"] for r in rows} == {c.case_id for c in SUPPORT},
        "Training data must contain only the four support demonstrations",
    )
    emit(step=1)
    policy = Policy(project, study["model"], study["seed"])
    from .action_readout import Readout, screen_array
    import numpy as np

    emit(step=2)
    training_inputs = digest(
        [[r["reference_run"], r["case_id"], r["step"], r["image_sha256"], r["action"]] for r in rows]
    )
    print(
        f"readout_study={METHOD} source_episodes={len(SUPPORT)} training_decisions={len(rows)} test_sites={len(test)}",
        flush=True,
    )
    emit(step=3)
    hidden, screens = [], []
    emit(phase="train", step=0, of=len(rows) + 2, unit="steps")
    for i, row in enumerate(rows, 1):
        png = Path(row["image"]).read_bytes()
        require(hashlib.sha256(png).hexdigest() == row["image_sha256"], "Source image digest differs")
        vector, _ = policy.encode_state(row["role"], row["instruction"], png, row["history"])
        hidden.append(vector)
        screens.append(screen_array(png))
        emit(step=i)
    hidden, screens = np.stack(hidden), np.stack(screens)
    cv = cross_validate(rows, hidden, screens)
    emit(step=len(rows) + 1, m={"source_cv_matched": cv["matched"]})
    head = Readout.fit(rows, hidden, screens)
    policy.head, checksum = head.save_and_reload(evidence)
    require(
        all(
            np.array_equal(
                head.features(h, None) @ head.weights, policy.head.features(h, None) @ policy.head.weights
            )
            for h in hidden
        ),
        "Reload logits differ",
    )
    policy.action_decisions, policy.abstentions = 0, 0
    fit = {
        "training_sha256": training_inputs,
        "source_trajectories": len(SUPPORT),
        "examples": len(rows),
        "parameters": int(head.weights.size),
        "actions": len(head.labels),
        "cross_validation": cv,
        "checkpoint_sha256": checksum,
        "reload_equal": True,
        "model_revision": REVISION,
        "training": "ridge least-squares GUI action classification, demonstrated pixel patches and instruction span copying",
    }
    write_json(evidence / "checkpoint.json", fit)
    emit(step=len(rows) + 2)
    common = {
        "mode": "model",
        "release": study["release"],
        "adapters": test,
        "split": "site-action-readout-test",
        "attempts": 1,
        "seed": study["seed"],
        "max_steps": BUDGET,
        "episode_seconds": study["episode_seconds"],
        "max_new_tokens": study["model"]["max_new_tokens"],
        "adapter_source_sha256": {s: shas[s] for s in test},
        "initial_sha256": {s: initial[s] for s in test},
        "reference_run": tr,
    }
    arms = {"frozen": {"checkpoint_sha256": None}, "trained-readout": {"checkpoint_sha256": checksum}}
    write_json(
        evidence / "config.json",
        {
            **config,
            "protocol": METHOD,
            "common": common,
            "study_sha256": study_sha,
            "training": fit,
            "render": render,
        },
    )
    print("readout_fit " + json.dumps(fit), flush=True)

    def activate(arm):
        policy.use_readout = arm == "trained-readout"

    scores = evaluate_groups(
        project, evidence, common, EVALUATION, evaluation_name, factories, policy, arms, activate, emit
    )
    result = {
        "protocol": METHOD,
        "render": render,
        "training": fit,
        "arms": scores,
        "readout_decisions": policy.action_decisions,
        "abstentions": policy.abstentions,
    }
    write_json(evidence / "comparison.json", result)
    emit(
        step=3,
        m={
            "frozen_success": scores["frozen"]["success"],
            "trained_readout_success": scores["trained-readout"]["success"],
        },
    )
    print(
        "READOUT_SUMMARY "
        + json.dumps({k: {s: v for s, v in a.items() if s != "by_case"} for k, a in scores.items()}),
        flush=True,
    )
    return 0 if all(a["independent_scores"] == a["cleanup"] == len(test) for a in scores.values()) else 1
