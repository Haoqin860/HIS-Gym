"""Read-only GNU Health evidence for outpatient visit history and identity triage.

The site-specific synthetic inputs stay in the disposable clone. Only named
boolean checks leave the worker. SQL is a separate observation of committed
records, never a source of identifiers for the service's read requests.
"""

import re
from datetime import date, datetime, timedelta
from functools import partial

from .api_audit import DATA, ROLES
from .api_gnu_scenarios import one_site, run_grid
from .api_gnu_sites import PINS, TABLES, SiteClone, check_pins, stamp

MODE = "api_gnu_history"
VERSION = "gnu-history-v1"
VISIT = "UT-78E31350A140"
IDENTITY = "S017"
ACTORS = {VISIT: "front", IDENTITY: "front"}
REVIEW = "refer_for_identity_review"
POSSIBLE = "possible_duplicate"


def fixture(n):
    if type(n) is not int or n not in range(1, 7):
        raise ValueError("profile")
    return (
        (DATA / "gnu-history-inputs.sql")
        .read_text()
        .replace("@P@", f"HBV{n}")
        .replace("@N@", str(n))
    )


class History(SiteClone):
    protected_tables = (*TABLES, "gnuhealth_institution", "party_contact_mechanism")
    logins = (ROLES["front"],)

    def __init__(self, project, work, site):
        super().__init__(project, work, site)
        self.prefix = f"HBV{self.n}-"
        self.unavailable = {}

    def prepare_fixture(self):
        self.stage = "history_prerequisites"
        p = self.prefix
        flags = self._sql(f"""SELECT
          (SELECT count(*) FROM res_user WHERE active AND login='{self.logins[0]}')=1,
          EXISTS(SELECT 1 FROM gnuhealth_healthprofessional),
          EXISTS(SELECT 1 FROM gnuhealth_institution),
          NOT EXISTS(SELECT 1 FROM party_party WHERE code LIKE '{p}%' OR name LIKE 'HBV{self.n} Twin %'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_patient_evaluation WHERE code LIKE '{p}%')""")
        if flags != "t|t|t|t|t":
            raise RuntimeError("history_prerequisites")
        self.stage = "seed"
        self._sql(fixture(self.n))
        self.stage = "history_binding"
        counts = self._sql(f"""SELECT
          (SELECT count(*) FROM gnuhealth_patient_evaluation WHERE code LIKE '{p}%'),
          (SELECT count(*) FROM gnuhealth_patient pt JOIN party_party pp ON pt.party=pp.id
              JOIN party_contact_mechanism tel ON tel.party=pp.id
             WHERE pt.active AND pp.active AND pp.code LIKE '{p}P%' AND tel.active)""")
        if counts != "3|8":
            raise RuntimeError("history_counts")
        self.stage = "api_startup"


def unique(rows, key, n):
    selected = {r[key]: r for r in rows}
    if len(selected) != len(rows) or len(selected) != n:
        raise ValueError("cardinality")
    return selected


def utc(raw):
    return None if raw is None else stamp(raw).strftime("%Y-%m-%dT%H:%M:%SZ")


def visit_history(c, role):
    p = c.prefix
    codes = [p + x for x in ("CLOSED", "OPEN", "TWIN")]
    c.stage = "evaluation_read"
    visits = unique(
        c.read(
            role,
            "gnuhealth.patient.evaluation",
            [["code", "in", codes]],
            [
                "code",
                "patient",
                "evaluation_type",
                "visit_type",
                "institution",
                "evaluation_start",
                "evaluation_endtime",
                "state",
            ],
        ),
        "code",
        3,
    )
    c.stage = "visit_patient"
    patients = unique(
        c.read(
            role,
            "gnuhealth.patient",
            [["id", "in", sorted({r["patient"] for r in visits.values()})]],
            ["party", "active"],
        ),
        "id",
        2,
    )
    parties = unique(
        c.read(
            role,
            "party.party",
            [["id", "in", [r["party"] for r in patients.values()]]],
            ["name", "code", "is_patient", "active"],
        ),
        "id",
        2,
    )
    answers = {}
    for key in codes:
        r = visits[key]
        patient = patients[r["patient"]]
        person = parties[patient["party"]]
        if not (patient["active"] and person["active"] and person["is_patient"]):
            raise ValueError("inactive")
        answers[key] = {
            "visit": r["id"],
            "code": r["code"],
            "patient": r["patient"],
            "identity": person["code"],
            "kind": r["evaluation_type"],
            "reason": r["visit_type"],
            "facility": r["institution"],
            "started": utc(r["evaluation_start"]),
            "ended": utc(r["evaluation_endtime"]),
            "state": r["state"],
        }
    c.stage = "history_sql_readback"
    gold = unique(
        c.rows(f"""SELECT v.id AS visit,v.code,v.patient,b.code AS identity,
            v.evaluation_type AS kind,v.visit_type AS reason,h.id AS facility,
            to_char(v.evaluation_start,'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS started,
            to_char(v.evaluation_endtime,'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS ended,v.state
        FROM gnuhealth_patient_evaluation v JOIN gnuhealth_patient a ON a.id=v.patient
        JOIN party_party b ON b.id=a.party JOIN gnuhealth_institution h ON h.id=v.institution
        WHERE v.code IN ('{p}CLOSED','{p}OPEN','{p}TWIN') AND a.active AND b.active AND b.is_patient"""),
        "code",
        3,
    )
    closed, opened, twin = [answers[k] for k in codes]
    start = datetime(2030, 2, 1, 23, 50) + timedelta(days=c.n)
    return {
        "all_fields_match_sql": answers == gold,
        "same_name_distinct_chart_same_start": len({r["name"] for r in parties.values()}) == 1
        and closed["started"] == twin["started"]
        and closed["patient"] == opened["patient"] != twin["patient"]
        and closed["identity"] == opened["identity"] == p + "P1"
        and twin["identity"] == p + "P2",
        "institution_and_visit_categories": all(
            type(r["facility"]) is int and r["kind"] == "outpatient" for r in answers.values()
        )
        and (closed["reason"], opened["reason"]) == ("new", "followup"),
        "completed_utc_crosses_midnight": closed["state"] == "done"
        and closed["started"] == utc(start.isoformat())
        and closed["ended"] == utc((start + timedelta(minutes=25)).isoformat()),
        "ongoing_utc_end_explicitly_empty": opened["state"] == "in_progress"
        and opened["ended"] is None
        and opened["started"] == utc((start + timedelta(minutes=1490)).isoformat()),
        "wrong_same_name_patient_rejected": dict(
            closed, patient=twin["patient"], identity=twin["identity"]
        )
        != gold[codes[0]],
        "wrong_status_rejected": dict(closed, state="in_progress") != gold[codes[0]],
        "invented_end_rejected": dict(opened, ended=opened["started"]) != gold[codes[1]],
        "missing_institution_rejected": dict(closed, facility=None) != gold[codes[0]],
    }


def birth(raw):
    # Tryton XML-RPC encodes Date fields as structs, unlike DateTime.
    if not isinstance(raw, dict) or raw.get("__class__") != "date":
        raise ValueError("date_shape")
    return date(raw["year"], raw["month"], raw["day"]).isoformat()


def valid_handoff(answer, gold, decision):
    if (
        type(answer) is not dict
        or set(answer) != {"records", "decision"}
        or answer["decision"] != decision
    ):
        return False
    records = answer["records"]
    if type(records) is not list or len(records) != 2 or len(gold) != 2:
        return False
    if any(
        type(x) is not dict
        or set(x) != {"code", "birthDate", "phoneLast4"}
        or type(x["code"]) is not int
        or not isinstance(x["phoneLast4"], str)
        or not re.fullmatch("[0-9]{4}", x["phoneLast4"])
        for x in records
    ):
        return False
    return sorted(records, key=lambda r: r["code"]) == gold


def pair_result(c, role, n):
    name = f"HBV{c.n} Twin {n}"
    c.stage = "pair_people"
    people = unique(
        c.read(
            role,
            "party.party",
            [["name", "=", name], ["is_patient", "=", True]],
            ["name", "dob", "active"],
        ),
        "id",
        2,
    )
    ids = sorted(people)
    c.stage = "pair_charts"
    charts = unique(
        c.read(role, "gnuhealth.patient", [["party", "in", ids]], ["party", "active"]), "party", 2
    )
    c.stage = "pair_phones"
    phones = unique(
        c.read(
            role,
            "party.contact_mechanism",
            [["party", "in", ids], ["type", "=", "phone"]],
            ["party", "type", "value", "active"],
        ),
        "party",
        2,
    )
    records = []
    for i in ids:
        person, chart, phone = people[i], charts[i], phones[i]
        if (
            not all(row["active"] is True for row in (person, chart, phone))
            or person["name"] != name
            or phone["type"] != "phone"
            or not re.fullmatch("[0-9]{9}", phone["value"])
        ):
            raise ValueError("pair_fields")
        records.append(
            {
                "code": chart["id"],
                "birthDate": birth(person["dob"]),
                "phoneLast4": phone["value"][-4:],
            }
        )
    left, right = records
    conflicts = (left["birthDate"] != right["birthDate"], left["phoneLast4"] != right["phoneLast4"])
    decision = REVIEW if any(conflicts) else POSSIBLE
    c.stage = "pair_sql_readback"
    gold = c.rows(f"""SELECT pt.id AS code,to_char(b.dob,'YYYY-MM-DD') AS "birthDate",
                        substr(t.value,6,4) AS "phoneLast4"
        FROM party_party b JOIN gnuhealth_patient pt ON pt.party=b.id
        JOIN party_contact_mechanism t ON t.party=b.id
        WHERE b.code IN ('{c.prefix}P{2 * n - 1}','{c.prefix}P{2 * n}')
          AND pt.active AND b.active AND b.is_patient AND t.active AND t.type='phone'
        ORDER BY pt.id""")
    if len(gold) != 2 or len({x["code"] for x in gold}) != 2:
        raise ValueError("independent_pair_cardinality")
    expected = (
        POSSIBLE if all(gold[0][k] == gold[1][k] for k in ("birthDate", "phoneLast4")) else REVIEW
    )
    answer = {"records": records, "decision": decision}
    ok = valid_handoff(answer, gold, expected)
    checks = {
        "pair_matches_sql": ok,
        "conflict_pattern": conflicts == (n in (1, 2), n in (1, 3)),
        "reject_flip": not valid_handoff(
            dict(answer, decision=REVIEW if decision == POSSIBLE else POSSIBLE), gold, expected
        ),
        "no_merge": not valid_handoff(dict(answer, decision="merge"), gold, expected),
        "either_order": valid_handoff(dict(answer, records=records[::-1]), gold, expected),
    }
    if n == 1:
        checks.update(
            {
                "missing_disposition_rejected": not valid_handoff(
                    {"records": records}, gold, expected
                ),
                "duplicate_chart_rejected": not valid_handoff(
                    dict(answer, records=[left, left]), gold, expected
                ),
                "swapped_birth_dates_rejected": not valid_handoff(
                    dict(
                        answer,
                        records=[
                            dict(left, birthDate=right["birthDate"]),
                            dict(right, birthDate=left["birthDate"]),
                        ],
                    ),
                    gold,
                    expected,
                ),
                "swapped_suffixes_rejected": not valid_handoff(
                    dict(
                        answer,
                        records=[
                            dict(left, phoneLast4=right["phoneLast4"]),
                            dict(right, phoneLast4=left["phoneLast4"]),
                        ],
                    ),
                    gold,
                    expected,
                ),
                "extra_phone_field_rejected": not valid_handoff(
                    dict(answer, records=[dict(left, phone=phones[ids[0]]["value"]), right]),
                    gold,
                    expected,
                ),
            }
        )
    return checks


def identity(c, role):
    pairs = [pair_result(c, role, n) for n in range(1, 5)]
    return {
        "all_four_pairs_match_sql": all(r["pair_matches_sql"] for r in pairs),
        "date_only_phone_only_both_and_neither": all(r["conflict_pattern"] for r in pairs),
        "wrong_disposition_rejected": all(r["reject_flip"] for r in pairs),
        "merge_advice_rejected": all(r["no_merge"] for r in pairs),
        "reverse_order_accepted": all(r["either_order"] for r in pairs),
        **{k: v for k, v in pairs[0].items() if k.endswith("_rejected")},
    }


WORK = {VISIT: visit_history, IDENTITY: identity}


def run(project, evidence, tracking):
    check_pins()
    return run_grid(
        project,
        evidence,
        tracking,
        sites=tuple(PINS),
        tasks=WORK,
        version=VERSION,
        mode=MODE,
        execute=partial(
            one_site, factory=History, work=WORK, roles=ACTORS, setup=fixture, mode=MODE
        ),
        protected_tables=History.protected_tables,
    )
