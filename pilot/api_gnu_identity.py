"""S017 scope extension. Paired synthetic content, five contrasts, native GNU Health IDs.

This only checks fields and grading on newly restored copies. The previous
four-pattern evidence remains in place. Profile codes map by hospital type,
not by sort order. SQL is an independent readback after native reads.
"""

import re
from functools import partial

from . import api_marley_identity as paired
from .api_audit import ROLES
from .api_gnu_history import birth, unique
from .api_gnu_scenarios import one_site, run_grid
from .api_gnu_sites import PINS, PROFILES, TABLES, SiteClone, check_pins

MODE = "api_gnu_identity"
VERSION = "gnu-identity-paired-v1"
TASK = paired.TASK
PAIR = {"com": 1, "sec": 2, "ter": 3, "tcm": 4, "mch": 5, "reh": 6}
ROLE = "front"


def partner(n):
    if type(n) is not int or not 1 <= n <= 6:
        raise ValueError("profile_index")
    return f"H30-MARLEY-P{PAIR[PROFILES[n - 1]]:02}"


def cohorts(n):
    rows = list(paired.synthetic(partner(n)))
    if (
        len(rows) != 15
        or len({r[0] for r in rows}) != 15
        or len({r[1] for r in rows}) != 5
    ):
        raise ValueError("chart_grid")
    return [rows[i : i + 3] for i in range(0, 15, 3)]


def fixture(n):
    # Only literal, generated, tightly typed data is interpolated. No model,
    # provider, response, or user text is accepted at this boundary.
    people, numbers = [], []
    for group in cohorts(n):
        for code, title, dob, mobile, state, docstatus in group:
            if not (
                re.fullmatch(r"[0-9]{8}", code)
                and re.fullmatch(r"Index [a-f0-9]{13}", title)
                and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", dob)
                and re.fullmatch(r"[0-9]{11}", mobile)
                and state in ("Active", "Disabled")
                and docstatus == 0
            ):
                raise ValueError("unsafe_fixture_shape")
            live = "TRUE" if state == "Active" else "FALSE"
            key = f"HBI{n}-{code}"
            people.append(f"('{key}','{title}',TRUE,TRUE,{live},'{dob}','f')")
            numbers.append(f"('{key}','{mobile}')")
    return f"""BEGIN;
    INSERT INTO party_party(code,name,is_patient,is_person,active,dob,gender)
    VALUES {",".join(people)};
    INSERT INTO gnuhealth_patient(party,active)
      SELECT id,active FROM party_party WHERE code LIKE 'HBI{n}-%' ORDER BY code;
    WITH contacts(code,tel) AS (VALUES {",".join(numbers)})
    INSERT INTO party_contact_mechanism(party,type,value,value_compact,active,sequence)
      SELECT p.id,'phone',t.tel,t.tel,p.active,1 FROM party_party p
      JOIN contacts t ON t.code=p.code ORDER BY p.code;
    COMMIT;
    """


class IdentitySite(SiteClone):
    # Same protected scope as the prior GNU history and identity audit.
    protected_tables = (*TABLES, "gnuhealth_institution", "party_contact_mechanism")
    logins = (ROLES[ROLE],)

    def __init__(self, project, work, site):
        super().__init__(project, work, site)
        self.unavailable = {}
        target = partner(self.n)
        # This stays in the private per-site file, for joining actual prior receipts.
        self.matched_input = {
            "partner_site": "h30/" + target,
            "partner_setup_sha256": paired.setup_digest(target),
            "rubric_sha256": paired.RUBRIC,
            "coverage_credit": False,
        }

    def prepare_fixture(self):
        self.stage = "identity_prerequisites"
        sql = fixture(self.n)
        titles = ",".join(f"'{g[0][1]}'" for g in cohorts(self.n))
        if (
            self._sql(f"""SELECT
          (SELECT count(*) FROM res_user WHERE active AND login='{self.logins[0]}')=1,
          NOT EXISTS(SELECT 1 FROM party_party
            WHERE code LIKE 'HBI{self.n}-%' OR name IN ({titles}))""")
            != "t|t"
        ):
            raise ValueError("identity_fixture_overlap_or_actor")
        self.stage = "identity_seed"
        self._sql(sql)
        self.stage = "identity_binding"
        counts = self._sql(f"""SELECT count(*),count(DISTINCT p.name),
          count(*) FILTER(WHERE p.active AND t.active AND c.active),
          count(*) FILTER(WHERE NOT p.active AND NOT t.active AND NOT c.active)
          FROM party_party p JOIN gnuhealth_patient t ON t.party=p.id
          JOIN party_contact_mechanism c ON c.party=p.id AND c.type='phone'
          WHERE p.code LIKE 'HBI{self.n}-%'""")
        if counts != "15|5|10|5":
            raise ValueError("wrong_identity_counts")
        self.stage = "api_startup"


def business_read(c, role, title):
    """Only a queue name and the interactive service's results guide RPC calls."""
    c.stage = "identity_people"
    people = unique(
        c.read(
            role,
            "party.party",
            [["name", "=", title], ["is_patient", "=", True], ["active", "=", True]],
            ["name", "active", "dob", "is_patient"],
        ),
        "id",
        2,
    )
    ids = sorted(people)
    c.stage = "identity_charts"
    charts = unique(
        c.read(
            role,
            "gnuhealth.patient",
            [["party", "in", ids], ["active", "=", True]],
            ["party", "active"],
        ),
        "party",
        2,
    )
    c.stage = "identity_phones"
    phones = unique(
        c.read(
            role,
            "party.contact_mechanism",
            [["party", "in", ids], ["type", "=", "phone"], ["active", "=", True]],
            ["party", "type", "value", "active"],
        ),
        "party",
        2,
    )
    if people.keys() != charts.keys() or people.keys() != phones.keys():
        raise ValueError("wrong_patient_linkage")
    rows = []
    for key in ids:
        someone, chart, phone = people[key], charts[key], phones[key]
        if not (
            all(r["active"] is True for r in (someone, chart, phone))
            and someone["name"] == title
            and someone["is_patient"] is True
            and type(chart["id"]) is int
            and chart["id"] > 0
            and phone["type"] == "phone"
            and re.fullmatch(r"[0-9]{11}", phone["value"])
        ):
            raise ValueError("wrong_identity_fields")
        rows.append((str(chart["id"]), title, birth(someone["dob"]), phone["value"]))
    return sorted(rows)


def reference(c, group):
    """Check each committed relation, including the disabled decoy and full numbers."""
    c.stage = "identity_sql"
    # This query uses the setup's independent membership keys, not API identifiers.
    sql = f"""SELECT p.code AS binding,p.name,p.dob,t.id AS chart,c.value AS phone,
        p.active AS person_live,t.active AS chart_live,c.active AS phone_live
        FROM party_party p JOIN gnuhealth_patient t ON t.party=p.id
        JOIN party_contact_mechanism c ON c.party=p.id
        WHERE p.code LIKE 'HBI{c.n}-%' AND p.name='{group[0][1]}'
        AND p.is_patient AND c.type='phone'"""
    records = unique(c.rows(sql), "binding", 3)
    live, excluded = [], []
    for code, title, dob, phone, state, _ in group:
        row = records[f"HBI{c.n}-{code}"]
        enabled = state == "Active"
        if not (
            all(row[k] is enabled for k in ("person_live", "chart_live", "phone_live"))
            and type(row["chart"]) is int
            and row["chart"] > 0
            and (row["name"], row["dob"], row["phone"]) == (title, dob, phone)
        ):
            raise ValueError("identity_fixture_mismatch")
        (live if enabled else excluded).append(
            (str(row["chart"]), row["name"], row["dob"], row["phone"])
        )
    if (
        len(live) != 2
        or len(excluded) != 1
        or len({r[0] for r in live + excluded}) != 3
    ):
        raise ValueError("identity_chart_cardinality")
    return sorted(live), excluded[0]


def identity(c, role):
    if role != ROLE:
        raise ValueError("identity_actor")
    groups = cohorts(c.n)
    before = c.protected()
    answers = [business_read(c, role, group[0][1]) for group in groups]
    refs = [reference(c, group) for group in groups]
    unchanged = c.protected() == before
    c.stage = "identity_checks"
    results = []
    for docs, (active, inactive), pattern in zip(
        answers, refs, paired.PATTERNS, strict=True
    ):
        if docs != active:
            raise ValueError("identity_api_and_sql_disagree")
        results.append(paired.controls((docs, active, inactive), pattern, unchanged))
    checks = {
        key: all(r[key] is True for r in results if key in r)
        for key in sorted(set().union(*results))
    }
    checks["five_pairs_with_disabled_namesakes"] = len(results) == 5
    checks["protected_during_readback"] = unchanged
    return checks


def run(project, evidence, tracking):
    check_pins()
    if set(PAIR) != set(PROFILES) or set(PAIR.values()) != set(range(1, 7)):
        raise ValueError("invalid_profile_map")
    work = {TASK: identity}
    return run_grid(
        project,
        evidence,
        tracking,
        sites=tuple(PINS),
        tasks=work,
        version=VERSION,
        mode=MODE,
        execute=partial(
            one_site,
            factory=IdentitySite,
            work=work,
            roles={TASK: ROLE},
            setup=fixture,
            mode=MODE,
        ),
        protected_tables=IdentitySite.protected_tables,
    )
