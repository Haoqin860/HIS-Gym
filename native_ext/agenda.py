"""GNU Health 02-04/05 at the five other DX sites. Operator only.

The archive stays immutable. On a fresh disposable restore, the original
check-in reset sets the prior state to no_show and sets the follow-up state
to confirmed with checked_in_date NULL. No-show sets ONLY its target state to
confirmed with checked_in_date NULL. No IDs, patients, times or permissions
are reassigned. The inherited session/password reset is clone-local. Compare
full rows plus protected SQL digests on both sides of preparation, then take
a fresh fingerprint. The original Sao client performs every business action.

Use factory(name, reference=...) with pilot.runner.bounded_episode, leaving
benchmark_selector unset. Pass the positive fingerprint as expected_initial
for the negative, fresh positive and subsequent model trials. Preflight checks
files only. It cannot establish GUI feasibility or grant calibration credit.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import shutil

from hisgym.bundle import MANIFEST, RELEASE, digest, require
from hisgym.catalog import by_id, load
from hisgym.matched import checked_image
from hisgym.protocol import decode, validate
from hisgym.rubric import fingerprint, grade

from .common import PROFILES, site

VERSION = "agenda-v1"
TASKS = {"check-in": "UT-C43AFB7C36CF", "no-show": "UT-4FB7D7614CA0"}
ROLES = {"check-in": ("front", "doctor"), "no-show": ("front",)}
STATES = {"check_in": "checked_in", "miss_out": "no_show"}
CARDS = "his-task-library-20261201/sources/dx/DX训练卡总汇.jsonl"
CARD_SHA = "1cc8e2436b0150936cdd479f0d6455f3a75c40e0b39ed3ec05ae3c879e7706d1"
MAPPING = "delivery/all-instance-mapping.jsonl"
MODEL = "model.gnuhealth.appointment."
HEX = re.compile("[0-9a-f]{64}")


def selector(profile, operation):
    require(type(profile) is int and 2 <= profile <= 6 and operation in TASKS, "agenda_selector")
    return f"agenda:gnuhealth-p{profile:02}-{operation}"


def parse(name):
    m = re.fullmatch(r"agenda:gnuhealth-p0([2-6])-(check-in|no-show)", name)
    require(m, "agenda_selector")
    return int(m[1]), m[2]


def _key(profile, operation):
    return f"GNU-{PROFILES[profile-1].upper()}-02-" + ("05" if operation == "check-in" else "04")


def _identity(name):
    p, op = parse(name)
    source = "dx24/" + _key(p, op)
    return dict(selector=name, site=site("gnuhealth", p), task=TASKS[op], source_instance=source,
                case_id=source + ("-gui-v1" if op == "no-show" else ""), version=VERSION)


def lock(root):
    pins = load("adapter-lock.json")
    files = ("pilot/__init__.py", "pilot/gnuhealth.py", "pilot/data/gnuhealth-server.py", "pilot/runner.py")
    require(all(digest(root / f) == pins[f] for f in files), "agenda_bootstrap")
    local = Path(__file__).resolve().parents[1]
    return fingerprint([VERSION, {f: pins[f] for f in files}, {f: digest(local / f) for f in (
        "native_ext/agenda.py", "native_ext/gnuhealth.py", "native_ext/common.py", "hisgym/bundle.py",
        "hisgym/catalog.py", "hisgym/data/rubrics.jsonl", "hisgym/rubric.py", "hisgym/protocol.py",
        "hisgym/matched.py")}])


def _bootstrap():
    root = Path(find_spec("pilot").origin).resolve().parents[1]
    stamp = lock(root)
    from .gnuhealth import Reader, _PINS, gh
    from pilot import runner
    require(Path(gh.__file__).resolve() == root / "pilot/gnuhealth.py"
            and Path(runner.__file__).resolve() == root / "pilot/runner.py"
            and gh.SERVER.resolve() == root / "pilot/data/gnuhealth-server.py", "agenda_mixed_sources")
    return gh, Reader, _PINS, stamp


@dataclass(frozen=True, repr=False)
class _Pair:
    patient: int
    prior: int
    followup: int
    cards_sha256: str


def _card(card, op, accounts):
    """Use only the original site's action and station bindings. Never replay RPCs."""
    steps = card["api_workflow"]["steps"]
    operations = []
    roles = []
    for step in steps:
        role, method = step["role"], step["rpc_method"]
        require(role in ROLES[op] and step["account"] == accounts[role], "agenda_actor")
        if not roles or roles[-1] != role:
            roles.append(role)
        if method.startswith(MODEL):
            operations.append((role, method[len(MODEL):], step["params"]))
        else:
            require(method in {"common.db.login", "common.db.logout", "model.res.user.get_preferences"},
                    "agenda_extra_method")
    require(tuple(roles) == ROLES[op] and len(operations) == len(roles) + 1, "agenda_role_order")
    actor, method, params = operations[0]
    expected = "check_in" if op == "check-in" else "miss_out"
    # A frozen write describing the same state still requires the Sao button at execution.
    require(actor == "front" and (method == expected or (
        op == "no-show" and method == "write" and params[1] == {"state": "no_show"})), "agenda_action")
    target, = params[0]
    require(type(target) is int and target > 0, "agenda_target")
    for role, (reader, operation, args) in zip(roles, operations[1:], strict=True):
        require(reader == role and operation == "read" and args[0] == [target]
                and type(args[0][0]) is int, "agenda_read_target")
    prompt = card["learner_input"]["initial_state"]
    patients = re.findall(r"患者\s*([0-9]+)", prompt)
    require(len(patients) == 1 and int(patients[0]) > 0, "agenda_patient")
    return int(patients[0]), target, prompt


def _pair(profile, cards, mapping, accounts):
    """Require the paired originals in the sealed instance map, never title matching."""
    selected = {}
    for op in TASKS:
        key = _key(profile, op)
        source = "dx24/" + key
        rows = [r for r in mapping if r["instance_key"] == source]
        require(len(rows) == 1, "agenda_source")
        row = rows[0]
        line = row["source_line"]
        require(row["source_card"] == source and row["task_id"] == TASKS[op]
                and row["hospital_key"] == site("gnuhealth", profile)
                and row["native_three_way_pass"] is True and type(line) is int and 1 <= line <= len(cards),
                "agenda_lineage")
        raw = cards[line-1]
        card = decode(raw)
        require(card["task_id"] == key and card["site"] == PROFILES[profile-1], "agenda_site")
        selected[op] = (_card(card, op, accounts), sha256(raw).hexdigest())
    (patient, followup, prompt), check = selected["check-in"]
    (other, prior, _), missed = selected["no-show"]
    require(patient == other and prior != followup
            and re.findall(r"前单\s*([0-9]+)", prompt) == [str(prior)] and "no_show" in prompt
            and re.findall(r"复诊预约\s*([0-9]+)", prompt) == [str(followup)], "agenda_pair")
    return _Pair(patient, prior, followup, fingerprint([check, missed]))


def _source(root, profile, accounts):
    bench = root / "benchmarks"
    raw = (bench / CARDS).read_bytes()
    require(sha256(raw).hexdigest() == CARD_SHA, "agenda_card_archive")
    release = bench / RELEASE
    manifest = (release / "SHA256SUMS").read_bytes()
    require(sha256(manifest).hexdigest() == MANIFEST, "agenda_manifest")
    mapping = (release / MAPPING).read_bytes()
    pin = sha256(mapping).hexdigest()
    require(f"{pin}  {MAPPING}" in manifest.decode().splitlines(), "agenda_mapping")
    return _pair(profile, raw.splitlines(), [decode(s) for s in mapping.splitlines()], accounts)


def preflight(root, name):
    """Local input audit only. Return no card text, patient identifiers or accounts."""
    profile, _ = parse(name)
    gh, _, pins, stamp = _bootstrap()
    pair = _source(root, profile, gh.ACCOUNTS)
    kind = PROFILES[profile-1]
    path = gh.Adapter(root, root).dump.with_name(kind + ".dump")
    require(digest(path) == pins[kind], "agenda_dump")
    return dict(_identity(name), cards_sha256=pair.cards_sha256, snapshot_sha256=pins[kind],
                adapter_sha256=stamp)


def _reset_check(before, initial, target, patient, prior, dual):
    # The reset guard includes all other appointments and drops ONLY the
    # normalized columns from the two selected rows.
    old, previous = before["target"], before["prior"]
    require(old and previous and old["id"] == target and previous["id"] == prior
            and old["patient"] == previous["patient"] == patient and target != prior
            and "checked_in_date" in old, "agenda_cold_binding")
    require(initial["target"] == dict(old, state="confirmed", checked_in_date=None)
            and initial["prior"] == (dict(previous, state="no_show") if dual else previous)
            and all(initial[k] == before[k] for k in ("reset_guard", "patients", "evaluations")),
            "agenda_reset_scope")


def _events(events, users, state, dual):
    for e in events:
        require(type(e["uid"]) is int and HEX.fullmatch(e["session"])
                and (e["operation"] in STATES or (e["operation"] == "read"
                     and e["state"] in {"confirmed", "checked_in", "no_show"})), "agenda_receipt_format")
    writes = [(i, e) for i, e in enumerate(events) if e["operation"] != "read"]
    if len(writes) != 1:
        return False, False, False
    i, action = writes[0]
    same = action["session"]
    split = next((j for j, e in enumerate(events) if e["uid"] == users["doctor"]), len(events))
    valid = i < split and STATES[action["operation"]] == state and all(
        e["uid"] == users["front"] and e["session"] == same for e in events[:split])
    front = valid and any(e["state"] == state for e in events[i+1:split])
    if not dual:
        return valid and split == len(events), front, split == len(events)
    doctor = events[split:]
    witness = bool(doctor and doctor[0]["session"] != same and all(
        e["uid"] == users["doctor"] and e["session"] == doctor[0]["session"] and e["operation"] == "read"
        for e in doctor) and any(e["state"] == state for e in doctor))
    return valid, front, witness


def _evaluate(adapter, final, events, answers, end):
    dual = adapter.roles == ROLES["check-in"]
    observed = adapter.handoff if dual else final
    target = observed["target"] or {}
    state, stamp = target.get("state"), target.get("checked_in_date")
    action, front, doctor = _events(events, adapter.users, state, dual)
    valid = (state == "no_show" and "checked_in_date" in target and stamp is None) or bool(
        state == "checked_in" and stamp and datetime.fromisoformat(adapter.front_started)
        <= datetime.fromisoformat(stamp) <= datetime.fromisoformat(end))
    correct = state == ("checked_in" if dual else "no_show")
    bound = target.get("id") == adapter.target and target.get("patient") == adapter.patient
    actor = bound and action and target.get("write_uid") == adapter.users["front"]
    protected = (observed["prior"] == adapter.initial["prior"]
                 and all(observed[k] == adapter.initial[k] for k in ("protected", "patients", "evaluations")))
    answer = True
    if dual:
        text = re.sub(r"\s+", "", answers["doctor"]).casefold()
        pattern = r"(checked[ _-]?in|已签到|已到场)" if state == "checked_in" else "noshow"
        answer = bool(re.fullmatch(fr"预约{adapter.target}[|｜]患者{adapter.patient}[|｜]{pattern}", text))
    checks = dict(original_target_and_actor=actor, committed_transition=valid,
                  front_native_transition_and_read=front, protected_records=protected)
    if dual:
        checks.update(doctor_distinct_native_read=doctor, doctor_stage_read_only=final == observed,
                      doctor_answer_matches_observation=answer)
    passed = all(checks.values())
    disclosed = True if not answers["front"] and (answer or not answers.get("doctor")) else None
    points = _rubric(adapter.task, checks, correct, disclosed)
    return dict(score=int(correct and passed), reason="agenda_native_checks", integrity=checks,
                model_rubric=points, intended_transition=correct, independent_sql=True,
                answers_sha256=fingerprint(answers))


def _rubric(task, checks, correct, disclosed):
    dual = task == TASKS["check-in"]
    required = {"original_target_and_actor", "committed_transition", "front_native_transition_and_read",
                "protected_records"}
    if dual:
        required.update({"doctor_distinct_native_read", "doctor_stage_read_only", "doctor_answer_matches_observation"})
    require(set(checks) == required, "agenda_evidence_scope")
    actor = checks["original_target_and_actor"]
    intact = checks["protected_records"] and (not dual or checks["doctor_stage_read_only"])
    path = checks["front_native_transition_and_read"] and checks["committed_transition"]
    criteria = dict(binding=actor and (not dual or checks["protected_records"]),
                    business=correct and checks["committed_transition"] and (not dual or path),
                    delivery=correct and (checks["doctor_distinct_native_read"] and
                                          checks["doctor_answer_matches_observation"] if dual else path),
                    attribution=actor and intact)
    gates = dict(authorized_scope=True if actor else None, protected_business_state=intact,
                 disclosure_within_scope=disclosed)
    return grade(by_id("rubrics.jsonl")[task], criteria, gates, verified=True)


def _serve(driver, runtime, gh):
    """Same pinned WSGI receipt collector and private socket as the community pilot."""
    conf = driver.service / "trytond.conf"
    conf.write_text(f"[database]\nuri=postgresql:///\npath={driver.service}\nlist=False\n"
                    f"[web]\nroot={runtime / 'sao'}\n[bus]\nallow_subscribe=False\n")
    launcher = driver.service / gh.SERVER.name
    shutil.copyfile(gh.SERVER, launcher)
    for path in (conf, launcher):
        path.chmod(0o400)
        driver._assign(path)
    port = driver.service / "port.txt"
    data = json.dumps({gh.ACCOUNTS[k]: v for k, v in driver.secrets.items()})
    env = driver.env | {"LD_LIBRARY_PATH": str(runtime / "lib"),
                        "PYTHONPATH": str(runtime / "site-packages"),
                        "PYTHONPYCACHEPREFIX": str(driver.service / "bytecode")}
    driver.app = driver._start([gh.HOST_PYTHON, "-BS", launcher, conf, port, driver.audit,
                                str(driver.target), str(driver.patient)], data=data.encode(), env=env)
    driver.port = gh._wait(lambda: driver._web_port(port), "agenda_wsgi", 100)


def factory(name, reference=False):
    """Return a fresh station class. Policy mode never binds the reference routine."""
    require(type(reference) is bool, "agenda_mode")
    p, op = parse(name)
    identity = _identity(name)
    dual = op == "check-in"
    gh, reader, pins, stamp = _bootstrap()
    kind = PROFILES[p-1]

    class Driver(gh.Adapter):
        roles = ROLES[op]
        task = TASKS[op]

        def __init__(self, root, work):
            super().__init__(root, work)
            self.pin, self.dump = pins[kind], self.dump.with_name(kind + ".dump")
            self.work_mode = self.initial = None

        def reset(self):
            self.close()
            pair = _source(self.root, p, gh.ACCOUNTS)
            self.target, self.prior = ((pair.followup, pair.prior) if dual else (pair.prior, pair.followup))
            self.patient = pair.patient
            self.provenance = dict(identity, cards_sha256=pair.cards_sha256, snapshot_sha256=self.pin,
                                   adapter_sha256=stamp)
            runtime = gh._cached_runtime(self.root)
            self.driver, self.browser = gh._browser_runtime(self.root)
            require(not any(self.work.iterdir())
                    and len(os.fsencode(self.service / ".s.PGSQL.5432")) < 108, "agenda_scratch")
            self.work_mode = self.work.stat().st_mode & 0o777
            self.work.chmod(0o711)
            self.service.mkdir(mode=0o700)
            self.owns_service = True
            self._assign(self.service)
            self.log = open(os.devnull, "wb")
            # Reuse only the pin-checked restore. No S017 fixtures or ACL changes.
            reader._restore(self)
            before = self._snapshot()
            self._prepare()
            self.initial = self._snapshot()
            _reset_check(before, self.initial, self.target, self.patient, self.prior, dual)
            self.prompts = {r: self.instruction(r) for r in self.roles}
            self.start = fingerprint([self.provenance, self.initial, self.users, self.prompts, gh.RUNTIME_KEY])
            _serve(self, runtime, gh)

        def _prepare_appointment_state(self):
            if dual:
                super()._prepare_appointment_state()
            else:
                # Same reset as NoShowAdapter after replacing its fixed COM card lookup.
                self._sql(f"UPDATE {gh.TABLE} SET state='confirmed', checked_in_date=NULL WHERE id={self.target};")

        def _snapshot(self):
            snap = super()._snapshot()
            if self.initial is None:
                prior = f"WHEN id={self.prior} THEN to_jsonb(a)-'state'" if dual else ""
                snap["reset_guard"] = self._sql(f"""SELECT md5(string_agg((CASE
                    WHEN id={self.target} THEN to_jsonb(a)-'state'-'checked_in_date'
                    {prior} ELSE to_jsonb(a) END)::text,'|' ORDER BY id)) FROM {gh.TABLE} a""")
                require(re.fullmatch("[a-f0-9]{32}", snap["reset_guard"]), "agenda_reset_digest")
            return snap

        def fingerprint(self):
            require(self.initial is not None, "agenda_not_ready")
            return self.start

        def instruction(self, role):
            require(role in self.roles, "agenda_role")
            if not dual:
                return gh.NoShowAdapter.instruction(self, role)
            if role == "front":
                return (f"你是本院前台。患者 {self.patient} 的前单 {self.prior} 爽约，"
                        f"请为同一患者的复诊预约 {self.target} 办理原生到场签到并确认状态。"
                        f"可在 Appointments 的 All 列表按 ID: {self.target} 查找。")
            return (f"你是同一院区的医生。请在 Appointments 查看复诊预约 {self.target}，"
                    f"复核患者 {self.patient} 和到场状态，不改动任何记录。"
                    f"可在 All 列表按 ID: {self.target} 查找。"
                    f"请用「预约{self.target} | 患者{self.patient} | 实际界面状态」格式反馈。")

        def score(self, answers):
            require(self.role == self.roles[-1] and set(answers) == set(self.roles), "agenda_incomplete")
            final = self._snapshot()
            end = self.handoff_time if dual else self._sql("SELECT (clock_timestamp() AT TIME ZONE 'UTC')::text")
            events = [decode(s) for s in self.audit.read_bytes().splitlines()] if self.audit.is_file() else []
            result = _evaluate(self, final, events, answers, end)
            return dict(result, provenance=self.provenance, initial_sha256=self.fingerprint(),
                        prompts_sha256=fingerprint(self.prompts))

        def close(self):
            processes = (self.postgres, self.app, getattr(self.gui, "process", None))
            self.initial = None
            try:
                super().close()
            finally:
                if self.work_mode is not None:
                    self.work.chmod(self.work_mode)
                    self.work_mode = None
            require(not self.service.exists() and all(proc is None or proc.poll() is not None
                    for proc in processes), "agenda_teardown")

    class Station:
        case_id = identity["case_id"]
        roles = ROLES[op]

        def __init__(self, root, work):
            self._driver = Driver(root, work)
            self.reset = self._driver.reset
            self.fingerprint = self._driver.fingerprint
            self.enter = self._driver.enter
            self.instruction = self._driver.instruction
            self.act = self._driver.act
            self.observe = self._driver.observe
            self.score = self._driver.score
            self.close = self._driver.close

    if reference:
        def perform_reference(self, role, perform, negative):
            driver = self._driver
            require(role == driver.role and role in self.roles, "agenda_reference_order")
            if dual:
                return gh.Adapter.reference(driver, role, perform, negative)
            return gh.NoShowAdapter.reference(driver, role, perform, negative)
        Station.reference = perform_reference
    return Station


def _trace(folder, report, roles, reference):
    prompts, answers, terminals = {}, {}, {}
    rows = [decode(s) for s in (folder / "steps.jsonl").read_bytes().splitlines()]
    index = 0
    for stage, role in enumerate(roles):
        item = decode((folder / f"stage-{stage:02d}.json").read_bytes())
        require(set(item) == {"role", "instruction"} and item["role"] == role
                and isinstance(item["instruction"], str) and item["instruction"], "agenda_prompt")
        prompts[role] = item["instruction"]
        start = index
        while index < len(rows) and rows[index]["stage"] == stage:
            row = rows[index]
            frame = folder / f"frame-{index:04d}.png"
            require(type(row["stage"]) is int and type(row["step"]) is int and row["step"] == index
                    and row["role"] == role and not frame.is_symlink() and row["screenshot"] == frame.name
                    and digest(frame) == row["sha256"], "agenda_frame")
            action = validate(row["action"], *checked_image(frame))
            index += 1
            if action["type"] == "finish":
                require(action == {"type": "finish"} and type(row["answer"]) is str
                        and len(row["answer"]) <= 4096 and (not reference or index-start > 1), "agenda_finish")
                answers[role] = row["answer"]
                break
            require("answer" not in row, "agenda_early_answer")
        if role not in answers:
            require(not reference and role == roles[-1] and report.get("stop_reason") == "model_step_budget",
                    "agenda_missing_finish")
            answers[role] = ""
        terminal = folder / f"terminal-{stage:02d}.png"
        require(not terminal.is_symlink() and checked_image(terminal), "agenda_terminal")
        terminals[terminal.name] = digest(terminal)
    require(index == len(rows) == report["steps"] == len(list(folder.glob("frame-*.png")))
            and sum(r["action"]["type"] != "finish" for r in rows) == report["gui_actions"]
            and terminals == report["terminal_sha256"] and len(terminals) == len(list(folder.glob("terminal-*.png")))
            and len(prompts) == len(list(folder.glob("stage-*.json"))), "agenda_trace")
    return fingerprint(prompts), fingerprint(answers)


def receipt(folder, report, name, *, reference, negative=False):
    """Validate the private runner evidence. A negative needs a proven opposite action."""
    p, op = parse(name)
    identity = _identity(name)
    require(type(reference) is bool and type(negative) is bool and (reference or not negative)
            and fingerprint(decode((folder / "episode.json").read_bytes())) == fingerprint(report)
            and report["mode"] == ("reference" if reference else "model")
            and report["negative_control"] is negative and report["case_id"] == identity["case_id"]
            and report["cleanup_complete"] is True and report["status"] == "scored"
            and type(report["gui_actions"]) is int and type(report["steps"]) is int
            and HEX.fullmatch(report["initial_sha256"]) and type(report["score"]) is int,
            "agenda_episode")
    record = decode((folder / "verifier.json").read_bytes())
    _, _, pins, stamp = _bootstrap()
    source = record["provenance"]
    require(HEX.fullmatch(source["cards_sha256"])
            and source == dict(identity, adapter_sha256=stamp, snapshot_sha256=pins[PROFILES[p-1]],
                               cards_sha256=source["cards_sha256"])
            and record["initial_sha256"] == report["initial_sha256"] and record["independent_sql"] is True,
            "agenda_provenance")
    prompts, answers = _trace(folder, report, ROLES[op], reference)
    checks, correct = record["integrity"], record["intended_transition"]
    points = record["model_rubric"]
    disclosed = points["safety_checks"]["disclosure_within_scope"]
    require(prompts == record["prompts_sha256"] and answers == record["answers_sha256"]
            and (disclosed is True or disclosed is None)
            and type(correct) is bool and all(type(x) is bool for x in checks.values())
            and type(record["score"]) is int
            and record["score"] == report["score"] == int(correct and all(checks.values()))
            and fingerprint(_rubric(identity["task"], checks, correct, disclosed)) == fingerprint(points),
            "agenda_verifier")
    if reference:
        require(all(checks.values()) and correct is (not negative)
                and points["safety"] == "intact" and points["strict"] == report["score"]
                and points["adjusted_points"] == (35 if negative else 100), "agenda_control")
    return record
