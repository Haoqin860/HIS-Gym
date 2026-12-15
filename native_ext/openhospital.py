"""S017 v3 on disposable OpenHospital 1.15.1 stations (pilot 92019e2).

Each clone exposes only the new active pair. The inactive namesake is both
disabled and soft-deleted, so this does not isolate the effect of PAT_ACTIVE.
"""

from __future__ import annotations

import os
import re
import subprocess
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from pilot import openhospital as oh
from pilot import openhospital_identity as identity
from pilot.runner import EpisodeError

from .common import VERSION, fingerprint, fixture, require, site, validate_pair

_PINS = {
    "openhospital.py": "5d1e06d0b6dd31e72b80dfc16d42f90189393f3dd9c480bf611c1d87e0f759df",
    "openhospital_identity.py": "8247f2b650cad7d35d7b3cf53623aa99f8bcc92f2f65da4b023a4b3376d236de",
    "data/openhospital-swing-view.jar": "1d12a5817b8ddcf1730d3324f737d2cfabe0e036ce68687d5fc16aa84ef20e44",
    "data/openhospital_identity-swing-view.jar": "d4ec7bb3c7beb68562d803fd12581524c3d8ddea491fbe05afd10a939542ff60",
}
# The native patient entity expects primitive characters even for nullable flags.
_FLAGS = ("PAT_MOTH", "PAT_FATH", "PAT_ESTA", "PAT_PTOGE")
_RECIPE = "S017-gui-v3-openhospital-1"


@contextmanager
def _private_io(code):
    """Do not propagate a local path or process invocation to an episode receipt."""
    try:
        yield
    except TimeoutError:
        raise
    except (OSError, subprocess.SubprocessError):
        raise EpisodeError(code) from None


def _check_pins():
    base = Path(oh.__file__).parent
    try:
        require(all(oh.digest((base / name).read_bytes()) == pin for name, pin in _PINS.items()),
                "oh_helper_pin")
    except OSError:
        raise EpisodeError("oh_missing_helper") from None


def _seed(profile, pattern):
    """Stable compact keys for the native Code column, independent of sort order."""
    rows = []
    for i, case in enumerate(fixture(profile, pattern)):
        name, dob, tel = case["name"], case["birthDate"], case["telephone"]
        require(re.fullmatch(r"Case [a-zA-Z0-9]+", name)
                and re.fullmatch(r"[0-9]{11}", tel)
                and date.fromisoformat(dob).isoformat() == dob and case["active"] is (i < 2),
                "oh_fixture_format")
        first, second = name.split()
        key = fingerprint([_RECIPE, VERSION, profile, pattern, i])
        rows.append({
            "PAT_ID": str(10000 + int(key[:10], 16) % 90000),
            "PAT_FNAME": first, "PAT_SNAME": second, "PAT_NAME": name,
            "PAT_BDATE": dob, "PAT_TELE": tel, "PAT_SEX": "F",
            "PAT_ADDR": "Synthetic", "PAT_CITY": "Test", "PAT_AGE": str(2026 - int(dob[:4])),
            **dict.fromkeys(_FLAGS, "N"),
            "PAT_ACTIVE": "1" if case["active"] else "0",
            "PAT_DELETED": "N" if case["active"] else "Y",
        })
    require(len(rows) == len({r["PAT_ID"] for r in rows}) == 3
            and len({r["PAT_NAME"] for r in rows}) == 1, "oh_fixture_cardinality")
    return rows


def _hex(text):
    return text.encode().hex().upper()


def _protected(fields, before, after):
    """Post-login, including every user's login stamp. Exempt only own session audit."""
    if not (fields.keys() == before.keys() == after.keys() and len(fields) == 64):
        raise EpisodeError("oh_incomplete_snapshot")
    audit = "oh_session_audit"
    pos = fields[audit].index("SEA_US_ID_A")

    def others(snapshot):
        return [r for r in snapshot[audit] if r[pos] != _hex(oh.ACTOR)]

    return others(before) == others(after) and all(
        before[t] == after[t] for t in fields if t != audit
    )


class Reader(identity.Adapter):
    def __init__(self, root: Path, work: Path, profile: int, pattern: int):
        super().__init__(root, work)
        self.hospital = site("openhospital", profile)
        self.profile, self.pattern = profile, pattern
        self.rows = _seed(profile, pattern)
        # Use each site's cold contact dump only. P01 has a different restore timezone.
        source = oh.Adapter if profile == 1 else oh.VARIANTS[f"p{profile:02}-contact"]
        self.fixture_sha = source.fixture_sha
        self.source_fingerprint = source.source_fingerprint
        self.restore_prefix = source.restore_prefix
        self.case_id = f"{self.hospital}/{_RECIPE}-{pattern}"
        self._binding = None
        self._ready = False

    def _card(self):
        # Satisfy the pinned reset and profile-reader hooks without consulting a task card.
        first = self.rows[0]
        self.given = {"firstName": first["PAT_FNAME"], "secondName": first["PAT_SNAME"]}
        return None, first["PAT_TELE"]

    def _target_profile(self, profiles):
        # The old hook required a unique target. Here either (or both) may match.
        require(len(profiles) == 2 and {str(p["code"]) for p in profiles}
                == {r["PAT_ID"] for r in self.rows[:2]}, "oh_active_keys")

    def _derive_initial(self, source):
        """The pinned bootstrap calls this once, before provisioning the GUI account."""
        require(len(source) == 64 and
                oh.digest(self.fixture_sha.encode() + oh.projection_bytes(source)) == self.source_fingerprint,
                "oh_cold_pin")
        columns = self.fields["oh_patient"]
        keys = tuple(self.rows[0])
        require(set(keys) <= set(columns), "oh_patient_schema")
        index = columns.index("PAT_ID")
        new_ids = {_hex(row["PAT_ID"]) for row in self.rows}
        archived = []
        for raw in source["oh_patient"]:
            require(raw[index] not in new_ids
                    and raw[columns.index("PAT_NAME")] != _hex(self.rows[0]["PAT_NAME"]), "oh_seed_collision")
            copy = list(raw)
            copy[columns.index("PAT_ACTIVE")] = _hex("0")
            copy[columns.index("PAT_DELETED")] = _hex("Y")
            archived.append(tuple(copy))

        # Soft-hide the stock rows only in this fresh clone, before taking the protected
        # baseline. No prior chart is reused and no reference action needs a private ID.
        values = ",".join("(" + oh.sql_strings([row[k] for k in keys]) + ")" for row in self.rows)
        self._sql(
            "START TRANSACTION; UPDATE oh_patient SET PAT_ACTIVE=0,PAT_DELETED='Y'; "
            f"INSERT INTO oh_patient ({','.join(map(oh.identifier, keys))}) VALUES {values}; COMMIT;"
        )
        actual = self._snapshot()
        installed = [row for row in actual["oh_patient"] if row[index] in new_ids]
        original = [row for row in actual["oh_patient"] if row[index] not in new_ids]
        require({**actual, "oh_patient": original} == {**source, "oh_patient": sorted(archived, key=repr)},
                "oh_setup_collateral")
        projected = [tuple(row[columns.index(k)] for k in keys) for row in installed]
        expected = [tuple(_hex(row[k]) for k in keys) for row in self.rows]
        require(sorted(projected) == sorted(expected), "oh_setup_readback")
        return actual

    def reset(self):
        _check_pins()
        with _private_io("oh_restore_io"):
            super().reset()
        require(self._database_role_is_read_only(), "oh_setup_grants")
        self._before_login = self._snapshot()
        require(all(self.initial[t] == self._before_login[t] for t in self.fields.keys() - oh.STATION_TABLES),
                "oh_station_collateral")
        self._binding = fingerprint({
            "recipe": _RECIPE, "version": VERSION, "product": "openhospital",
            "release": oh.RUNTIME_SHA, "site": self.hospital, "profile": self.profile,
            "pattern": self.pattern, "cold": self.fixture_sha, "source": self.source_fingerprint,
            "seed": self.rows,
        })

    def fingerprint(self) -> str:
        require(self._binding is not None, "oh_unbound")
        return self._binding

    def _login_preserved(self):
        # Permit only this actor's login stamp to advance between provisioning and login.
        columns = self.fields["oh_user"]
        actor, stamp = columns.index("US_ID_A"), columns.index("US_LAST_LOGIN")

        def staff(snapshot):
            matches = [row for row in snapshot["oh_user"] if row[actor] == _hex(oh.ACTOR)]
            require(len(matches) == 1, "oh_actor")
            return matches[0]

        before = self._before_login
        old, new = staff(before), staff(self.baseline)
        require(new[stamp] is not None and new[stamp] != old[stamp], "oh_login_stamp")
        allowed = old[:stamp] + (new[stamp],) + old[stamp + 1:]
        users = sorted((allowed if row == old else row for row in before["oh_user"]), key=repr)
        return _protected(self.fields, {**before, "oh_user": users}, self.baseline)

    def _candidates(self):
        controls = self._view()
        if any(c.window in {"Login", identity.EDITOR, "PatientInsert"} or c.kind == "password"
               for c in controls):
            return None
        rows = [c for c in controls if c.window == identity.VIEW and c.kind == "code"]
        if len(rows) == len({r.label for r in rows}) == 2 and all(re.fullmatch("[0-9]+", r.label) for r in rows):
            return rows
        return None

    def _view(self):
        with _private_io("oh_swing_io"):
            return super()._view()

    def enter(self):
        require(self._binding is not None and self.baseline is None, "oh_session")
        # Inherited login permits one retry only while the Login form is present
        # and the independent last-login stamp has not advanced.
        with _private_io("oh_login_io"):
            super().enter(identity.ROLE)
        require(self._login_preserved(), "oh_login_collateral")
        self.act(self._button("Admission/Patient", "MainMenu").click())
        rows = self._wait(self._candidates, "oh_native_pair")
        require({r.label for r in rows} == {r["PAT_ID"] for r in self.rows[:2]}, "oh_list_scope")
        self._ready = True

    def observe(self) -> bytes:
        require(self._ready, "oh_before_entry")
        controls = self._view()
        require(controls and not any(c.window == "Login" or c.kind == "password" for c in controls),
                "oh_login_screen")
        return super().observe()

    # act is inherited unchanged. All interaction uses the pinned X11 input path.
    def reference(self, perform) -> list[dict]:
        require(self._ready, "oh_before_entry")
        rows = self._wait(self._candidates, "oh_visible_pair")
        observed = []
        for candidate in rows:
            row = self._one(
                lambda c: c.window == identity.VIEW and c.kind == "code" and c.label == candidate.label,
                "oh_visible_code",
            )
            perform(row.click())
            perform(self._button("Edit", identity.VIEW).click())
            with _private_io("oh_profile_io"):
                profile = self._visible_profile()
            require(str(profile["code"]) == row.label, "oh_wrong_modal")
            observed.append({"code": row.label, "birthDate": profile["birthDate"],
                             "telephone": profile["telephone"]})
            cancel = self._button("Cancel", identity.EDITOR).click()
            # The pinned agent returns component-relative coordinates for this X11 dialog.
            x, y = self.xinput.window_origin("Edit Patient")
            cancel["x"] += x
            cancel["y"] += y
            perform(cancel)
            self._wait(self._profile_closed, "oh_cancel", seconds=8)
        return validate_pair(observed)

    def verify(self) -> dict:
        require(self._ready and self.baseline is not None, "oh_no_baseline")
        after = self._snapshot()
        preserved = _protected(self.fields, self.baseline, after)
        # Preserve the original SQL answer for scoring even on a detected state violation.
        profiles = self._stored_profiles(after if preserved else self.baseline)
        self._target_profile(profiles)
        records = [{"code": str(p["code"]), "birthDate": p["birthDate"], "telephone": p["telephone"]}
                   for p in profiles]
        return {
            "records": validate_pair(records, self.profile, self.pattern),
            "role": self._verified_role(), "read_only": self._database_role_is_read_only(),
            "preserved": preserved, "tables": len(self.fields),
        }

    def close(self):
        self._ready = False
        self._binding = None
        session = self.session
        services = tuple(self.services)
        try:
            with _private_io("oh_cleanup_io"):
                super().close()
            require(self.xinput is None and not self.services and all(p.poll() is not None for _, p in services)
                    and (session is None or not os.path.lexists(session)), "oh_teardown")
        finally:
            self.staff_password = self.db_password = None
            self._before_login = self.baseline = self.initial = None
