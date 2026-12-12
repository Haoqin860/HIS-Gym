"""Read-only inpatient statistics on six independently restored GNU Health sites.

Hospitalization day is interpreted in the site's UTC+08 calendar. The frozen
status and current bed define the live census. discharge_date is an *estimate*.
We exercise roster and admissions, never infer actual discharge or length of stay.
"""

import re
from datetime import datetime, timedelta
from functools import partial
from types import MappingProxyType

from . import api_marley_census as paired
from .api_audit import Clone
from .api_gnu_identity import partner
from .api_gnu_scenarios import one_site, run_grid
from .api_gnu_sites import PINS, TABLES, SiteClone, check_pins, stamp

MODE = "api_gnu_census"
VERSION = "gnu-census-v1"
ROLE = "census"
LOGIN = "bench_inpatient_stats_v1"
GROUP = "Benchmark Inpatient Statistics Reader"
STAY = "gnuhealth.inpatient.registration"
MOVE = "gnuhealth.bed.transfer"
BED = "gnuhealth.hospital.bed"
WARD = "gnuhealth.hospital.ward"
MODELS = (STAY, MOVE, BED, WARD)
OPEN_STATES = ("hospitalized", "done", "finished")
OFFSET = timedelta(hours=8)
STEP = 3
STATE = {
    "Admitted": "hospitalized",
    "Discharged": "done",
    "Admission Scheduled": "confirmed",
}


def utc(value):
    return datetime.fromisoformat(value) - OFFSET


def wall(value):
    return (stamp(value) + OFFSET).isoformat(sep=" ")


def literal(value):
    """Only closed generator outputs may enter setup SQL."""
    if value is None:
        return "NULL"
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9:. _-]+", value):
        raise ValueError("invalid_input_literal")
    return "'" + value + "'"


def values(items):
    return ",".join("(" + ",".join(literal(x) for x in row) + ")" for row in items)


def planned(n):
    """Translate content, retain the same opaque stay, patient and ward codes."""
    demo = paired.fixture(partner(n))
    records = []
    for r in demo["records"]:
        moves = r["moves"]
        # Confirmed but never admitted is deliberately scheduled inside the interval.
        admitted = r["admitted_datetime"] or (r["scheduled_date"] + " 08:00:00")
        # Give every stay a future estimate, even those already discharged.
        estimate = datetime.fromisoformat(demo["asof"]) + timedelta(days=4)
        records.append(
            (
                r["name"],
                r["patient"],
                r["patient_name"],
                STATE[r["status"]],
                utc(admitted).isoformat(sep=" "),
                (estimate - OFFSET).isoformat(sep=" "),
                moves[-1]["service_unit"] if moves else None,
                moves[0]["service_unit"] if len(moves) == 2 else None,
                utc(moves[-1]["check_in"]).isoformat(sep=" ")
                if len(moves) == 2
                else None,
            )
        )
    return records


def fixture(n):
    """All inserts happen inside the isolated restore before authentication."""
    demo = paired.fixture(partner(n))
    wards = values([(w,) for w in demo["wards"]])
    beds = values(
        (
            m["service_unit"],
            m["ward"],
            "occupied"
            if not m["left"]
            else "to_clean"
            if r["status"] == "Discharged"
            else "free",
        )
        for r in demo["records"]
        for m in r["moves"]
    )
    model_list = ",".join(map(literal, MODELS))
    return f"""BEGIN;
    INSERT INTO res_group (name,active) VALUES ('{GROUP}',TRUE);
    INSERT INTO res_user (name,login,active,menu,language)
      SELECT '{GROUP}','{LOGIN}',TRUE,menu,language FROM res_user
      WHERE login='dxqa_front' AND active;
    INSERT INTO "res_user-res_group" ("user","group")
      SELECT u.id,g.id FROM res_user u CROSS JOIN res_group g
      WHERE u.login='{LOGIN}' AND g.name='{GROUP}';
    INSERT INTO ir_model_access (model,"group",active,perm_read,perm_create,perm_write,perm_delete)
      SELECT m.id,g.id,TRUE,TRUE,FALSE,FALSE,FALSE FROM ir_model m CROSS JOIN res_group g
      WHERE g.name='{GROUP}' AND m.model IN ({model_list});
    CREATE TEMP TABLE bench_stays ON COMMIT DROP AS
      WITH src(code,person,title,state,admitted,estimated,bed,prior_bed,moved) AS
        (VALUES {values(planned(n))}) SELECT * FROM src;
    CREATE TEMP TABLE bench_beds ON COMMIT DROP AS
      WITH src(code,ward,state) AS (VALUES {beds}) SELECT * FROM src;
    INSERT INTO party_party(code,name,is_person,is_patient,gender,active)
      SELECT DISTINCT person,title,TRUE,TRUE,'f',TRUE FROM bench_stays ORDER BY person;
    INSERT INTO gnuhealth_patient(party,active)
      SELECT id,TRUE FROM party_party WHERE code IN (SELECT person FROM bench_stays) ORDER BY id;
    WITH q(name) AS (VALUES {wards})
    INSERT INTO gnuhealth_hospital_ward(name,institution,gender,state,number_of_beds)
      SELECT q.name,(SELECT min(id) FROM gnuhealth_institution),'unisex','beds_available',
         (SELECT count(*) FROM bench_beds WHERE ward=q.name)
      FROM q;
    INSERT INTO product_template(name,code,default_uom,type,active)
      SELECT code,code,(SELECT min(id) FROM product_uom WHERE active),'service',TRUE
      FROM bench_beds ORDER BY code;
    INSERT INTO product_product(template,code,is_bed,active)
      SELECT id,code,TRUE,TRUE FROM product_template
      WHERE code IN (SELECT code FROM bench_beds) ORDER BY id;
    INSERT INTO gnuhealth_hospital_bed(product,institution,ward,bed_type,state)
      SELECT p.id,w.institution,w.id,'gatch',b.state FROM bench_beds b
      JOIN product_product p ON p.code=b.code AND p.is_bed AND p.active
      JOIN gnuhealth_hospital_ward w ON w.name=b.ward ORDER BY b.code;
    INSERT INTO gnuhealth_inpatient_registration
       (name,patient,institution,admission_type,hospitalization_date,discharge_date,bed,state)
      SELECT s.code,a.id,(SELECT min(id) FROM gnuhealth_institution),'routine',
        s.admitted::timestamp,s.estimated::timestamp,b.id,s.state
      FROM bench_stays s JOIN party_party p ON p.code=s.person
      JOIN gnuhealth_patient a ON a.party=p.id
      LEFT JOIN product_product t ON t.code=s.bed
      LEFT JOIN gnuhealth_hospital_bed b ON b.product=t.id ORDER BY s.code;
    INSERT INTO gnuhealth_bed_transfer(registration,bed_from,bed_to,transfer_date)
      SELECT r.id,prior.id,r.bed,s.moved::timestamp FROM bench_stays s
      JOIN gnuhealth_inpatient_registration r ON r.name=s.code
      JOIN product_product p ON p.code=s.prior_bed
      JOIN gnuhealth_hospital_bed prior ON prior.product=p.id
      WHERE s.moved IS NOT NULL;
    COMMIT;"""


class CensusSite(SiteClone):
    # A dedicated sandbox user, never an extra grant for an existing staff login.
    role_logins = MappingProxyType({ROLE: LOGIN})
    logins = (LOGIN,)
    protected_tables = (
        *TABLES,
        "gnuhealth_institution",
        "gnuhealth_inpatient_registration",
        "gnuhealth_bed_transfer",
        "gnuhealth_hospital_bed",
        "gnuhealth_hospital_ward",
        "product_product",
        "product_template",
        "ir_model_access",
        "res_group",
        '"res_user-res_group"',
    )

    def __init__(self, project, work, site):
        super().__init__(project, work, site)
        self.unavailable = {}
        target = partner(self.n)
        self.matched_input = {
            "partner_site": "h30/" + target,
            "partner_setup_sha256": paired.setup_digest(target),
            "review_rule_sha256": paired.RULES,
            "current_census_only": True,
            "discharge_date_is_estimate": True,
        }

    def prepare_fixture(self):
        self.stage = "census_prerequisites"
        self.institution = int(self._sql("SELECT min(id) FROM gnuhealth_institution"))
        models = ",".join(map(literal, MODELS))
        demo = paired.fixture(partner(self.n))
        keys = {item for r in demo["records"] for item in (r["name"], r["patient"])}
        keys.update(demo["wards"])
        keys.update(m["service_unit"] for r in demo["records"] for m in r["moves"])
        ids = ",".join(map(literal, sorted(keys)))
        flags = self._sql(f"""SELECT
          NOT EXISTS(SELECT 1 FROM res_user WHERE login='{LOGIN}'),
          NOT EXISTS(SELECT 1 FROM res_group WHERE name='{GROUP}'),
          (SELECT count(*) FROM res_user WHERE login='dxqa_front' AND active)=1,
          (SELECT count(*) FROM ir_model WHERE model IN ({models}))=4,
          EXISTS(SELECT 1 FROM product_uom WHERE active),
          NOT EXISTS(SELECT 1 FROM party_party WHERE code IN ({ids})),
          NOT EXISTS(SELECT 1 FROM gnuhealth_hospital_ward WHERE name IN ({ids})),
          NOT EXISTS(SELECT 1 FROM product_template WHERE code IN ({ids})),
          NOT EXISTS(SELECT 1 FROM product_product WHERE code IN ({ids})),
          NOT EXISTS(SELECT 1 FROM gnuhealth_inpatient_registration WHERE name IN ({ids}))""")
        if flags != "|".join(["t"] * 10):
            raise ValueError("census_prerequisites")
        self.stage = "census_seed"
        self._sql(fixture(self.n))
        self.stage = "census_role_binding"
        result = self._sql(f"""SELECT
            (SELECT count(*) FROM res_user u JOIN "res_user-res_group" ug ON ug."user"=u.id
             WHERE u.active AND u.login='{LOGIN}')=1,
            (SELECT count(*) FROM res_user u JOIN "res_user-res_group" ug ON ug."user"=u.id
             JOIN res_group g ON g.id=ug."group" JOIN ir_model_access a ON a."group"=g.id
             JOIN ir_model m ON a.model=m.id WHERE u.login='{LOGIN}' AND g.name='{GROUP}' AND g.active
             AND a.active AND a.perm_read AND NOT a.perm_create AND NOT a.perm_write AND NOT a.perm_delete
             AND m.model IN ({models}))=4""")
        if result != "t|t":
            raise ValueError("census_permissions")
        self.stage = "api_startup"

    def verify_access(self, role):
        self.stage = "census_effective_rights"
        if role != ROLE:
            raise ValueError("unexpected_census_role")
        # The only extra RPC is a metadata query. All business operations remain search/read.
        rights = Clone.rpc(
            self,
            "model.ir.model.access.get_access",
            [list(MODELS), {}],
            self.session(role),
        )
        problem = access_problem(rights)
        if problem:
            self.stage = "census_effective_rights_" + problem
            raise ValueError("unexpected_effective_rights")


def access_problem(rights):
    """Only fixed model and operation labels may enter the diagnostic."""
    if type(rights) is not dict:
        return "invalid_response"
    for model in MODELS:
        entry = rights.get(model)
        if type(entry) is not dict:
            return model + "_missing"
        for op in ("read", "write", "create", "delete"):
            if type(entry.get(op)) not in (int, bool) or entry[op] != (op == "read"):
                return model + "_" + op
    return None


def page(c, role, model, domain, fields):
    """Only domain filters go into the RPC. IDs and relations come from native reads."""
    if model not in MODELS or role != ROLE:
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
            if ids != [] or (model == STAY and len(rows) <= STEP):
                raise ValueError("no_paged_stays")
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


def index(rows, field="id"):
    result = {r[field]: r for r in rows}
    if len(result) != len(rows) or not result:
        raise ValueError("missing_or_duplicate_key")
    return result


def transact(c, role, *, institution, ward=None, at=None, start=None, end=None):
    roster = ward is not None
    domain = [["institution", "=", institution]]
    if roster:
        domain += [
            ["state", "=", "hospitalized"],
            ["hospitalization_date", "<=", utc(at)],
        ]
    else:
        domain += [
            ["hospitalization_date", ">=", utc(start)],
            ["hospitalization_date", "<", utc(end)],
            ["state", "in", list(OPEN_STATES)],
        ]
    raw = page(
        c,
        role,
        STAY,
        domain,
        ["name", "patient", "bed", "state", "hospitalization_date", "institution"],
    )
    stays = index(raw)
    transfers = page(
        c,
        role,
        MOVE,
        [["registration", "in", list(stays)]],
        ["registration", "bed_from", "bed_to", "transfer_date"],
    )
    by_stay = index(
        transfers, "registration"
    )  # At most one transfer per stay in this input.
    if not by_stay.keys() <= stays.keys():
        raise ValueError("transfer_scope")
    ids = {r["bed"] for r in raw} | {t["bed_from"] for t in transfers}
    beds = index(
        page(
            c, role, BED, [["id", "in", sorted(ids)]], ["ward", "state", "institution"]
        )
    )
    ward_ids = {b["ward"] for b in beds.values()}
    wards = index(
        page(c, role, WARD, [["id", "in", sorted(ward_ids)]], ["name", "institution"])
    )
    if (
        beds.keys() != ids
        or wards.keys() != ward_ids
        or any(
            r["institution"] != institution
            for r in [*raw, *beds.values(), *wards.values()]
        )
    ):
        raise ValueError("cross_institution")
    rows = []
    history = []
    for r in raw:
        original = current = r["bed"]
        opening = wall(r["hospitalization_date"])
        if r["state"] not in OPEN_STATES or type(r["patient"]) is not int:
            raise ValueError("wrong_stay")
        if roster and (
            r["state"] != "hospitalized"
            or opening > at
            or beds[current]["state"] != "occupied"
        ):
            raise ValueError("inactive_bed")
        if not roster and not start <= opening < end:
            raise ValueError("wrong_admission_day")
        transfer = by_stay.get(r["id"])
        tick = None
        if transfer:
            original = transfer["bed_from"]
            tick = wall(transfer["transfer_date"])
            if (
                transfer["bed_to"] != current
                or original == current
                or tick < opening
                or (roster and tick > at)
            ):
                raise ValueError("invalid_transfer")
        history.append(
            (r["name"], r["state"], str(r["patient"]), opening, original, current, tick)
        )
        selected = current if roster else original
        district = wards[beds[selected]["ward"]]["name"]
        if not roster or district == ward:
            rows.append((r["name"], str(r["patient"]), district, selected, opening))
    return sorted(rows), sorted(history)


def verify_inputs(c, demo):
    """Match every restored stay to the paired generator, including decoys and transfers.

    Keep locally allocated patient IDs for the scored handoff. No public output
    includes these identifiers, names or locations.
    """
    c.stage = "census_input_join"
    keys = ",".join(literal(r["name"]) for r in demo["records"])
    rows = c.rows(f"""SELECT r.name,r.patient,p.code,p.name AS title,r.state,
        to_char(r.hospitalization_date,'YYYY-MM-DD HH24:MI:SS') AS admission,
        to_char(r.discharge_date,'YYYY-MM-DD HH24:MI:SS') AS estimate,
        nowprod.code AS current_bed,oldprod.code AS old_bed,
        to_char(m.transfer_date,'YYYY-MM-DD HH24:MI:SS') AS transferred,
        w.name AS current_ward,ow.name AS old_ward,
        b.state AS current_status,ob.state AS old_status,m.bed_to,
        r.bed,m.bed_from,r.institution
        FROM gnuhealth_inpatient_registration r
        JOIN gnuhealth_patient a ON a.id=r.patient AND a.active
        JOIN party_party p ON p.id=a.party AND p.active AND p.is_patient
        LEFT JOIN gnuhealth_bed_transfer m ON m.registration=r.id
        LEFT JOIN gnuhealth_hospital_bed b ON b.id=r.bed AND b.institution=r.institution
        LEFT JOIN gnuhealth_hospital_bed ob ON ob.id=m.bed_from AND ob.institution=r.institution
        LEFT JOIN product_product nowprod ON nowprod.id=b.product AND nowprod.is_bed AND nowprod.active
        LEFT JOIN product_product oldprod ON oldprod.id=ob.product AND oldprod.is_bed AND oldprod.active
        LEFT JOIN gnuhealth_hospital_ward w ON w.id=b.ward AND w.institution=r.institution
        LEFT JOIN gnuhealth_hospital_ward ow ON ow.id=ob.ward AND ow.institution=r.institution
        WHERE r.name IN ({keys})""")
    by_name = index(rows, "name")
    if sorted(
        (
            r["name"],
            r["code"],
            r["title"],
            r["state"],
            r["admission"],
            r["estimate"],
            r["current_bed"],
            r["old_bed"],
            r["transferred"],
        )
        for r in rows
    ) != sorted(planned(c.n)):
        raise ValueError("restored_input_mismatch")
    people = {}
    for stay in demo["records"]:
        r = by_name[stay["name"]]
        moves = stay["moves"]
        status = {
            "Admitted": "occupied",
            "Discharged": "to_clean",
            "Admission Scheduled": None,
        }[stay["status"]]
        if (
            r["institution"] != c.institution
            or r["current_status"] != status
            or r["current_ward"] != (moves[-1]["ward"] if moves else None)
            or r["old_ward"] != (moves[0]["ward"] if len(moves) > 1 else None)
            or r["old_status"] != ("free" if len(moves) > 1 else None)
            or r["bed_to"] != (r["bed"] if len(moves) > 1 else None)
            or type(r["patient"]) is not int
            or people.setdefault(r["code"], r["patient"]) != r["patient"]
        ):
            raise ValueError("invalid_patient_or_bed")
        stay["patient"] = str(r["patient"])
    if len(set(people.values())) != len(people):
        raise ValueError("merged_patient")


def reference(c, demo, roster):
    """Read the whole institution independently. No RPC-selected IDs enter SQL."""
    c.stage = "census_reference"

    def clock(value):
        return "TIMESTAMP " + literal(utc(value).isoformat(sep=" "))

    if roster:
        selected = "r.bed"
        where = f"""r.state='hospitalized' AND r.hospitalization_date<={clock(demo["asof"])}
            AND b.state='occupied'"""
    else:
        selected = "coalesce(m.bed_from,r.bed)"
        where = f"""r.state IN ('hospitalized','done','finished')
            AND r.hospitalization_date>={clock(demo["start"])}
            AND r.hospitalization_date<{clock(demo["end"])}"""
    if type(c.institution) is not int:
        raise ValueError("invalid_institution")
    data = c.rows(f"""SELECT r.name,r.state,p.id AS patient,r.bed,coalesce(m.bed_from,r.bed) AS first_bed,
      w.name AS ward,b.id AS selected,
      to_char(r.hospitalization_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS opening,
      to_char(m.transfer_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS transferred
      FROM gnuhealth_inpatient_registration r JOIN gnuhealth_patient p ON p.id=r.patient
      LEFT JOIN gnuhealth_bed_transfer m ON m.registration=r.id
      JOIN gnuhealth_hospital_bed b ON b.id={selected} AND b.institution=r.institution
      JOIN gnuhealth_hospital_ward w ON w.id=b.ward AND w.institution=r.institution
      WHERE r.institution={c.institution} AND {where}""")
    index(data, "name")
    rows = sorted(
        (r["name"], str(r["patient"]), r["ward"], r["selected"], r["opening"])
        for r in data
        if not roster or r["ward"] == demo["wards"][0]
    )
    timeline = sorted(
        (
            r["name"],
            r["state"],
            str(r["patient"]),
            r["opening"],
            r["first_bed"],
            r["bed"],
            r["transferred"],
        )
        for r in data
    )
    expected = {
        r["name"]
        for r in demo["records"]
        if r["admitted_datetime"]
        and (
            r["status"] == "Admitted"
            if roster
            else demo["start"] <= r["admitted_datetime"] < demo["end"]
        )
    }
    if not rows or {r["name"] for r in data} != expected:
        raise ValueError("incomplete_institution")
    return rows, timeline


def evaluate(c, role, *, roster):
    c.verify_access(role)
    demo = paired.fixture(partner(c.n))
    if roster:
        observed, history = transact(
            c, role, institution=c.institution, ward=demo["wards"][0], at=demo["asof"]
        )
    else:
        observed, history = transact(
            c, role, institution=c.institution, start=demo["start"], end=demo["end"]
        )
    verify_inputs(c, demo)
    truth, timeline = reference(c, demo, roster)
    c.stage = "census_answer_controls"
    try:
        controls = (paired.roster_controls if roster else paired.admission_controls)(
            demo, observed, truth
        )
    except StopIteration:
        raise ValueError("missing_control_record") from None
    return {
        **controls,
        "read_only_grants_verified": True,
        "installed_history_verified": True,
        "api_pages_transfers_and_beds_match_sql": observed == truth
        and history == timeline,
    }


WORK = {
    paired.CENSUS: partial(evaluate, roster=True),
    paired.ADMISSIONS: partial(evaluate, roster=False),
}


def run(project, evidence, tracking):
    check_pins()
    if list(WORK) != list(paired.RULES) or len({partner(i) for i in range(1, 7)}) != 6:
        raise ValueError("paired_grid")
    return run_grid(
        project,
        evidence,
        tracking,
        sites=list(PINS),
        tasks=WORK,
        version=VERSION,
        mode=MODE,
        execute=partial(
            one_site,
            factory=CensusSite,
            work=WORK,
            roles=dict.fromkeys(WORK, ROLE),
            setup=fixture,
            mode=MODE,
        ),
        protected_tables=CensusSite.protected_tables,
    )
