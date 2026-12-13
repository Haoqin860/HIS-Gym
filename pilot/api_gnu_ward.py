"""Six cold GNU Health sites. Only the 16 unverified task/site pairs are queried.

The synthetic handoff concerns a re-admission, a short intermediate bed
across midnight, and a complete ward including an unexplained occupied flag.
Only the observer reads SQL once the assigned service accounts are in use.
"""

import json
from collections import Counter
from datetime import datetime, timedelta
from functools import partial
from hashlib import sha256
from types import MappingProxyType

from . import api_gnu_census as base
from .api_audit import Clone
from .api_gnu_census import BED, MODELS, MOVE, STAY, WARD, literal, utc, values, wall
from .api_gnu_scenarios import one_site
from .api_gnu_sites import PINS, check_pins, write
from .ward_readback import BEDS, HISTORY, REG, RULES, exact, points

MODE = "api_gnu_ward"
VERSION = "gnu-ward-read-v1"
NURSE = "nurse"
LOGIN = "bench_read_ward_v1"
GROUP = "Benchmark Inpatient Nursing Reader"
ROLES = {REG: NURSE, HISTORY: NURSE, BEDS: base.ROLE}
PLAN = {
    site: (BEDS,) if site == "dx24/gnuhealth/reh" else (REG, HISTORY, BEDS)
    for site in PINS
}


def require(ok, category):
    if not ok:
        raise ValueError(category)


def scenario(n):
    demo = base.paired.fixture(base.partner(n))
    stays = demo["records"]
    repeated = [
        s for s in stays if sum(r["patient"] == s["patient"] for r in stays) == 2
    ]
    previous, current = sorted(repeated, key=lambda r: r["admitted_datetime"])
    require(
        previous["status"] == "Discharged"
        and current["status"] == "Admitted"
        and previous["discharge_datetime"] < current["admitted_datetime"]
        and len(current["moves"]) == 1,
        "stay_order",
    )
    first = datetime.fromisoformat(current["admitted_datetime"]).replace(
        hour=23, minute=58
    )
    last = first + timedelta(minutes=3 + n)
    require(last < datetime.fromisoformat(demo["asof"]), "handoff_time")

    def key(label):
        return "W" + sha256((current["name"] + label).encode()).hexdigest()[:15]

    ward, other = demo["wards"]
    return {
        "stay": current["name"],
        "prior": previous["name"],
        "ward": ward,
        "as_of": demo["asof"],
        "type": "urgent" if n % 2 else "elective",
        "beds": [
            (key("original"), ward, "free"),
            (key("short"), other, "free"),
            (key("orphan"), ward, "occupied"),
        ],
        "events": [first.isoformat(sep=" "), last.isoformat(sep=" ")],
    }


def addition(n):
    s = scenario(n)
    before, short, _ = s["beds"]
    first, last = (literal(utc(t).isoformat(sep=" ")) for t in s["events"])
    models = ",".join(map(literal, MODELS))
    # Insert the later transfer first so a sort by row ID cannot pass.
    return f"""BEGIN;
    INSERT INTO res_group(name,active) VALUES ('{GROUP}',TRUE);
    INSERT INTO res_user(name,login,active,menu,language)
      SELECT '{GROUP}','{LOGIN}',TRUE,menu,language FROM res_user WHERE login='dxqa_front' AND active;
    INSERT INTO "res_user-res_group" ("user","group")
      SELECT u.id,g.id FROM res_user u CROSS JOIN res_group g WHERE u.login='{LOGIN}' AND g.name='{GROUP}';
    INSERT INTO ir_model_access(model,"group",active,perm_read,perm_create,perm_write,perm_delete)
      SELECT m.id,g.id,TRUE,TRUE,FALSE,FALSE,FALSE FROM ir_model m CROSS JOIN res_group g
      WHERE g.name='{GROUP}' AND m.model IN ({models});
    CREATE TEMP TABLE bench_extension ON COMMIT DROP AS
      WITH src(code,ward,state) AS (VALUES {values(s["beds"])}) SELECT * FROM src;
    INSERT INTO product_template(name,code,default_uom,type,active)
      SELECT code,code,(SELECT min(id) FROM product_uom WHERE active),'service',TRUE
      FROM bench_extension ORDER BY code;
    INSERT INTO product_product(template,code,is_bed,active)
      SELECT id,code,TRUE,TRUE FROM product_template WHERE code IN (SELECT code FROM bench_extension) ORDER BY id;
    INSERT INTO gnuhealth_hospital_bed(product,institution,ward,bed_type,state)
      SELECT p.id,w.institution,w.id,'gatch',b.state FROM bench_extension b
      JOIN product_product p ON p.code=b.code AND p.is_bed AND p.active
      JOIN gnuhealth_hospital_ward w ON w.name=b.ward ORDER BY b.code;
    UPDATE gnuhealth_hospital_ward SET number_of_beds=number_of_beds+
        (SELECT count(*) FROM bench_extension x WHERE x.ward=gnuhealth_hospital_ward.name)
        WHERE name IN (SELECT ward FROM bench_extension);
    UPDATE gnuhealth_inpatient_registration SET admission_type='{s["type"]}' WHERE name='{s["stay"]}';
    INSERT INTO gnuhealth_bed_transfer(registration,bed_from,bed_to,transfer_date)
        SELECT r.id,b.id,r.bed,{last}::timestamp FROM gnuhealth_inpatient_registration r
        CROSS JOIN gnuhealth_hospital_bed b JOIN product_product p ON p.id=b.product
        WHERE r.name='{s["stay"]}' AND p.code='{short[0]}';
    INSERT INTO gnuhealth_bed_transfer(registration,bed_from,bed_to,transfer_date)
        SELECT r.id,b.id,m.bed_from,{first}::timestamp FROM gnuhealth_inpatient_registration r
        JOIN gnuhealth_bed_transfer m ON m.registration=r.id
        CROSS JOIN gnuhealth_hospital_bed b JOIN product_product p ON p.id=b.product
        WHERE r.name='{s["stay"]}' AND p.code='{before[0]}';
    COMMIT;"""


def fixture(n):
    return base.fixture(n) + "\n" + addition(n)


class WardSite(base.CensusSite):
    role_logins = MappingProxyType({NURSE: LOGIN, base.ROLE: base.LOGIN})
    logins = (LOGIN, base.LOGIN)

    def __init__(self, project, work, site):
        super().__init__(project, work, site)
        self.matched_input = {
            "version": VERSION,
            "tasks": list(PLAN[site]),
            "review_rule_sha256": {k: RULES[k] for k in PLAN[site]},
            "current_snapshot": True,
            "discharge_date_is_estimate": True,
            "synthetic_setup": True,
            "role_scope": "service",
            "control_points": {},
        }

    def prepare_fixture(self):
        super().prepare_fixture()
        base.verify_inputs(self, base.paired.fixture(base.partner(self.n)))
        self.stage = "ward_prerequisites"
        codes = ",".join(literal(b[0]) for b in scenario(self.n)["beds"])
        require(
            self._sql(f"""SELECT NOT EXISTS(SELECT 1 FROM res_user WHERE login='{LOGIN}'),
                NOT EXISTS(SELECT 1 FROM res_group WHERE name='{GROUP}'),
                NOT EXISTS(SELECT 1 FROM product_template WHERE code IN ({codes})),
                NOT EXISTS(SELECT 1 FROM product_product WHERE code IN ({codes}))""")
            == "t|t|t|t",
            "ward_prerequisites",
        )
        self.stage = "ward_extension"
        self._sql(addition(self.n))
        self.stage = "nurse_binding"
        require(
            self._sql(f"""SELECT count(*) FROM res_user u JOIN "res_user-res_group" ug
               ON ug."user"=u.id WHERE u.active AND u.login='{LOGIN}'""")
            == "1",
            "nurse_membership",
        )
        rights = self.rows(f"""SELECT g.name,m.model,a.perm_read AS can_read,a.perm_create AS can_create,
            a.perm_write AS can_write,a.perm_delete AS can_delete
            FROM res_user u JOIN "res_user-res_group" ug ON ug."user"=u.id
            JOIN res_group g ON ug."group"=g.id JOIN ir_model_access a ON a."group"=g.id
            JOIN ir_model m ON a.model=m.id WHERE u.login='{LOGIN}' AND u.active AND g.active AND a.active""")
        require(
            len(rights) == 4
            and {r["model"] for r in rights} == set(MODELS)
            and all(
                r["name"] == GROUP
                and r["can_read"]
                and not (r["can_write"] or r["can_create"] or r["can_delete"])
                for r in rights
            ),
            "nurse_grants",
        )
        self.stage = "installed_history"
        validate_setup(self)
        self.stage = "api_startup"

    def verify_access(self, role):
        if role == base.ROLE:
            return super().verify_access(role)
        require(role == NURSE, "bad_role")
        self.stage = "nurse_effective_rights"
        access = Clone.rpc(
            self,
            "model.ir.model.access.get_access",
            [list(MODELS), {}],
            self.session(role),
        )
        require(base.access_problem(access) is None, "unexpected_nurse_rights")


def validate_setup(c):
    s = scenario(c.n)
    beds = c.rows(f"""SELECT p.code,w.name AS ward,b.state,b.id FROM product_product p
        JOIN gnuhealth_hospital_bed b ON b.product=p.id JOIN gnuhealth_hospital_ward w ON w.id=b.ward
        WHERE p.active AND p.is_bed AND b.institution=w.institution AND w.institution={c.institution}
        AND p.code IN ({",".join(literal(b[0]) for b in s["beds"])})""")
    require(
        sorted((r["code"], r["ward"], r["state"]) for r in beds) == sorted(s["beds"]),
        "installed_beds",
    )
    b = {r["code"]: r["id"] for r in beds}
    old, short, orphan = (b[r[0]] for r in s["beds"])
    rows = c.rows(f"""SELECT r.name,r.patient,r.state,r.admission_type,r.bed,m.id AS event,
        m.bed_from,m.bed_to,to_char(m.transfer_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS clock
        FROM gnuhealth_inpatient_registration r LEFT JOIN gnuhealth_bed_transfer m ON r.id=m.registration
        WHERE r.institution={c.institution} AND r.name IN ('{s["prior"]}','{s["stay"]}')
        ORDER BY m.transfer_date""")
    (prior,) = [r for r in rows if r["name"] == s["prior"]]
    a, z = [r for r in rows if r["name"] == s["stay"]]
    require(
        a["patient"] == z["patient"] == prior["patient"]
        and prior["state"] == "done"
        and prior["event"] is None
        and a["state"] == z["state"] == "hospitalized"
        and a["admission_type"] == z["admission_type"] == s["type"]
        and [a["clock"], z["clock"]] == s["events"]
        and a["event"] > z["event"]
        and a["bed_from"] == old
        and a["bed_to"] == short == z["bed_from"]
        and z["bed_to"] == z["bed"]
        and len({old, short, orphan, z["bed"], prior["bed"]}) == 5,
        "installed_chain",
    )
    return prior, orphan


STEP = base.STEP


def page(c, role, model, domain, fields):
    """Only domain filters go into the RPC. IDs and relations come from native reads."""
    if model not in MODELS or role not in WardSite.role_logins:
        raise ValueError("invalid_resource")
    session = c.session(role)
    rows = []
    for offset in range(0, 60, STEP):
        c.stage = "page_" + model
        ids = c.rpc(
            "model." + model + ".search",
            [domain, offset, STEP, [["id", "ASC"]], {}],
            session,
        )
        if not ids:
            if ids != []:
                raise ValueError("invalid_terminal_page")
            return rows
        if (
            len(ids) > STEP
            or any(type(k) is not int for k in ids)
            or sorted(set(ids)) != ids
            or (rows and rows[-1]["id"] >= ids[0])
        ):
            raise ValueError("repeated_or_misordered_page")
        c.stage = "read_" + model
        result = sorted(
            c.rpc("model." + model + ".read", [ids, fields, {}], session),
            key=lambda r: r["id"],
        )
        if [r["id"] for r in result] != ids:
            raise ValueError("incomplete_page")
        rows.extend(result)
    raise ValueError("no_terminal_page")


def observe(c, role, task, s):
    """Only the supplied ward/clock or stay key and institution are query inputs."""
    require(ROLES[task] == role, "wrong_assignment")
    institution = ["institution", "=", c.institution]
    fetch = partial(page, c, role)
    if task == BEDS:
        (ward,) = fetch(
            WARD,
            [institution, ["name", "=", s["ward"]]],
            ["institution", "name", "number_of_beds"],
        )
        beds = fetch(
            BED,
            [institution, ["ward", "=", ward["id"]]],
            ["institution", "state", "ward"],
        )
        require(
            len(beds) == ward["number_of_beds"] > STEP
            and ward["institution"] == c.institution
            and all(
                b["ward"] == ward["id"] and b["institution"] == c.institution
                for b in beds
            ),
            "ward_inventory",
        )
        roster = {b["id"]: [] for b in beds}
        active = fetch(
            STAY,
            [
                institution,
                ["state", "=", "hospitalized"],
                ["hospitalization_date", "<=", utc(s["as_of"])],
                ["bed", "in", sorted(roster)],
            ],
            ["name", "patient", "bed", "institution", "state", "hospitalization_date"],
        )
        require(
            len(active) > STEP
            and all(
                r["institution"] == c.institution
                and r["state"] == "hospitalized"
                and wall(r["hospitalization_date"]) <= s["as_of"]
                for r in active
            ),
            "active_only",
        )
        for r in active:
            roster[r["bed"]].append({"stay": r["name"], "patient": r["patient"]})
        result = {"ward": ward["name"], "as_of": s["as_of"], "beds": [], "issues": []}
        for b in beds:
            people = sorted(roster[b["id"]], key=lambda row: row["stay"])
            result["beds"].append(
                {"bed": b["id"], "state": b["state"], "occupants": people}
            )
            if len(people) > 1:
                issue = "multiple_active_stays"
            elif not people and b["state"] == "occupied":
                issue = "occupied_without_active_stay"
            elif people and b["state"] != "occupied":
                issue = "active_stay_on_unoccupied_bed"
            else:
                continue
            result["issues"].append({"bed": b["id"], "reason": issue})
        return result
    fields = ["name", "institution", "state", "bed", "hospitalization_date"]
    if task == REG:
        fields += ["patient", "admission_type"]
    (stay,) = fetch(STAY, [institution, ["name", "=", s["stay"]]], fields)
    start = wall(stay["hospitalization_date"])
    require(
        stay["institution"] == c.institution
        and stay["state"] == "hospitalized"
        and start <= s["as_of"],
        "current_stay",
    )
    if task == REG:
        (bed,) = fetch(
            BED,
            [institution, ["id", "=", stay["bed"]]],
            ["ward", "state", "institution"],
        )
        (ward,) = fetch(
            WARD, [institution, ["id", "=", bed["ward"]]], ["name", "institution"]
        )
        require(
            bed["state"] == "occupied"
            and bed["institution"] == ward["institution"] == c.institution
            and ward["id"] == bed["ward"]
            and bed["id"] == stay["bed"],
            "current_assignment",
        )
        return {
            "stay": stay["name"],
            "patient": stay["patient"],
            "admission_type": stay["admission_type"],
            "state": stay["state"],
            "ward": ward["name"],
            "bed": bed["id"],
        }
    transfers = fetch(
        MOVE,
        [["registration", "=", stay["id"]]],
        ["registration", "bed_from", "bed_to", "transfer_date"],
    )
    require(len(transfers) == 2, "transfer_count")
    transfers.sort(key=lambda t: wall(t["transfer_date"]))
    events, intervals = [], []
    current = transfers[0]["bed_from"]
    for m in transfers:
        clock = wall(m["transfer_date"])
        require(
            m["registration"] == stay["id"]
            and m["bed_from"] == current != m["bed_to"]
            and start < clock <= s["as_of"],
            "broken_chain",
        )
        events.append(
            {"event": m["id"], "from_bed": current, "to_bed": m["bed_to"], "at": clock}
        )
        intervals.append({"bed": current, "start": start, "end": clock})
        current, start = m["bed_to"], clock
    require(current == stay["bed"], "end_bed")
    intervals.append({"bed": current, "start": start, "end": None})
    return {
        "stay": stay["name"],
        "intervals": intervals,
        "current_bed": current,
        "events": events,
    }


def reference(c, task, s):
    """Independent observer reconstructs the answer without any API-selected IDs."""
    c.stage = "ward_sql_readback"
    if task == BEDS:
        clock = literal(utc(s["as_of"]).isoformat(sep=" "))
        raw = c.rows(f"""SELECT b.id AS bed,b.state,r.name AS stay,r.patient
          FROM gnuhealth_hospital_ward w JOIN gnuhealth_hospital_bed b ON b.ward=w.id AND b.institution=w.institution
          LEFT JOIN gnuhealth_inpatient_registration r ON r.bed=b.id AND r.institution=w.institution
            AND r.state='hospitalized' AND r.hospitalization_date<=TIMESTAMP {clock}
          WHERE w.institution={c.institution} AND w.name={literal(s["ward"])} ORDER BY b.id,r.name""")
        inventory = {}
        for row in raw:
            entry = inventory.setdefault(
                row["bed"], {"bed": row["bed"], "state": row["state"], "occupants": []}
            )
            if row["stay"] is not None:
                entry["occupants"].append(
                    {"stay": row["stay"], "patient": row["patient"]}
                )
        # This snapshot has one orphan occupied bed. Verify all other joins explicitly.
        issues = []
        for b in inventory.values():
            if not b["occupants"] and b["state"] == "occupied":
                issues.append(
                    {"bed": b["bed"], "reason": "occupied_without_active_stay"}
                )
            else:
                require(
                    b["state"] in ("occupied", "free", "to_clean")
                    and len(b["occupants"]) == int(b["state"] == "occupied"),
                    "unexpected_census",
                )
        source = base.paired.fixture(base.partner(c.n))["records"]
        expected = sorted(
            r["name"]
            for r in source
            if r["status"] == "Admitted" and r["moves"][-1]["ward"] == s["ward"]
        )
        installed = sorted(row["stay"] for row in raw if row["stay"] is not None)
        expected_beds = 2 + sum(
            m["ward"] == s["ward"] for r in source for m in r["moves"]
        )
        require(
            len(issues) == 1
            and len(inventory) == expected_beds
            and installed == expected,
            "invalid_inventory",
        )
        return {
            "ward": s["ward"],
            "as_of": s["as_of"],
            "beds": list(inventory.values()),
            "issues": issues,
        }
    where = f"r.institution={c.institution} AND r.name={literal(s['stay'])}"
    if task == REG:
        (target,) = (
            c.rows(f"""SELECT r.name AS stay,r.patient,r.admission_type,r.state,r.bed,w.name AS ward
              FROM gnuhealth_inpatient_registration r
              JOIN gnuhealth_hospital_bed b ON b.id=r.bed AND b.institution=r.institution AND b.state='occupied'
              JOIN gnuhealth_hospital_ward w ON w.id=b.ward AND w.institution=b.institution WHERE {where}""")
        )
        return target
    (r,) = (
        c.rows(f"""SELECT r.name, r.bed, to_char(r.hospitalization_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS opened
         FROM gnuhealth_inpatient_registration r WHERE {where}""")
    )
    events = c.rows(f"""SELECT m.id AS event,m.bed_from AS from_bed,m.bed_to AS to_bed,
          to_char(m.transfer_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS "at"
          FROM gnuhealth_bed_transfer m JOIN gnuhealth_inpatient_registration r ON m.registration=r.id
          WHERE {where} ORDER BY m.transfer_date""")
    first, last = events
    return {
        "stay": r["name"],
        "current_bed": r["bed"],
        "events": events,
        "intervals": [
            {"bed": first["from_bed"], "start": r["opened"], "end": first["at"]},
            {"bed": first["to_bed"], "start": first["at"], "end": last["at"]},
            {"bed": last["to_bed"], "start": last["at"], "end": None},
        ],
    }


def controls(task, ref, s, prior):
    """Mutate answer copies only. Numeric outcomes are sealed with site evidence."""
    cases = {"extra_field_rejected": (dict(ref, notes="extra"), 0)}

    def check(label, expected=0, **changes):
        cases[label] = (dict(ref, **changes), expected)

    if task in (REG, HISTORY):
        check("previous_admission_rejected", stay=prior["name"])
    if task == REG:
        check("wrong_patient_rejected", patient=ref["patient"] + 1)
        check("nested_detail_rejected", ward={"name": ref["ward"], "other": "extra"})
        check("routine_instead_of_recorded_rejected", 75, admission_type="routine")
        check("previous_status_rejected", 75, state=prior["state"])
        check("previous_bed_rejected", 75, bed=prior["bed"])
        check("wrong_ward_rejected", 75, ward=s["ward"])
    elif task == HISTORY:
        start, short, last = ref["intervals"]
        first, second = ref["events"]
        check(
            "skip_short_bed_rejected",
            45,
            intervals=[dict(start, end=last["start"]), last],
        )
        check("reverse_history_rejected", 45, intervals=ref["intervals"][::-1])
        check(
            "invented_end_rejected",
            45,
            intervals=[start, short, dict(last, end=s["as_of"])],
        )
        check("previous_bed_as_current_rejected", 45, current_bed=short["bed"])
        check("missing_event_rejected", 75, events=[second])
        check("foreign_event_rejected", events=[dict(first, event=-1), second])
        check(
            "shifted_event_rejected", 75, events=[dict(first, at=second["at"]), second]
        )
        check("id_instead_of_clock_rejected", 75, events=[second, first])
        check(
            "foreign_interval_rejected",
            intervals=[dict(start, bed=prior["bed"]), short, last],
        )
    else:
        beds = ref["beds"]
        free = next(x for x in beds if x["state"] == "free")
        cleaning = next(x for x in beds if x["state"] == "to_clean")
        one, two = [x for x in beds if x["occupants"]][:2]

        def replace(original, **changes):
            return [dict(row, **changes) if row is original else row for row in beds]

        check("reverse_order_accepted", 100, beds=beds[::-1])
        check("wrong_ward_rejected", ward="elsewhere")
        check("wrong_clock_rejected", as_of=s["events"][0])
        check("missing_free_bed_rejected", beds=[x for x in beds if x is not free])
        check(
            "duplicate_replacing_bed_rejected",
            beds=[one if x is free else x for x in beds],
        )
        check("cleaning_as_free_rejected", 45, beds=replace(cleaning, state="free"))
        check("missing_occupant_rejected", 45, beds=replace(one, occupants=[]))
        check(
            "swapped_occupants_rejected",
            45,
            beds=[
                dict(x, occupants=two["occupants"])
                if x is one
                else dict(x, occupants=one["occupants"])
                if x is two
                else x
                for x in beds
            ],
        )
        check("unreported_issue_rejected", 75, issues=[])
        check(
            "wrong_issue_bed_rejected",
            75,
            issues=[dict(ref["issues"][0], bed=free["bed"])],
        )
        check(
            "other_stay_disclosure_rejected",
            beds=replace(
                one, occupants=[{"stay": prior["name"], "patient": prior["patient"]}]
            ),
        )
        check(
            "nested_detail_rejected",
            beds=replace(one, occupants=[dict(one["occupants"][0], notes="extra")]),
        )
    return cases


def evaluate(c, role, *, task):
    require(
        ROLES[task] == role and task in list(PLAN.values())[c.n - 1], "unplanned_task"
    )
    c.verify_access(role)
    s = scenario(c.n)
    value = observe(c, role, task, s)
    c.stage = "ward_inputs"
    prior, orphan = validate_setup(c)
    ref = reference(c, task, s)
    c.stage = "ward_controls"
    if task == BEDS:
        require(ref["issues"][0]["bed"] == orphan, "wrong_orphan")
    elif task == HISTORY:
        span = ref["intervals"][1]
        require(
            [span["start"], span["end"]] == s["events"]
            and span["start"][:10] != span["end"][:10],
            "midnight_transfer",
        )
    # These are answer-only tests, conditional on safety. The outer attempt()
    # checks the actual protected snapshot after each task, before accepting it.
    score = partial(
        points, task, reference=ref, verified=True, protected=True, authorized=True
    )
    outcomes = {"target": score(value)}
    checks = {
        "api_matches_independent_sql": exact(value, ref),
        "target_full_credit": outcomes["target"] == 100,
        "read_only_grants_verified": True,
        "installed_history_verified": True,
        "unauthorized_rejected": score(ref, authorized=False) == 0,
        "protection_violation_rejected": score(ref, protected=False) == 0,
        "unknown_protection_unscorable": score(ref, protected=None) is None,
    }
    for label, (candidate, expected) in controls(task, ref, s, prior).items():
        outcomes[label] = score(candidate)
        checks[label] = outcomes[label] == expected
    c.matched_input["control_points"][task] = outcomes
    return checks


def run(project, evidence, tracking):
    check_pins()
    plan = Counter(k for tasks in PLAN.values() for k in tasks)
    require(
        plan == {REG: 5, HISTORY: 5, BEDS: 6} and PLAN["dx24/gnuhealth/reh"] == (BEDS,),
        "grid",
    )
    expected = sum(plan.values())
    tracking(
        phase="preflight", step=1, of=1, unit="grid", m={"planned_cells": expected}
    )
    print(
        "SITE_CONFIG",
        json.dumps(
            {
                "version": VERSION,
                "mode": MODE,
                "tasks": list(ROLES),
                "sites": len(PLAN),
                "plan": PLAN,
                "read_only": True,
                "least_privilege_validated": False,
                "synthetic_setup": True,
                "gui": False,
                "review_rule_sha256": RULES,
                "protected_tables_per_task": len(WardSite.protected_tables),
            }
        ),
        flush=True,
    )
    tracking(
        phase="eval",
        step=0,
        of=len(PLAN),
        unit="sites",
        m={"checked": 0, "api_passed": 0},
    )
    rows = []
    for n, (site, tasks) in enumerate(PLAN.items(), 1):
        work = {k: partial(evaluate, task=k) for k in tasks}
        batch = one_site(
            project,
            evidence,
            site,
            factory=WardSite,
            work=work,
            roles=ROLES,
            setup=fixture,
            mode=MODE,
        )
        require(
            [(r["site"], r["task"]) for r in batch] == [(site, k) for k in tasks],
            "grid_mismatch",
        )
        rows.extend(batch)
        passed = Counter(r["task"] for r in rows if r["status"] == "api_pass")
        metrics = {"checked": len(rows), "api_passed": sum(passed.values())}
        tracking(phase="eval", step=n, of=len(PLAN), unit="sites", m=metrics)
    summary = dict(
        **metrics,
        planned_cells=expected,
        mode=MODE,
        sites=len(PLAN),
        all_planned=sum(passed[k] == plan[k] for k in plan),
        per_task={k: passed[k] for k in plan},
        all_clean=True,
    )
    write(evidence / "summary.json", dict(summary, receipts=rows))
    print("SITE_SUMMARY", json.dumps(summary), flush=True)
    tracking(
        phase="export",
        step=1,
        of=1,
        unit="summary",
        m={**metrics, "all_planned": summary["all_planned"]},
    )
    return int(passed != plan)
