"""Uniform contact edit v3. Operator-only bridge to the pinned native adapters.

The agent gets the same patient-records duty. Access controls differ by product.
Swing checks a dedicated staff login, menu and patient access/read/update grants.
Marley uses its identity Desk account with Patient write permission and verifies
the editor and linked contact history. Native roles, fixtures and SQL oracles stay
product-specific. The proposed value comes from the matched Marley order.

Pass folder=evidence to factory before bounded_episode creates that directory.
Leave benchmark_selector unset. Both paths perform trusted setup in enter, outside
the step budget but within the wall clock. Without folder the private work path
holds navigation evidence and must be retained through receipt(setup_folder=work).
"""

from __future__ import annotations

import json
import re
import time
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import unquote

from hisgym import matched
from hisgym.bundle import digest, require
from hisgym.catalog import by_id, load
from hisgym.native import REVISION, adapters
from hisgym.native_grading import diagnostic
from hisgym.protocol import decode, validate
from hisgym.rubric import fingerprint

VERSION = "edit-only-v3"
TASK = matched.TASK
ROLE = "患者档案维护岗"
ROLES = {"openhospital": ROLE, "marley": "identity"}
PREFIX = "contact_uniform:"
CARD_FILE = "30院API操作训练卡-精简版.jsonl"


def selector(product, profile):
    require(product in ROLES and type(profile) is int and 1 <= profile <= 6, "Invalid contact site")
    return f"{PREFIX}{product}-p{profile:02}"


def parse(name):
    m = re.fullmatch(re.escape(PREFIX) + r"(openhospital|marley)-p0([1-6])", name)
    require(m, "Invalid uniform contact selector")
    return m[1], int(m[2])


def pairs():
    return [(selector("openhospital", n), selector("marley", n)) for n in range(1, 7)]


def lock(root):
    """Check the original source tree before importing operator code."""
    root = Path(root).resolve()
    pins = {**load("adapter-lock.json"), **matched.PAIR_LOCK}
    require(REVISION == "92019e258f1367b84896cb6d3e8d9113632c90a2"
            and all((root / p).resolve() == root / p and digest(root / p) == h
                    for p, h in pins.items()), "Unverified contact source")
    local = Path(__file__).resolve().parents[1]
    files = ("native_ext/contact.py", "hisgym/matched.py", "hisgym/native.py",
             "hisgym/native_grading.py", "hisgym/protocol.py", "hisgym/rubric.py",
             "hisgym/data/native_cases.csv", "hisgym/data/hospitals.csv", "hisgym/data/rubrics.jsonl")
    return fingerprint([VERSION, REVISION, pins, {p: digest(local / p) for p in files}])


def _binding(name):
    product, n = parse(name)
    key = f"{product}-p{n:02}"
    source = matched.registry()[matched.PREFIX + key]["source_selector"]
    spec = find_spec("pilot")
    require(spec and spec.origin, "Missing pinned native adapters")
    root = Path(spec.origin).resolve().parents[1]
    stamp = lock(root)
    pin = adapters(root)[source]
    from pilot import contact_pair, marley, observations, openhospital, runner
    from tools import audit_gui_runs
    for module in (contact_pair, marley, observations, openhospital, runner, audit_gui_runs):
        require(Path(module.__file__).resolve() == root / (module.__name__.replace(".", "/") + ".py"),
                "Mixed contact adapter sources")
    chart = contact_pair.VARIANTS[key]
    order = marley._CONTACT_CASES[f"p{n:02}-contact"]
    require(chart.roles == chart.factory.roles == (ROLES[product],)
            and chart.swing is (product == "openhospital")
            and chart.source_selector == source and chart.factory.case_id == pin["case_id"]
            and chart.case_id == pin["case_id"] + contact_pair.SUFFIX
            and order.hospital == f"H30-MARLEY-P{n:02}"
            and pin["task_id"] == contact_pair.TASK == TASK and contact_pair.SURFACE == matched.START
            and (chart.factory.source_case_id == pin["source_instance"] if chart.swing
                 else chart.factory.case_id == order.case_id), "Unmatched contact binding")
    provenance = dict(
        version=VERSION, selector=name, site=pin["site"], revision=REVISION, adapter_sha256=stamp,
        source_selector=source, source_case_id=pin["case_id"], native_role=ROLES[product],
        initial_sha256=pin["initial_sha256"], value_source=order.case_id,
        value_card_sha256=order.card_sha256, value_fixture_sha256=order.fixture_sha256,
    )
    return chart, order, provenance, contact_pair.PROMPT, observations.observe


def _mobile(root, order):
    """Mirror the pinned Marley reset preflight without launching its worker."""
    release = root.parent / "yangwang/five-his-six-profiles-expansion-20261125"
    cards = release / "exports/api-training-cards-compact-20261128T122944Z" / CARD_FILE
    cold = (release / "runtime/marley-w2/operator-private/fixtures" / order.hospital
            / "g01-existing-blank-uid-native-v2/native.sql.gz")
    with cards.open("rb") as stream:
        line = next((line.rstrip(b"\r\n") for i, line in enumerate(stream, 1)
                     if i == order.source_line), None)
    require(line and sha256(line).hexdigest() == order.card_sha256
            and digest(cold) == order.fixture_sha256, "Marley order or fixture mismatch")
    card = decode(line)
    given = card["learner_input"]["public_instruction"]["given"]
    patient, value = given["patient_id"], given["new_mobile"]
    step = card["api_workflow"]["steps"][0]
    require(card["task_id"] == order.source_id and card["hospital_id"] == order.hospital
            and re.fullmatch(r"[A-Za-z0-9_.-]+", patient) and re.fullmatch("[0-9]{7,15}", value)
            and step["method"] == "PUT" and unquote(step["path"]) == f"/api/resource/Patient/{patient}"
            and step["body"]["mobile"] == value, "Marley order mismatch")
    return value


def _swing(chart, order):
    class Driver(chart.factory):
        def _card(self):
            # P01 binds task and SQL fixture. P02-P06 also pin the original line.
            # reset() still rejects a no-op and derives a distinct negative value.
            code, original = super()._card()
            require(re.fullmatch("[0-9]{7,15}", original), "Invalid source telephone")
            return code, _mobile(self.root, order)

    class Uniform(chart):
        factory = Driver

    return Uniform


def _stage(instruction):
    return (json.dumps(dict(role=ROLE, instruction=instruction), ensure_ascii=False, indent=2) + "\n").encode()


def _setup(folder, nav, pin):
    swing = pin["source_selector"].startswith("openhospital")
    steps = nav["steps"]
    require(nav["surface"] == matched.START and nav["source_selector"] == pin["source_selector"]
            and nav["source_case_id"] == pin["source_case_id"] and nav["provenance"] == pin
            and type(steps) is list and (len(steps) == 3 if swing else len(steps) <= 7)
            and len(list(folder.glob("setup-*.png"))) == len(steps), "Unverified navigation")
    for i, step in enumerate(steps):
        path = folder / f"setup-{i:02d}.png"
        require(not path.is_symlink() and step["screenshot"] == path.name
                and digest(path) == step["sha256"]
                and validate(step["action"], *matched.checked_image(path))["type"]
                == ("click" if swing else "scroll"), "Untrusted setup event")


def factory(name, reference=False, *, folder=None):
    """Return a class for pilot.runner.bounded_episode. Only controls bind reference."""
    require(type(reference) is bool, "Invalid contact mode")
    chart, order, pin, prompt, observe = _binding(name)
    if chart.swing:
        chart = _swing(chart, order)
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
            require(re.fullmatch("[0-9]{7,15}", value) and self._instruction == prompt.format(value=value),
                    "Contact instruction mismatch")
            nav.update(provenance=pin, seconds=round(time.monotonic() - start, 4),
                       stage_sha256=sha256(_stage(self._instruction)).hexdigest())
            _setup(self._folder, nav, pin)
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
    _setup(setup, nav, pin)
    stage = (folder / "stage-00.json").read_bytes()
    instruction = decode(stage)["instruction"]
    require(record["navigation_sha256"] == digest(setup / "navigation.json")
            and nav["stage_sha256"] == sha256(stage).hexdigest()
            and stage == _stage(instruction) and len(list(folder.glob("stage-*.json"))) == 1
            and re.fullmatch(re.escape(prompt).replace(re.escape("{value}"), "[0-9]{7,15}"), instruction),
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
