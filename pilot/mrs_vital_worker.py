"""Verify one native measurement group without sending the answer to the API reader."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

if __package__:
    from . import mrs_link_worker as common
    from . import vital_review as review
else:
    import mrs_link_worker as common
    import vital_review as review

require, uid = review.require, common.uid
ROLE = "Benchmark Vital Record Reader"
PRIVILEGES = tuple(
    sorted(
        (*common.PRIVILEGES, "Get Observations", "Get Concepts", "Get Encounter Types")
    )
)
EXPECTED = common.EXPECTED | {"obs", "concept", "concept_numeric"}
TECHNICAL = common.TECHNICAL
STAGES = (
    "pre_role_snapshot",
    *common.STAGES[:4],
    "dictionary",
    "sql",
    "visit",
    "patient",
    "encounter",
    "source_match",
    "protected",
    "controls",
    "reset",
)
# These are the native concept identifiers, not instance UUIDs. The submitted
# units come from this fixed dictionary, checked against each site's catalogue.
CODES = {
    "5088" + "A" * 32: ("temperature", "DEG C"),
    "5242" + "A" * 32: ("respiratory_rate", "breaths/min"),
    "5085" + "A" * 32: ("systolic_bp", "mmHg"),
    "5086" + "A" * 32: ("diastolic_bp", "mmHg"),
}
FIXTURE_CHECKS = {
    "native_concept_units_match_dictionary",
    "original_measurement_tables_survive_role_setup",
    "visit_patient_encounter_match",
    "all_observation_keys_and_times_match",
    "original_card_handoff_match",
    "one_group_with_both_pressures_absent",
    "independent_sql_before_after_equal",
    "protected_scope_unchanged",
}


def mark(stage):
    require(stage in STAGES)
    Path("/work/phase").write_text(stage)


def utc(text):
    dt = datetime.fromisoformat(text)
    require(dt.tzinfo is not None)
    return dt.astimezone(UTC).replace(tzinfo=None)


def minute(dt):
    return dt.isoformat(" ", timespec="minutes")


def signature(answer, visit, patient, encounter, obs, *, scale="°C"):
    review.check_reference(answer, scale=scale)
    require(
        obs.keys() == answer["values"].keys() and len(set(obs.values())) == len(obs)
    )
    values = sorted(
        (key, format(Decimal(v["value"]).normalize(), "f"), review.unit(v["unit"]))
        for key, v in answer["values"].items()
    )
    row = [
        uid(visit),
        uid(patient),
        uid(encounter),
        sorted((k, uid(key)) for k, key in obs.items()),
        answer[review.CHART],
        answer[review.CLOCK],
        values,
        sorted(answer["missing"]),
    ]
    return sha256(
        json.dumps(row, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def dictionary(query, *, codes=CODES):
    ids = ",".join("'" + key + "'" for key in codes)
    rows = query(f"""SELECT c.uuid,n.units FROM concept c JOIN concept_numeric n USING(concept_id)
            WHERE c.retired=0 AND c.uuid IN ({ids})""").splitlines()
    require(
        len(rows) == len(codes)
        and dict(line.split("\t") for line in rows)
        == {key: v[1] for key, v in codes.items()}
    )


def oracle(
    query,
    visit,
    clock,
    *,
    codes=CODES,
    expected_items=("temperature", "respiratory_rate"),
):
    """Bind the exact minute, patient and encounter before enumerating *all* live observations."""
    when = datetime.strptime(clock, "%Y-%m-%d %H:%M")
    require(minute(when) == clock)
    header = query(f"""SELECT p.uuid,pi.identifier,e.uuid,e.encounter_datetime
         FROM visit v JOIN encounter e ON e.visit_id=v.visit_id AND e.patient_id=v.patient_id
         JOIN patient p0 ON p0.patient_id=v.patient_id JOIN person p ON p.person_id=p0.patient_id
         JOIN patient_identifier pi ON pi.patient_id=p0.patient_id
         WHERE v.uuid='{uid(visit)}' AND v.voided=0 AND p.voided=0 AND p0.voided=0 AND e.voided=0
          AND pi.preferred=1 AND pi.voided=0 AND DATE_FORMAT(e.encounter_datetime,'%Y-%m-%d %H:%i')='{clock}'""").splitlines()
    (record,) = header
    pid, chart, eid, instant = record.split("\t")
    point = datetime.fromisoformat(instant)
    require(minute(point) == clock)
    rows = query(f"""SELECT o.uuid,p.uuid,o.obs_datetime,c.uuid,o.value_numeric,n.units
          FROM obs o JOIN encounter e USING(encounter_id) JOIN person p ON p.person_id=o.person_id
          LEFT JOIN concept c ON c.concept_id=o.concept_id AND c.retired=0
          LEFT JOIN concept_numeric n ON n.concept_id=c.concept_id
          WHERE e.uuid='{uid(eid)}' AND o.voided=0""").splitlines()
    data, keys = {}, {}
    for line in rows:
        oid, person, stamp, code, val, symbol = line.split("\t")
        require(
            person == pid and datetime.fromisoformat(stamp) == point and code in codes
        )
        key, expected = codes[code]
        require(
            symbol == expected and key not in data and review.number(val) is not None
        )
        keys[key] = uid(oid)
        data[key] = {"value": Decimal(val), "unit": review.unit(symbol)}
    require(
        set(data) == set(expected_items)
        and len(set(keys.values())) == len(expected_items)
    )
    return (
        uid(pid),
        eid,
        point,
        keys,
        {
            review.CHART: chart,
            review.CLOCK: clock,
            "values": {
                key: {"value": str(item["value"]), "unit": item["unit"]}
                for key, item in data.items()
            },
            "missing": sorted(review.ITEMS.keys() - data.keys()),
        },
    )


def native(get, visit, clock, *, codes=CODES, progress=None):
    """Only input to the lookup is the visit plus the target UTC minute."""
    progress = progress or mark
    progress("visit")
    v = get(
        "visit/" + uid(visit),
        "custom:(uuid,voided,patient:(uuid),encounters:(uuid,voided,encounterDatetime))",
    )
    require(v["uuid"] == visit and v["voided"] is False)
    pid = uid(v["patient"]["uuid"])
    (entry,) = [
        r
        for r in v["encounters"]
        if r["voided"] is False and minute(utc(r["encounterDatetime"])) == clock
    ]
    eid = uid(entry["uuid"])
    progress("patient")
    p = get(
        "patient/" + pid,
        "custom:(uuid,voided,identifiers:(identifier,preferred,voided))",
    )
    require(p["uuid"] == pid and p["voided"] is False)
    (chart,) = [
        i["identifier"]
        for i in p["identifiers"]
        if i["preferred"] is True and i["voided"] is False
    ]
    require(type(chart) is str and chart.strip())
    progress("encounter")
    e = get(
        "encounter/" + eid,
        "custom:(uuid,encounterDatetime,patient:(uuid),visit:(uuid),voided,obs:(uuid,voided,concept:(uuid),person:(uuid),obsDatetime,value))",
    )
    require(
        e["uuid"] == eid
        and e["visit"]["uuid"] == visit
        and e["patient"]["uuid"] == pid
        and e["voided"] is False
    )
    point = utc(e["encounterDatetime"])
    require(point == utc(entry["encounterDatetime"]))
    values, keys = {}, {}
    for item in e["obs"]:
        require(
            item["voided"] is False
            and item["person"]["uuid"] == pid
            and utc(item["obsDatetime"]) == point
        )
        code = item["concept"]["uuid"]
        require(code in codes)
        k, unit = codes[code]
        require(
            k not in keys
            and type(item["value"]) in (float, int)
            and review.number(str(item["value"])) is not None
        )
        keys[k] = uid(item["uuid"])
        values[k] = {"value": str(item["value"]), "unit": review.unit(unit)}
    return (
        pid,
        eid,
        point,
        keys,
        {
            review.CHART: chart,
            review.CLOCK: minute(point),
            "values": values,
            "missing": sorted(review.ITEMS.keys() - values.keys()),
        },
    )


def run(cfg, http, sql, db, kind):
    import __main__ as runtime

    require(
        runtime.__file__ == "/program.py" and cfg["schema"] == db and kind == "vital"
    )

    def query(text):
        return sql(text, db)

    mark("pre_role_snapshot")
    cold = common.fingerprint(query)
    get, confirm = common.install(http, query, role_name=ROLE, privileges=PRIVILEGES)
    mark("dictionary")
    before = common.fingerprint(query)
    require(EXPECTED <= before.keys())
    # Account setup adds a person, but it must never touch patients or measurements.
    fixed = {
        "visit",
        "patient",
        "patient_identifier",
        "encounter",
        "obs",
        "concept",
        "concept_numeric",
    }
    require(all(cold[k] == before[k] for k in fixed))
    dictionary(query)
    visit, clock = cfg["lookup"]
    mark("sql")
    truth = oracle(query, visit, clock)
    actual = native(get, visit, clock)
    confirm()
    mark("source_match")
    require(actual[:4] == truth[:4])
    for pid, eid, _, keys, answer in (actual, truth):
        require(signature(answer, visit, pid, eid, keys) == cfg["original_signature"])
    mark("protected")
    require(oracle(query, visit, clock) == truth)
    count, changed = common.protected(before, common.fingerprint(query))
    mark("controls")
    checks = review.controls(actual[4], truth[4])
    require(all(v is True for v in checks.values()))
    checks.update(dict.fromkeys(FIXTURE_CHECKS, True))
    mark("reset")
    return {
        "checks": checks,
        "startup_audit": common.startup_counts(Path("/work")),
        "direct_grants": list(PRIVILEGES),
        "native_actor_verified": True,
        "read_only_role_verified": True,
        "protected_tables": count,
        "changed_technical_tables": changed,
    }
