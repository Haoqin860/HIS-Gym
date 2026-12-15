"""Disposable synthetic lab setup and SQL-only oracle, independent of GUI observations.

A synthetic quantitative assay uses the native single-choice exam procedure.
The literal 'number unit' is an allowed exam row and the actual stored result.
No unit is inferred from the directory name. No live patient data is copied.
"""
from __future__ import annotations

from datetime import date, timedelta
import re

from pilot import openhospital as oh
from pilot.runner import EpisodeError
from .common import fingerprint, site

RESULT = "UT-FE43FF30FF65"
LEDGER = "UT-3D2646F1D192"
TASKS = (RESULT, LEDGER)
VERSION = "oh-lab-read-1"
BASIS = ("OpenHospital LAB_DATE in Asia/Shanghai, local midnight inclusive to next midnight exclusive, "
         "active completed outpatient reports. Native laboratory result reader or laboratory ledger reader. "
         "Synthetic single-choice assay with literal numeric result and unit.")
ROLES = {RESULT: ("lab_result", "Lab result reader"), LEDGER: ("lab_ledger", "Lab ledger reader")}
PERMISSIONS = ("laboratories.access", "laboratories.read", "patients.read", "exams.read",
               "examrows.read", "examtypes.read")


def check(value, reason):
    if not value:
        raise EpisodeError("lab_" + reason)


def _key(profile, label):
    return str(1000 + int(fingerprint([VERSION, profile, label])[:10], 16) % 9000)


def parameters(task, profile):
    check(task in TASKS and type(profile) is int and 1 <= profile <= 6, "scope")
    day = date(2026, 11, 5 + 2 * profile)
    return {"site": site("openhospital", profile), "day": day.isoformat(),
            "target": _key(profile, "repeat") if task == RESULT else None}


def cohort(profile):
    day = date.fromisoformat(parameters(LEDGER, profile)["day"])
    people = []
    for key in ("left", "right"):
        people.append(dict(PAT_ID=_key(profile, key), PAT_FNAME="Lab", PAT_SNAME="Case",
                           PAT_NAME="Lab Case", PAT_SEX="F", PAT_CITY="Test", PAT_AGE="35",
                           PAT_MOTH="N", PAT_FATH="N", PAT_ESTA="N", PAT_PTOGE="N",
                           PAT_ACTIVE="1", PAT_DELETED="N"))
    # Same-name / same-clock foil, different assay on the same chart, and
    # a prior-day result for the same patient and assay.
    schedule = (
        ("prior", 0, -1, "23:59:00", True),
        ("first", 0, 0, "00:00:00", True),
        ("other", 1, 0, "09:30:00", True),
        ("repeat", 0, 0, "09:30:00", True),
        ("disabled", 1, 0, "12:10:00", False),
        ("next", 1, 1, "00:00:00", True),
    )
    tests, reports = {}, []
    for i, (label, person, offset, clock, active) in enumerate(schedule):
        item = "XZ" if label in {"first", "next"} else "XQ"
        unit = "U/L" if item == "XZ" else "mg/L"
        # The exact unit is part of the native displayed string, not added in scoring.
        value = f"{profile + 2}.{((i + 3 * profile) % 6 + 1) * 10:02d} {unit}"
        tests.setdefault(item, []).append(value)
        reports.append(dict(
            LAB_ID=_key(profile, label), LAB_PAT_ID=people[person]["PAT_ID"],
            LAB_PAT_NAME=people[person]["PAT_NAME"], LAB_SEX=people[person]["PAT_SEX"],
            LAB_EXA_ID_A=item, LAB_DATE=f"{day + timedelta(days=offset)} {clock}",
            LAB_MATERIAL="blood", LAB_RES=value, LAB_PAT_INOUT="O", LAB_STATUS="done",
            LAB_ACTIVE=str(int(active)), LAB_CREATED_DATE=f"{day + timedelta(days=2)} 08:00:00",
        ))
    check(len({p["PAT_ID"] for p in people}) == 2 and len({r["LAB_ID"] for r in reports}) == 6,
          "fixture_collision")
    return people, tests, reports


def _literal(text):
    check(type(text) is str and re.fullmatch(r"[A-Za-z0-9 ./_:-]*", text), "unsafe_setup_value")
    return "'" + text + "'"


def _insert(table, records, fields):
    keys = list(records[0])
    check(set(keys) <= set(fields[table]) and all(list(r) == keys for r in records), "schema_" + table)
    rows = ",".join("(" + ",".join(_literal(record[k]) for k in keys) + ")" for record in records)
    return f"INSERT INTO {oh.identifier(table)} ({','.join(map(oh.identifier, keys))}) VALUES {rows}"


def _project(fields, snapshot, table, keys):
    cols = fields[table]
    check(set(keys) <= set(cols), "schema_" + table)
    return [tuple(row[cols.index(k)] for k in keys) for row in snapshot[table]]


def _hex(text):
    return text.encode().hex().upper()


def _check_added(fields, source, current, added):
    # Compare the full multiset of all original rows, including inactive rows.
    from collections import Counter
    check(current.keys() == source.keys() == fields.keys() and len(fields) == 64, "setup_tables")
    for table in fields:
        prior, actual = Counter(source[table]), Counter(current[table])
        check(not prior - actual, "setup_original_changed")
        delta = list((actual - prior).elements())
        if table not in added:
            check(not delta, "setup_collateral")
            continue
        keys = list(added[table][0])
        measured = _project(fields, {table: delta}, table, keys)
        expected = [tuple(_hex(row[k]) for k in keys) for row in added[table]]
        check(Counter(measured) == Counter(expected), "setup_delta_" + table)


def install(reader, source):
    """Install in this clone only. Require the site's own native directory type."""
    fields = reader.fields
    check(len(fields) == 64 and {"oh_laboratory", "oh_exam", "oh_examrow", "oh_patient"} <= fields.keys(),
          "schema")
    check(not source["oh_laboratory"], "cold_reports_present")
    people, tests, reports = cohort(reader.profile)
    codes = {_hex(p["PAT_ID"]) for p in people}
    check(not any(x in codes or name == _hex(people[0]["PAT_NAME"]) for x, name in
                  _project(fields, source, "oh_patient", ["PAT_ID", "PAT_NAME"])), "patient_collision")
    exam_cols = fields["oh_exam"]
    check({"EXA_ID_A", "EXA_DESC", "EXA_PROC", "EXA_DEFAULT"} <= set(exam_cols), "exam_schema")
    # Reuse only the catalog type/configuration of a stock single-choice assay.
    # No existing item, option, result or patient is relabeled.
    rows = _project(fields, source, "oh_exam", ["EXA_ID_A", "EXA_DESC", "EXA_PROC"])
    check(any(proc == _hex("1") for _, _, proc in rows), "native_choice_template")
    assays = [dict(EXA_ID_A=k, EXA_DESC="Assay " + k[-1], EXA_PROC="1", EXA_DEFAULT=values[0])
              for k, values in tests.items()]
    check(not any(code == _hex(a["EXA_ID_A"]) or name == _hex(a["EXA_DESC"])
                  for code, name, _ in rows for a in assays),
          "exam_collision")
    options = [dict(EXR_EXA_ID_A=item, EXR_DESC=text) for item, values in tests.items() for text in values]
    # Copy native category references only. Leave audit columns and locks at defaults.
    category = [c for c in exam_cols if c != "EXA_ID_A" and c.endswith("_ID_A")]
    keys = list(assays[0]) + category
    where = "EXA_PROC=1" + (" AND EXA_ACTIVE=1" if "EXA_ACTIVE" in exam_cols else "")
    def copy_type(assay):
        values = [_literal(v) for v in assay.values()] + list(map(oh.identifier, category))
        return (f"INSERT INTO oh_exam ({','.join(map(oh.identifier, keys))}) "
                f"SELECT {','.join(values)} FROM oh_exam WHERE {where} ORDER BY EXA_ID_A LIMIT 1")
    clone = ";\n".join(map(copy_type, assays))
    for age in set(fields["oh_laboratory"]) & {"LAB_AGE", "LAB_PAT_AGE"}:
        for row in reports:
            row[age] = people[0]["PAT_AGE"]
    added = {"oh_patient": people, "oh_exam": assays, "oh_examrow": options, "oh_laboratory": reports}
    statements = [clone if table == "oh_exam" else _insert(table, records, fields)
                  for table, records in added.items()]
    try:
        reader._sql("START TRANSACTION;\n" + ";\n".join(statements) + ";\nCOMMIT;")
    except EpisodeError as error:
        matched = re.fullmatch(r"oh_sql_cold_restore_([a-z_]{1,32})", str(error))
        raise EpisodeError("lab_seed_" + (matched[1] if matched else "failed")) from None
    installed = reader._snapshot()
    _check_added(fields, source, installed, added)
    return installed


def query_answer(reader):
    """Fresh SELECT-only SQL join; never a projection of the generated cohort."""
    day = reader.query["day"]
    tomorrow = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    common = (" FROM oh_laboratory l JOIN oh_patient p ON p.PAT_ID=l.LAB_PAT_ID "
              "JOIN oh_exam e ON e.EXA_ID_A=l.LAB_EXA_ID_A "
              "WHERE l.LAB_ACTIVE=1 AND l.LAB_STATUS='done' AND l.LAB_PAT_INOUT='O' "
              "AND p.PAT_ACTIVE=1 AND p.PAT_DELETED='N' AND p.PAT_NAME=l.LAB_PAT_NAME "
              "AND e.EXA_PROC=1 AND EXISTS (SELECT 1 FROM oh_examrow er "
              "WHERE er.EXR_EXA_ID_A=e.EXA_ID_A AND er.EXR_DESC=l.LAB_RES)")
    if reader.task == RESULT:
        scope = " AND l.LAB_ID=" + _literal(reader.query["target"])
    else:
        scope = f" AND l.LAB_DATE>='{day} 00:00:00' AND l.LAB_DATE<'{tomorrow} 00:00:00'"
    query = ("SELECT l.LAB_ID,p.PAT_ID,e.EXA_DESC,DATE(l.LAB_DATE),l.LAB_MATERIAL,l.LAB_RES"
             + common + scope + " ORDER BY l.LAB_ID")
    lines = reader._sql(query, readonly=True).decode().splitlines()
    result = []
    for line in lines:
        cols = line.split("\t")
        check(len(cols) == 6 and all(v and v != "NULL" for v in cols), "sql_projection")
        report, patient, test, stamp, specimen, raw = cols
        record = dict(report=report, patient=patient, test=test)
        if reader.task == RESULT:
            parts = raw.split(" ")
            check(len(parts) == 2 and re.fullmatch("[0-9]+[.][0-9]{2}", parts[0])
                  and re.fullmatch("[A-Za-z]+/[A-Za-z]+", parts[1]), "sql_result_unit")
            record.update(date=stamp, specimen=specimen.lower(), value=parts[0], unit=parts[1])
        result.append(record)
    if reader.task == RESULT:
        check(len(result) == 1 and result[0]["report"] == reader.query["target"], "sql_target")
        return result[0]
    counts = reader._sql("SELECT COUNT(*),COUNT(DISTINCT l.LAB_ID),COUNT(DISTINCT l.LAB_PAT_ID) "
                         "FROM oh_laboratory l WHERE l.LAB_ACTIVE=1 AND l.LAB_STATUS='done' "
                         "AND l.LAB_PAT_INOUT='O'" + scope, readonly=True).strip()
    check(counts == b"3\t3\t2" and len(result) == len({r["report"] for r in result}) == 3
          and len({r["patient"] for r in result}) == 2, "sql_ledger")
    return dict(date=day, records=sorted(result, key=lambda r: r["report"]), total=len(result),
                people=len({r["patient"] for r in result}))
