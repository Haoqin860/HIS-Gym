"""Chart-only contact correction. Trusted navigation is isolated from scored actions."""
from __future__ import annotations

import hashlib
from pathlib import Path

from . import marley
from . import openhospital as oh
from .runner import EpisodeError, checked_action, dimensions

PROVENANCE_FILES = (Path(oh.__file__), Path(marley.__file__))
TASK = "UT-3E7D1B7FE5A3"
SURFACE = "verified_patient_edit_form"
SUFFIX = "-chart-only-v1"
PROMPT = "已打开并核验目标患者档案。仅将联系电话更正为 {value} 并保存。保持其他资料、关联记录和其他患者档案不变。"
BROWSER = "AdmittedPatientBrowser"
EDITOR = "PatientInsert"


def _telephone(driver):
    label = driver._one(lambda c: c.window == EDITOR and c.kind == "label" and c.label == "Telephone",
                        "the native telephone label")
    return driver._one(lambda c: c.window == EDITOR and c.kind == "field"
                       and c.x >= label.x + label.width - 4
                       and abs(c.y + c.height / 2 - label.y - label.height / 2) <= 9,
                       "the editable native telephone field")


def _edit_click(driver, component):
    x, y = driver.xinput.window_origin("Edit Patient")
    action = component.click()
    action["x"] += x
    action["y"] += y
    return action


def _open_swing(driver, navigate):
    # The six bound dumps each contain one patient. Do not silently reuse
    # this setup for a disambiguation task or a different population.
    if len(driver.baseline["oh_patient"]) != 1:
        raise EpisodeError("Chart-only setup requires the pinned single-patient population")
    driver._target(driver.baseline)
    navigate(driver._button("Admission/Patient", "MainMenu").click())
    target = driver._one(lambda c: c.window == BROWSER and c.kind == "code"
                         and c.label == str(driver.patient_code), "the unique chart code")
    navigate(target.click())
    navigate(driver._button("Edit", BROWSER).click())
    _edit_click(driver, _telephone(driver))
    after = driver._snapshot()
    if not driver._verified_role() or any(after[k] != v for k, v in driver.baseline.items()
                                          if k != "oh_session_audit"):
        raise EpisodeError("OpenHospital navigation changed protected data or role")


def _open_desk(driver, navigate):
    # The original enter() already verified login, Patient document name,
    # the Mobile control, and a native readback. Allow only viewport scrolling.
    if not driver.entered:
        raise EpisodeError("Marley chart has no verified session")
    for _ in range(8):
        _, _, dy = driver._call("field")
        if dy == 0:
            return
        navigate({"type": "scroll", "dx": 0, "dy": dy})
    raise EpisodeError("Marley Mobile field is outside the initial viewport")


def _edit_swing(driver, perform, negative):
    _, text = driver._reference_contact(negative)
    perform(_edit_click(driver, _telephone(driver)))
    perform({"type": "press", "key": "Ctrl+a"})
    perform({"type": "type", "text": text})
    driver.negative_control = negative
    perform(_edit_click(driver, driver._button("OK", EDITOR)))

    def closed():
        view = driver._view()
        return any(c.window == BROWSER and c.kind == "window" for c in view) and not any(
            c.window == EDITOR and c.kind == "window" for c in view)

    driver.reference_dialog_closed = bool(driver._wait(closed, "the patient editor closing",
                                                     seconds=10, required=False))


class _Chart:
    def __init__(self, root, work):
        self.driver = self.factory(root, work)
        self.ready = False

    def reset(self):
        self.ready = False
        self.driver.reset()

    def fingerprint(self):
        return self.driver.fingerprint()

    def enter(self, role):
        self.driver.enter(role)

    def prepare_chart(self, folder):
        if self.ready:
            raise EpisodeError("Chart was already prepared")
        steps = []

        def navigate(action):
            if action.get("type") != ("click" if self.swing else "scroll"):
                raise EpisodeError("Unexpected action in chart setup")
            frame = self.driver.observe()
            checked_action(action, *dimensions(frame))
            name = f"setup-{len(steps):02d}.png"
            (folder / name).write_bytes(frame)
            steps.append({"screenshot": name, "sha256": hashlib.sha256(frame).hexdigest(), "action": action})
            self.driver.act(action)

        (_open_swing if self.swing else _open_desk)(self.driver, navigate)
        self.ready = True
        return {"surface": SURFACE, "source_selector": self.source_selector,
                "source_case_id": self.driver.case_id, "steps": steps}

    def instruction(self, role):
        if not self.ready or role not in self.roles:
            raise EpisodeError("Unverified chart or role")
        return PROMPT.format(value=self.driver.phone if self.swing else self.driver.expected)

    def observe(self):
        return self.driver.observe()

    def act(self, action):
        if not self.ready:
            raise EpisodeError("Chart not yet verified")
        self.driver.act(action)

    def reference(self, role, perform, negative):
        if not self.ready or role not in self.roles:
            raise EpisodeError("Unverified chart or role")
        if self.swing:
            return _edit_swing(self.driver, perform, negative)
        return self.driver.reference(role, perform, negative)

    def score(self, answers):
        if not self.ready:
            raise EpisodeError("Chart setup missing from reference")
        return self.driver.score(answers)

    def close(self):
        self.ready = False
        self.driver.close()


# Publish each derived class under its own importable name for spawn workers.
VARIANTS = {}
for product, module in (("openhospital", oh), ("marley", marley)):
    for number in range(1, 7):
        key = f"p{number:02d}"
        variant = f"{key}-contact"
        factory = module.Adapter if number == 1 else module.VARIANTS[variant]
        source = product if number == 1 else f"{product}:{variant}"
        name = f"_{product}_{key}"
        value = type(name, (_Chart,), {
            "__module__": __name__, "factory": factory, "roles": factory.roles,
            "source_selector": source, "case_id": factory.case_id + SUFFIX, "swing": module is oh,
        })
        globals()[name] = value
        VARIANTS[f"{product}-{key}"] = value
