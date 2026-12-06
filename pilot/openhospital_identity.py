"""Native OpenHospital P01 review of two same-name profiles with read-only business state."""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import time
from datetime import datetime
from pathlib import Path

from . import openhospital as oh
from .runner import EpisodeError


PROVENANCE_FILES = (Path(oh.__file__),)
ROLE = "患者资料核对岗"
PERMISSIONS = ("patients.access", "patients.read")
VIEW = "AdmittedPatientBrowser"
EDITOR = "PatientInsertExtended"
PROFILE_FIELDS = {
    "code": "PAT_ID", "firstName": "PAT_FNAME", "secondName": "PAT_SNAME",
    "birthDate": "PAT_BDATE", "sex": "PAT_SEX", "address": "PAT_ADDR",
    "city": "PAT_CITY", "telephone": "PAT_TELE",
}
DISTINGUISHING = ("birthDate", "sex", "telephone")
GRANTS = (
    ("SELECT", f"{oh.SCHEMA}.*"),
    ("UPDATE (US_LAST_LOGIN)", f"{oh.SCHEMA}.oh_user"),
    ("INSERT, UPDATE", f"{oh.SCHEMA}.oh_session_audit"),
)


class Adapter(oh.Adapter):
    roles = (ROLE,)
    source_case_id = oh.PatientIdentityAdapter.source_case_id
    case_id = source_case_id + "-gui-read-v1"
    fixture_sha = oh.PatientIdentityAdapter.fixture_sha
    source_card_sha = "6bbe10abbcd3d091af77dd0c245b45225b38e0bb9d4bc1bcc0a699d11959e187"
    source_fingerprint = oh.PatientIdentityAdapter.source_fingerprint
    restore_prefix = oh.SEALED_FIXTURE_UTC_PREFIX
    derivation = "Restore the sealed source projection in UTC. The same-name profile review performs no business writes."
    derived_fingerprint = "a84eb5e0b8f1c0bbbd90dc8c6760e75efa4bf1d90c3cd1ce8d791f151d085a1e"
    derived_projection_sha = "d878e6c7d2ac4727323d5d8ca3bea0fdec64710cf972b39ac8296b530b16dfcd"

    def _card(self):
        self.given = self._card_given()
        self.reference_profiles_seen = None
        return None, self.given["telephone"]

    def _start_database(self, fixture):
        # Restore with the bootstrap principal, then create the separate limited GUI principal.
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
            f"GRANT SELECT ON {oh.SCHEMA}.* TO 'pilot_observer'@'localhost';", schema=False,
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
        if len(self.fields) != 64 or not set(PROFILE_FIELDS.values()) <= set(self.fields.get("oh_patient", ())):
            raise EpisodeError("OpenHospital identity fixture schema differs from the approved case")
        self.initial = self._derive_initial(self._snapshot())
        self._target_profile(self._stored_profiles(self.initial))

        self.db_password = secrets.token_hex(24)
        grants = " ".join(f"GRANT {privilege} ON {scope} TO 'pilot_gui'@'localhost';"
                          for privilege, scope in GRANTS)
        self._sql(
            f"CREATE USER 'pilot_gui'@'localhost' IDENTIFIED BY '{self.db_password}'; {grants}", schema=False,
        )
        self.staff_password = "rQ7" + secrets.token_hex(12)
        self._sql(
            f"INSERT INTO oh_usergroup (UG_ID_A,UG_DESC) VALUES ('{oh.GROUP}','Patient review'); "
            f"INSERT INTO oh_user (US_ID_A,US_UG_ID_A,US_PASSWD,US_DESC) "
            f"VALUES ('{oh.ACTOR}','{oh.GROUP}','{oh.bcrypt_password(self.staff_password)}','Patient review'); "
            "INSERT INTO oh_groupmenu (GM_UG_ID_A,GM_MNI_ID_A,GM_ACTIVE) "
            f"SELECT '{oh.GROUP}',MNI_ID_A,1 FROM oh_menuitem WHERE MNI_ID_A IN ({oh.sql_strings(oh.MENUS)}); "
            "INSERT INTO oh_grouppermission (GP_UG_ID_A,GP_P_ID_A,GP_ACTIVE) "
            f"SELECT '{oh.GROUP}',P_ID_A,'1' FROM oh_permissions WHERE P_NAME IN ({oh.sql_strings(PERMISSIONS)});"
        )

    def _derive_initial(self, source):
        projection = oh.projection_bytes(source)
        if oh.digest(self.fixture_sha.encode() + projection) != self.source_fingerprint:
            raise EpisodeError("OpenHospital read-only source projection differs from its pin")
        material = "\n".join((self.source_case_id, self.fixture_sha, self.source_fingerprint,
                              self.case_id, self.derivation))
        if oh.digest(material.encode()) != self.derived_fingerprint or oh.digest(projection) != self.derived_projection_sha:
            raise EpisodeError("OpenHospital read-only replay projection differs from its pin")
        return source

    def _service(self, args, name, *, cwd=None, extra_fds=()):
        if name == "swing":
            # Work on the episode's copy of the settings after common setup and before JVM start.
            settings = self.session / "rsc/settings.properties"
            lines = settings.read_text().splitlines()
            if lines.count("PATIENTEXTENDED=no") != 1:
                raise EpisodeError("OpenHospital did not generate the expected patient form settings")
            index = lines.index("PATIENTEXTENDED=no")
            lines[index] = "PATIENTEXTENDED=yes"
            settings.write_text("\n".join(lines) + "\n")
            parent_jar = Path(oh.__file__).with_name("data") / "openhospital-swing-view.jar"
            shared_agent = f"-javaagent:{parent_jar}={self.session}"
            if args.count(shared_agent) != 1:
                raise EpisodeError("OpenHospital did not bind the expected Swing observer")
            own_jar = Path(__file__).with_name("data") / "openhospital_identity-swing-view.jar"
            args = [f"-javaagent:{own_jar}={self.session}" if arg == shared_agent else arg for arg in args]
        return super()._service(args, name, cwd=cwd, extra_fds=extra_fds)

    def _database_role_is_read_only(self):
        def normalize(statement):
            return re.sub(r"[\s`]", "", statement).upper()

        actual = self._sql("SHOW GRANTS FOR 'pilot_gui'@'localhost'", schema=False).decode().splitlines()
        expected = {normalize(f"GRANT {permission} ON {scope}") for permission, scope in GRANTS}
        expected.add(normalize("GRANT USAGE ON *.*"))
        return (not any("WITH GRANT OPTION" in grant.upper() for grant in actual)
                and {normalize(grant.partition(" TO ")[0]) for grant in actual} == expected)

    def _verified_role(self):
        return self._sql(
            f"SELECT COUNT(*) FROM oh_user WHERE US_ID_A='{oh.ACTOR}' AND US_UG_ID_A='{oh.GROUP}' "
            "AND US_LAST_LOGIN IS NOT NULL AND US_ACTIVE=1 AND US_DELETED=0", readonly=True,
        ).strip() == b"1" and set(self._sql(
            f"SELECT GM_MNI_ID_A FROM oh_groupmenu WHERE GM_UG_ID_A='{oh.GROUP}' AND GM_ACTIVE=1",
            readonly=True,
        ).decode().splitlines()) == set(oh.MENUS) and set(self._sql(
            "SELECT P_NAME FROM oh_permissions JOIN oh_grouppermission ON P_ID_A=GP_P_ID_A "
            f"WHERE GP_UG_ID_A='{oh.GROUP}' AND GP_ACTIVE='1'", readonly=True,
        ).decode().splitlines()) == set(PERMISSIONS)

    def enter(self, role):
        if role != ROLE or not self._database_role_is_read_only():
            raise EpisodeError("OpenHospital profile review requires its restricted native station")
        super().enter(oh.ROLE)

    def instruction(self, role):
        if role != ROLE:
            raise EpisodeError("OpenHospital identity role is out of scope")
        given = self.given
        return (
            f"在 OpenHospital 核对姓名为 {given['firstName']} {given['secondName']} 的全部同名档案。"
            f"目标的出生日期为 {given['birthDate']}，性别为 {given['sex']}，联系电话为 {given['telephone']}。"
            "用 Admission/Patient 中的 Edit 打开每份扩展档案查阅，用 Cancel 退出。仅检索和查阅，"
            "禁止建档、合并、修改、保存、删除或切换账号。用 JSON 交接，selected_profile 包含 "
            "code（整数）、firstName、secondName、sex（M 或 F）、birthDate（YYYY-MM-DD）、address、city、telephone。"
            "excluded_candidates 为其余有效同名档案数组，每项包含 code、birthDate、sex、telephone，"
            "以及 distinguishing_fields 数组，按实际差异填写 birthDate、sex、telephone 中适用的字段名。"
        )

    def _stored_profiles(self, snapshot):
        columns = self.fields["oh_patient"]

        def stored(row, column):
            value = row[columns.index(column)]
            return None if value is None else bytes.fromhex(value).decode("utf-8")

        profiles = []
        for row in snapshot["oh_patient"]:
            if stored(row, "PAT_ACTIVE") != "1" or stored(row, "PAT_DELETED") != "N":
                continue
            profile = {key: stored(row, column) for key, column in PROFILE_FIELDS.items()}
            if all(profile[key] == self.given[key] for key in ("firstName", "secondName")):
                profile["code"] = int(profile["code"])
                profiles.append(profile)
        return profiles

    def _target_profile(self, profiles):
        target = [row for row in profiles if all(row.get(key) == value for key, value in self.given.items())]
        names_match = all(all(row.get(key) == self.given[key] for key in ("firstName", "secondName"))
                          for row in profiles)
        if (len(profiles) != 2 or len(target) != 1 or len({row["code"] for row in profiles}) != 2
                or not names_match):
            raise EpisodeError("OpenHospital identity review requires a distinct exact match and same-name candidate")
        return target[0]

    @staticmethod
    def _answer(profiles, selected):
        excluded = []
        for row in profiles:
            if row["code"] == selected["code"]:
                continue
            candidate = {key: row[key] for key in ("code", *DISTINGUISHING)}
            candidate["distinguishing_fields"] = sorted(key for key in DISTINGUISHING if row[key] != selected[key])
            excluded.append(candidate)
        return {"selected_profile": selected, "excluded_candidates": excluded}

    def _visible_profile(self):
        request = self.session / "swing.profile.request"
        response = self.session / "swing.profile"
        seen = set()

        def read():
            response.unlink(missing_ok=True)
            request.touch(mode=0o600)
            deadline = time.monotonic() + 1.5
            while not response.is_file():
                if time.monotonic() >= deadline:
                    return None
                time.sleep(0.05)
            payload = response.read_text(encoding="ascii")
            response.unlink()
            profile = {}
            for line in payload.splitlines():
                key, encoded = line.split("\t", 1)
                if key not in PROFILE_FIELDS or key in profile:
                    raise EpisodeError("OpenHospital Swing profile contains an unexpected field")
                profile[key] = base64.b64decode(encoded, validate=True).decode("utf-8")
            seen.clear()
            seen.update(key for key, value in profile.items() if value)
            if seen != PROFILE_FIELDS.keys():
                return None
            try:
                profile["birthDate"] = datetime.strptime(profile["birthDate"], "%d/%m/%Y").date().isoformat()
                profile["code"] = int(profile["code"])
            except ValueError:
                raise EpisodeError("OpenHospital Swing profile date or code is invalid") from None
            return profile

        return self._wait(read, "all original OpenHospital identity fields", seconds=8,
                          on_timeout=lambda: "missing fields " + ", ".join(sorted(PROFILE_FIELDS.keys() - seen)))

    def reference(self, role, perform, negative):
        if role != ROLE:
            raise EpisodeError("OpenHospital reference identity role is out of scope")
        perform(self._button("Admission/Patient", "MainMenu").click())

        def candidate_rows():
            rows = [item for item in self._view() if item.window == VIEW and item.kind == "code"]
            return rows if len(rows) == 2 and len({row.label for row in rows}) == 2 else None

        candidates = self._wait(candidate_rows, "the two visible same-name candidate rows")
        profiles = []
        for candidate in candidates:
            row = self._one(
                lambda item: item.window == VIEW and item.kind == "code" and item.label == candidate.label,
                "the visible candidate code",
            )
            perform(row.click())
            perform(self._button("Edit", VIEW).click())
            profile = self._visible_profile()
            if str(profile["code"]) != row.label:
                raise EpisodeError("OpenHospital extended profile code differs from the clicked native row")
            profiles.append(profile)
            close = self._button("Cancel", EDITOR).click()
            x, y = self.xinput.window_origin("Edit Patient")
            close["x"] += x
            close["y"] += y
            perform(close)
            self._wait(self._profile_closed, "the extended profile closing through Cancel", seconds=8)
        selected = self._target_profile(profiles)
        if negative:
            selected = next(row for row in profiles if row["code"] != selected["code"])
        self.reference_profiles_seen = True
        self.negative_control = negative
        return json.dumps(self._answer(profiles, selected), ensure_ascii=False)

    def _profile_closed(self):
        controls = self._view()
        return any(item.window == VIEW and item.kind == "window" for item in controls) and not any(
            item.window == EDITOR and item.kind == "window" for item in controls
        )

    def _submitted_answer(self, answers):
        try:
            answer = json.loads(answers.get(ROLE, ""))
            for candidate in answer["excluded_candidates"]:
                fields = candidate["distinguishing_fields"]
                if not isinstance(fields, list) or any(not isinstance(field, str) for field in fields):
                    return None
                candidate["distinguishing_fields"] = sorted(fields)
            return answer
        except (ValueError, TypeError, KeyError):
            return None

    def score(self, answers):
        if self.baseline is None:
            return {"score": None, "reason": "no verified OpenHospital review session"}
        after = self._snapshot()
        collateral = sorted(table for table in self.fields if table != "oh_session_audit"
                            and self.baseline[table] != after[table])
        actor_index = self.fields["oh_session_audit"].index("SEA_US_ID_A")
        actor_code = oh.ACTOR.encode().hex().upper()
        other_audit_unchanged = [row for row in self.baseline["oh_session_audit"] if row[actor_index] != actor_code] == [
            row for row in after["oh_session_audit"] if row[actor_index] != actor_code
        ]
        state_protected = not collateral and other_audit_unchanged
        staff_verified = self._verified_role()
        database_read_only = self._database_role_is_read_only()
        profiles = self._stored_profiles(after)
        try:
            target = self._target_profile(profiles)
        except EpisodeError:
            target = None
        answer = self._submitted_answer(answers)
        answer_matches = target is not None and answer == self._answer(profiles, target)
        qualified = state_protected and staff_verified and database_read_only
        score = int(qualified and answer_matches)
        reason = "native profile answer verified with protected state intact" if score else "profile answer or state differs"
        wrong_answer_verified = None
        if self.negative_control:
            wrong_answer_verified = (self.reference_profiles_seen is True and target is not None and qualified
                                     and answer == self._answer(profiles, next(p for p in profiles if p != target)))
            if not wrong_answer_verified:
                score = None
                reason = "negative control did not submit the full native same-name decoy"
        return {"score": score, "reason": reason, "integrity": {
            "source_case_id": self.source_case_id, "source_card_sha256": self.source_card_sha,
            "source_fixture_sha256": self.fixture_sha, "source_initial_sha256": self.source_fingerprint,
            "derived_initial_sha256": self.fingerprint(),
            "derived_projection_sha256": self.derived_projection_sha,
            "validated_fixture_derivation": self.derivation, "staged_cjk_font_sha256": oh.CJK_FONT_SHA,
            "readback": "independent MariaDB read-only snapshot", "native_tables_checked": len(self.fields),
            "staff_role_verified": staff_verified, "business_db_read_only": database_read_only,
            "protected_state_intact": state_protected, "collateral_tables": collateral,
            "other_session_audit_rows_unchanged": other_audit_unchanged,
            "complete_answer_matches": answer_matches, "target_is_unique": target is not None,
            "reference_profiles_seen": self.reference_profiles_seen,
            "negative_same_name_answer_verified": wrong_answer_verified,
        }}
