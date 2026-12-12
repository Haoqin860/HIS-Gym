"""Disposable, versioned outpatient scenario. Only setup writes to the isolated copy."""

from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import NamedTuple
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


class Profile(NamedTuple):
    site: str
    version: str
    codes: dict
    scale: str
    encounter_type: str
    privileges: tuple


OZONE = Profile(SITE, VERSION, vital.CODES, "°C", "Vitals", PRIVILEGES)


def scenario(profile=OZONE):
    """The two complete observations must not be used to fill the earlier omissions."""
    data = common.fixture(profile.site, namespace=profile.version)
    # Keep original P01 scenario keys unchanged. Vary times, values and keys by site.
    tag = profile.version
    if profile == OZONE:
        measures = (
            ("target", 0, "09:10", ("36.5", "18")),
            ("adjacent", 0, "09:15", ("36.6", "19", "118", "74")),
            ("namesake", 1, "09:10", ("36.7", "17", "122", "78")),
        )
    else:
        require(profile.site.startswith("H30-BAHMNI-") and profile.scale == "F")
        tag += "/" + profile.site
        n = int(profile.site[-1])
        clock = f"09:{5 + n:02}"
        measures = (
            ("target", 0, clock, (f"98.{n}", str(16 + n % 3))),
            ("adjacent", 0, f"09:{10 + n:02}", (f"99.{n}", "19", str(115 + n), "74")),
            ("namesake", 1, clock, (f"97.{n}", "20", str(122 + n), "78")),
        )

    def key(label):
        return str(uuid5(NAMESPACE_URL, f"his-benchmark/{tag}/{label}"))

    groups = []
    for label, who, clock, numbers in measures:
        values = {
            name: {
                "unit": profile.scale if name == "temperature" else review.ITEMS[name],
                "value": number,
            }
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
        review.check_reference(answer, scale=profile.scale)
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


def prepare(query, groups, *, profile=OZONE):
    """Use the native active record type, concept IDs, patient, author and location."""
    require(groups == scenario(profile)[1])
    require(profile.encounter_type in ("Vitals", "Consultation"))
    kind = query(
        f"SELECT encounter_type_id FROM encounter_type WHERE name='{profile.encounter_type}' AND retired=0"
    )
    require(kind.isdecimal() and int(kind) > 0)
    ids = {}
    for code, (name, _) in profile.codes.items():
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


def sql_groups(query, groups, *, profile=OZONE):
    return [
        vital.oracle(
            query, *lookup(g), codes=profile.codes, expected_items=tuple(g["obs"])
        )
        for g in groups
    ]


def compare(groups, actual, truth, *, profile=OZONE, points=None):
    require(
        len(groups) == len(actual) == len(truth) == 3 and groups == scenario(profile)[1]
    )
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
            g["answer"],
            visit,
            g["patient"],
            g["encounter"],
            g["obs"],
            scale=profile.scale,
        )
        for pid, eid, _, obs, answer in (observed, sql):
            require(
                vital.signature(answer, visit, pid, eid, obs, scale=profile.scale)
                == expected_pin
            )
        require(review.score(observed[4], sql[4], scale=profile.scale) == 100)
    target = truth[0][4]
    checks = review.controls(actual[0][4], target, scale=profile.scale)
    results = {"target": review.score(actual[0][4], target, scale=profile.scale)}
    for i, label in enumerate(("adjacent", "namesake"), 1):
        other = actual[i][4]
        require(not other["missing"] and set(other["values"]) == set(review.ITEMS))
        results[label + "_group"] = review.score(other, target, scale=profile.scale)
        checks[label + "_group_rejected"] = results[label + "_group"] == 0
        mixed = deepcopy(target)
        for name in target["missing"]:
            mixed["values"][name] = other["values"][name]
        mixed["missing"] = []
        results[label + "_pressures"] = review.score(mixed, target, scale=profile.scale)
        checks[label + "_pressures_rejected"] = results[label + "_pressures"] == 25
    require(all(v is True for v in checks.values()))
    if points is not None:
        points.update(results)
    return checks


def run(cfg, http, sql, db, kind):
    return run_profile(cfg, http, sql, db, kind, OZONE)


def run_profile(cfg, http, sql, db, kind, profile):
    import __main__ as runtime

    require(
        runtime.__file__ == "/program.py"
        and cfg["schema"] == db == profile.site.lower().replace("-", "_")
        and cfg["hospital_id"] == profile.site
        and cfg["scenario"] == profile.version
        and kind == "vital"
        and "original_signature" not in cfg
    )

    def query(text):
        return sql(text, db)

    mark("catalogue")
    vital.dictionary(query, codes=profile.codes)
    data, groups = scenario(profile)
    mark("visits")
    common.prepare(query, cfg["visit_template"], data)
    common.oracle(query, data)
    mark("measurements")
    prepare(query, groups, profile=profile)
    mark("pre_role_snapshot")
    cold = common.fingerprint(query)
    require(EXPECTED <= cold.keys())
    get, confirm = common.install(
        http, query, role_name=ROLE, privileges=profile.privileges
    )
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
    vital.dictionary(query, codes=profile.codes)
    mark("sql")
    truth = sql_groups(query, groups, profile=profile)
    actual = [vital.native(get, *lookup(groups[0]), codes=profile.codes)]
    for group in groups[1:]:
        mark(group["label"])
        actual.append(
            vital.native(
                get, *lookup(group), codes=profile.codes, progress=lambda _: None
            )
        )
    mark("source_match")
    confirm()
    common.oracle(query, data)
    require(sql_groups(query, groups, profile=profile) == truth)
    mark("protected")
    count, changed = common.protected(before, common.fingerprint(query))
    mark("controls")
    points = {}
    checks = compare(groups, actual, truth, profile=profile, points=points)
    checks.update(dict.fromkeys(FIXTURE_CHECKS, True))
    mark("reset")
    return {
        "checks": checks,
        **({"handoff_points": points} if profile != OZONE else {}),
        "startup_audit": common.startup_counts(Path("/work")),
        "direct_grants": list(profile.privileges),
        "native_actor_verified": True,
        "read_only_role_verified": True,
        "protected_tables": count,
        "changed_technical_tables": changed,
    }
