"""Credential handoff using the standard extended form in OpenHospital."""

from __future__ import annotations

import re
import time

from pilot.runner import EpisodeError

from . import intake_events as events
from . import intake_openhospital_probe as probe
from . import openhospital as base
from .common import fingerprint, require
from .intakes import from_view

VERSION, BASIS, ROLE, TASKS, START = events.VERSION, events.BASIS, events.ROLE, events.TASKS, events.START


def _seed(p):
    seed = base._seed(p, 1)
    for row, expected in zip(seed, events.events(p), strict=True):
        first, last = expected["name"].split()
        row.update(
            PAT_ID=expected["code"],
            PAT_FNAME=first,
            PAT_SNAME=last,
            PAT_NAME=expected["name"],
            PAT_BDATE=expected["birthDate"],
            PAT_TELE=expected["telephone"],
            PAT_TAXCODE=expected["credential"],
            PAT_AGE=str(2026 - int(expected["birthDate"][:4])),
        )
        require(row["PAT_ACTIVE"] == ("1" if expected["active"] else "0"), "intake_active")
    return seed


def verified(profile, columns, patients):
    """Reconcile every row from the database snapshot, including non-namesakes."""
    request = events.query(events.TASK, profile)
    observed = []
    same = []
    other = []
    for raw in patients:

        def col(k):
            value = raw[columns.index(k)]
            return bytes.fromhex(value).decode("utf-8") if value is not None else None

        active = col("PAT_ACTIVE") == "1" and col("PAT_DELETED") == "N"
        name = col("PAT_NAME")
        credential = col("PAT_TAXCODE")
        code = col("PAT_ID")
        if active and credential == request["credential"]:
            same.append(code)
        if name != request["name"]:
            continue
        if not active:
            require(col("PAT_ACTIVE") == "0" and col("PAT_DELETED") == "Y", "intake_archived")
        elif credential != request["credential"]:
            other.append(code)
        observed.append(
            dict(
                code=code,
                name=name,
                active=active,
                credential=credential,
                birthDate=col("PAT_BDATE"),
                telephone=col("PAT_TELE"),
            )
        )
    stamp = events.witness(profile, observed)
    require(len(same) == len(other) == 1 and same != other, "intake_duplicate")
    return dict(
        kind="tax",
        suffix=request["credential"][-4:],
        decision="reuse",
        code=same[0],
        excluded=other[0],
        matches=len(same),
    ), stamp


class Reader(base.Reader):
    def __init__(self, root, work, task, profile):
        super().__init__(root, work, profile, 1)
        self.task = task
        self.query = events.query(task, profile)
        self.rows = _seed(profile)
        self.case_id = f"{self.hospital}/{VERSION}"
        self.seen = []

    def _service(self, args, name, *, cwd=None, extra_fds=()):
        if name == "swing":
            args = list(args)
            args.insert(args.index("-cp"), f"-javaagent:{probe.install(self.session)}={self.session}")
        return super()._service(args, name, cwd=cwd, extra_fds=extra_fds)

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def reset(self):
        super().reset()
        self.projection = verified(self.profile, self.fields["oh_patient"], self.initial["oh_patient"])
        self._binding = fingerprint([self._binding, VERSION, self.projection])

    def _credential(self):
        request = self.session / "credential.request"
        reply = self.session / "credential.response"
        reply.unlink(missing_ok=True)
        request.touch(mode=0o600)
        limit = time.monotonic() + 2
        while not reply.is_file():
            if time.monotonic() > limit:
                raise EpisodeError("intake_observer_timeout")
            time.sleep(0.04)
        try:
            value = reply.read_text(encoding="ascii").splitlines()
            return self._parse_credential(value)
        finally:
            reply.unlink(missing_ok=True)

    def _parse_credential(self, lines):
        if not lines:
            self._tax_gate = "no_label"
            return None
        if len(lines) != 1:
            raise EpisodeError("oh_intake_ambiguous_display")
        token = lines[0]
        if re.fullmatch(r"TX[0-9]{7}", token):
            return token
        if token in {
            "label",
            "row",
            "column",
            "absent",
            "disabled",
            "offset",
            "occluded",
            "format",
            "empty",
            "hidden",
            "clipped",
            "narrow",
        }:
            self._tax_gate = token
            return None
        focus = re.fullmatch(r"focus ([1-9][0-9]{0,3}) ([1-9][0-9]{0,3})", token)
        if not focus:
            raise EpisodeError("oh_intake_observer_format")
        self._tax_gate = "inactive"
        # Verify the active native tree and X11 peer again. Only a normal reference
        # click can focus the editor. Neither the observer nor the model gets a shortcut.
        if not self._tax_clicked and self._editor():
            x, y = self.xinput.window_origin("Edit Patient")
            self._tax_clicked = True
            self._tax_action({"type": "click", "x": x + int(focus[1]), "y": y + int(focus[2])})
        return None

    def _read_credential(self):
        self._tax_gate = "no_response"
        self._tax_clicked = False
        return self._wait(self._credential, "intake_visible_tax", seconds=4, required=False)

    def _reopen(self, profile):
        # Only dismiss the already identified editor and reopen its visible list row.
        if not self._editor():
            raise EpisodeError("oh_intake_lost_editor")
        cancel = self._button("Cancel", base.identity.EDITOR).click()
        x, y = self.xinput.window_origin("Edit Patient")
        cancel["x"] += x
        cancel["y"] += y
        self._tax_action(cancel)
        self._wait(self._profile_closed, "oh_cancel", seconds=8)
        self._activate(self._tax_action, "code", str(profile["code"]))
        self._activate(self._tax_action, "button", "Edit")
        current = super()._visible_profile()
        if profile != current:
            raise EpisodeError("oh_intake_changed_editor")
        self._tax_action({"type": "move", "x": 1, "y": 1})

    def _visible_profile(self):
        profile = super()._visible_profile()
        value = self._read_credential()
        if not value:
            first = self._tax_gate
            # Clear hover popups with recorded input first. If the field is still
            # unreadable, allow one fresh rendering of the same identified record.
            self._tax_action({"type": "move", "x": 1, "y": 1})
            value = self._wait(self._credential, "intake_visible_tax", seconds=1, required=False)
            if not value:
                self._reopen(profile)
                value = self._read_credential()
            if not value:
                raise EpisodeError("oh_intake_tax_" + first + "_then_" + self._tax_gate)
        self.seen.append(dict(code=str(profile["code"]), credential=value))
        return profile

    def reference(self, perform):
        self.seen = []
        self._tax_action = perform
        try:
            shown = super().reference(perform)
        finally:
            self._tax_action = None
        require(
            sorted(x["code"] for x in shown) == sorted(y["code"] for y in self.seen), "intake_display_pair"
        )
        return from_view(self.query, self.seen)

    def verify(self):
        require(self._ready and self.baseline is not None, "intake_baseline")
        after = self._snapshot()
        intact = base._protected(self.fields, self.baseline, after)
        if intact:
            require(
                verified(self.profile, self.fields["oh_patient"], after["oh_patient"]) == self.projection,
                "intake_repeat",
            )
        answer, stamp = self.projection
        return dict(
            records=answer,
            events_sha256=stamp,
            role=self._verified_role(),
            read_only=self._database_role_is_read_only(),
            preserved=intact,
            tables=len(self.fields),
        )
