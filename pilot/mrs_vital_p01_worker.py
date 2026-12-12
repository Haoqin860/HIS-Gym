"""Disposable, versioned outpatient scenario. Only setup writes to the isolated copy."""

from copy import deepcopy
from datetime import datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

if __package__:
    from . import mrs_vital_worker as vital
else:
    import mrs_vital_worker as vital

common, review, require = vital.common, vital.review, vital.require
ROLE, PRIVILEGES = vital.ROLE, vital.PRIVILEGES
EXPECTED, TECHNICAL = vital.EXPECTED | {"encounter_type"}, vital.TECHNICAL
SITE = "H30-OZONE-P01"
VERSION = "mrs-vital-ozone-p01-outpatient-v1"
STAGES = (
    "catalogue",
    "visits",
    "measurements",
    "pre_role_snapshot",
    *common.STAGES[:4],
    "dictionary",
    "sql",
    "visit",
    "patient",
    "encounter",
    "adjacent",
    "namesake",
    "source_match",
    "protected",
    "controls",
    "reset",
)
FIXTURE_CHECKS = {
    "native_concept_units_match_dictionary",
    "synthetic_measurement_tables_survive_role_setup",
    "same_name_and_visit_start_distinct_charts",
    "one_visit_two_distinct_minutes",
    "three_groups_match_setup_and_independent_sql",
    "target_has_both_pressures_absent",
    "complete_adjacent_group_verified",
    "complete_namesake_group_verified",
    "independent_sql_before_after_equal",
    "protected_scope_unchanged",
}
FOILS = {
    "adjacent_group_rejected",
    "adjacent_pressures_rejected",
    "namesake_group_rejected",
    "namesake_pressures_rejected",
}


def mark(stage):
    require(stage in STAGES)
    Path("/work/phase").write_text(stage)


def scenario():
    """The two complete observations must not be used to fill the earlier omissions."""
    data = common.fixture(SITE, namespace=VERSION)

    def key(label):
        return str(uuid5(NAMESPACE_URL, f"his-benchmark/{VERSION}/{label}"))

    groups = []
    for label, who, clock, numbers in (
        ("target", 0, "09:10", ("36.5", "18")),
        ("adjacent", 0, "09:15", ("36.6", "19", "118", "74")),
        ("namesake", 1, "09:10", ("36.7", "17", "122", "78")),
    ):
        values = {
            name: {"unit": review.ITEMS[name], "value": number}
            for name, number in zip(
                ("temperature", "respiratory_rate", "systolic_bp", "diastolic_bp"),
                numbers,
            )
        }
        answer = {
            review.CHART: data["charts"][who],
            review.CLOCK: "2026-03-08 " + clock,
            "values": values,
            "missing": sorted(review.ITEMS.keys() - values.keys()),
        }
        review.check_reference(answer)
        groups.append(
            {
                "label": label,
                "visit": data["visits"][who],
                "patient": data["patients"][who],
                "encounter": key(label),
                "obs": {k: key(label + "/" + k) for k in values},
                "answer": answer,
            }
        )
    return data, groups


def prepare(query, groups):
    """Use the native active record type, concept IDs, patient, author and location."""
    require(groups == scenario()[1])
    kind = query(
        "SELECT encounter_type_id FROM encounter_type WHERE name='Vitals' AND retired=0"
    )
    require(kind.isdecimal() and int(kind) > 0)
    ids = {}
    for code, (name, _) in vital.CODES.items():
        cid = query(f"SELECT concept_id FROM concept WHERE uuid='{code}' AND retired=0")
        require(cid.isdecimal() and int(cid) > 0)
        ids[name] = int(cid)
    require(len(set(ids.values())) == len(review.ITEMS))
    inserts = ["START TRANSACTION;"]
    for group in groups:
        visit = common.uid(group["visit"])
        eid = common.uid(group["encounter"])
        stamp = group["answer"][review.CLOCK] + ":00"
        inserts.append(f"""
        INSERT INTO encounter
          (encounter_type,patient_id,location_id,encounter_datetime,creator,date_created,voided,visit_id,uuid)
        SELECT {int(kind)},patient_id,location_id,'{stamp}',creator,'{stamp}',0,visit_id,'{eid}'
        FROM visit WHERE uuid='{visit}' AND voided=0 AND date_started <= '{stamp}' AND date_stopped > '{stamp}';""")
        for field, oid in group["obs"].items():
            number = review.number(group["answer"]["values"][field]["value"])
            require(number is not None)
            inserts.append(f"""
            INSERT INTO obs
              (person_id,concept_id,encounter_id,obs_datetime,location_id,value_numeric,creator,date_created,voided,uuid,status)
            SELECT patient_id,{ids[field]},encounter_id,encounter_datetime,location_id,{number},
                   creator,date_created,0,'{common.uid(oid)}','FINAL'
            FROM encounter WHERE uuid='{eid}' AND voided=0;""")
    query("".join(inserts) + "COMMIT;")


def lookup(group):
    return group["visit"], group["answer"][review.CLOCK]


def sql_groups(query, groups):
    return [
        vital.oracle(query, *lookup(g), expected_items=tuple(g["obs"])) for g in groups
    ]


def compare(groups, actual, truth):
    require(len(groups) == len(actual) == len(truth) == 3 and groups == scenario()[1])
    for g, observed, sql in zip(groups, actual, truth, strict=True):
        visit, clock = lookup(g)
        expected = (
            g["patient"],
            g["encounter"],
            datetime.fromisoformat(clock),
            g["obs"],
        )
        require(observed[:4] == sql[:4] == expected)
        expected_pin = vital.signature(
            g["answer"], visit, g["patient"], g["encounter"], g["obs"]
        )
        for pid, eid, _, obs, answer in (observed, sql):
            require(vital.signature(answer, visit, pid, eid, obs) == expected_pin)
        require(review.score(observed[4], sql[4]) == 100)
    target = truth[0][4]
    checks = review.controls(actual[0][4], target)
    for i, label in enumerate(("adjacent", "namesake"), 1):
        other = actual[i][4]
        require(not other["missing"] and set(other["values"]) == set(review.ITEMS))
        checks[label + "_group_rejected"] = review.score(other, target) == 0
        mixed = deepcopy(target)
        for name in target["missing"]:
            mixed["values"][name] = other["values"][name]
        mixed["missing"] = []
        checks[label + "_pressures_rejected"] = review.score(mixed, target) == 25
    require(all(v is True for v in checks.values()))
    return checks


def run(cfg, http, sql, db, kind):
    import __main__ as runtime

    require(
        runtime.__file__ == "/program.py"
        and cfg["schema"] == db == "h30_ozone_p01"
        and cfg["hospital_id"] == SITE
        and cfg["scenario"] == VERSION
        and kind == "vital"
        and "original_signature" not in cfg
    )

    def query(text):
        return sql(text, db)

    mark("catalogue")
    vital.dictionary(query)
    data, groups = scenario()
    mark("visits")
    common.prepare(query, cfg["visit_template"], data)
    common.oracle(query, data)
    mark("measurements")
    prepare(query, groups)
    mark("pre_role_snapshot")
    cold = common.fingerprint(query)
    require(EXPECTED <= cold.keys())
    get, confirm = common.install(http, query, role_name=ROLE, privileges=PRIVILEGES)
    mark("dictionary")
    before = common.fingerprint(query)
    fixed = {
        "visit",
        "patient",
        "patient_identifier",
        "encounter",
        "encounter_type",
        "obs",
        "concept",
        "concept_numeric",
    }
    require(all(before[k] == cold[k] for k in fixed))
    vital.dictionary(query)
    mark("sql")
    truth = sql_groups(query, groups)
    actual = [vital.native(get, *lookup(groups[0]))]
    for group in groups[1:]:
        mark(group["label"])
        actual.append(vital.native(get, *lookup(group), progress=lambda _: None))
    mark("source_match")
    confirm()
    common.oracle(query, data)
    require(sql_groups(query, groups) == truth)
    mark("protected")
    count, changed = common.protected(before, common.fingerprint(query))
    mark("controls")
    checks = compare(groups, actual, truth)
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
