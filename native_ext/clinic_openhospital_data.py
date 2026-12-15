"""Private OPD derivative and independent SQL reader for a disposable OpenHospital clone."""

import re
from collections import Counter
from datetime import date, timedelta

from pilot import openhospital as oh
from pilot.runner import EpisodeError

from . import openhospital as bootstrap
from .common import fingerprint, site

# Freeze the original key namespace and the COUNTS interface.
VERSION = "oh-clinic-opd-v1"
LINK_VERSION = "oh-clinic-link-extended-v2"
LINK_SETTING = "PATIENTEXTENDED=yes"
LINK_AUDIT = {
    "PAT_CREATED_BY": "opd_seed",
    "PAT_LAST_MODIFIED_BY": "opd_seed",
    "PAT_CREATED_DATE": bootstrap._STAMP,
    "PAT_LAST_MODIFIED_DATE": bootstrap._STAMP,
}
LINK, COUNTS = TASKS = ("UT-3972D48426CE", "UT-DF2CC9475BE3")
ROLE = "Benchmark Visit Link Reader"
SCALE = "°C"  # Interface default only. No vitals task is registered here.
BASIS = (
    "OpenHospital · 有效 OPD 就诊按 Asia/Shanghai 就诊日期归属，当日零点含、次日零点不含。"
    "就诊号用 OPD ID，科室用门诊 Ward 名称。关联核对岗可查患者主档，统计岗仅查 OPD。"
)
# Keep the two distinct permission sets of the sealed OPD preflight.
ROLES = {
    LINK: (ROLE, ("opds.read", "patients.access", "patients.read")),
    COUNTS: ("Benchmark OPD Statistics Reader", ("opds.read",)),
}


def check(condition, reason):
    if not condition:
        raise EpisodeError("opd_" + reason)


def role_for(task):
    check(task in TASKS, "task")
    return ROLES[task][0]


def _key(profile, kind, i):
    return str(1000 + int(fingerprint([VERSION, "opd", profile, kind, i])[:10], 16) % 9000)


def _birthday(profile, person):
    return date(1991, person + 1, profile + 9).isoformat()


def parameters(task, profile):
    check(task in TASKS and type(profile) is int and 1 <= profile <= 6, "scope")
    q = {"site": site("openhospital", profile), "day": date(2026, 11, 7 + profile * 2).isoformat()}
    if task == LINK:
        # A second independent lookup criterion for the master record.
        q.update(target=_key(profile, "visit", profile % 2), dob=_birthday(profile, profile % 2))
    return q


def cohort(profile):
    day = date.fromisoformat(parameters(COUNTS, profile)["day"])
    switch = profile % 2
    wards = [
        {
            "WRD_ID_A": k,
            "WRD_NAME": "Clinic " + k,
            "WRD_NBEDS": "0",
            "WRD_NQUA_NURS": "2",
            "WRD_NDOC": "2",
            "WRD_IS_OPD": "1",
            "WRD_IS_PHARMACY": "0",
        }
        for k in ("XQ1", "XQ2")
    ]
    # Namesakes in the same clinic at midnight, a repeat across departments,
    # a late visit, both out-of-day foils, and an inactive record.
    slots = [
        (0, 0, 0, "00:00:00", True),
        (1, 0, 0, "00:00:00", True),
        (switch, 1, 0, "09:45:00", True),
        (2, 0, 0, "23:59:59", True),
        (1, 1, -1, "23:59:59", True),
        (0, 0, 1, "00:00:00", True),
        (2, 1, 0, "13:30:00", False),
    ]
    extra = (1, 2, 0, 1, 0, 2)[profile - 1]
    slots.extend((3 + i, i, 0, f"14:{20 + i}:00", True) for i in range(extra))
    patients, visits = [], []
    for i in range(3 + extra):
        surname = "".join(chr(97 + int(c, 16)) for c in fingerprint([VERSION, profile, max(i, 1)])[:5])
        patients.append(
            {
                "PAT_ID": _key(profile, "patient", i),
                "PAT_FNAME": "Case",
                "PAT_SNAME": surname,
                "PAT_NAME": "Case " + surname,
                "PAT_BDATE": _birthday(profile, i),
                "PAT_SEX": "F",
                "PAT_CITY": "Test",
                "PAT_AGE": "35",
                "PAT_MOTH": "N",
                "PAT_FATH": "N",
                "PAT_ESTA": "N",
                "PAT_PTOGE": "N",
                "PAT_ACTIVE": "1",
                "PAT_DELETED": "N",
            }
        )
    for i, (person, team, delta, clock, active) in enumerate(slots):
        visits.append(
            {
                "OPD_ID": _key(profile, "visit", i),
                "OPD_WRD_ID_A": wards[team ^ switch]["WRD_ID_A"],
                "OPD_DATE": f"{day + timedelta(days=delta)} {clock}",
                "OPD_PROG_YEAR": str(i + 1),
                "OPD_SEX": "F",
                "OPD_AGE": "35",
                "OPD_NOTE": "",
                "OPD_PAT_ID": patients[person]["PAT_ID"],
                "OPD_USR_ID_A": "opd_seed",
                "OPD_ACTIVE": str(int(active)),
                "OPD_CREATED_DATE": f"{day + timedelta(days=3)} 08:00:00",
            }
        )
    ids = [v["OPD_ID"] for v in visits] + [p["PAT_ID"] for p in patients]
    check(
        len(set(ids)) == len(ids) and len({p["PAT_NAME"] for p in patients}) == len(patients) - 1,
        "fixture_collision",
    )
    return {"oh_ward": wards, "oh_patient": patients, "oh_opd": visits}


def literal(value):
    check(type(value) is str and re.fullmatch(r"[a-zA-Z0-9 ._:-]*", value), "literal")
    return "'" + value + "'"


def _insert(table, rows, fields):
    keys = list(rows[0])
    check(set(keys) <= set(fields[table]) and all(list(r) == keys for r in rows), "schema_" + table)
    values = ",".join("(" + ",".join(map(literal, row.values())) + ")" for row in rows)
    return f"INSERT INTO {oh.identifier(table)} ({','.join(map(oh.identifier, keys))}) VALUES {values}"


def _hex(value):
    return value.encode().hex().upper()


def check_delta(fields, source, current, expected):
    """Require exact old-row multisets and the requested inserts, even on station tables."""
    check(len(fields) == 64 and source.keys() == current.keys() == fields.keys(), "setup_tables")
    for table, cols in fields.items():
        before, after = Counter(source[table]), Counter(current[table])
        check(not before - after, "original_changed")
        rows = expected.get(table, [])
        delta = after - before
        check(delta.total() == len(rows), "unexpected_insert")
        if rows:
            positions = [cols.index(key) for key in rows[0]]
            found = Counter(tuple(row[i] for i in positions) for row in delta.elements())
            wanted = Counter(tuple(map(_hex, row.values())) for row in rows)
            check(found == wanted, "insert_readback_" + table)


def install(reader, source):
    added = cohort(reader.profile)
    fields = reader.fields
    check(len(fields) == 64 and added.keys() <= fields.keys(), "schema")
    check(not source["oh_opd"], "cold_visits")
    for table, cols in (("oh_patient", ("PAT_ID", "PAT_NAME")), ("oh_ward", ("WRD_ID_A", "WRD_NAME"))):
        for col in cols:
            check(col in fields[table], "schema_" + table)
            existing = {r[fields[table].index(col)] for r in source[table]}
            check(not any(_hex(row[col]) in existing for row in added[table]), "collision_" + table)
    settings = []
    if reader.task == LINK:
        # Only new OPD patients use this derivative. Give their new native
        # settings the inactive synthetic author's audit trail and zero consent.
        patients = added["oh_patient"]
        for row in patients:
            row.update(LINK_AUDIT)
        table = bootstrap._CONSENSUS
        try:
            settings, expected = bootstrap._consensus_seed(
                fields.get(table, ()),
                source.get(table, ()),
                patients,
                {name: _hex(value) for name, value in LINK_AUDIT.items()},
            )
        except (ValueError, TypeError, KeyError):
            raise EpisodeError("opd_consensus_contract") from None
    statements = [_insert(table, rows, fields) for table, rows in added.items()]
    statements.extend(settings)
    try:
        reader._sql("START TRANSACTION;\n" + ";\n".join(statements) + ";\nCOMMIT;")
    except EpisodeError as exc:
        match = re.fullmatch(r"oh_sql_cold_restore_([a-z_]{1,32})", str(exc))
        raise EpisodeError("opd_seed_" + (match[1] if match else "failed")) from None
    installed = reader._snapshot()
    if reader.task == LINK:
        table = bootstrap._CONSENSUS
        check(installed.get(table) == expected, "consensus_readback")
        # Account for the verified new rows exactly once. Every other row,
        # including every pre-existing settings row, remains protected.
        source = {**source, table: expected}
    check_delta(fields, source, installed, added)
    return installed


def query_answer(reader):
    """No fixture or GUI projection. Fresh observer SELECTs of both ends and aggregate."""
    q = reader.query
    day = date.fromisoformat(q["day"])
    start, end = (literal(f"{d} 00:00:00") for d in (day, day + timedelta(days=1)))

    def rows(sql):
        return [line.split("\t") for line in reader._sql(sql, readonly=True).decode().splitlines()]

    ledger = " FROM oh_opd o JOIN oh_ward w ON o.OPD_WRD_ID_A=w.WRD_ID_A"
    where = (
        " WHERE o.OPD_ACTIVE=1 AND w.WRD_IS_OPD=1 AND w.WRD_ACTIVE=1"
        f" AND o.OPD_DATE>={start} AND o.OPD_DATE<{end}"
    )
    if reader.task == LINK:
        target = rows(
            "SELECT o.OPD_ID,o.OPD_PAT_ID,p.PAT_NAME"
            + ledger
            + " JOIN oh_patient p ON o.OPD_PAT_ID=p.PAT_ID"
            + where
            + " AND p.PAT_ACTIVE=1 AND p.PAT_DELETED='N' AND o.OPD_ID="
            + literal(q["target"])
        )
        check(len(target) == 1 and len(target[0]) == 3, "sql_visit")
        visit, patient, name = target[0]
        pair = rows(
            "SELECT PAT_ID,DATE(PAT_BDATE) FROM oh_patient WHERE PAT_ACTIVE=1 AND PAT_DELETED='N'"
            " AND PAT_NAME=" + literal(name)
        )
        masters = [code for code, birthday in pair if birthday == q["dob"]]
        check(
            len(pair) == len({r[0] for r in pair}) == 2
            and len(masters) == 1
            and patient in {r[0] for r in pair},
            "sql_master",
        )
        return {"visit": visit, "patient": patient, "master": masters[0], "same": patient == masters[0]}
    check(reader.task == COUNTS, "task")
    scope = ledger + where
    groups = rows("SELECT w.WRD_NAME,COUNT(DISTINCT o.OPD_ID)" + scope + " GROUP BY w.WRD_NAME")
    totals = rows("SELECT COUNT(*),COUNT(DISTINCT o.OPD_ID),COUNT(DISTINCT o.OPD_PAT_ID)" + scope)
    check(len(totals) == 1 and len(totals[0]) == 3, "sql_totals")
    n, total, people = map(int, totals[0])
    by_department = {name: int(count) for name, count in groups}
    check(
        len(groups) == len(by_department) == 2
        and len(set(by_department.values())) == 2
        and sum(by_department.values()) == n == total > people > 1,
        "sql_departments",
    )
    return {"date": q["day"], "by_department": by_department, "total": total, "people": people}
