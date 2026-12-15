"""Synthetic outpatient fixtures and private SQL projection for a restored clone only."""

import re
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal

from .common import fingerprint, require
from .gnuhealth import _LOCK

VERSION = "gnu-clinic-sao-v2"
LINK, COUNT, VITAL = TASKS = ("UT-3972D48426CE", "UT-DF2CC9475BE3", "UT-388BA2202412")
ROLE = "doctor"
SCALE = "°C"
BASIS = ("GNU Health · 医生只读 · 已完成门诊评估，按评估开始时间的东八区自然日归属，"
         "含当日零点、不含次日零点。患者键用 PUID，科室用 Specialty 名称。"
         "单次体征按该次评估开始时间折算 UTC。")
# Fixed field units in this version of GNU Health, including the field help's
# "celcius" and "breaths per minute". The numeric values are never converted.
UNITS = {"temperature": SCALE, "respiratory_rate": "breaths/min",
         "systolic_bp": "mmHg", "diastolic_bp": "mmHg"}


def _token(profile, domain, i=0):
    # Keep the v1 visit and patient identifiers stable across the PUID correction.
    return fingerprint(["gnu-clinic-sao-v1", domain, profile, i])[:5].upper()


def query(profile, task):
    require(type(profile) is int and 1 <= profile <= 6 and task in TASKS, "clinic_gnu_case")
    prefix = "EV" + _token(profile, "batch")[:3]
    day = date(2030, 6, 12 + profile).isoformat()
    target = None if task == COUNT else prefix + _token(profile, "visit")
    # A separate master lookup by DOB, independent of the evaluation's link.
    name = "Case " + "".join(chr(97 + int(x, 16)) for x in _token(profile, "name")).capitalize()
    dob = date(1984, 3, 8 + profile).isoformat() if task == LINK else None
    return prefix, day, target, name, dob


def inputs(profile):
    prefix, day, _, name, dob = query(profile, LINK)
    start = datetime.fromisoformat(day)
    patients = ["PC" + _token(profile, "person", i) for i in range(2)]
    birthdays = [dob, (date.fromisoformat(dob) + timedelta(days=43)).isoformat()]
    departments = ["Unit " + _token(profile, "team", i) for i in range(3)]
    # A same-minute namesake, a later visit by the target patient, an open
    # record, and completed records just before and exactly at the upper edge.
    p = int(profile in (2, 3, 6))
    events = [(0, p, 0), (0, 1-p, profile % 2), (535, p, 1),
              (615, 1-p, 2), (-1, 1-p, 2), (1440, p, 2)]
    rows = []
    for i, (minute, person, team) in enumerate(events):
        local = start + timedelta(minutes=minute)
        rows.append(dict(visit=prefix + _token(profile, "visit", i), patient=patients[person],
                         name=name, dob=birthdays[person], department=departments[team],
                         stamp=(local - timedelta(hours=8)).isoformat(" "),
                         state="in_progress" if i == 3 else "done",
                         temperature=f"36.{profile + i % 3}",
                         respiratory_rate="0" if i == 0 else str(14 + i),
                         systolic_bp=str(110 + profile + i),
                         diastolic_bp=None if i == 0 else str(68 + i)))
    for key, n in (("visit", 6), ("patient", 2), ("department", 3)):
        require(len({r[key] for r in rows}) == n, "clinic_gnu_key_collision")
    return rows


def literal(value):
    if value is None:
        return "NULL"
    require(type(value) is str and re.fullmatch(r"[A-Za-z0-9 ._:-]+", value), "clinic_gnu_literal")
    return "'" + value + "'"


def seed(profile):
    # The private cold restore has no other clients. Insert new business rows
    # only. Session invalidation and write denials follow the S017 station.
    rows = inputs(profile)
    values = ",".join("(" + ",".join(map(literal, row.values())) + ")" for row in rows)
    return f"""BEGIN;
    CREATE TEMP TABLE encounters(visit text,patient text,name text,dob date,department text,
         stamp timestamp,state text,temp numeric,rr integer,sbp integer,dbp integer) ON COMMIT DROP;
    INSERT INTO encounters VALUES {values};
    INSERT INTO party_party(code,ref,name,is_patient,is_person,active,gender,dob)
       SELECT DISTINCT patient,patient,name,TRUE,TRUE,TRUE,'f',dob FROM encounters ORDER BY patient;
    INSERT INTO gnuhealth_patient(party,active)
       SELECT id,TRUE FROM party_party WHERE code IN (SELECT patient FROM encounters) ORDER BY code;
    INSERT INTO gnuhealth_specialty(code,name)
       SELECT DISTINCT 'GS'||right(department,5),department FROM encounters ORDER BY department;
    INSERT INTO gnuhealth_patient_evaluation
       (code,patient,evaluation_start,evaluation_endtime,evaluation_type,state,discharge_reason,
        specialty,healthprof,temperature,respiratory_rate,systolic,diastolic)
       SELECT e.visit,p.id,e.stamp,CASE WHEN e.state='done' THEN e.stamp+interval '20 minutes' END,
         'outpatient',e.state,'home',s.id,(SELECT min(id) FROM gnuhealth_healthprofessional),
         e.temp,e.rr,e.sbp,e.dbp FROM encounters e JOIN party_party a ON a.code=e.patient
         JOIN gnuhealth_patient p ON p.party=a.id JOIN gnuhealth_specialty s ON s.name=e.department
         ORDER BY e.visit;
    DELETE FROM ir_session;
    UPDATE res_user SET password_hash=NULL,password_reset=NULL,password_reset_expire=NULL;
    UPDATE ir_model_access a SET perm_create=FALSE,perm_write=FALSE,perm_delete=FALSE
      FROM ir_model m WHERE m.id=a.model AND m.model !~ '^(ir|res)[.]';
    {_LOCK}
    COMMIT;"""


def projection(prefix, day, name):
    """Select both ends independently. Use the server's UTC timestamp for eligibility."""
    return f"""SELECT json_build_object('visits', (
        SELECT json_agg(v ORDER BY v.visit) FROM (
          SELECT e.id,p.id AS pid,a.id AS party,s.id AS sid,e.code AS visit,
            a.code AS patient,a.ref AS puid,a.name,a.dob,s.name AS department,e.state,
            to_char(e.evaluation_start,'YYYY-MM-DD HH24:MI:SS') AS stamp,
            e.temperature::text AS temperature,
            e.respiratory_rate::text AS respiratory_rate,
            e.systolic::text AS systolic_bp,e.diastolic::text AS diastolic_bp,
            (a.active AND a.is_person AND a.is_patient AND p.active AND e.healthprof IS NOT NULL
             AND e.discharge_reason='home' AND e.evaluation_type='outpatient'
             AND ((e.state='done' AND e.evaluation_endtime=e.evaluation_start+interval '20 minutes')
             OR (e.state='in_progress' AND e.evaluation_endtime IS NULL))) AS valid,
            (e.state='done' AND e.evaluation_type='outpatient'
             AND (e.evaluation_start+interval '8 hours')::date=DATE '{day}') AS included
          FROM gnuhealth_patient_evaluation e JOIN gnuhealth_patient p ON p.id=e.patient
          JOIN party_party a ON a.id=p.party JOIN gnuhealth_specialty s ON s.id=e.specialty
          WHERE e.code LIKE '{prefix}%') v),
       'masters', (SELECT json_agg(m ORDER BY m.code) FROM (
          SELECT a.id,a.code,a.ref AS puid,a.dob,p.id AS pid FROM party_party a
          JOIN gnuhealth_patient p ON p.party=a.id
          WHERE a.active AND a.is_patient AND a.is_person AND p.active AND a.name='{name}') m))"""


def gold(task, profile, raw):
    _, day, target, _, dob = query(profile, task)
    rows, people = raw["visits"], raw["masters"]
    expected = {r["visit"]: r for r in inputs(profile)}
    require(len(rows) == 6 and {r["visit"] for r in rows} == expected.keys(), "clinic_gnu_cohort")
    for r in rows:
        require(r.get("puid") == r["patient"], "clinic_gnu_visit_puid")
        exact = expected[r["visit"]]
        require(r["valid"] is True and all(r[k] == v for k, v in exact.items() if k != "temperature")
                and isinstance(r["temperature"], str)
                and Decimal(r["temperature"]) == Decimal(exact["temperature"]),
                "clinic_gnu_visit_binding")
        included = r["state"] == "done" and (
            datetime.fromisoformat(r["stamp"]) + timedelta(hours=8)).date().isoformat() == day
        require(r["included"] is included, "clinic_gnu_day_boundary")
    for key, label, n in (("id", "visit", 6), ("pid", "patient", 2),
                          ("party", "patient", 2), ("sid", "department", 3)):
        require(all(type(r[key]) is int and r[key] > 0 for r in rows)
                and len({r[key] for r in rows}) == len({(r[key], r[label]) for r in rows}) == n,
                "clinic_gnu_distinct_links")
    require(all(m.get("puid") == m["code"] for m in people), "clinic_gnu_master_puid")
    require(len(people) == 2 and all(type(m["id"]) is type(m["pid"]) is int for m in people)
            and {(m["id"], m["pid"], m["code"], m["dob"]) for m in people}
            == {(r["party"], r["pid"], r["patient"], r["dob"]) for r in rows}, "clinic_gnu_masters")
    selected = [r for r in rows if r["included"]]
    if task == COUNT:
        groups = Counter(r["department"] for r in selected)
        return dict(date=day, by_department=dict(groups), total=len({r["id"] for r in selected}),
                    people=len({r["pid"] for r in selected}))
    [visit] = [r for r in selected if r["visit"] == target]
    if task == LINK:
        [master] = [r for r in people if r["dob"] == dob]
        return dict(visit=visit["visit"], patient=visit["patient"], master=master["code"],
                    same=visit["party"] == master["id"] and visit["pid"] == master["pid"])
    temp = format(Decimal(visit["temperature"]).normalize(), "f")
    return dict(patient_identifier=visit["patient"], measurement_time_UTC=visit["stamp"][:16],
                values={k: dict(value=temp if k == "temperature" else visit[k], unit=u)
                        for k, u in UNITS.items() if visit[k] is not None},
                missing=[k for k in UNITS if visit[k] is None])
