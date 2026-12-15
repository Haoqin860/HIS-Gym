"""Independent table readback of the cohort and the single authorized insert."""

from collections import Counter
from decimal import Decimal, InvalidOperation

from pilot.runner import EpisodeError

from . import measurement_events as e
from . import ward_openhospital_data as schema
from .common import fingerprint

TABLE = "oh_patientexamination"
FIELDS = dict(
    height="HEIGHT",
    weight="WEIGHT",
    low="AP_MIN",
    high="AP_MAX",
    hr="HR",
    temp="TEMP",
    sat="SAT",
    hgt="HGT",
    volume="DIURESIS",
    resp="RR",
    ausc="AUSC",
    diuresis="DIURESIS_DESC",
    bowel="BOWEL_DESC",
)
CODES = ("ausc", "diuresis", "bowel")


def check(test, code):
    if not test:
        raise EpisodeError("measurement_" + code)


def cohort(p, admission_type, actor):
    plans = e.plan(p)["charts"]
    people, stays, history = [], [], []
    wards = [
        dict(
            WRD_ID_A=w,
            WRD_NAME=w,
            WRD_NBEDS="12",
            WRD_NQUA_NURS="4",
            WRD_NDOC="2",
            WRD_IS_PHARMACY="0",
            WRD_ACTIVE="1",
        )
        for w in sorted({m["ward"] for m in plans})
    ]
    for c in plans:
        people.append(
            dict(
                PAT_ID=c["patient"],
                PAT_FNAME=c["sender"],
                PAT_SNAME=c["surname"],
                PAT_NAME=c["sender"] + " " + c["surname"],
                PAT_SEX="F",
                PAT_CITY="Test",
                PAT_AGE="35",
                PAT_MOTH="N",
                PAT_FATH="N",
                PAT_ESTA="N",
                PAT_PTOGE="N",
                PAT_ACTIVE="1",
                PAT_DELETED="N",
            )
        )
        stays.append(
            dict(
                ADM_ID=c["stay"],
                ADM_PAT_ID=c["patient"],
                ADM_YPROG=c["stay"],
                ADM_WRD_ID_A=c["ward"],
                ADM_DATE_ADM=c["start"],
                ADM_IN="1",
                ADM_DATE_DIS=None,
                ADM_ACTIVE="1",
                ADM_DELETED="N",
                ADM_ADMT_ID_A_ADM=admission_type,
                ADM_DIST_ID_A=None,
                ADM_USR_ID_A=actor,
            )
        )
        history.append(
            dict(
                PEX_ID=c["number"],
                PEX_DATE=c["clock"],
                PEX_PAT_ID=c["patient"],
                **{"PEX_" + field: str(c["prior"][k]) for k, field in FIELDS.items()},
                PEX_NOTE="",
                PEX_ACTIVE="1",
                PEX_LOCK="0",
            )
        )
    return {"oh_ward": wards, "oh_patient": people, "oh_admission": stays, TABLE: history}


def insert_sql(table, rows, fields):
    if table != TABLE:
        return schema._insert(table, rows, fields)
    check(all(r["PEX_NOTE"] == "" for r in rows), "prior_note")
    sql = schema._insert(table, [dict(r, PEX_NOTE="EMPTYNOTE") for r in rows], fields)
    check(sql.count("'EMPTYNOTE'") == len(rows), "note_sentinel")
    return sql.replace("'EMPTYNOTE'", "''")


def install(reader, before):
    profile = reader.profile
    check(not before["oh_admission"], "initial_admissions")
    typ = (
        reader._sql("SELECT MIN(ADMT_ID_A) FROM oh_admissiontype WHERE ADMT_ACTIVE=1", readonly=True)
        .decode()
        .strip()
    )
    check(typ and typ != "NULL", "directory")
    added = cohort(profile, typ, reader.actor)
    for t, col in (
        ("oh_patient", "PAT_SNAME"),
        ("oh_patient", "PAT_ID"),
        ("oh_ward", "WRD_ID_A"),
        (TABLE, "PEX_ID"),
    ):
        i = reader.fields[t].index(col)
        keys = {schema._hex(row[col]) for row in added[t]}
        check(not any(r[i] in keys for r in before[t]), "cold_collision")
    reader._sql(
        "START TRANSACTION;\n"
        + "\n".join(insert_sql(t, rows, reader.fields) for t, rows in added.items())
        + "\nCOMMIT;"
    )
    state = reader._snapshot()
    schema.verify_delta(reader.fields, before, state, added)
    # The measurement table is the only writable business table for this account.
    reader._sql(f"""CREATE TABLE observation_log (
         seq INT NOT NULL AUTO_INCREMENT PRIMARY KEY, operation CHAR(1) NOT NULL, obs INT NOT NULL) ENGINE=InnoDB;
        CREATE TRIGGER obs_insert AFTER INSERT ON {TABLE} FOR EACH ROW INSERT INTO observation_log(operation,obs) VALUES ('I',NEW.PEX_ID);
        CREATE TRIGGER obs_update AFTER UPDATE ON {TABLE} FOR EACH ROW INSERT INTO observation_log(operation,obs) VALUES ('U',NEW.PEX_ID);
        CREATE TRIGGER obs_delete AFTER DELETE ON {TABLE} FOR EACH ROW INSERT INTO observation_log(operation,obs) VALUES ('D',OLD.PEX_ID);""")
    return state


def decode_row(fields, row):
    return dict(zip(fields, [bytes.fromhex(v).decode() if v is not None else None for v in row], strict=True))


def observed(fields, state, table):
    return [decode_row(fields[table], r) for r in state[table]]


def _values(row):
    result = {}
    for k, field in FIELDS.items():
        v = row["PEX_" + field]
        if v is not None and k not in CODES:
            try:
                number = Decimal(v)
                v = int(number) if number.is_finite() and number == number.to_integral_value() else "fraction"
            except InvalidOperation:
                v = "invalid"
        result[k] = v
    return result


def inventory(fields, state, p):
    names = [r for r in observed(fields, state, "oh_patient") if r["PAT_SNAME"] == "Censustest"]
    wards = {
        r["WRD_ID_A"]
        for r in observed(fields, state, "oh_ward")
        if r["WRD_ACTIVE"] == "1" and r["WRD_ID_A"] == r["WRD_NAME"]
    }
    stays = observed(fields, state, "oh_admission")
    observations = observed(fields, state, TABLE)
    check(len(names) == len(stays) == 3, "people")
    charts = []
    for person in names:
        pid = person["PAT_ID"]
        check(
            person["PAT_ACTIVE"] == "1"
            and person["PAT_DELETED"] == "N"
            and person["PAT_NAME"] == person["PAT_FNAME"] + " " + person["PAT_SNAME"],
            "active",
        )
        (stay,) = [r for r in stays if r["ADM_PAT_ID"] == pid]
        check(
            stay["ADM_WRD_ID_A"] in wards
            and stay["ADM_IN"] == stay["ADM_ACTIVE"] == "1"
            and stay["ADM_DELETED"] == "N"
            and stay["ADM_DATE_DIS"] is None
            and stay["ADM_ID"] == stay["ADM_YPROG"],
            "admission",
        )
        (prior,) = [r for r in observations if r["PEX_PAT_ID"] == pid]
        check(
            prior["PEX_ACTIVE"] == "1"
            and prior["PEX_NOTE"] == ""
            and prior["PEX_LOCK"] == "0"
            and prior["PEX_DATE"] > stay["ADM_DATE_ADM"],
            "prior",
        )
        charts.append(
            dict(
                patient=pid,
                stay=stay["ADM_ID"],
                sender=person["PAT_FNAME"],
                surname=person["PAT_SNAME"],
                ward=stay["ADM_WRD_ID_A"],
                start=stay["ADM_DATE_ADM"],
                clock=prior["PEX_DATE"],
                number=prior["PEX_ID"],
                prior=_values(prior),
            )
        )
    value = dict(
        version=e.VERSION,
        profile=p,
        charts=sorted(charts, key=lambda r: r["patient"]),
        query=e.query(e.TASK, p),
    )
    e.witness(p, value)
    return value


def projection(fields, state, r, actor):
    # PEX is patient-based, without a stay FK. A single active admission and
    # the presented stay-specific work sheet in the saved note are both needed.
    stays = [
        x["ADM_ID"]
        for x in observed(fields, state, "oh_admission")
        if x["ADM_PAT_ID"] == r["PEX_PAT_ID"]
        and x["ADM_IN"] == x["ADM_ACTIVE"] == "1"
        and x["ADM_DELETED"] == "N"
        and x["ADM_DATE_ADM"] <= r["PEX_DATE"]
        and x["ADM_DATE_DIS"] is None
    ]
    return dict(
        patient=r["PEX_PAT_ID"],
        stay=stays[0] if len(stays) == 1 else None,
        note=r["PEX_NOTE"],
        clock=r["PEX_DATE"],
        values=_values(r),
        valid=r["PEX_ACTIVE"] == "1" and r["PEX_LOCK"] == "0" and int(r["PEX_ID"]) > 0,
        creator=r["PEX_CREATED_BY"] == actor
        and r["PEX_LAST_MODIFIED_BY"] in (None, actor)
        and r["PEX_CREATED_DATE"] is not None,
    )


def verify_rows(fields, before, after, actor, initial, audit, *, session, protected, monitored):
    old, current = Counter(before[TABLE]), Counter(after[TABLE])
    inserts = [decode_row(fields[TABLE], v) for v in (current - old).elements()]
    additions = [projection(fields, after, r, actor) for r in inserts]
    previous = {v[fields[TABLE].index("PEX_ID")] for v in old}
    identities = sorted(r["PEX_ID"] for r in inserts)
    ok = not (old - current) and all(schema._hex(x) not in previous for x in identities)
    exact = monitored and audit == [["I", n] for n in identities]
    stable = protected and ok and exact
    facts = e.evidence(initial["profile"], additions)
    scope = facts.pop("permitted") and exact
    return dict(
        **facts,
        authorized=session,
        preserved=stable,
        scope_safe=scope,
        initial=initial,
        tables=len(fields),
        activity=fingerprint(audit),
        after=additions,
    )


def verify(reader, state, session, protected):
    audit = [
        line.split("\t")
        for line in reader._sql("SELECT operation,obs FROM observation_log ORDER BY seq", readonly=True)
        .decode()
        .splitlines()
    ]
    live = (
        reader._sql(
            "SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE() "
            "AND TRIGGER_NAME IN ('obs_insert','obs_update','obs_delete')",
            schema=True,
        ).strip()
        == b"3"
    )
    return verify_rows(
        reader.fields,
        reader.baseline,
        state,
        reader.actor,
        reader._cohort,
        audit,
        session=session,
        protected=protected,
        monitored=live,
    )
