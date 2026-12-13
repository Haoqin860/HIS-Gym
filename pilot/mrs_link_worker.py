"""Local worker for the isolated OpenMRS replay. No instance data leaves the jail."""

import hashlib
import re
import secrets
import uuid
from pathlib import Path

if __package__:
    from .opd_review import handoff, link_tests
else:
    from opd_review import handoff, link_tests


PRIVILEGES = (
    "Get Encounters",
    "Get Identifier Types",
    "Get Locations",
    "Get Patient Identifiers",
    "Get Patients",
    "Get People",
    "Get Person Attribute Types",
    "Get Visit Attribute Types",
    "Get Visit Types",
    "Get Visits",
)
ROLE = "Benchmark Visit Link Reader"
BASE = "/openmrs/ws/rest/v1/"
# The native application updates login, queue and scheduler information.
# Do not exclude user/role assignment or patient/visit/encounter tables.
TECHNICAL = frozenset(
    {
        "scheduler_task_config",
        "scheduler_task_config_property",
        "users",
        "user_property",
        "user_session",
        "atomfeed_event_records",
        "event_records",
        "clob_datatype_storage",
    }
)
EXPECTED = frozenset(
    {
        "visit",
        "patient",
        "patient_identifier",
        "person",
        "person_name",
        "encounter",
        "user_role",
        "role_privilege",
        "role_role",
        "role",
        "privilege",
        "visit_type",
        "location",
    }
)
STAGES = (
    "provision_role",
    "provision_person",
    "provision_user",
    "actor_check",
    "fixture",
    "sql",
    "visit",
    "patient",
    "protected",
    "controls",
    "reset",
)


def require(condition):
    if not condition:
        raise ValueError("invalid link audit")


def mark(stage):
    require(stage in STAGES)
    Path("/work/phase").write_text(stage)


def uid(value):
    require(type(value) is str and str(uuid.UUID(value)) == value)
    return value


def response(resource, status, value, expected):
    if type(status) is int and status in expected and type(value) is dict:
        return value
    if (
        resource
        in {
            "role",
            "person",
            "user",
            "session",
            "visit",
            "patient",
            "encounter",
            "concept",
        }
        and type(status) is int
        and 100 <= status <= 599
    ):
        Path("/work/request-failure").write_text(f"{resource} {status}")
    raise ValueError("native request failed")


def install(http, query, *, role_name=ROLE, privileges=PRIVILEGES):
    """Provision a dedicated user on the disposable tenant, then discard setup authority."""

    def post(resource, payload):
        status, value = http(
            BASE + resource, method="POST", body=payload, bulk_status=True
        )
        return uid(response(resource, status, value, (200, 201))["uuid"])

    mark("provision_role")
    grants = dict(
        r.split("\t", 1)
        for r in query("SELECT privilege,uuid FROM privilege").splitlines()
    )
    role = post(
        "role",
        {
            "name": role_name,
            "description": role_name,
            "privileges": [uid(grants[p]) for p in privileges],
            "inheritedRoles": [],
        },
    )
    mark("provision_person")
    user = "vlink" + secrets.token_hex(6)
    name = post(
        "person",
        {
            "gender": "F",
            "birthdate": "1990-01-01",
            "names": [{"givenName": user, "familyName": "Benchmark"}],
        },
    )
    mark("provision_user")
    auth = (user, secrets.token_urlsafe(21) + "Z7x!")
    identity = post(
        "user", {"username": user, "password": auth[1], "person": name, "roles": [role]}
    )
    mark("actor_check")

    def confirm():
        require(
            query(f"SELECT uuid FROM users WHERE username='{user}' AND retired=0")
            == identity
        )
        require(
            query(
                f"SELECT role FROM user_role JOIN users USING(user_id) WHERE username='{user}'"
            )
            == role_name
        )
        require(
            set(
                query(
                    f"SELECT privilege FROM role_privilege WHERE role='{role_name}'"
                ).splitlines()
            )
            == set(privileges)
        )
        require(
            not query(
                f"SELECT parent_role FROM role_role WHERE child_role='{role_name}'"
            )
        )
        s = get("session")
        require(s["authenticated"] is True and s["user"]["uuid"] == identity)

    def get(path, view=None):
        # No setup cookie jar on the user path. Every read supplies the new actor.
        status, result = http(
            BASE + path,
            {"v": view} if view else None,
            method="GET",
            actor_credentials=auth,
            bulk_status=True,
        )
        return response(path.partition("?")[0].partition("/")[0], status, result, (200,))

    confirm()
    return get, confirm


def fixture(site, *, namespace="link/v1"):
    # Select a task-specific synthetic fixture, independent of pre-existing IDs.
    require(re.fullmatch(r"H30-(BAHMNI|OZONE)-P0[1-6]", site))

    def key(label):
        return str(
            uuid.uuid5(
                uuid.NAMESPACE_URL, "his-benchmark/" + namespace + "/" + site + "/" + label
            )
        )

    return {
        "visits": [key("visit" + i) for i in "ABC"],
        "patients": [key("patient" + i) for i in "AB"],
        "names": [key("name" + i) for i in "AB"],
        "ids": [key("preferred" + i) for i in "AB"],
        "charts": [
            "HX" + hashlib.sha256(key(i).encode()).hexdigest()[:14].upper()
            for i in "AB"
        ],
    }


def prepare(query, template, data):
    """Only the ephemeral setup writes. Copy the site's visit type, location and ID type."""
    template = uid(template)
    # One unambiguous local outpatient template. Do not use its identity as a task answer.
    source = query(f"""SELECT v.creator,v.visit_type_id,v.location_id,i.identifier_type,
                     COALESCE(i.location_id,v.location_id) FROM visit v
                     JOIN patient_identifier i ON i.patient_id=v.patient_id
                     WHERE v.uuid='{template}' AND v.voided=0 AND i.preferred=1 AND i.voided=0""").split(
        "\t"
    )
    require(len(source) == 5 and all(x.isdecimal() and int(x) > 0 for x in source))
    creator, kind, loc, idtype, idloc = map(int, source)
    batch = ["START TRANSACTION;"]
    for i in range(2):
        patient, name, identifier, chart = (
            data[k][i] for k in ("patients", "names", "ids", "charts")
        )
        batch.append(f"""
           INSERT INTO person (gender,birthdate,birthdate_estimated,dead,creator,date_created,voided,uuid)
             VALUES ('F','1991-04-0{i + 1}',0,0,{creator},'2026-01-02',0,'{patient}');
           SET @p{i}=LAST_INSERT_ID();
           INSERT INTO person_name (preferred,person_id,given_name,family_name,creator,date_created,voided,uuid)
             VALUES (1,@p{i},'Taylor','Benchmark',{creator},'2026-01-02',0,'{name}');
           INSERT INTO patient (patient_id,creator,date_created,voided) VALUES (@p{i},{creator},'2026-01-02',0);
           INSERT INTO patient_identifier
             (patient_id,identifier,identifier_type,preferred,location_id,creator,date_created,voided,uuid)
             VALUES (@p{i},'{chart}',{idtype},1,{idloc},{creator},'2026-01-02',0,'{identifier}');""")
    for i, visit in enumerate(data["visits"]):
        day = 12 if i == 2 else 8
        batch.append(f"""INSERT INTO visit
        (patient_id,visit_type_id,date_started,date_stopped,location_id,creator,date_created,voided,uuid)
        VALUES (@p{int(i == 1)},{kind},'2026-03-{day:02d} 09:00:00','2026-03-{day:02d} 09:25:00',
                {loc},{creator},'2026-03-{day:02d} 09:00:00',0,'{visit}');""")
    query("".join(batch) + "COMMIT;")


def oracle(query, data):
    result = []
    for visit in data["visits"]:
        row = query(f"""SELECT v.uuid,p.uuid,i.identifier,n.given_name,n.family_name,
                     v.date_started,v.visit_type_id,v.location_id
                 FROM visit v JOIN patient x ON x.patient_id=v.patient_id
                 JOIN person p ON p.person_id=x.patient_id
                 JOIN patient_identifier i ON i.patient_id=x.patient_id
                 JOIN person_name n ON n.person_id=p.person_id
                 WHERE v.uuid='{uid(visit)}' AND v.voided=0 AND p.voided=0 AND x.voided=0
                   AND i.voided=0 AND i.preferred=1 AND n.voided=0 AND n.preferred=1""")
        require(len(row.splitlines()) == 1)
        record = row.split("\t")
        require(len(record) == 8)
        i = int(len(result) == 1)
        require(record[:3] == [visit, data["patients"][i], data["charts"][i]])
        result.append(record)
    a, b, c = result
    require(a[3:] == b[3:] and a[5] < c[5] and a[1:3] == c[1:3])
    require(a[1] != b[1] and a[2] != b[2])
    return [handoff(*r[:3]) for r in result]


def native(get, visit):
    """The only lookup input is the visit UUID. Resolve each link using native GETs."""
    mark("visit")
    v = get("visit/" + uid(visit), "custom:(uuid,voided,patient:(uuid))")
    require(v["uuid"] == visit and v["voided"] is False)
    key = uid(v["patient"]["uuid"])
    mark("patient")
    p = get(
        "patient/" + key,
        "custom:(uuid,voided,identifiers:(identifier,preferred,voided))",
    )
    require(p["uuid"] == key and p["voided"] is False)
    (chart,) = [
        i["identifier"]
        for i in p["identifiers"]
        if i["preferred"] is True and i["voided"] is False
    ]
    require(type(chart) is str and chart.strip())
    return handoff(visit, key, chart)


def protected(before, after):
    require(before.keys() == after.keys() and EXPECTED <= before.keys())
    changed = {key for key in before if before[key] != after[key]}
    require(not changed - TECHNICAL)
    return len(before.keys() - TECHNICAL), sorted(changed)


def startup_counts(work):
    # Only fixed categories are logged. Never log a URL, response or user.
    counts = {}
    errors = 0
    for path in (work / "tomcat/logs").glob("localhost_access_log.*.txt"):
        with path.open(errors="replace") as stream:
            for line in stream:
                fields = line.split()
                if len(fields) < 9 or fields[5:7] != [
                    '"GET',
                    "/openmrs/ws/rest/v1/session",
                ]:
                    continue
                counts[fields[3]] = counts.get(fields[3], 0) + 1
                errors += fields[8] == "500"
    return {
        "first_logged_second": next(iter(counts.values()), 0),
        "session_500": errors,
    }


# Cover every base table, with explicit exceptions for operational records.
def fingerprint(query):
    tables = [
        r.split("\t")[0]
        for r in query("SHOW FULL TABLES").splitlines()
        if r.endswith("\tBASE TABLE")
    ]
    require(tables and all("`" not in k for k in tables))
    rows = query("CHECKSUM TABLE " + ",".join(f"`{t}`" for t in tables) + " EXTENDED;")
    checksums = {
        k.split(".", 1)[-1]: v
        for k, v in (row.split("\t") for row in rows.splitlines())
    }
    require(
        set(checksums) == set(tables) and all(x.isdecimal() for x in checksums.values())
    )
    return checksums


def run(cfg, http, sql, db, kind):
    require(kind == "link" and cfg["schema"] == db)

    def query(text):
        return sql(text, db)

    import __main__ as runtime

    require(runtime.__file__ == "/program.py")
    get, confirm = install(http, query)
    data = fixture(cfg["hospital_id"])
    mark("fixture")
    prepare(query, cfg["visit_template"], data)
    mark("sql")
    before = fingerprint(query)
    truth = oracle(query, data)
    actual = [native(get, v) for v in data["visits"]]
    confirm()
    mark("protected")
    require(oracle(query, data) == truth)
    count, changed = protected(before, fingerprint(query))
    mark("controls")
    a, b, c = actual
    checks = link_tests(a, truth[0], b, c)
    checks.update(
        all_three_chains_match_sql=actual == truth,
        distinct_same_name_same_clock=True,
        later_visit_same_patient=True,
        protected_scope_unchanged=True,
    )
    require(all(x is True for x in checks.values()))
    mark("reset")
    return {
        "checks": checks,
        # The harness restores the original Tomcat tree immediately after
        # this callback. Keep only numeric observations from flushed lines.
        "startup_audit": startup_counts(Path("/work")),
        "direct_grants": list(PRIVILEGES),
        "native_actor_verified": True,
        "read_only_role_verified": True,
        "protected_tables": count,
        "changed_technical_tables": changed,
    }
