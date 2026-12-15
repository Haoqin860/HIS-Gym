"""A separately pinned, edit-only condition. Base menu-to-save trials stay unchanged."""

import json
import re
import struct
import time

from .bundle import digest, require
from .catalog import by_id
from .protocol import decode, validate

TASK = "UT-3E7D1B7FE5A3"
START = "verified_patient_edit_form"
CALIBRATION = "eaa678b6-059d-4f09-ba6f-3a27c36e0427"
PAIR_LOCK = {"pilot/contact_pair.py": "e20e3f216e06321768ac61dcb3c7395f42a770e7c8febdcac9249ba9fd95d1c0"}
ADAPTER = "dc0fbd3b7e07cba59f0d42628f73c0ebb0138b9ca98a005df0e1cad420bbc39d"
VERSION = "edit-only-v2"
PREFIX = "contact_pair:"
APPS = ("openhospital", "marley")


def pairs():
    """Profiles are paired by hospital type, never by the sort order of IDs."""
    return [(f"{PREFIX}openhospital-p{i:02}", f"{PREFIX}marley-p{i:02}") for i in range(1, 7)]


def registry():
    base = by_id("native_cases.csv", "selector")
    sites = by_id("hospitals.csv", "site")
    result = {}
    for i, names in enumerate(pairs(), 1):
        profiles = set()
        for app, name in zip(APPS, names, strict=True):
            original = app if i == 1 else f"{app}:p{i:02}-contact"
            case = base[original]
            require(case["task"] == TASK and case["site"] == f"h30/H30-{app.upper()}-P{i:02}",
                    "Unmatched chart source")
            profiles.add(sites[case["site"]]["profile"])
            result[name] = dict(case, selector=name, source_selector=original, start=START,
                                calibration_run=CALIBRATION, condition=VERSION)
        require(len(profiles) == 1, "Mismatched chart profiles")
    require(len(set(sites[v["site"]]["profile"] for v in result.values())) == 6, "Incomplete profiles")
    return result


def inventory():
    return {**by_id("native_cases.csv", "selector"), **registry()}


def extend(base):
    """Preserve the exact source fingerprint and independently verify the derived class."""
    extra = {}
    for name, row in registry().items():
        original = row["source_selector"]
        pin = base[original]
        require(pin["task_id"] == TASK and pin["site"] == row["site"], "Invalid source pin")
        extra[name] = dict(pin, source_selector=original, source_case_id=pin["case_id"],
                          case_id=pin["case_id"] + "-chart-only-v1", start_surface=START,
                          adapter_sha256=ADAPTER, calibration_run=CALIBRATION)
    return {**base, **extra}


def checked_image(path):
    with path.open("rb") as stream:
        header = stream.read(24)
    require(len(header) == 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR",
            "Malformed frame")
    shape = struct.unpack(">II", header[16:])
    require(all(0 < n <= 8192 for n in shape), "Invalid viewport")
    return shape


def check_setup(folder, name, *, complete=True):
    """Setup frames are never model observations or chargeable GUI actions."""
    spec = registry()[name]
    doc = decode((folder / "navigation.json").read_bytes())
    original = spec["source_selector"]
    swing = original.startswith("openhospital")
    steps = doc["steps"]
    require(doc["version"] == VERSION and doc["surface"] == START
            and doc["source_selector"] == original
            and type(doc["source_case_id"]) is str and doc["source_case_id"]
            and type(steps) is list and (len(steps) == 3 if swing else len(steps) <= 7)
            and len(steps) == len(list(folder.glob("setup-*.png"))), "Chart setup mismatch")
    for index, item in enumerate(steps):
        path = folder / f"setup-{index:02d}.png"
        require(item["screenshot"] == path.name and not path.is_symlink() and digest(path) == item["sha256"]
                and validate(item["action"], *checked_image(path))["type"] == ("click" if swing else "scroll"),
                "Non-navigation event or bad setup frame")
    if complete:
        stage = folder / "stage-00.json"
        episode = decode((folder / "episode.json").read_bytes())
        require(doc["source_case_id"] + "-chart-only-v1" == episode["case_id"]
                and doc["stage_sha256"] == digest(stage) and not (folder / "stage-01.json").exists()
                and re.fullmatch(r"已打开并核验目标患者档案。仅将联系电话更正为 [0-9]{7,15} 并保存。保持其他资料、关联记录和其他患者档案不变。",
                                 decode(stage.read_bytes())["instruction"]), "Invalid chart start")
    return {"condition": VERSION, "source": original, "navigation_actions": len(steps),
            "navigation_sha256": digest(folder / "navigation.json"),
            "instruction_sha256": doc["stage_sha256"]}


def model_adapter(calibrated, name, pin, folder):
    """Use the calibrated navigation only before entering the public action loop.

    The historical runner treats prepare_chart as a reference-only capability.
    Keep its two paths intact. This new adapter exposes only role entry, GUI
    I/O and verification. There is deliberately no reference method.
    """
    original = registry()[name]["source_selector"]
    require(calibrated.source_selector == original and calibrated.case_id == pin["case_id"]
            and len(calibrated.roles) == 1 and pin["start_surface"] == START
            and pin["adapter_sha256"] == ADAPTER, "Chart provenance mismatch")

    class EditOnly:
        roles = calibrated.roles
        case_id = calibrated.case_id

        def __init__(self, root, work):
            self._chart = calibrated(root, work)
            self._entered = False

        def reset(self):
            require(not self._entered, "Unexpected second restore")
            self._chart.reset()

        def fingerprint(self):
            return self._chart.fingerprint()

        def enter(self, role):
            require(not self._entered and role == self.roles[0], "Bad role transition")
            self._chart.enter(role)
            start = time.monotonic()
            nav = self._chart.prepare_chart(folder)
            require(nav["source_case_id"] == pin["source_case_id"] and nav["source_selector"] == original,
                    "Chart source differs")
            self._instruction = self._chart.instruction(role)
            from hashlib import sha256
            stage = json.dumps({"role": role, "instruction": self._instruction}, ensure_ascii=False, indent=2) + "\n"
            doc = dict(nav, version=VERSION, seconds=round(time.monotonic() - start, 4),
                       stage_sha256=sha256(stage.encode()).hexdigest())
            with (folder / "navigation.json").open("x", encoding="utf-8") as stream:
                json.dump(doc, stream, ensure_ascii=False)
            check_setup(folder, name, complete=False)
            self._entered = True

        def instruction(self, role):
            require(self._entered and role == self.roles[0], "No initialized chart")
            return self._instruction

        def observe(self):
            require(self._entered, "Chart setup incomplete")
            return self._chart.observe()

        def act(self, action):
            require(self._entered, "Chart setup incomplete")
            self._chart.act(action)

        def score(self, answers):
            require(self._entered and set(answers) == set(self.roles), "Incomplete assignment")
            return self._chart.score(answers)

        def close(self):
            self._chart.close()

    return EditOnly
