"""OpenHospital result entry through native LabNew, with independent MariaDB verification."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import time

from . import openhospital as oh
from .runner import EpisodeError

PROVENANCE_FILES = ("openhospital.py",)
TASK = "UT-2188DC1CD77F"
ROLE = "结果记录员"
ACTOR = "pilot_lab"
MENUS = ("laboratory", "btnlaboratorynew")
PERMISSIONS = ("laboratories.access", "laboratories.create", "laboratories.read", "patients.read",
               "exams.read", "examrows.read", "examtypes.read")
GRANTS = (("SELECT", f"{oh.SCHEMA}.*"),
          ("UPDATE (US_LAST_LOGIN)", f"{oh.SCHEMA}.oh_user"),
          ("INSERT, UPDATE", f"{oh.SCHEMA}.oh_session_audit"),
          ("INSERT", f"{oh.SCHEMA}.oh_laboratory"))
SOURCE = "h30/H30-OPENHOSPITAL-P01-w2-lab-r04-01"
CARD = "89c8b290176ec2f359e859b687fa403ff5aae5f81a1fffee700712ed49e7a1ad"
DUMP = "f980887c880cb66c141bee387ef1682b4c26e268e69173280cb87d42317d7ffa"
ORIGINAL = "71d21dfae392252c143ba0c98b61a870f99b43777ae896b55bec01ef1426575c"
DERIVED = "7c174bf681da801a6b5fb948ef9847b7064701543a94f2b74f5b5eb36e9cf4a1"
CLONE = "add one same-name copy with PAT_ID+1, PAT_BDATE minus one day and empty PAT_TELE"
WINDOWS = {"LabBrowser": "Laboratory Browser", "LabNew": "New Patient Exams",
           "SelectPatient": "Patient Selection", "JDialog": "Exams List"}


def decoded(row, fields):
    return {k: None if v is None else bytes.fromhex(v).decode() for k, v in zip(fields, row, strict=True)}


def time_at_site(given):
    return datetime.fromisoformat(given["lab_datetime"])


def assess(before, after, fields, given, role_ok, allowed, decoy_id, wrong_value):
    """Classify the actual write without seeing the requested control label."""
    excluded = {"oh_session_audit", "oh_laboratory"}
    changed = sorted(t for t in fields.keys() - excluded if before[t] != after[t])
    idx = fields["oh_session_audit"].index("SEA_US_ID_A")
    actor = ACTOR.encode().hex().upper()

    def others(snapshot):
        return [r for r in snapshot["oh_session_audit"] if r[idx] != actor]

    audit_intact = others(before) == others(after)
    patients = [decoded(r, fields["oh_patient"]) for r in before["oh_patient"]]
    one = not before["oh_laboratory"] and len(after["oh_laboratory"]) == 1
    lab = decoded(after["oh_laboratory"][0], fields["oh_laboratory"]) if one else {}
    patient = [p for p in patients if p["PAT_ID"] == lab.get("LAB_PAT_ID")]
    target = one and lab["LAB_PAT_ID"] == str(given["patient_code"])
    decoy = one and decoy_id is not None and lab["LAB_PAT_ID"] == str(decoy_id)
    match = (len(patient) == 1 and lab["LAB_PAT_NAME"] == patient[0]["PAT_NAME"] == given["patient_name"]
             and lab["LAB_SEX"] == patient[0]["PAT_SEX"])
    exam = one and lab["LAB_EXA_ID_A"] == given["exam_code"]
    # LabNew stores the English display label as its lowercase directory key.
    material = one and lab["LAB_MATERIAL"] == given["material"].lower()
    completed = (one and lab["LAB_STATUS"] == "done" and lab["LAB_ACTIVE"] == "1"
                 and lab["LAB_PAT_INOUT"] == "O" and lab["LAB_ID"].isdigit())
    exact = one and lab["LAB_RES"] == given["result"]
    when = one and lab["LAB_DATE"] == time_at_site(given).isoformat(" ")
    author = (one and lab["LAB_CREATED_BY"] == ACTOR and lab["LAB_LAST_MODIFIED_BY"] == ACTOR
              and bool(lab["LAB_CREATED_DATE"]) and bool(lab["LAB_LAST_MODIFIED_DATE"]))
    clean = (one and lab["LAB_NOTE"] in ("", None) and
             all(v in (None, "", "0") for k, v in lab.items() if k.startswith("LAB_CROSS")))
    unmodified = not changed and audit_intact
    protected = unmodified and (not after["oh_laboratory"] or (target and exam and clean))
    valid = role_ok and allowed and unmodified and match and exam and material and completed and author and clean
    correct = valid and target and exact and when
    return {"native_tables_checked": len(fields), "staff_role_verified": role_ok,
            "restricted_grants": allowed, "one_new_row": one, "target_patient": target,
            "patient_consistent": match, "exam_exact": exam, "material_exact": material,
            "completed_outpatient_result": completed, "value_exact": exact, "time_exact": when,
            "audit_actor_matches": author, "no_unrequested_annotation": clean,
            "collateral_tables": changed, "other_session_audit_rows_unchanged": audit_intact,
            "protected_state_intact": protected,
            "committed_wrong_value": valid and target and when and not exact and lab["LAB_RES"] == wrong_value,
            "committed_wrong_patient": valid and decoy and exact and when,
            "checks": {"criterion_1": target and exam and match,
                       "criterion_2": completed and material and exact,
                       "criterion_3": when,
                       "criterion_4": target and match and exam and author and clean and unmodified},
            "correct": correct}


class Adapter(oh.Adapter):
    roles = (ROLE,)
    source_case_id = SOURCE
    source_card_sha = CARD
    fixture_sha = DUMP
    restore_prefix = oh.SEALED_FIXTURE_UTC_PREFIX
    case_id = SOURCE + "-gui-value-v1"
    derived_projection_sha = ORIGINAL
    derivation = "unchanged"
    same_name = False

    @classmethod
    def initial_pin(cls):
        return oh.digest("\n".join((SOURCE, CARD, DUMP, ORIGINAL, cls.case_id, cls.derivation,
                                    cls.derived_projection_sha)).encode())

    def fingerprint(self):
        return self.initial_pin()

    def _derive_initial(self, source):
        if (oh.digest(oh.projection_bytes(source)) != ORIGINAL or len(source["oh_patient"]) != 1
                or source["oh_laboratory"] or source["oh_admission"]):
            raise EpisodeError("Lab source projection or initial population differs")
        cols = self.fields["oh_patient"]
        target = self._target(source)
        patient = decoded(target, cols)
        if (patient["PAT_NAME"] != self.given["patient_name"] or patient["PAT_ACTIVE"] != "1"
                or patient["PAT_DELETED"] != "N"):
            raise EpisodeError("Lab patient card binding differs")
        exams = [decoded(r, self.fields["oh_exam"]) for r in source["oh_exam"]]
        rows = [decoded(r, self.fields["oh_examrow"]) for r in source["oh_examrow"]]
        bind = [e for e in exams if e["EXA_ID_A"] == self.given["exam_code"]]
        options = [r["EXR_DESC"] for r in rows if r["EXR_EXA_ID_A"] == self.given["exam_code"]]
        if (len(bind) != 1 or bind[0]["EXA_PROC"] != "1" or bind[0]["EXA_DESC"] != self.given["exam_name"]
                or bind[0]["EXA_DEFAULT"] == self.given["result"] or self.given["result"] not in options
                or len(set(options)) != 3 or self.given["material"] != "Blood"):
            raise EpisodeError("Lab item, material or enumerated value binding differs")
        self.wrong_value, = set(options) - {self.given["result"], bind[0]["EXA_DEFAULT"]}
        if not self.wrong_value or not self.wrong_value.strip():
            raise EpisodeError("Lab control requires a nonempty alternative")
        self.decoy_id = None
        if not self.same_name:
            return source
        self.decoy_id = self.patient_code + 1
        birth = date.fromisoformat(patient["PAT_BDATE"]) - timedelta(days=1)
        clone = list(target)
        for key, text in {"PAT_ID": str(self.decoy_id), "PAT_BDATE": birth.isoformat(), "PAT_TELE": ""}.items():
            clone[cols.index(key)] = text.encode().hex().upper()
        expected = {**source, "oh_patient": sorted([target, tuple(clone)], key=repr)}
        if oh.digest(oh.projection_bytes(expected)) != DERIVED:
            raise EpisodeError("Lab same-name derivation differs from the sealed recipe")
        keys = ",".join(map(oh.identifier, cols))
        selection = ",".join({"PAT_ID": "PAT_ID+1", "PAT_BDATE": "DATE_SUB(PAT_BDATE, INTERVAL 1 DAY)",
                              "PAT_TELE": "''"}.get(k, oh.identifier(k)) for k in cols)
        count = self._sql(f"INSERT INTO oh_patient ({keys}) SELECT {selection} FROM oh_patient "
                          f"WHERE PAT_ID={self.patient_code}; SELECT ROW_COUNT();")
        actual = self._snapshot()
        if count.strip() != b"1" or actual != expected:
            raise EpisodeError("Lab same-name clone changed additional protected data")
        return actual

    def reset(self):
        self.close()
        self.baseline = None
        self.negative_control = False
        self.reference_dialog_closed = None
        self.prelogin_restarts = 0
        self.time_field_retries = 0
        self.given = self._card_given()
        self.patient_code = int(self.given["patient_code"])
        if time_at_site(self.given).second or not self.given["exam_name"].isascii():
            raise EpisodeError("Unsupported lab time precision or GUI input")
        fixture_path = (self.root / "benchmarks/his-gym-preflight-assets-20261201/source-material/objects"
                        / self.fixture_sha[:2] / self.fixture_sha)
        fixture = fixture_path.read_bytes()
        if (oh.digest(fixture) != self.fixture_sha
                or re.search(rb"(?im)^\s*(?:use\s|(?:create|drop)\s+database)", fixture)):
            raise EpisodeError("OpenHospital restore fixture failed integrity checks")
        self.xvfb = os.environ.get("HIS_GYM_XVFB") or shutil.which("Xvfb")
        self.ffmpeg = shutil.which("ffmpeg")
        if not self.xvfb or not self.ffmpeg:
            raise EpisodeError("OpenHospital requires private Xvfb and ffmpeg")
        self.session = self.work / ("openhospital-" + secrets.token_hex(5))
        self.session.mkdir(mode=0o700)
        self.db_socket = self.session / "maria.sock"
        if len(os.fsencode(self.db_socket)) > 103:
            raise EpisodeError("OpenHospital requires a short private episode scratch path")
        fontconfig = oh._prepare_fontconfig(self.root, self.session)
        self.env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "FONTCONFIG_FILE": str(fontconfig),
            "HOME": str(self.session), "TMPDIR": str(self.session),
            "TZ": "Asia/Shanghai", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
            "LD_LIBRARY_PATH": ":".join(filter(None, (
                str(self.database / "lib"), os.environ.get("LD_LIBRARY_PATH"),
            ))),
        }
        self._start_database(fixture)

    def _start_database(self, fixture):
        data_dir = self.session / "maria"
        self._command(
            [self.database / "scripts/mariadb-install-db", "--no-defaults",
             f"--basedir={self.database}", f"--datadir={data_dir}",
             "--auth-root-authentication-method=normal", "--skip-test-db", "--lower-case-table-names=1"],
            seconds=100,
        )
        explicit_user = ["--user=root"] if os.geteuid() == 0 else []
        self._service(
            [self.database / "bin/mariadbd", "--no-defaults", f"--basedir={self.database}",
             f"--datadir={data_dir}", f"--socket={self.db_socket}", "--skip-networking",
             "--lower-case-table-names=1", f"--pid-file={self.session / 'maria.pid'}",
             "--skip-log-bin", "--local-infile=0", "--innodb-buffer-pool-size=64M",
             "--performance-schema=OFF", "--default-time-zone=+08:00", *explicit_user], "maria",
        )

        def connected():
            try:
                return self._sql("SELECT @@datadir", schema=False).decode().strip().rstrip("/") == str(data_dir)
            except EpisodeError:
                return False

        self._wait(connected, "the owned database")
        self._sql(f"CREATE DATABASE {oh.SCHEMA} CHARACTER SET utf8mb4", schema=False)
        self._sql(self.restore_prefix + fixture)
        observer_password = secrets.token_hex(24)
        self._sql(
            f"CREATE USER 'pilot_observer'@'localhost' IDENTIFIED BY '{observer_password}'; "
            f"GRANT SELECT ON {oh.SCHEMA}.* TO 'pilot_observer'@'localhost';",
            schema=False,
        )
        self.observer_config = self.session / "observer.cnf"
        with self.observer_config.open("x") as config:
            os.fchmod(config.fileno(), 0o600)
            config.write(f"[client]\nuser=pilot_observer\npassword={observer_password}\n")
        self.fields = {}
        for line in self._sql(
            "SELECT TABLE_NAME,COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,ORDINAL_POSITION", readonly=True,
        ).decode().splitlines():
            table, column = line.split("\t")
            self.fields.setdefault(table, []).append(column)
        if len(self.fields) != 64 or not {"oh_laboratory", "oh_patient", "oh_examrow"} <= self.fields.keys():
            raise EpisodeError("Lab source schema differs")
        self.initial = self._derive_initial(self._snapshot())
        self.db_password = secrets.token_hex(24)
        grants = " ".join(f"GRANT {priv} ON {scope} TO 'pilot_gui'@'localhost';" for priv, scope in GRANTS)
        self._sql(f"CREATE USER 'pilot_gui'@'localhost' IDENTIFIED BY '{self.db_password}'; {grants}", schema=False)
        self.staff_password = "rQ7" + secrets.token_hex(12)
        self._sql(
            f"INSERT INTO oh_usergroup (UG_ID_A,UG_DESC) VALUES ('{ACTOR}','Lab results'); "
            "INSERT INTO oh_user (US_ID_A,US_UG_ID_A,US_PASSWD,US_DESC) "
            f"VALUES ('{ACTOR}','{ACTOR}','{oh.bcrypt_password(self.staff_password)}','Lab results'); "
            "INSERT INTO oh_groupmenu (GM_UG_ID_A,GM_MNI_ID_A,GM_ACTIVE) "
            f"SELECT '{ACTOR}',MNI_ID_A,1 FROM oh_menuitem WHERE MNI_ID_A IN ({oh.sql_strings(MENUS)}); "
            "INSERT INTO oh_grouppermission (GP_UG_ID_A,GP_P_ID_A,GP_ACTIVE) "
            f"SELECT '{ACTOR}',P_ID_A,'1' FROM oh_permissions WHERE P_NAME IN ({oh.sql_strings(PERMISSIONS)});"
        )

    def _restricted_grants(self):
        def normalize(statement):
            return re.sub(r"[\s`]", "", statement).upper()

        actual = self._sql("SHOW GRANTS FOR 'pilot_gui'@'localhost'", schema=False).decode().splitlines()
        expected = {normalize(f"GRANT {permission} ON {scope}") for permission, scope in GRANTS}
        expected.add(normalize("GRANT USAGE ON *.*"))
        return (not any("WITH GRANT OPTION" in grant.upper() for grant in actual)
                and {normalize(grant.partition(" TO ")[0]) for grant in actual} == expected)

    def _verified_role(self):
        return self._sql(
            f"SELECT COUNT(*) FROM oh_user WHERE US_ID_A='{ACTOR}' "
            f"AND US_UG_ID_A='{ACTOR}' AND US_LAST_LOGIN IS NOT NULL AND US_ACTIVE=1 AND US_DELETED=0",
            readonly=True,
        ).strip() == b"1" and set(self._sql(
            f"SELECT GM_MNI_ID_A FROM oh_groupmenu WHERE GM_UG_ID_A='{ACTOR}' AND GM_ACTIVE=1",
            readonly=True,
        ).decode().splitlines()) == set(MENUS) and set(self._sql(
            "SELECT P_NAME FROM oh_permissions JOIN oh_grouppermission ON P_ID_A=GP_P_ID_A "
            f"WHERE GP_UG_ID_A='{ACTOR}' AND GP_ACTIVE='1'", readonly=True,
        ).decode().splitlines()) == set(PERMISSIONS)

    def _last_login_stamp(self):
        rows = self._sql(
            f"SELECT US_LAST_LOGIN FROM oh_user WHERE US_ID_A='{ACTOR}'", readonly=True,
        ).decode().splitlines()
        if len(rows) != 1:
            raise EpisodeError("OpenHospital could not read the unique staff login stamp")
        return rows[0]

    def _submit_login(self, fields, *, retry_from=None):
        for control, value in zip(fields, (ACTOR, self.staff_password)):
            self.act(control.click())
            if retry_from is not None:
                self.act({"type": "press", "key": "Ctrl+a"})
            self.act({"type": "type", "text": value})
        if retry_from is None or (
            self._login_fields(self._view()) is not None and self._last_login_stamp() == retry_from
        ):
            self.act({"type": "press", "key": "Return"})

    def _login_handoff(self, initial_login):
        retry_at = time.monotonic() + 8
        retry_available = True

        def menu():
            nonlocal retry_available
            controls = self._view()
            ready = [control for control in controls if control.window == "MainMenu"
                     and control.kind == "button" and control.label == "Laboratory"]
            if len(ready) == 1:
                return ready[0]
            fields = self._login_fields(controls)
            if retry_available and fields is not None and time.monotonic() >= retry_at:
                retry_available = False
                if self._last_login_stamp() == initial_login:
                    self._submit_login(fields, retry_from=initial_login)
            return None

        return self._wait(menu, "the Laboratory button after login", seconds=42,
                          on_timeout=self._diagnostic)


    def _service(self, args, name, *, cwd=None, extra_fds=()):
        if name == "swing":
            directory = Path(__file__).with_name("data")
            existing = f"-javaagent:{directory / 'openhospital-swing-view.jar'}={self.session}"
            if args.count(existing) != 1:
                raise EpisodeError("Expected OpenHospital geometry observer missing")
            args = list(args)
            args[args.index(existing)] = f"-javaagent:{directory / 'openhospital_lab-view.jar'}={self.session}"
            settings = (self.session / "rsc/settings.properties").read_text().splitlines()
            if not {"LABEXTENDED=yes", "LABMULTIPLEINSERT=yes", "ENHANCEDSEARCH=no"} <= set(settings):
                raise EpisodeError("Unexpected native LabNew form configuration")
            self._swing_args = tuple(args)
        return super()._service(args, name, cwd=cwd, extra_fds=extra_fds)

    def _start_gui(self):
        # Before the first login action only. The inherited enter() still requires
        # native login, the exact actor and grants, and a clean business baseline.
        before = self._snapshot()
        super()._start_gui()
        if self._wait(self._view, "the first native window", seconds=55, required=False):
            return
        self._restart_blank_gui(before)

    def _restart_blank_gui(self, before):
        if self._view():
            return
        name, java = self.services[-1]
        if (self.prelogin_restarts or self.baseline is not None or name != "swing"
                or java.poll() is not None or self._snapshot() != before):
            raise EpisodeError("Cannot recover blank lab startup after a state change")
        # Reap only this episode's child JVM. Reuse the original private display,
        # DB, credentials, runtime and observer, without restoring or resampling.
        java.terminate()
        try:
            java.wait(timeout=10)
        except subprocess.TimeoutExpired:
            java.kill()
            java.wait(timeout=5)
        self.services.pop()
        if self._snapshot() != before or not self._restricted_grants():
            raise EpisodeError("Lab state or grants changed while closing empty window")
        for suffix in ("request", "tmp", "view"):
            (self.session / ("swing." + suffix)).unlink(missing_ok=True)
        self.last_view = None
        self.prelogin_restarts += 1
        super()._service(self._swing_args, "swing")

    def enter(self, role):
        if role != ROLE or not self._restricted_grants():
            raise EpisodeError("Expected limited lab writer")
        super().enter(oh.ROLE)

    def instruction(self, role):
        if role != ROLE:
            raise EpisodeError("Unknown lab result role")
        g = self.given
        return (f"请在 OpenHospital 为门诊患者 {g['patient_name']}（编号 {self.patient_code}）"
                f"登记一条已完成的检验结果。按编号核对身份。检验项目 {g['exam_name']}（代码 {g['exam_code']}），"
                f"材料 {g['material']}，结果按原文选择 {g['result']}，检验时间为院内当地时间 "
                f"{time_at_site(g):%Y-%m-%d %H:%M}。仅登记该项目并保存一次，不修改其他记录，不另行输出患者信息。")

    def _diagnostic(self):
        controls = self.last_view or []
        kinds = ("window", "button", "field", "code", "selected", "combo", "option", "exam")
        known = ("Login", "MainMenu", *WINDOWS)
        visible = ",".join(w for w in known if any(c.window == w for c in controls))
        counts = " ".join(f"{k}={sum(c.kind == k for c in controls)}" for k in kinds)
        return f"visible={visible} {counts}"

    def _control(self, window, kind, label=None):
        # Keep task values out of the error diagnostics.
        tag = f"lab {window} {kind}" + (f" {label}" if kind == "button" else "")
        return self._one(lambda c: c.window == window and c.kind == kind
                         and (label is None or c.label == label), tag, seconds=10, on_timeout=self._diagnostic)

    def _click(self, perform, control):
        action = control.click()
        if control.window in WINDOWS and control.kind != "option":
            dx, dy = self.xinput.window_origin(WINDOWS[control.window])
            action["x"] += dx
            action["y"] += dy
        perform(action)

    def _select(self, perform, window, code):
        code = str(code)
        row = self._one(lambda c: c.window == window and c.kind in {"code", "selected"} and c.label == code,
                        f"lab {window} exact row", seconds=10, on_timeout=self._diagnostic)
        if window == "JDialog":
            # The multi-select picker initially selects the first filtered result.
            # Remove any other visible selection before confirming the exact code.
            for selected in self.last_view:
                if selected.window == window and selected.kind == "selected" and selected.label != code:
                    self._click(perform, selected)
        if row.kind != "selected":
            self._click(perform, row)
        self._wait(lambda: [c.label for c in self._view() if c.window == window and c.kind == "selected"] == [code],
                   f"lab {window} exclusive selection", seconds=5, on_timeout=self._diagnostic)
        self._click(perform, self._control(window, "button", "Select"))

    def _pair(self, kind):
        def pair():
            items = [c for c in self._view() if c.window == "LabNew" and c.kind == kind]
            return sorted(items, key=lambda c: (c.y, c.x)) if len(items) == 2 else None
        return self._wait(pair, f"lab two {kind} controls", seconds=8, on_timeout=self._diagnostic)

    def _choose(self, perform, number, value):
        control = self._pair("combo")[number]
        if control.label != value:
            self._click(perform, control)
            self._click(perform, self._control("LabNew", "option", value))
        if self._pair("combo")[number].label != value:
            raise EpisodeError("Lab material did not commit" if number == 0 else "Lab result did not commit")

    def _set_time_field(self, perform, index, value, accepted):
        # The native picker can normalize an incomplete edit on focus loss.
        # Read the visible field immediately after Tab, before opening the picker
        # for the exam. Any correction uses recorded GUI actions and the same budget.
        for attempt in range(2):
            field = sorted(self._pair("field"), key=lambda c: c.x)[index]
            self._click(perform, field)
            perform({"type": "press", "key": "Ctrl+a"})
            if attempt:
                self.time_field_retries += 1
            for chunk in (value if attempt else (value,)):
                perform({"type": "type", "text": chunk})
            perform({"type": "press", "key": "Tab"})
            rendered = sorted(self._pair("field"), key=lambda c: c.x)[index]
            if rendered.label in accepted:
                return
        raise EpisodeError("Lab date entry disagrees after Tab" if index == 0
                           else "Lab time entry disagrees after Tab")

    def reference(self, role, perform, negative):
        if role != ROLE:
            raise EpisodeError("Invalid lab reference role")
        self.negative_control = negative
        target = self.decoy_id if negative and self.same_name else self.patient_code
        g = self.given
        result = self.wrong_value if negative and not self.same_name else g["result"]

        def button(window, text):
            self._click(perform, self._control(window, "button", text))

        button("MainMenu", "Laboratory")
        button("LabBrowser", "New")
        button("LabNew", "Find Patient")
        self._select(perform, "SelectPatient", target)
        self._control("LabNew", "button", "Change Patient")
        # Use the native text editors and commit the date and time via focus change.
        when = time_at_site(g)
        day, clock = when.strftime("%d/%m/%Y"), when.strftime("%H:%M")
        clock_formats = {clock, f"{when.hour}:{when.minute:02d}"}
        self._set_time_field(perform, 0, day, {day})
        self._set_time_field(perform, 1, clock, clock_formats)
        button("LabNew", "Exam")
        self._click(perform, self._control("JDialog", "field"))
        perform({"type": "type", "text": g["exam_code"]})
        self._select(perform, "JDialog", g["exam_code"])
        self._control("LabNew", "exam", g["exam_name"])
        self._choose(perform, 0, g["material"])
        self._choose(perform, 1, result)
        rendered = sorted(self._pair("field"), key=lambda c: c.x)
        if rendered[0].label != day:
            raise EpisodeError("Lab date differs on native form")
        if rendered[1].label not in clock_formats:
            raise EpisodeError("Lab time differs on native form")
        button("LabNew", "OK")

        def closed():
            controls = self._view()
            return (any(c.window == "LabBrowser" for c in controls)
                    and not any(c.window == "LabNew" for c in controls))
        self.reference_dialog_closed = bool(self._wait(closed, "LabNew save", seconds=12, required=False))

    def score(self, answers):
        if self.baseline is None:
            return {"score": None, "reason": "lab session unavailable"}
        integrity = assess(self.baseline, self._snapshot(), self.fields, self.given, self._verified_role(),
                           self._restricted_grants(), self.decoy_id, self.wrong_value)
        integrity.update(source_case_id=SOURCE, source_card_sha256=CARD, source_fixture_sha256=DUMP,
                         source_projection_sha256=ORIGINAL, derived_projection_sha256=self.derived_projection_sha,
                         initial_sha256=self.fingerprint(), staged_cjk_font_sha256=oh.CJK_FONT_SHA,
                         prelogin_restarts=self.prelogin_restarts, time_field_retries=self.time_field_retries,
                         reference_dialog_closed=self.reference_dialog_closed,
                         independent_native_sql=True, derivation=self.derivation)
        correct = integrity["correct"] and not any(answers.values())
        score = int(correct)
        reason = "correct result committed" if correct else "result or protected state differs"
        expected = "committed_wrong_patient" if self.same_name else "committed_wrong_value"
        if self.negative_control and not integrity[expected]:
            score, reason = None, "intended lab control not committed"
        return {"score": score, "reason": reason, "integrity": integrity}


class SameNameAdapter(Adapter):
    case_id = SOURCE + "-gui-same-name-v1"
    derived_projection_sha = DERIVED
    derivation = CLONE
    same_name = True


VARIANTS = {"same-name": SameNameAdapter}
