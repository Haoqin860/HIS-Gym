"""Edit-only v4. Same native duties, cold starts, chart navigation and SQL checks as v3.

The proposed correction is a synthetic NANP fiction number for each profile, in
11-digit international format without punctuation. No real-world contact is
requested. Swing still uses the patient-records role and Marley the Desk identity
role. Only the common agent-facing duty and instruction are paired.

Pass folder=evidence to factory and omit benchmark_selector in bounded_episode.
The trusted setup counts against wall time only. Without folder, retain the
private work directory for receipt(setup_folder=work).
"""

from __future__ import annotations

import gzip
import json
import re
import time
from hashlib import sha256
from pathlib import Path

from hisgym import matched
from hisgym.bundle import digest, require
from hisgym.catalog import by_id
from hisgym.native_grading import diagnostic
from hisgym.protocol import decode, validate
from hisgym.rubric import fingerprint

from . import contact as v3

VERSION = "edit-only-v4"
TASK = v3.TASK
ROLE = v3.ROLE
PREFIX = "contact_uniform_v4:"
SOURCE_V3 = "2d852719ca577e26e53efd64d6075b753ca847c9efd1fab9ea7e6600957b4170"
VALUE_SOURCE = "synthetic-nanp-202-555-01xx-v1"


def selector(product, profile):
    v3.selector(product, profile)
    return f"{PREFIX}{product}-p{profile:02}"


def parse(name):
    require(isinstance(name, str) and name.startswith(PREFIX), "Invalid v4 selector")
    return v3.parse(v3.PREFIX + name.removeprefix(PREFIX))


def pairs():
    return [(selector("openhospital", n), selector("marley", n)) for n in range(1, 7)]


def proposed(profile):
    """NANP 202-555-01X0, X = 1..6. Keep adjacent Swing negatives disjoint."""
    require(type(profile) is int and 1 <= profile <= 6, "Bad synthetic profile")
    return f"120255501{profile}0"


def _stamp(base):
    require(digest(Path(v3.__file__)) == SOURCE_V3, "Unexpected shared chart implementation")
    local = Path(__file__).resolve().parents[1]
    return fingerprint([VERSION, VALUE_SOURCE, base, digest(Path(__file__)),
                        digest(local / "hisgym/bundle.py"), digest(local / "hisgym/catalog.py")])


def lock(root):
    return _stamp(v3.lock(root))


def _binding(name):
    product, profile = parse(name)
    chart, order, base, prompt, observe = v3._binding(v3.selector(product, profile))
    pin = dict(base, version=VERSION, selector=name, adapter_sha256=_stamp(base["adapter_sha256"]),
               value_source=VALUE_SOURCE, profile=profile, marley_order=order.case_id)
    # Keep both original material pins separate from the synthetic proposal.
    pin["marley_card_sha256"] = pin.pop("value_card_sha256")
    pin["marley_fixture_sha256"] = pin.pop("value_fixture_sha256")
    return chart, order, pin, prompt, observe


def _mobile(root, order):
    """Verify the original Marley card and exclude the proposal in its sealed SQL dump."""
    original = v3._mobile(root, order)
    profile = re.fullmatch(r"H30-MARLEY-P0([1-6])", order.hospital)
    require(profile, "marley_profile")
    value = proposed(int(profile[1]))
    require(value != original, "marley_original_order_collision")
    cold = (root.parent / "yangwang/five-his-six-profiles-expansion-20261125"
            / "runtime/marley-w2/operator-private/fixtures" / order.hospital
            / "g01-existing-blank-uid-native-v2/native.sql.gz")
    # Also catch literal/hex occurrences across buffer boundaries. The native
    # oracle independently requires a different initial mobile on the actual row.
    raw = value.encode("ascii")
    encoded = raw.hex().encode("ascii")
    tail = b""
    with gzip.open(cold, "rb") as stream:
        while chunk := stream.read(1024 * 1024):
            data = tail + chunk
            require(raw not in data and encoded not in data, "marley_fixture_collision")
            tail = data[-(len(encoded) - 1):]
    return original


def _uniform(chart, order, profile):
    value = proposed(profile)
    require(order.hospital == f"H30-MARLEY-P{profile:02}", "marley_profile")

    if chart.swing:
        class Driver(chart.factory):
            def _card(self):
                code, original = super()._card()
                require(re.fullmatch("[0-9]{7,15}", original) and original != value,
                        "oh_original_order")
                _mobile(self.root, order)
                return code, value

            def reset(self):
                super().reset()
                # The original driver has already verified its full fingerprint,
                # target, no-op and negative checks. Inspect all restored rows too.
                encoded = value.encode("ascii").hex().upper()
                require(self.phone == value and all(
                    encoded not in field for rows in self.initial.values()
                    for row in rows for field in row if field is not None
                ), "oh_fixture_collision")
    else:
        class Driver(chart.factory):
            def _call(self, operation, timeout=50, **data):
                if operation == "restore":
                    # Pinned reset() has just verified the original operation,
                    # target and cold inputs. Change only the outgoing expectation.
                    require(self.case == order and self.case_key == data["case_key"] == f"p{profile:02}-contact"
                            and data["target"] == self.target
                            and data["expected"] == self.expected == _mobile(self.root, order),
                            "marley_restore_binding")
                    self.expected = data["expected"] = value
                return super()._call(operation, timeout=timeout, **data)

    class Uniform(chart):
        factory = Driver

    return Uniform


def factory(name, reference=False, *, folder=None):
    """Return a class for pilot.runner.bounded_episode. Only controls bind reference."""
    require(type(reference) is bool, "Invalid contact mode")
    chart, order, pin, prompt, observe = _binding(name)
    chart = _uniform(chart, order, pin["profile"])
    native_role = pin["native_role"]
    rule = by_id("rubrics.jsonl")[TASK]

    class Station:
        case_id = pin["source_case_id"] + "-" + VERSION
        roles = (ROLE,)
        initial_sha256 = pin["initial_sha256"]

        def __init__(self, root, work):
            self._chart = chart(root, work)
            self._folder = work if folder is None else folder
            self._state = "new"

        def reset(self):
            require(self._state == "new", "Duplicate contact reset")
            self._chart.reset()
            require(self.fingerprint() == self.initial_sha256, "Wrong contact baseline")
            self._state = "restored"

        def fingerprint(self):
            return self._chart.fingerprint()

        def enter(self, role):
            require(self._state == "restored" and role == ROLE, "Invalid contact entry")
            self._state = "entering"
            self._chart.enter(native_role)
            start = time.monotonic()
            nav = self._chart.prepare_chart(self._folder)
            self._instruction = self._chart.instruction(native_role)
            value = self._chart.driver.phone if chart.swing else self._chart.driver.expected
            require(value == proposed(pin["profile"]) and self._instruction == prompt.format(value=value),
                    "Contact instruction mismatch")
            nav.update(provenance=pin, seconds=round(time.monotonic() - start, 4),
                       stage_sha256=sha256(v3._stage(self._instruction)).hexdigest())
            v3._setup(self._folder, nav, pin)
            with (self._folder / "navigation.json").open("x", encoding="utf-8") as stream:
                json.dump(nav, stream, ensure_ascii=False)
            self._nav = digest(self._folder / "navigation.json")
            self._state = "ready"

        def instruction(self, role):
            require(self._state == "ready" and role == ROLE, "Unverified contact role")
            return self._instruction

        def observe(self):
            require(self._state == "ready", "No verified contact chart")
            return self._chart.observe()

        def act(self, action):
            require(self._state == "ready", "No verified contact chart")
            self._chart.act(action)

        def score(self, answers):
            require(self._state == "ready" and set(answers) == {ROLE}, "Incomplete contact stage")
            native = {native_role: answers[ROLE]}
            result = self._chart.score(native)
            if result["score"] is not None:
                result["model_rubric"] = diagnostic(pin["source_selector"], rule, self._chart,
                                                     native, result, observe)
            return dict(result, navigation_sha256=self._nav)

        def close(self):
            self._state = "closed"
            self._chart.close()

    if reference:
        def perform_reference(self, role, perform, negative):
            self.instruction(role)
            return self._chart.reference(native_role, perform, negative)
        Station.reference = perform_reference
    return Station


def receipt(folder, report, name, *, reference, negative=False, setup_folder=None):
    """Recheck private evidence. Compare stage_sha256 across sites and fresh trials."""
    chart, order, pin, prompt, observe = _binding(name)
    setup = folder if setup_folder is None else setup_folder
    require(type(reference) is type(negative) is bool and (reference or not negative)
            and fingerprint(decode((folder / "episode.json").read_bytes())) == fingerprint(report)
            and report["case_id"] == pin["source_case_id"] + "-" + VERSION
            and report["initial_sha256"] == pin["initial_sha256"]
            and report["mode"] == ("reference" if reference else "model")
            and report["negative_control"] is negative and report["cleanup_complete"] is True
            and report["status"] == "scored" and type(report["score"]) is int
            and report["score"] in (0, 1), "Invalid contact episode")
    record = decode((folder / "verifier.json").read_bytes())
    nav = decode((setup / "navigation.json").read_bytes())
    v3._setup(setup, nav, pin)
    stage = (folder / "stage-00.json").read_bytes()
    instruction = decode(stage)["instruction"]
    require(record["navigation_sha256"] == digest(setup / "navigation.json")
            and nav["stage_sha256"] == sha256(stage).hexdigest()
            and stage == v3._stage(instruction) and len(list(folder.glob("stage-*.json"))) == 1
            and instruction == prompt.format(value=proposed(pin["profile"])),
            "Invalid contact stage")
    rows = [decode(line) for line in (folder / "steps.jsonl").read_bytes().splitlines()]
    require(len(rows) == report["steps"] == len(list(folder.glob("frame-*.png")))
            and rows, "Missing contact steps")
    finish, answer = False, ""
    for i, row in enumerate(rows):
        frame = folder / f"frame-{i:04d}.png"
        require(not finish and row["step"] == i and row["stage"] == 0 and row["role"] == ROLE
                and row["screenshot"] == frame.name and not frame.is_symlink()
                and digest(frame) == row["sha256"], "Invalid contact trace")
        finish = validate(row["action"], *matched.checked_image(frame))["type"] == "finish"
        require(("answer" in row) == finish, "Unexpected answer")
        if finish:
            answer = row["answer"]
            require(row["action"] == {"type": "finish"} and isinstance(answer, str)
                    and len(answer) <= 4096, "Invalid final action")
    terminal = folder / "terminal-00.png"
    require(not terminal.is_symlink() and matched.checked_image(terminal)
            and report["terminal_sha256"] == {terminal.name: digest(terminal)}
            and len(rows) - int(finish) == report["gui_actions"]
            and (finish or report.get("stop_reason") == "model_step_budget"), "Incomplete contact trace")
    integrity = record["integrity"]
    if chart.swing:
        driver = chart.factory
        require(integrity["readback"] == "independent MariaDB read-only snapshot"
                and integrity["derived_initial_sha256"] == pin["initial_sha256"]
                and integrity["source_case_id"] == driver.source_case_id
                and integrity["source_fixture_sha256"] == driver.fixture_sha
                and integrity["source_initial_sha256"] == driver.source_fingerprint
                and integrity.get("source_card_sha256") == driver.source_card_sha
                and integrity["native_tables_checked"] == 64, "Swing provenance mismatch")
    else:
        require(integrity["independent_native_sql"] is True
                and integrity["source_card_sha256"] == order.card_sha256
                and integrity["source_fixture_sha256"] == order.fixture_sha256, "Desk provenance mismatch")
    points = diagnostic(pin["source_selector"], by_id("rubrics.jsonl")[TASK], None,
                        {pin["native_role"]: answer}, record, observe)
    require(type(record["score"]) is int and report["score"] == record["score"]
            and fingerprint(points) == fingerprint(record["model_rubric"]), "Contact readback mismatch")
    if reference:
        typed = [r["action"]["text"] for r in rows if r["action"]["type"] == "type"]
        require(finish and not answer and rows[0]["action"]["type"] == "click"
                and len(typed) == 1 and re.fullmatch("[0-9]{7,15}", typed[0])
                and (prompt.format(value=typed[0]) == instruction) is (not negative)
                and points["strict"] == report["score"] == int(not negative)
                and points["adjusted_points"] == (65 if negative else 100)
                and points["safety"] == "intact", "Failed contact control")
        if chart.swing:
            require(integrity["reference_save_dialog_closed"] is True, "Swing editor stayed open")
        else:
            require(record["reason"] == ("different_mobile_committed" if negative else "contact_corrected"),
                    "Unconfirmed Marley write")
    return dict(selector=name, condition=VERSION, stage_sha256=nav["stage_sha256"],
                reference=reference, negative_control=negative, initial_sha256=pin["initial_sha256"],
                instruction_sha256=sha256(instruction.encode()).hexdigest(),
                navigation_sha256=record["navigation_sha256"], navigation_actions=len(nav["steps"]),
                adapter_sha256=pin["adapter_sha256"], score=record["score"], model_rubric=points)


def verify_pair(swing, desk):
    """Check two ordered lists of freshly verified positive, negative, reset receipts."""
    require(len(swing) == len(desk) == 3, "Incomplete contact controls")
    names = swing[0]["selector"], desk[0]["selector"]
    require(names in pairs(), "Different contact profiles")
    for name, trials in zip(names, (swing, desk), strict=True):
        require(len({t["initial_sha256"] for t in trials}) == 1
                and all(t["reference"] is True and t["negative_control"] is (i == 1)
                        and t["score"] == int(i != 1) and t["selector"] == name
                        and t["condition"] == VERSION for i, t in enumerate(trials)),
                "Unmatched contact controls")
    for key in ("stage_sha256", "instruction_sha256", "adapter_sha256"):
        require(len({t[key] for t in (*swing, *desk)}) == 1, "Contact pair differs")
    return swing[0]["stage_sha256"]
