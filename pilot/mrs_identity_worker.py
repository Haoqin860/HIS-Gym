"""S017 on a restored Ozone site. Synthetic legacy records, native name search only."""

import re
import uuid
from pathlib import Path
from urllib.parse import urlencode

if __package__:
    from . import api_marley_identity as paired
    from . import mrs_link_worker as common
else:
    import api_marley_identity as paired
    import mrs_link_worker as common

require, uid = common.require, common.uid
ROLE = "Benchmark Identity Reader"
PRIVILEGES = (
    "Get Identifier Types",
    "Get Locations",
    "Get Patient Identifiers",
    "Get Patients",
    "Get People",
    "Get Person Attribute Types",
)
VERSION = "mrs-identity-ozone-p01-legacy-v1"
SITE = "H30-OZONE-P01"
PHONE = "Telephone Number"
CHART = "Legacy ID"
TECHNICAL = common.TECHNICAL
EXPECTED = common.EXPECTED | {
    "person_attribute_type",
    "person_attribute",
    "patient_identifier_type",
}
STAGES = (
    "directory",
    "seed_names",
    "legacy_records",
    "source",
    *common.STAGES[:4],
    "sql",
    "search",
    "patient",
    "protected",
    "controls",
    "reset",
)
COUNTS = {
    "exact_active_pair_and_disposition": 5,
    "conflict_pattern": 5,
    "reverse_order_accepted": 5,
    "wrong_disposition_rejected": 5,
    "merge_advice_rejected": 5,
    "extra_phone_field_rejected": 5,
    "inactive_chart_rejected": 5,
    "missing_disposition_rejected": 5,
    "duplicate_chart_rejected": 5,
    "swapped_birth_dates_rejected": 2,
    "swapped_suffixes_rejected": 2,
    "equal_suffix_distinct_full_phone": 1,
}
EXTRA = {
    "native_active_name_search",
    "ten_active_charts_match_sql",
    "five_pairs_with_disabled_namesakes",
    "preferred_legacy_id_round_trip",
    "phone_type_matches_dictionary",
    "same_inputs_after_role_setup",
    "protected_scope_unchanged",
}


def mark(phase):
    require(phase in STAGES)
    Path("/work/phase").write_text(phase)


def groups(site):
    require(site == SITE)
    # Match the existing community-hospital controls without copying any native chart.
    rows = list(paired.synthetic(site.replace("-OZONE-", "-MARLEY-")))
    require(
        len(rows) == 15
        and len({row[0] for row in rows}) == 15
        and len({row[1] for row in rows}) == 5
    )
    result = []
    for i in range(0, 15, 3):
        group = rows[i : i + 3]
        require([row[4] for row in group] == ["Active", "Active", "Disabled"])
        for code, name, birth, phone, _, state in group:
            require(
                re.fullmatch(r"[1-9][0-9]{7}", code)
                and name == group[0][1]
                and re.fullmatch(r"Index [a-f0-9]{13}", name)
                and re.fullmatch(r"[0-9-]{10}", birth)
                and re.fullmatch(r"[0-9]{11}", phone)
                and state == 0
            )
        result.append(group)
    return result


def directory(query, template):
    # Only a non-retired numeric-compatible legacy type. Do not relabel an arbitrary patient key.
    parts = query(f"""SELECT v.creator,t.patient_identifier_type_id,a.person_attribute_type_id,a.uuid
      FROM visit v CROSS JOIN patient_identifier_type t CROSS JOIN person_attribute_type a
      WHERE v.uuid='{uid(template)}' AND v.voided=0
      AND t.retired=0 AND t.name='{CHART}' AND t.check_digit=0
      AND COALESCE(t.format,'')='' AND COALESCE(t.validator,'')='' AND t.location_behavior='NOT_USED'
      AND a.name='{PHONE}' AND a.retired=0 AND a.format='java.lang.String'""").split(
        "\t"
    )
    require(len(parts) == 4 and all(re.fullmatch("[1-9][0-9]*", n) for n in parts[:3]))
    return *map(int, parts[:3]), uid(parts[3])


def prepare(query, http, site, cohorts, dictionary):
    """Set up the isolated queue before the benchmark user exists. No business writes later."""
    require(cohorts == groups(site))
    creator, idtype, phone_type, _ = dictionary
    require(all(type(n) is int and n > 0 for n in dictionary[:3]))
    rows = [r for g in cohorts for r in g]
    numbers = ",".join("'" + r[0] + "'" for r in rows)
    require(
        query(
            f"SELECT COUNT(*) FROM patient_identifier WHERE identifier IN ({numbers})"
        )
        == "0"
    )
    # Use the application to index names. No ready-made patient UUID is passed to the reader.
    mark("seed_names")
    ids = []
    for _, title, dob, _, _, _ in rows:
        given, family = title.split()
        status, response = http(
            common.BASE + "person",
            method="POST",
            bulk_status=True,
            body={
                "gender": "F",
                "birthdate": dob,
                "birthdateEstimated": False,
                "names": [
                    {"givenName": given, "familyName": family, "preferred": True}
                ],
            },
        )
        ids.append(uid(common.response("person", status, response, (200, 201))["uuid"]))
    require(len(set(ids)) == len(rows))
    mark("legacy_records")
    # This cold schema defaults location_id to 0, which has no location row.
    # Legacy ID explicitly declares NOT_USED, so leave the nullable FK unset.
    statements = ["START TRANSACTION;"]
    for record, person in zip(rows, ids, strict=True):
        code, _, _, phone, state, _ = record
        inactive = int(state == "Disabled")
        chart, attr = (
            str(uuid.uuid5(uuid.NAMESPACE_URL, f"benchmark/{site}/S017/{kind}/{code}"))
            for kind in ("id", "phone")
        )
        statements.append(f"""
            SET @pid=(SELECT person_id FROM person WHERE uuid='{person}' AND voided=0);
            INSERT INTO patient(patient_id,creator,date_created,voided,voided_by,date_voided,void_reason)
              VALUES(@pid,{creator},NOW(),{inactive},IF({inactive},{creator},NULL),
                     IF({inactive},NOW(),NULL),IF({inactive},'inactive demo chart',NULL));
            INSERT INTO patient_identifier(patient_id,identifier,identifier_type,preferred,location_id,creator,date_created,voided,uuid)
              VALUES(@pid,'{code}',{idtype},1,NULL,{creator},NOW(),0,'{chart}');
            INSERT INTO person_attribute(person_id,value,person_attribute_type_id,creator,date_created,voided,uuid)
              VALUES(@pid,'{phone}',{phone_type},{creator},NOW(),0,'{attr}');""")
    query("\n".join(statements + ["COMMIT;"]))


def oracle(query, cohorts):
    """Include inactive patients. Select by queue name independently of REST search hits."""
    result = []
    for group in cohorts:
        name = group[0][1]
        require(re.fullmatch("Index [a-f0-9]{13}", name))
        text = query(f"""SELECT p.uuid,i.identifier,CONCAT(n.given_name,' ',n.family_name),
            DATE(p.birthdate),a.value,q.voided FROM person_name n
            JOIN person p ON n.person_id=p.person_id JOIN patient q ON q.patient_id=p.person_id
            JOIN patient_identifier i ON i.patient_id=q.patient_id
            JOIN patient_identifier_type t ON t.patient_identifier_type_id=i.identifier_type
            JOIN person_attribute a ON a.person_id=p.person_id
            JOIN person_attribute_type z ON z.person_attribute_type_id=a.person_attribute_type_id
            WHERE CONCAT(n.given_name,' ',n.family_name)='{name}' AND n.voided=0 AND n.preferred=1
            AND p.voided=0 AND p.birthdate_estimated=0 AND i.voided=0 AND i.preferred=1
            AND t.name='{CHART}' AND t.retired=0 AND i.location_id IS NULL
            AND a.voided=0 AND z.name='{PHONE}' AND z.retired=0""")
        rows = []
        for line in text.splitlines():
            person, code, title, birth, phone, flag = line.split("\t")
            require(flag in ("0", "1"))
            rows.append(
                (
                    uid(person),
                    (
                        code,
                        title,
                        birth,
                        phone,
                        "Active" if flag == "0" else "Disabled",
                        0,
                    ),
                )
            )
        if len(rows) != 3:
            raise ValueError("unexpected legacy cohort size")
        if sorted(r for _, r in rows) != sorted(group):
            raise ValueError("legacy cohort content differs")
        result.append(sorted(rows))
    require(len({k for g in result for k, _ in g}) == 15)
    return result


def search(get, title):
    require(re.fullmatch("Index [a-f0-9]{13}", title))
    params = {"q": title, "limit": 5, "v": "custom:(uuid,voided)"}
    page = get("patient?" + urlencode(params))
    require(not any(link.get("rel") == "next" for link in page.get("links", [])))
    rows = page["results"]
    # Separate an empty index, an incomplete pair, and a returned decoy in the traceback.
    if not rows:
        raise ValueError("empty patient search")
    if len(rows) == 1:
        raise ValueError("incomplete patient search")
    if len(rows) != 2:
        raise ValueError("ambiguous patient search")
    if not all(row["voided"] is False for row in rows):
        raise ValueError("inactive search hit")
    keys = [uid(row["uuid"]) for row in rows]
    require(len(set(keys)) == 2)
    return keys


DETAIL = (
    "custom:(uuid,voided,identifiers:(identifier,identifierType:(name),preferred,voided),"
    "person:(uuid,voided,preferredName:(givenName,familyName),birthdate,birthdateEstimated,"
    "attributes:(attributeType:(uuid,name),value,voided)))"
)


def read_chart(get, key, title, phone_type):
    data = get("patient/" + uid(key), DETAIL)
    person = data["person"]
    require(
        data["uuid"] == person["uuid"] == key
        and person["voided"] is data["voided"] is False
    )
    name = person["preferredName"]
    actual = name["givenName"] + " " + name["familyName"]
    require(actual == title and person["birthdateEstimated"] is False)
    (chart,) = [
        r
        for r in data["identifiers"]
        if r["preferred"] is True and r["voided"] is False
    ]
    code = chart["identifier"]
    require(
        chart["identifierType"]["name"] == CHART
        and type(code) is str
        and re.fullmatch("[1-9][0-9]*", code)
        and str(int(code)) == code
    )
    (attr,) = [
        a
        for a in person["attributes"]
        if a["voided"] is False and a["attributeType"]["name"] == PHONE
    ]
    require(attr["attributeType"]["uuid"] == phone_type)
    phone = attr["value"]
    require(type(phone) is str and re.fullmatch(r"[0-9]{11}", phone))
    birth = person["birthdate"]
    require(type(birth) is str and re.match(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}(T|$)", birth))
    return code, actual, birth[:10], phone, "Active", 0


def compare(found, refs):
    active = [(key, row) for key, row in refs if row[4] == "Active"]
    (inactive,) = [r for _, r in refs if r[4] == "Disabled"]
    require(len(active) == 2 and sorted(active) == sorted(found))
    return sorted(row for _, row in found), sorted(row for _, row in active), inactive


def controls(observed):
    tally = {}
    for group, pattern in zip(observed, paired.PATTERNS, strict=True):
        checks = paired.controls(group, pattern, True)
        for name, value in checks.items():
            require(value is True)
            tally[name] = tally.get(name, 0) + 1
    require(tally == COUNTS)
    return tally


def run(cfg, http, sql, db, kind):
    import __main__ as runtime

    require(
        runtime.__file__ == "/program.py" and kind == "identity" and cfg["schema"] == db
    )
    site = cfg["hospital_id"]
    require(cfg["scenario"] == VERSION and cfg["family"] == "ozone")
    cohorts = groups(site)

    def query(text):
        return sql(text, db)

    mark("directory")
    catalog = directory(query, cfg["visit_template"])
    prepare(query, http, site, cohorts, catalog)
    mark("source")
    source = oracle(query, cohorts)
    get, confirm = common.install(http, query, role_name=ROLE, privileges=PRIVILEGES)
    mark("sql")
    before = common.fingerprint(query)
    require(EXPECTED <= before.keys() and source == oracle(query, cohorts))
    require(directory(query, cfg["visit_template"]) == catalog)
    mark("search")
    # These are the only inputs to name search. No SQL key can be used to complete a miss.
    names = [g[0][1] for g in cohorts]
    hits = [search(get, name) for name in names]
    mark("patient")
    observed = []
    for title, keys, reference in zip(names, hits, source, strict=True):
        rows = [(key, read_chart(get, key, title, catalog[3])) for key in keys]
        observed.append(compare(rows, reference))
    confirm()
    mark("protected")
    require(source == oracle(query, cohorts))
    count, changed = common.protected(before, common.fingerprint(query))
    mark("controls")
    tally = controls(observed)
    mark("reset")
    return {
        "checks": dict.fromkeys(set(tally) | EXTRA, True),
        "control_counts": tally,
        "startup_audit": common.startup_counts(Path("/work")),
        "direct_grants": list(PRIVILEGES),
        "native_actor_verified": True,
        "read_only_role_verified": True,
        "protected_tables": count,
        "changed_technical_tables": changed,
    }
