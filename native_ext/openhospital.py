"""S017 v3 on disposable OpenHospital 1.15.1 stations (pilot 92019e2).

Each clone exposes only the new active pair. The inactive namesake is both
disabled and soft-deleted, so this does not isolate the effect of PAT_ACTIVE.
"""

from __future__ import annotations

import base64
import ctypes
import os
import re
import signal
import subprocess
import time
import zipfile
import zlib
from contextlib import contextmanager
from datetime import date, datetime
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
# Copy only non-identifying native categories and valid audit relationships.
# No names, phone numbers, free text, clinical history, photos or tax codes.
_FLAGS = ("PAT_MOTH", "PAT_FATH", "PAT_ESTA", "PAT_PTOGE")
_TEMPLATE = (*_FLAGS, "PAT_LEDU", "PAT_PROFESSION", "PAT_MAR_STAT", "PAT_BTYPE",
             "PAT_CREATED_BY", "PAT_LAST_MODIFIED_BY")
_NULLS = ("PAT_NEXT_KIN", "PAT_PROFILE_PHOTO_ID", "PAT_ALLERGIES", "PAT_ANAMNESIS")
_CODE_NAMESPACE = "S017-gui-v3-openhospital-4"
_RECIPE = "S017-gui-v3-openhospital-5"
_CONSENSUS = "oh_patient_consensus"
_CONSENSUS_COLUMNS = ("PTC_ID", "PTC_PAT_ID", "PTC_CONSENSUS", "PTC_SERVICE",
                      "PTC_CREATED_BY", "PTC_CREATED_DATE", "PTC_LAST_MODIFIED_BY",
                      "PTC_LAST_MODIFIED_DATE", "PTC_ACTIVE")
_STAMP = "2026-01-01 00:00:00"


# Passive AWT release diagnostics. Build IndexEvents.java with
# javac --release 17 -g:none -proc:none (JDK 21). No input injection, text fields,
# table contents, hidden application state or credentials enter this channel.
_EVENT_SOURCE = r"""import java.awt.*;
import java.awt.event.*;
import java.nio.file.*;
import javax.swing.*;

public final class IndexEvents {
    public static void premain(String directory) {
        Path events = Path.of(directory, "index.events");
        Toolkit.getDefaultToolkit().addAWTEventListener(event -> {
            if (!(event instanceof MouseEvent mouse)
                    || mouse.getID() != MouseEvent.MOUSE_RELEASED
                    || mouse.getButton() != MouseEvent.BUTTON1) return;
            Component c = mouse.getComponent();
            Window w = SwingUtilities.getWindowAncestor(c);
            if (w == null || !w.isShowing()
                    || !w.getClass().getSimpleName().equals("AdmittedPatientBrowser")) return;
            String category = "other";
            if (c instanceof JTable table) {
                int row = table.rowAtPoint(mouse.getPoint());
                category = row >= 0 && table.getVisibleRect().contains(mouse.getPoint())
                        && table.getSelectedRowCount() == 1 && table.isRowSelected(row)
                        ? "selected" : "unselected";
            } else if (c instanceof JButton button && "Edit".equals(button.getText())) {
                ButtonModel model = button.getModel();
                category = button.isEnabled() && model.isArmed() && model.isPressed()
                        && button.getVisibleRect().contains(mouse.getPoint()) ? "armed" : "disarmed";
            }
            try {
                Files.writeString(events, category + "\n", StandardOpenOption.APPEND);
            } catch (java.io.IOException ignored) { /* No evidence. */ }
        }, AWTEvent.MOUSE_EVENT_MASK);
    }
}"""
_EVENT_SOURCE_SHA = "aa57b69570885c7e5eade3d8f5b4a449771911def311a80fa6cc0cda530e05d6"
_EVENT_CLASS_SHA = "a5e8be258bca52e4ddc97f94612fe4ec139a157cda6cca9b3a3c1d87c25acdd2"
_EVENT_CLASS = (
    b"eNq1Vtl3E1UY/12a9E7TC5SULaDIUiRtqXFfEkDbUqDYpoWWsok6zdzSoclMzExpUdz3fV+CC7jirkWNBUXhxQePf4rPHh8U/e5M"
    b"AukCejzHnJOZO9/91t+33PvzmRM/AFiL0yHMQAVHQCCISoaaffp+PZbWrb2xrv59MuUyVK4xLdNdx1ARre/j0CYw9bg509qrIcQg"
    b"TMuQo5fJ/dJynWoIzOSYJTAbNQxhT8Iy7diAmZaxbt0dZJhhDzAkoh2TtSV2TyXVd0zVkAghjFqOuQLzML/klj7ixnptOz1kku9z"
    b"9kp3vRzQh9PuWdrcaFFZGWciTGgsFIhgEcNsL4T1ppPV3dSgNBiui05nvkyNJxFr3t7bphYdpuNKS+YSHBeRD2e5SvtB+L8aFcBS"
    b"gWVYzlCrG8ZkBQwro/9oZLPKSh1DZBJjpz3sSI81hBW4VGAVogxBQqR9vZfMdkVvEGhU9Cqitwy7rm0papPAZYhRTonaameytkVq"
    b"GOaXQ3eWTnm4AldyXCVwNa5hWKRYRmPOiKnyp57bXDNtuqZ0/Ixsp0qxR5qtlHRcm4JcFZ1Oa5kpX4DsXIfrOW4QiCNBeZq0T0GY"
    b"Ts+grSx6Ae5Sxb1WYB1uZNBUKGndIR9qS2F4FeYRSXczWjhaBdajraT73D7DTJLvMTPZtEzqGVlWRuVlqmEjodRsZEzXlQZViUmR"
    b"tOTsEUfmQuBoF9iMm6mn5B3Depq0zisvf7/jEvW7NHRSpmx3UOY4uortU0J0c6/en5YqS1sEtqLHD63bNlWGwuUZ8mgUWRLbBPqw"
    b"nSFErjSXeGujk1lVSSSxU2AXdjPMIrV9pmOSta3eJJiQfkUip9OSDOzBrRy3CdwOvdTrE1jIxZRtubppOdOa3aXMpgQMVYm1CmiZ"
    b"JllpbLVHWu1hVcFJDAjsBY2NmaZD5BIHQyDarhDbR0acIlFDmmIdtkrfHBbpnQCiX+sasqSgzTDJQgY5AUcln5MHvXLUow0L7MeI"
    b"j3GnbUhSvLgIQ0mXr8rbTCiRAwJ3qvqkamyzVK6MahzE3Rz3CNyrNhacR5osm05zLuML3C/wQFFNd046jjSU8p0aHqba0BWXhkfJ"
    b"McN0vK8wGB4XeAJPkoWMPiRbbSulU7O5g7RyKBMuoX9p9LzDtZzE8TTDwolDrysrra6sa9pWFZ7FcxzPC7yAFxmWTuTrIVOGnjPO"
    b"8VPBN3d3tyVp7izv+CdmwvBlvMLxqsBryBfzdk5gAz0ojuqRnOlK31uGPdMO6PImH9RzPdR0koZO6XyZJrDpzxmO10tuEL29q200"
    b"JT12jjfJk3Z17nmDlvwKtFImKZHZnMxQvU/q8BLgfXRapfVMv6HXFRnrLmdouEAU5eeHJz+TkEsNdepZbxxwvF/eeWUzu6bFtl3H"
    b"zenZTukO2oZTgw9VK0+rdnYlPg7hDXwi8Dbe0fAZndIsRNQvQvgSYxzHBL7C15TGczGZ1n57SMY6vHDIhj6gp2isHyBkMuVfv5QD"
    b"URTyXdpEJUBJreuw7aHhbGIqXucT7D2Qlf9t0zd5Ydn6qbutejrdQ3WXIEgKIXyLcY7jqudOMNRN4fa999twQwmG1/5/GKa5RpWO"
    b"lguERKd9u0UXCu+8kw7HSbp+/CtXOX5kWHJhVhoBPjPdFd6gY1n9Kmhi0a2Tnm/R1xx6M3oHG74FG/MYqnAYR4rbDcSqxJY0BE6C"
    b"76wIV/WMo7pjHHMaT2ABMBcXF3DJWPFeRdXry7EsGaiit9Z4GivyWNR4Cis6Vxewcg777QiqaVUfOIzAGC1WJ5vGcXk8EAn8hMWR"
    b"QAHX5lGr3msKuCm8oYBNh4gx3BEPNp1GMo+NTaeQjFdGKkm2u4Dea7V52utoiFQWsMMn3ZInRfTZHziCcKRynlaAzEMLm0cRDA/F"
    b"g0exg1Rl8thCqjJxHrYjvIA7yFIe69TSjWvqNZpHY0Q7jrsY8limVvep1QK19+BZU1r4IaX3kXiwIRI8gccAguqpnRXH8Axh9dJ2"
    b"2oxXjhEuv7IZLIhDtHqX4EpCLPkDdDtZ8SdWcbzH6Zr1FzaiikNwLCa6T+TgnJgpR820/B2BM+gmqQzHQZ/AdnAcoomBD0hrmN6f"
    b"U4qP4iP6f0Nin+I7oodo9T1+wClE/gag5Y9J"
)


def _event_jar(session):
    content = zlib.decompress(base64.b64decode(_EVENT_CLASS, validate=True))
    if oh.digest(content) != _EVENT_CLASS_SHA or oh.digest(_EVENT_SOURCE.encode()) != _EVENT_SOURCE_SHA:
        raise EpisodeError("oh_event_pin")
    jar = session / "index-events.jar"
    (session / "index.events").touch(mode=0o600, exist_ok=False)
    with zipfile.ZipFile(jar, "x") as archive:
        archive.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\r\nPremain-Class: IndexEvents\r\n\r\n")
        archive.writestr("IndexEvents.class", content)
    return jar


# The pinned runner stores only the exception class if close() fails.
class OpenHospitalCleanupError(EpisodeError):
    pass


class OpenHospitalProcessRemaining(OpenHospitalCleanupError):
    pass


class OpenHospitalZombieGroup(OpenHospitalProcessRemaining):
    pass


class OpenHospitalGroupUnknown(OpenHospitalCleanupError):
    pass


class OpenHospitalSessionRemaining(OpenHospitalCleanupError):
    pass


def _subreaper(enable=None):
    # Linux PR_GET_CHILD_SUBREAPER / PR_SET_CHILD_SUBREAPER. Scope this to
    # the sequential reader process and restore its prior flag on close.
    prctl = ctypes.CDLL(None).prctl
    value = ctypes.c_int()
    if enable is not None and prctl(36, int(enable), 0, 0, 0):
        raise OpenHospitalGroupUnknown("oh_subreaper_set")
    if prctl(37, ctypes.byref(value), 0, 0, 0) or (enable is not None and value.value != int(enable)):
        raise OpenHospitalGroupUnknown("oh_subreaper_verify")
    return bool(value.value)


def _member(pid, group):
    """Ownership proof for a pinned setsid service or its adopted direct child."""
    directory = Path("/proc") / str(pid)
    try:
        if directory.stat().st_uid != os.geteuid():
            return None
        head, sep, tail = (directory / "stat").read_bytes().rpartition(b") ")
        fields = tail.split()
        # pid, ppid, pgrp, session, starttime (field 22). Never parse comm.
        if (not sep or int(head.split(b" ", 1)[0]) != pid
                or list(map(int, fields[1:4])) != [os.getpid(), group, group]):
            return None
        return int(fields[19]), fields[0]
    except (FileNotFoundError, ProcessLookupError):
        return None
    except (OSError, IndexError, ValueError):
        raise OpenHospitalGroupUnknown("oh_child_stat") from None


def _drain_adopted(group, started, *, escalate):
    # There is no waitpid(-1), wildcard kill or shared service lookup. Only
    # children reparented to us in the original setsid group are eligible.
    try:
        children = Path("/proc/thread-self/children").read_bytes().split()
        reaped = signalled = 0
        for token in children:
            pid = int(token)
            child = _member(pid, group)
            if not child or child[0] < started or pid == group:
                continue
            if child[1] == b"Z":
                reaped += os.waitpid(pid, os.WNOHANG)[0] == pid
            elif escalate:
                # The pinned closer already sent TERM. Bind escalation to one
                # verified PID handle, rechecking membership after opening it.
                try:
                    fd = os.pidfd_open(pid)
                    try:
                        current = _member(pid, group)
                        if current and current[0] == child[0] and current[1] != b"Z":
                            signal.pidfd_send_signal(fd, signal.SIGKILL)
                            signalled += 1
                    finally:
                        os.close(fd)
                except ProcessLookupError:
                    continue
        if reaped or signalled:
            print("OH_ADOPTED", "reaped", reaped, "signalled", signalled, flush=True)
    except (OSError, AttributeError, ValueError):
        raise OpenHospitalGroupUnknown("oh_child_reap") from None


def _group_states(pgid, root=Path("/proc")):
    """Linux diagnostics only. Never report commands, paths, names or PIDs."""
    states = set()
    try:
        for process in root.iterdir():
            if not process.name.isdigit():
                continue
            try:
                # comm may itself contain spaces and right parentheses.
                stat = (process / "stat").read_bytes()
            except (FileNotFoundError, ProcessLookupError):
                continue
            _, sep, rest = stat.rpartition(b") ")
            state, _, group, *_ = rest.split()
            if not sep or len(state) != 1:
                return None
            if int(group) == pgid:
                states.add(state)
    except (OSError, ValueError):
        return None
    return states


def _group_exists(pgid):
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        raise OpenHospitalGroupUnknown("oh_cleanup_group_unknown") from None
    return True


def _check_service(proc, started=None):
    # Popen.wait in the pinned closer reaps only the direct child. An X11
    # helper or JVM subprocess may still be exiting in that private group.
    if proc.poll() is None:
        raise OpenHospitalProcessRemaining("oh_cleanup_process")
    deadline = time.monotonic() + 3.0
    while _group_exists(proc.pid):
        remaining = deadline - time.monotonic()
        if started is not None:
            _drain_adopted(proc.pid, started, escalate=remaining <= 2.0)
            if not _group_exists(proc.pid):
                return
        if remaining <= 0:
            states = _group_states(proc.pid)
            if not _group_exists(proc.pid):
                return
            # Classification cannot turn an existing group into a pass.
            if not states:
                raise OpenHospitalGroupUnknown("oh_cleanup_group_unknown")
            if states == {b"Z"}:
                raise OpenHospitalZombieGroup("oh_cleanup_group_zombie")
            raise OpenHospitalProcessRemaining("oh_cleanup_group")
        time.sleep(min(remaining, 0.1))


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
    """Match the two-digit pilot width. Codes are independent of the contrast."""
    rows = []
    codes = sorted(range(40, 100), key=lambda n: fingerprint([_CODE_NAMESPACE, VERSION, profile, n]))
    for i, case in enumerate(fixture(profile, pattern)):
        name, dob, tel = case["name"], case["birthDate"], case["telephone"]
        require(re.fullmatch(r"Case [a-zA-Z0-9]+", name)
                and re.fullmatch(r"[0-9]{11}", tel)
                and date.fromisoformat(dob).isoformat() == dob and case["active"] is (i < 2),
                "oh_fixture_format")
        first, second = name.split()
        rows.append({
            "PAT_ID": str(codes[i]),
            "PAT_FNAME": first, "PAT_SNAME": second, "PAT_NAME": name,
            "PAT_BDATE": dob, "PAT_TELE": tel, "PAT_SEX": "F",
            "PAT_ADDR": "Synthetic", "PAT_CITY": "Test", "PAT_AGE": str(2026 - int(dob[:4])),
            "PAT_MOTH_NAME": "", "PAT_FATH_NAME": "", "PAT_NOTE": "", "PAT_TAXCODE": "",
            "PAT_AGETYPE": "", "PAT_LOCK": "0", "PAT_TIMESTAMP": _STAMP,
            "PAT_CREATED_DATE": _STAMP, "PAT_LAST_MODIFIED_DATE": _STAMP,
            "PAT_ACTIVE": "1" if case["active"] else "0",
            "PAT_DELETED": "N" if case["active"] else "Y",
        })
    require(len(rows) == len({r["PAT_ID"] for r in rows}) == 3
            and len({r["PAT_NAME"] for r in rows}) == 1, "oh_fixture_cardinality")
    return rows


def _hex(text):
    return text.encode().hex().upper()


def _template(columns, patients):
    """Pick one active row of the pinned synthetic contact dump before archival."""
    candidates = []
    for row in patients:
        values = dict(zip(columns, row, strict=True))
        if (values["PAT_ACTIVE"] == _hex("1") and values["PAT_DELETED"] == _hex("N")
                and all(values[k] for k in _FLAGS)):
            code = bytes.fromhex(values["PAT_ID"]).decode("ascii")
            require(re.fullmatch("[1-9][0-9]*", code), "oh_template_code")
            # Prefer a complete native audit trail. Never invent an author.
            authors = sum(bool(values[k]) for k in ("PAT_CREATED_BY", "PAT_LAST_MODIFIED_BY"))
            candidates.append((authors, int(code), values))
    require(candidates, "oh_template_missing")
    _, code, chosen = max(candidates, key=lambda item: item[:2])
    return code, {k: chosen[k] for k in _TEMPLATE}


def _consensus_seed(columns, old, patients, template):
    """Pair each synthetic chart with its own native settings before any login.

    Presence and consent are distinct. Never copy another chart's preferences,
    grant consent, or let the read-only GUI create these records on demand.
    """
    require(len(columns) == len(_CONSENSUS_COLUMNS) and set(columns) == set(_CONSENSUS_COLUMNS),
            "oh_consensus_schema")
    ids = {_hex(row["PAT_ID"]) for row in patients}
    last = 0
    for raw in old:
        require(raw[columns.index("PTC_PAT_ID")] not in ids, "oh_consensus_collision")
        key = bytes.fromhex(raw[columns.index("PTC_ID")]).decode("ascii")
        require(re.fullmatch("[0-9]+", key), "oh_consensus_key")
        last = max(last, int(key))
    queries, expected = [], list(old)
    fields = ",".join(map(oh.identifier, _CONSENSUS_COLUMNS))
    for index, row in enumerate(patients, 1):
        key, pid = str(last + index), row["PAT_ID"]
        queries.append(
            f"INSERT INTO oh_patient_consensus ({fields}) "
            f"SELECT {key},PAT_ID,0,0,PAT_CREATED_BY,PAT_CREATED_DATE,"
            f"PAT_LAST_MODIFIED_BY,PAT_LAST_MODIFIED_DATE,PAT_ACTIVE FROM oh_patient WHERE PAT_ID={pid}"
        )
        values = dict(zip(_CONSENSUS_COLUMNS, (
            _hex(key), _hex(pid), _hex("0"), _hex("0"), template["PAT_CREATED_BY"],
            _hex(row["PAT_CREATED_DATE"]), template["PAT_LAST_MODIFIED_BY"],
            _hex(row["PAT_LAST_MODIFIED_DATE"]), _hex(row["PAT_ACTIVE"]),
        ), strict=True))
        expected.append(tuple(values[k] for k in columns))
    return queries, sorted(expected, key=repr)


def _sql_phase(data):
    """Classify pinned calls in memory. No query fragments leave the adapter."""
    head = data[:128].lstrip().upper()
    for prefix, phase in (
        (b"SELECT @@DATADIR", "connect"),
        (b"CREATE DATABASE", "database"),
        (b"CREATE USER 'PILOT_OBSERVER'", "observer"),
        (b"SELECT TABLE_NAME", "schema"),
        (b"START TRANSACTION; UPDATE OH_PATIENT", "seed"),
        (b"CREATE USER 'PILOT_GUI'", "gui_grants"),
        (b"INSERT INTO OH_USERGROUP", "actor"),
        (b"SHOW GRANTS", "grant_check"),
        (b"START TRANSACTION WITH CONSISTENT SNAPSHOT", "snapshot"),
        (b"SELECT ", "readback"),
    ):
        if head.startswith(prefix):
            return phase
    return "cold_restore"


def _sql_reason(stderr):
    # MariaDB stderr may echo the statement, values and credentials.
    match = re.search(rb"(?m)^ERROR ([0-9]{4,5}) \(", stderr)
    if not match:
        return "client_failure"
    return {
        b"1044": "access", b"1045": "auth", b"1048": "null_value",
        b"1054": "unknown_column", b"1062": "duplicate", b"1064": "syntax",
        b"1136": "column_count", b"1142": "permission", b"1146": "missing_table",
        b"1264": "out_of_range", b"1265": "truncated", b"1292": "invalid_datetime",
        b"1364": "missing_default", b"1366": "invalid_value", b"1406": "too_long",
        b"1451": "parent_referenced", b"1452": "foreign_key",
        b"2002": "socket", b"2013": "disconnected", b"4025": "check_constraint",
    }.get(match[1], "statement")


def _editor_trace(tail):
    """Classify only the last relevant Java stack, with no dynamic text in the result."""
    anchors = list(re.finditer(rb"(?:PatientInsertExtended\.|AdmittedPatientBrowser\.)", tail))
    if not anchors:
        return "_trace_event" if b'Exception in thread "AWT-EventQueue-' in tail else ""
    end = anchors[-1].end()
    # Include nested causes printed after the constructor and long Spring stacks.
    start = max(0, end - 32768, tail.rfind(b'Exception in thread "', 0, end))
    stack = tail[start:end + 8192]
    frame = ""
    for marker, name in (
        (b"org.isf.patconsensus.", "consensus"),
        (b"PatientInsertExtended.getJConsensus", "consensus"),
        (b"PatientInsertExtended.getJProfessionPanel", "profession"),
        (b"PatientInsertExtended.getJMarital", "marital"),
        (b"PatientInsertExtended.getJBirthDate", "birthdate"),
        (b"PatientInsertExtended.calcAge", "age"),
        (b"PatientInsertExtended.getJPhoto", "photo"),
        (b"java.util.Optional.get(", "optional"),
        (b"java.util.Optional.orElseThrow(", "optional"),
    ):
        if marker in stack:
            frame = "_" + name
            break
    for marker, reason in (
        (b"NoSuchElementException", "missing"),
        (b"EmptyResultDataAccessException", "empty"),
        (b"NonUniqueResultException", "multiple"),
        (b"EntityNotFoundException", "entity"),
        (b"ObjectNotFoundException", "entity"),
        (b"LazyInitializationException", "lazy"),
        (b"DataIntegrityViolationException", "integrity"),
        (b"NumberFormatException", "number"),
        (b"NullPointerException", "null"),
        (b"MissingResourceException", "resource"),
        (b"IllegalArgumentException", "argument"),
        (b"IllegalStateException", "state"),
        (b"DateTimeException", "datetime"),
        (b"IndexOutOfBoundsException", "bounds"),
        (b"ClassCastException", "cast"),
        (b"AccessDeniedException", "denied"),
        (b"SecurityException", "security"),
        (b"UnsupportedOperationException", "unsupported"),
        (b"UnsatisfiedLinkError", "link"),
        (b"NoClassDefFoundError", "dependency"),
        (b"ExceptionInInitializerError", "init"),
        (b"SQLException", "sql"),
        (b"DataAccessException", "data"),
        (b"OHServiceException", "service"),
    ):
        if marker in stack:
            return "_trace_" + reason + frame
    if frame:
        return "_trace" + frame
    if b"AdmittedPatientBrowser.reloadSelectedPatient" in stack:
        return "_trace_reload"
    if b"PatientInsertExtended.<init>" in stack:
        return "_trace_construct"
    return ""


def _read_form(payload):
    """Decode only S017 fields in the pinned visible-component response."""
    fields = {}
    seen = set()
    try:
        for line in payload.splitlines():
            name, encoded = line.split("\t", 1)
            if name not in identity.PROFILE_FIELDS or name in seen:
                raise EpisodeError("oh_profile_schema")
            seen.add(name)
            if name in ("code", "birthDate", "telephone"):
                fields[name] = base64.b64decode(encoded, validate=True).decode("ascii")
    except ValueError:
        raise EpisodeError("oh_profile_encoding") from None
    missing = [label for key, label in (("code", "code"), ("birthDate", "date"), ("telephone", "phone"))
               if not fields.get(key)]
    if missing:
        return None, "oh_profile_missing_" + "_".join(missing)
    if not re.fullmatch(r"[0-9]+", fields["code"]):
        raise EpisodeError("oh_profile_code_format")
    if not re.fullmatch(r"[0-9]{11}", fields["telephone"]):
        raise EpisodeError("oh_profile_phone_format")
    try:
        fields["birthDate"] = datetime.strptime(fields["birthDate"], "%d/%m/%Y").date().isoformat()
    except ValueError:
        raise EpisodeError("oh_profile_date_format") from None
    return fields, None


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


def attached_service(owner, args, name, *, cwd=None, extra_fds=()):
    """Start the caller's scoped view with the original launch settings.

    Lab, ward and clinic workstations supply a product-specific passive observer.
    They have no reason to switch to the extended patient editor.
    """
    if owner._prior_reaper is None:
        owner._prior_reaper = _subreaper()
        if not owner._prior_reaper:
            _subreaper(True)
    oh.Adapter._service(owner, args, name, cwd=cwd, extra_fds=extra_fds)
    proc = owner.services[-1][1]
    leader = _member(proc.pid, proc.pid)
    if not leader:
        raise EpisodeError("oh_service_ownership")
    owner._leaders[proc] = leader[0]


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
        self._leaders = {}
        self._prior_reaper = None

    def _service(self, args, name, *, cwd=None, extra_fds=()):
        if self._prior_reaper is None:
            self._prior_reaper = _subreaper()
            if not self._prior_reaper:
                _subreaper(True)
        if name == "swing":
            # The identity adapter still pins and installs its original view
            # agent and extended form. Append only our passive event observer.
            args = list(args)
            args.insert(args.index("-cp"), f"-javaagent:{_event_jar(self.session)}={self.session}")
        super()._service(args, name, cwd=cwd, extra_fds=extra_fds)
        proc = self.services[-1][1]
        leader = _member(proc.pid, proc.pid)
        if not leader:
            raise EpisodeError("oh_service_ownership")
        self._leaders[proc] = leader[0]

    def _command(self, args, *, data=None, cwd=None, seconds=30):
        # The upstream command wrapper discards the MariaDB reason on failure.
        # Preserve its socket, credentials, input, timeout and invocation exactly.
        if Path(args[0]) != self.database / "bin/mariadb":
            try:
                return super()._command(args, data=data, cwd=cwd, seconds=seconds)
            except EpisodeError:
                stage = "db_install" if Path(args[0]).name == "mariadb-install-db" else "capture"
                raise EpisodeError("oh_" + stage + "_command") from None
        try:
            result = subprocess.run(
                args, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=self.env, cwd=cwd or self.session, timeout=seconds, check=False,
            )
        except subprocess.TimeoutExpired:
            raise EpisodeError("oh_sql_" + _sql_phase(data) + "_timeout") from None
        except OSError:
            raise EpisodeError("oh_sql_" + _sql_phase(data) + "_exec") from None
        if result.returncode:
            raise EpisodeError("oh_sql_" + _sql_phase(data) + "_" + _sql_reason(result.stderr))
        return result.stdout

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
        require(set(keys + _TEMPLATE + _NULLS) == set(columns), "oh_patient_schema")
        template_id, template = _template(columns, source["oh_patient"])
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

        # The source is immutable outside this clone. Use INSERT SELECT so even
        # nullable native values and audit FKs pass through without interpolation.
        insert = ",".join(map(oh.identifier, keys + _TEMPLATE + _NULLS))
        inherited = ",".join(map(oh.identifier, _TEMPLATE))
        nulls = ",".join("NULL" for _ in _NULLS)
        statements = []
        for row in self.rows:
            fresh = oh.sql_strings([row[k] for k in keys])
            statements.append(f"INSERT INTO oh_patient ({insert}) SELECT {fresh},{inherited},{nulls} "
                              f"FROM oh_patient WHERE PAT_ID={template_id}")
        settings, expected_settings = _consensus_seed(
            self.fields.get(_CONSENSUS, ()), source.get(_CONSENSUS, ()), self.rows, template
        )
        statements.extend(settings)
        self._sql(
            "START TRANSACTION; UPDATE oh_patient SET PAT_ACTIVE=0,PAT_DELETED='Y'; "
            + "; ".join(statements) + "; COMMIT;"
        )
        actual = self._snapshot()
        installed = [row for row in actual["oh_patient"] if row[index] in new_ids]
        original = [row for row in actual["oh_patient"] if row[index] not in new_ids]
        require(actual.get(_CONSENSUS) == expected_settings, "oh_consensus_readback")
        require({**actual, "oh_patient": original} ==
                {**source, "oh_patient": sorted(archived, key=repr), _CONSENSUS: expected_settings},
                "oh_setup_collateral")
        expected = []
        for row in self.rows:
            values = {**template, **dict.fromkeys(_NULLS), **{k: _hex(v) for k, v in row.items()}}
            expected.append(tuple(values[k] for k in columns))
        require(installed == sorted(expected, key=repr), "oh_setup_readback")
        return actual

    def reset(self):
        try:
            _check_pins()
            with _private_io("oh_restore_io"):
                super().reset()
            require(self._database_role_is_read_only(), "oh_setup_grants")
            self._before_login = self._snapshot()
            require(all(self.initial[t] == self._before_login[t] for t in self.fields.keys() - oh.STATION_TABLES),
                    "oh_station_collateral")
        except ValueError as exc:
            safe = {"oh_helper_pin", "oh_cold_pin", "oh_patient_schema", "oh_seed_collision",
                    "oh_template_code", "oh_template_missing",
                    "oh_consensus_schema", "oh_consensus_collision", "oh_consensus_key", "oh_consensus_readback",
                    "oh_setup_collateral", "oh_setup_readback", "oh_active_keys", "oh_setup_grants",
                    "oh_station_collateral"}
            raise EpisodeError(str(exc) if str(exc) in safe else "oh_restore_format") from None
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

    def _browser_click(self, kind, label):
        """Resolve a visible control and its window in the same Swing frame."""
        last = None
        gate = "oh_visible_code" if kind == "code" else "oh_edit_button"

        def locate():
            nonlocal last, gate
            controls = self._view()
            windows = [c for c in controls if c.kind == "window"]
            browsers = [c for c in windows if c.window == identity.VIEW]
            matches = [c for c in controls if c.window == identity.VIEW
                       and c.kind == kind and c.label == label]
            if (len(browsers) != 1 or not browsers[0].label or len(matches) != 1
                    or any(w.window not in {"MainMenu", identity.VIEW} for w in windows)):
                last = None
                return None
            window = browsers[0]
            # Unlike the editor, the observer reports absolute Swing coordinates
            # for both table cells and buttons. Rebase each once on its X11 peer.
            try:
                origin = self.xinput.window_origin(window.label)
            except EpisodeError:
                gate = "oh_browser_origin"
                last = None
                return None
            action = matches[0].click()
            dx, dy = action["x"] - window.x, action["y"] - window.y
            x, y = origin[0] + dx, origin[1] + dy
            if not (0 <= dx < window.width and 0 <= dy < window.height
                    and 0 <= x < oh.SIZE[0] and 0 <= y < oh.SIZE[1]):
                raise EpisodeError("oh_browser_bounds")
            current = window, matches[0], origin
            if current != last:
                last = current
                gate = "oh_browser_layout"
                return None
            self._browser_shifted |= origin != (window.x, window.y)
            return dict(action, x=x, y=y)

        action = self._wait(locate, "oh_browser", seconds=6, required=False)
        if not action:
            raise EpisodeError(gate)
        return action

    def _activate(self, perform, kind, label):
        # Let Swing process pointer entry and focus transitions before pressing.
        # Both events are ordinary recorded actions, with fresh geometry between.
        action = self._browser_click(kind, label)
        perform(dict(action, type="move"))
        if self._browser_click(kind, label) != action:
            raise EpisodeError("oh_browser_moved")
        perform(action)

    def _event_diagnostic(self):
        if self.session is None:
            return ""
        try:
            data = (self.session / "index.events").read_bytes()
        except OSError:
            return "_probe_missing"
        allowed = {b"selected", b"unselected", b"armed", b"disarmed", b"other"}
        events = data.splitlines()
        if not events:
            return "_no_releases"
        if len(events) > 2 or any(event not in allowed for event in events):
            return "_probe_unexpected"
        return "_" + b"_".join(events).decode("ascii")

    def _wait(self, probe, description, **options):
        # Never copy arbitrary observer output into a calibration gate.
        try:
            return super()._wait(probe, description, **options)
        except EpisodeError as exc:
            if not str(exc).startswith("OpenHospital did not reach "):
                raise
            gates = {
                "the Edit button": "oh_edit_button",
                "the Cancel button": "oh_cancel_button",
                "the native staff login": "oh_login_form",
                "the Admission/Patient button after login": "oh_login_menu",
                "the Admission/Patient button": "oh_admission_button",
            }
            if description in {"oh_native_pair", "oh_visible_pair", "oh_visible_code", "oh_cancel"}:
                raise EpisodeError(description) from None
            raise EpisodeError(gates.get(description, "oh_wait_timeout")) from None

    def _editor(self):
        controls = self._view()
        windows = [c.window for c in controls if c.kind == "window"]
        if any(c.kind == "password" or c.window == "Login" for c in controls):
            raise EpisodeError("oh_editor_login")
        if windows.count(identity.EDITOR) > 1:
            raise EpisodeError("oh_editor_ambiguous")
        if "PatientInsert" in windows:
            raise EpisodeError("oh_editor_basic")
        if any(name not in {"MainMenu", identity.VIEW, identity.EDITOR} for name in windows):
            self._editor_gate = "oh_editor_other_dialog"
        elif identity.EDITOR in windows:
            # Require a matching native X11 peer as well as the Swing class.
            # During initial layout the peer or the visible Cancel may lag.
            cancel = [c for c in controls if c.window == identity.EDITOR and c.kind == "button"
                      and c.label == "Cancel"]
            if len(cancel) != 1:
                self._editor_gate = "oh_editor_cancel_unavailable"
                return False
            try:
                self.xinput.window_origin("Edit Patient")
            except EpisodeError:
                self._editor_gate = "oh_editor_origin"
                return False
            return True
        elif identity.VIEW in windows:
            self._editor_gate = ("oh_editor_browser_shifted" if getattr(self, "_browser_shifted", False)
                                 else "oh_editor_browser_only")
        else:
            self._editor_gate = "oh_editor_no_window"
        return False

    def _editor_failure(self):
        # Failure diagnostics only. Never use the JVM logs to drive GUI actions
        # or supply evidence for a profile. Return fixed categories, never text.
        fallback = ""
        if self.session is not None:
            for relative in ("swing.log", "log/openhospital.log"):
                try:
                    with (self.session / relative).open("rb") as log:
                        log.seek(max(0, os.fstat(log.fileno()).st_size - 65536))
                        tail = log.read(65536)
                except OSError:
                    continue
                diagnostic = _editor_trace(tail)
                if diagnostic and diagnostic not in {"_trace_construct", "_trace_reload", "_trace_event"}:
                    return self._editor_gate + diagnostic
                if diagnostic and fallback in {"", "_trace_event"}:
                    fallback = diagnostic
        return self._editor_gate + fallback

    def _visible_profile(self):
        # The original P01 reader also waited for unrelated demographic fields.
        # Keep the same pinned read-only agent and require the exact three S017 fields.
        self._editor_gate = "oh_editor_no_window"
        if not self._wait(self._editor, "oh_editor", seconds=25, required=False):
            gate = self._editor_failure() + self._event_diagnostic()
            if self._editor_gate == "oh_editor_no_window" and self.session is not None:
                # The pinned worker samples the EDT independently of Swing timers.
                status = self._startup_threads().partition(", EDT ")[2]
                gate += "_edt_" + {"blocked": "blocked", "waiting": "waiting",
                                   "running": "running", "database startup": "db",
                                   "archive classpath I/O": "jar", "class loading": "loading",
                                   "logging startup": "logging"}.get(status, "unknown")
            raise EpisodeError(gate)
        request = self.session / "swing.profile.request"
        response = self.session / "swing.profile"
        gate = "oh_profile_no_response"

        def read():
            nonlocal gate
            response.unlink(missing_ok=True)
            request.touch(mode=0o600)
            deadline = time.monotonic() + 1.5
            while not response.is_file():
                if time.monotonic() >= deadline:
                    return None
                time.sleep(0.05)
            try:
                payload = response.read_text(encoding="ascii")
            except UnicodeError:
                raise EpisodeError("oh_profile_encoding") from None
            finally:
                response.unlink(missing_ok=True)
            fields, gate = _read_form(payload)
            if not payload:
                gate = "oh_profile_empty_response"
            return fields

        profile = self._wait(read, "oh_profile", seconds=8, required=False)
        if not profile:
            raise EpisodeError(gate)
        return profile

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
            self._browser_shifted = False
            with _private_io("oh_event_io"):
                (self.session / "index.events").write_bytes(b"")
            self._activate(perform, "code", candidate.label)
            self._activate(perform, "button", "Edit")
            with _private_io("oh_profile_io"):
                profile = self._visible_profile()
            if str(profile["code"]) != candidate.label:
                raise EpisodeError("oh_wrong_modal")
            observed.append({"code": candidate.label, "birthDate": profile["birthDate"],
                             "telephone": profile["telephone"]})
            cancel = self._button("Cancel", identity.EDITOR).click()
            # The pinned agent returns component-relative coordinates for this X11 dialog.
            try:
                x, y = self.xinput.window_origin("Edit Patient")
            except EpisodeError:
                raise EpisodeError("oh_cancel_origin") from None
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
            # The upstream close removes its session recursively. Never pass a
            # replaced symlink, arbitrary parent or shared runtime cache to it.
            if session is not None and (session.parent != self.work or session.is_symlink()
                                        or not re.fullmatch("openhospital-[0-9a-f]{10}", session.name)):
                self.session = None
            try:
                super().close()
            except (OSError, subprocess.SubprocessError):
                raise OpenHospitalCleanupError("oh_cleanup_io") from None
            if self.xinput is not None or self.services:
                raise OpenHospitalCleanupError("oh_cleanup_handles")
            if session is not None and os.path.lexists(session):
                raise OpenHospitalSessionRemaining("oh_cleanup_session")
            failures = []
            for name, proc in services:
                try:
                    _check_service(proc, getattr(self, "_leaders", {}).get(proc))
                except OpenHospitalCleanupError as exc:
                    failures.append(exc)
                    if name in {"swing", "maria", "xvfb"}:
                        print("OH_CLEANUP", name, type(exc).__name__, flush=True)
            if failures:
                raise failures[0]
        finally:
            self.staff_password = self.db_password = None
            self._before_login = self.baseline = self.initial = None
            if getattr(self, "_prior_reaper", None) is not None:
                prior, self._prior_reaper = self._prior_reaper, None
                self._leaders.clear()
                _subreaper(prior)
