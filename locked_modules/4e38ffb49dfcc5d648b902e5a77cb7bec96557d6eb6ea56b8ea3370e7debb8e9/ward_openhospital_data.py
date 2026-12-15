"""Disposable admission history and independent observer. No GUI locators."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta

from pilot import openhospital as oh
from pilot.runner import EpisodeError

from .common import fingerprint

VERSION = "oh-ward-swing-v1"
ROSTER, ADMISSIONS = TASKS = ("UT-31F69C622377", "UT-59EC10D261DC")
ROLE = "Benchmark Admission Statistics Reader"
BASIS = (
    "OpenHospital · 东八区当地时间。名册按冻结时点当前病区和在院状态。只保留一个病区字段，"
    "仅窗口前入院的合成登记在准备时调整病区。全院入院人次按实际入院时间左闭右开，"
    "逐条核对窗口内登记的病区从未调整，不能从已转区登记重建历史首病区。"
)


def check(ok, code):
    if not ok:
        raise EpisodeError("ward_oh_" + code)


def _clock(profile, minute):
    return (datetime(2025, profile, 14) + timedelta(minutes=minute)).isoformat(" ")


def _key(profile, kind, number):
    return str(1000 + int(fingerprint([VERSION, profile, kind, number])[:10], 16) % 9000)


def parameters(task, profile):
    check(task in TASKS and type(profile) is int and 1 <= profile <= 6, "scope")
    if task == ROSTER:
        return {"ward": "W" + str(profile) + "A", "asof": _clock(profile, 3360)}
    return {"start": _clock(profile, 0), "end": _clock(profile, 2880)}


def cohort(profile):
    """As in the P01 API control, only pre-window arrivals change ward.

    The two new ward names are their short visible codes. Within this single
    calendar year both native admission identifiers use the same unique number.
    """
    a = parameters(ROSTER, profile)["ward"]
    b = a[:2] + "B"
    wards = [
        {
            "WRD_ID_A": w,
            "WRD_NAME": w,
            "WRD_NBEDS": "18",
            "WRD_NQUA_NURS": "4",
            "WRD_NDOC": "2",
            "WRD_IS_PHARMACY": "0",
            "WRD_ACTIVE": "1",
        }
        for w in (a, b)
    ]
    # person, original ward, arrival, discharge, current ward
    specs = [
        (0, b, -3100, None, a),
        (1, a, -2000, None, b),
        (2, a, -1, 105, a),
        (3, a, 0, 780, a),
        (4, a, 605, None, a),
        (3, b, 1920, None, b),
        (5, a, 2080, 3360, a),
        (6, b, 2879, None, b),
        (7, b, 2880, None, b),
    ]
    if profile % 3:
        ward = a if profile % 3 == 1 else b
        specs.append((8, ward, 920, None, ward))
    if profile > 3:
        specs.append((9, a, 1340, None, a))
    people, stays, moves = {}, [], {}
    for i, (person, first, arrival, discharge, current) in enumerate(specs):
        patient, stay = _key(profile, "patient", person), _key(profile, "stay", i)
        given = "Twin" if person in (0, 4) else "Case" + chr(65 + person)
        people[person] = {
            "PAT_ID": patient,
            "PAT_FNAME": given,
            "PAT_SNAME": "Censustest",
            "PAT_NAME": given + " Censustest",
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
        stays.append(
            {
                "ADM_ID": stay,
                "ADM_PAT_ID": patient,
                "ADM_YPROG": stay,
                "ADM_WRD_ID_A": first,
                "ADM_DATE_ADM": _clock(profile, arrival),
                "ADM_IN": str(int(discharge is None)),
                "ADM_DATE_DIS": None if discharge is None else _clock(profile, discharge),
                "ADM_ACTIVE": "1",
                "ADM_DELETED": "N",
            }
        )
        if first != current:
            check(arrival < 0 and discharge is None, "transfer_scope")
            moves[stay] = current
    check(
        len({p["PAT_ID"] for p in people.values()}) == len(people)
        and len({r["ADM_ID"] for r in stays}) == len(stays),
        "duplicate_code",
    )
    return wards, list(people.values()), stays, moves


def _literal(value):
    if value is None:
        return "NULL"
    check(type(value) is str and re.fullmatch(r"[a-zA-Z0-9:_ .-]+", value), "seed_value")
    return "'" + value + "'"


def _insert(table, rows, fields):
    columns = list(rows[0])
    check(set(columns) <= set(fields[table]) and all(list(r) == columns for r in rows), "seed_schema")
    values = ",".join("(" + ",".join(map(_literal, r.values())) + ")" for r in rows)
    return f"INSERT INTO {oh.identifier(table)} ({','.join(map(oh.identifier, columns))}) VALUES {values};"


def _hex(value):
    return None if value is None else value.encode().hex().upper()


def verify_delta(fields, before, after, added):
    """Every original row must survive, including inactive records and duplicates."""
    check(
        len(fields) == 64 and fields.keys() == before.keys() == after.keys() and added.keys() <= fields.keys(),
        "seed_incomplete",
    )
    for table, cols in fields.items():
        prior, actual = Counter(before[table]), Counter(after[table])
        check(not prior - actual, "seed_original_changed")
        delta = actual - prior
        if table not in added:
            check(not delta, "seed_collateral")
            continue
        expected = added[table]
        keys = list(expected[0])
        indexes = [cols.index(k) for k in keys]
        measured = Counter(tuple(r[i] for i in indexes) for r in delta.elements())
        check(measured == Counter(tuple(_hex(r[k]) for k in keys) for r in expected), "seed_mismatch")


def install(reader, source):
    wards, people, stays, moves = cohort(reader.profile)
    check(not source["oh_admission"], "cold_stays")
    for table, records, key in (("oh_patient", people, "PAT_SNAME"), ("oh_ward", wards, "WRD_NAME")):
        index = reader.fields[table].index(key)
        reserved = {_hex(r[key]) for r in records}
        check(all(row[index] not in reserved for row in source[table]), "seed_name_collision")
    # Stock directory codes, read by the observer before any insertion.
    codes = (
        reader._sql(
            "SELECT (SELECT MIN(ADMT_ID_A) FROM oh_admissiontype WHERE ADMT_ACTIVE=1),"
            "(SELECT MIN(DIST_ID_A) FROM oh_dischargetype WHERE DIST_ACTIVE=1)",
            readonly=True,
        )
        .decode()
        .strip()
        .split("\t")
    )
    check(len(codes) == 2 and all(x and x != "NULL" for x in codes), "directory")
    for row in stays:
        row.update(
            ADM_ADMT_ID_A_ADM=codes[0],
            ADM_DIST_ID_A=codes[1] if row["ADM_DATE_DIS"] else None,
            ADM_USR_ID_A=reader.actor,
        )
    added = {"oh_ward": wards, "oh_patient": people, "oh_admission": stays}
    reader._sql(
        "START TRANSACTION;\n"
        + "\n".join(_insert(t, rows, reader.fields) for t, rows in added.items())
        + "\nCOMMIT;"
    )
    verify_delta(reader.fields, source, reader._snapshot(), added)

    # Only the two just-inserted admissions in an otherwise empty ledger.
    # No station has signed in. Verify the original and final ward projections.
    changes = []
    for row in stays:
        stay = row["ADM_ID"]
        if stay not in moves:
            continue
        ward = moves[stay]
        changes.append(
            f"UPDATE oh_admission SET ADM_WRD_ID_A={_literal(ward)} "
            f"WHERE ADM_ID={_literal(stay)} AND ADM_PAT_ID={_literal(row['ADM_PAT_ID'])} "
            f"AND ADM_WRD_ID_A={_literal(row['ADM_WRD_ID_A'])} AND ADM_IN=1 "
            f"AND ADM_DATE_ADM < {_literal(_clock(reader.profile, 0))};"
        )
        row["ADM_WRD_ID_A"] = ward
    check(len(changes) == 2, "reassignments")
    reader._sql("START TRANSACTION;\n" + "\n".join(changes) + "\nCOMMIT;")
    installed = reader._snapshot()
    verify_delta(reader.fields, source, installed, added)
    return installed


def query_answer(reader):
    """Institution-wide SQL oracle, cross-checked against both fixture phases."""
    scope = parameters(reader.task, reader.profile)
    check(reader.query == scope, "scope_drift")
    _, _, stays, moves = cohort(reader.profile)
    if reader.task == ROSTER:
        clock, ward = scope["asof"], scope["ward"]
        where = f"ADM_DATE_ADM<='{clock}' AND ADM_DATE_DIS IS NULL AND ADM_IN=1 AND ADM_WRD_ID_A='{ward}'"
        expected = {
            (r["ADM_ID"], r["ADM_PAT_ID"], ward)
            for r in stays
            if r["ADM_DATE_ADM"] <= clock
            and r["ADM_DATE_DIS"] is None
            and moves.get(r["ADM_ID"], r["ADM_WRD_ID_A"]) == ward
        }
    else:
        start, end = scope["start"], scope["end"]
        where = f"ADM_DATE_ADM>='{start}' AND ADM_DATE_ADM<'{end}'"
        expected = {
            (r["ADM_ID"], r["ADM_PAT_ID"], r["ADM_WRD_ID_A"]) for r in stays if start <= r["ADM_DATE_ADM"] < end
        }
        check(not any(s in moves for s, _, _ in expected), "first_ward_lost")
    raw = reader._sql(
        "SELECT ADM_ID,PAT_ID,WRD_ID_A FROM oh_admission JOIN oh_patient ON PAT_ID=ADM_PAT_ID "
        "JOIN oh_ward ON WRD_ID_A=ADM_WRD_ID_A WHERE ADM_ACTIVE=1 AND ADM_DELETED='N' "
        "AND ADM_YPROG=ADM_ID AND PAT_ACTIVE=1 AND PAT_DELETED='N' AND WRD_ACTIVE=1 "
        "AND WRD_NAME=WRD_ID_A AND " + where + " ORDER BY ADM_ID",
        readonly=True,
    )
    observed = [tuple(line.split("\t")) for line in raw.decode().splitlines()]
    check(len(observed) == len(expected) and set(observed) == expected, "hospital_readback")
    patients = {p for _, p, _ in observed}
    if reader.task == ROSTER:
        check(len(observed) == len(patients) >= 2, "roster_size")
        return dict(**scope, entries=[{"stay": s, "patient": p} for s, p, _ in sorted(observed)])
    counts = Counter(w for _, _, w in observed)
    check(len(counts) >= 2 and len(patients) < len(observed), "readmission")
    return dict(**scope, total=len(observed), by_ward=dict(counts))
