"""Nursing directory handoffs on five restored sites. No patient data in any answer."""

import json
from functools import partial
from types import MappingProxyType

from . import facilities as score
from .api_audit import DATA, Clone
from .api_gnu_scenarios import Measured, one_site, run_grid
from .api_gnu_sites import PINS, TABLES, SiteClone, check_pins

MODE = "api_gnu_facilities"
VERSION = "gnu-facilities-v1"
SITES = tuple(s for s in PINS if not s.endswith("/reh"))
LOGIN = "bench_nurse_directory_v1"
GROUP = "Benchmark Nursing Directory Reader"
BED = "gnuhealth.hospital.bed"
WARD = "gnuhealth.hospital.ward"
UNIT = "gnuhealth.hospital.unit"
CAMPUS = "gnuhealth.institution"
PERMITTED = {"nurse": (BED, WARD, UNIT, CAMPUS)}
ROSTER = {k: "nurse" for k in (score.BED, score.WARD, score.UNIT)}
PLEDGE = json.loads((DATA / "gnu-facilities-scope.json").read_text())
# Input key selection varies independently from the visible display label.
# The key alone passes from setup to the reader. No reference fields are supplied.
TARGETS = {1: ("B", "1"), 2: ("A", "2"), 4: ("B", "2"), 5: ("A", "2"), 6: ("B", "1")}


def require(condition, diagnostic):
    if not condition:
        raise ValueError(diagnostic)


def fixture(n):
    require(type(n) is int and n in TARGETS, "site_index")
    text = (DATA / "gnu-facilities.sql").read_text()
    left, right = ("DQ", "RL") if n in (1, 4, 5) else ("RL", "DQ")
    for k, v in {
        "P": f"HBF{n}-",
        "LOGIN": LOGIN,
        "GROUP": GROUP,
        "LEFT": left,
        "RIGHT": right,
    }.items():
        text = text.replace("@" + k + "@", v)
    require("@" not in text, "unbound_variable")
    return text


class Review(SiteClone):
    role_logins = MappingProxyType({"nurse": LOGIN})
    logins = (LOGIN,)
    protected_tables = (
        *TABLES,
        "gnuhealth_institution",
        "gnuhealth_hospital_bed",
        "gnuhealth_hospital_ward",
        "gnuhealth_hospital_unit",
        "product_template",
        "product_product",
        "ir_model_access",
        "res_group",
        '"res_user-res_group"',
    )

    def __init__(self, project, work, site):
        require(site in SITES, "outside_plan")
        super().__init__(project, work, site)
        self.prefix = f"HBF{self.n}-"
        self.unavailable = {}

    def prepare_fixture(self):
        self.stage = "facilities_prerequisites"
        p = self.prefix
        exists = self._sql(f"""SELECT
          NOT EXISTS(SELECT 1 FROM party_party WHERE code LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_institution WHERE code LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_hospital_unit WHERE code LIKE '{p}%' OR name LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_hospital_ward WHERE name LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM product_product WHERE code LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM product_template WHERE code LIKE '{p}%' OR name LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM res_user WHERE login='{LOGIN}'),
          NOT EXISTS(SELECT 1 FROM res_group WHERE name='{GROUP}'),
          (SELECT count(*) FROM res_user WHERE active AND login='dxqa_front')=1,
          EXISTS(SELECT 1 FROM product_uom WHERE active)""")
        require(exists.split("|") == ["t"] * 10, "invalid_start")
        self.stage = "install_facilities"
        self._sql(fixture(self.n))
        self.stage = "bind_task_keys"
        side, index = TARGETS[self.n]
        keys = self.rows(f"""SELECT b.id AS bed,w.id AS ward,u.id AS unit
            FROM gnuhealth_hospital_bed b
            JOIN gnuhealth_hospital_ward w ON b.ward=w.id
            JOIN gnuhealth_hospital_unit u ON u.id=w.unit
            JOIN gnuhealth_institution i ON i.id=w.institution
            JOIN product_product x ON x.id=b.product
            WHERE i.code='{p}{side}' AND w.name='{p}Ward {index}' AND right(x.code,2)='-2'""")
        require(
            len(keys) == 1 and all(type(k) is int and k > 0 for k in keys[0].values()),
            "missing_anchor",
        )
        self.keys = keys[0]
        self.stage = "directory_role_binding"
        grants = self.rows(f"""SELECT m.model,g.name,a.perm_read,a.perm_create,a.perm_write,a.perm_delete
            FROM res_user u JOIN "res_user-res_group" ug ON ug."user"=u.id
            JOIN res_group g ON ug."group"=g.id AND g.active
            LEFT JOIN ir_model_access a ON a."group"=g.id AND a.active
            LEFT JOIN ir_model m ON a.model=m.id
            WHERE u.active AND u.login='{LOGIN}'""")
        require(
            len(grants) == 4
            and {r["model"] for r in grants} == set(PERMITTED["nurse"])
            and all(
                r["name"] == GROUP
                and r["perm_read"] is True
                and all(
                    r[k] is False for k in ("perm_create", "perm_write", "perm_delete")
                )
                for r in grants
            ),
            "unexpected_directory_grants",
        )
        self.stage = "api_startup"

    def verify_access(self, role):
        self.stage = "effective_" + role
        models = PERMITTED[role]
        rights = Clone.rpc(
            self,
            "model.ir.model.access.get_access",
            [list(models), {}],
            self.session(role),
        )
        for m in models:
            for action in ("read", "write", "create", "delete"):
                v = rights[m][action]
                self.stage = "effective_" + role + "_" + m + "_" + action
                require(
                    type(v) in (int, bool) and v == (action == "read"),
                    "access_mismatch",
                )


def read(c, role, model, domain, fields):
    """One row per page to exercise both pagination and the final empty page."""
    require(model in PERMITTED[role], "outside_role")
    session = c.session(role)
    rows = []
    for offset in range(9):
        c.stage = "search_" + model
        ids = c.rpc(
            "model." + model + ".search",
            [domain, offset, 1, [["id", "ASC"]], {}],
            session,
        )
        if ids == []:
            return rows
        require(
            type(ids) is list
            and len(ids) == 1
            and type(ids[0]) is int
            and (not rows or ids[0] > rows[-1]["id"]),
            "bad_page",
        )
        c.stage = "detail_" + model
        batch = c.rpc("model." + model + ".read", [ids, list(fields), {}], session)
        require(
            len(batch) == 1
            and type(batch[0]["id"]) is int
            and batch[0]["id"] == ids[0],
            "missing_detail",
        )
        rows.append({k: batch[0][k] for k in ("id", *fields)})
    raise ValueError("no_empty_page")


def measure(task, a, gold, foils, checks):
    control_checks, points = score.controls(task, a, gold, foils)
    return Measured({**checks, **control_checks}, points, PLEDGE[task])


def institutions(c, role):
    c.verify_access(role)
    rows = read(c, role, CAMPUS, [["code", "like", c.prefix + "%"]], ["code"])
    require(
        len(rows) == 2
        and {r["code"] for r in rows} == {c.prefix + "A", c.prefix + "B"},
        "missing_institution",
    )
    return {r["id"]: r["code"] for r in rows}


def page(c, role, model, sites, fields, count):
    rows = read(c, role, model, [["institution", "in", list(sites)]], fields)
    require(
        len(rows) == count and all(r["institution"] in sites for r in rows),
        "incomplete_directory",
    )
    return rows


def index(rows, key="id"):
    result = {r[key]: r for r in rows}
    require(len(result) == len(rows), "duplicate_key")
    return result


def pick(rows, condition):
    matched = [r for r in rows if condition(r)]
    require(len(matched) == 1, "ambiguous_control")
    return matched[0]


def bed_sql(c):
    return c.observe(f"""SELECT b.id AS bed_id,t.name AS number,b.institution,w.id AS ward_id,
        w.name AS ward_name,p.id AS product_id,b.state
        FROM gnuhealth_hospital_bed b
        JOIN gnuhealth_institution i ON b.institution=i.id
        JOIN gnuhealth_hospital_ward w ON w.id=b.ward AND w.institution=i.id
        JOIN product_product p ON p.id=b.product AND p.active AND p.is_bed
        JOIN product_template t ON t.id=p.template AND t.active AND t.type='service' AND p.code=t.code
        WHERE i.code IN ('{c.prefix}A','{c.prefix}B') ORDER BY b.id""")


def ward_sql(c):
    return c.observe(f"""SELECT w.id AS ward_id,w.institution,i.code AS campus,
        r.id AS reverse_ward_id,w.name AS label
        FROM gnuhealth_hospital_ward w JOIN gnuhealth_institution i ON i.id=w.institution
        JOIN gnuhealth_hospital_ward r ON r.institution=i.id AND r.id=w.id
        JOIN party_party a ON a.id=i.party AND a.active AND a.is_institution
        WHERE w.name LIKE '{c.prefix}%' ORDER BY w.id""")


def unit_sql(c):
    return c.observe(f"""SELECT u.id AS unit_id,u.code AS unit_code,i.id AS institution,
        i.code AS campus,u.name AS label,w.id AS ward_number
        FROM gnuhealth_hospital_unit u JOIN gnuhealth_institution i ON i.id=u.institution
        JOIN gnuhealth_hospital_ward w ON w.unit=u.id AND w.institution=i.id
        JOIN party_party a ON a.id=i.party AND a.active AND a.is_institution
        WHERE u.name LIKE '{c.prefix}%' ORDER BY u.id""")


def bed(c, role):
    sites = institutions(c, role)
    wards = index(page(c, role, WARD, sites, ["name", "institution"], 4))
    rows = page(
        c, role, BED, sites, ["rec_name", "institution", "ward", "product", "state"], 8
    )
    answers = [
        {
            "bed_id": r["id"],
            "number": r["rec_name"],
            "institution": r["institution"],
            "ward_id": r["ward"],
            "ward_name": wards[r["ward"]]["name"],
            "product_id": r["product"],
            "state": r["state"],
        }
        for r in rows
    ]
    a = index(answers, "bed_id")[c.keys["bed"]]
    twin = pick(
        answers,
        lambda r: r["number"] == a["number"] and r["institution"] != a["institution"],
    )
    neighbor = pick(answers, lambda r: r["ward_id"] == a["ward_id"] and r != a)
    other = pick(
        answers,
        lambda r: (
            r["institution"] == a["institution"]
            and r["ward_id"] != a["ward_id"]
            and r["state"] == "free"
        ),
    )
    truth = bed_sql(c)
    gold = index(truth, "bed_id")[c.keys["bed"]]
    checks = {
        "all_beds_services_and_wards_match_sql": answers == truth
        and all(
            wards[r["ward_id"]]["institution"] == r["institution"] for r in answers
        ),
        "eight_distinct_bed_services": len({r["product_id"] for r in truth}) == 8,
        "same_number_and_ward_name_across_institutions": twin["ward_name"]
        == a["ward_name"]
        and twin["ward_id"] != a["ward_id"],
        "adjacent_state_and_service_differ": neighbor["product_id"] != a["product_id"]
        and neighbor["state"] == "free"
        and a["state"] in {"to_clean", "na"},
        "target_after_first_page": answers[0] != a,
        "read_only_grants_verified": True,
    }
    return measure(
        score.BED, a, gold, score.bed_cases(a, neighbor, twin, other), checks
    )


def relation(c, role, task):
    sites = institutions(c, role)
    ward = task == score.WARD
    key = "ward" if ward else "unit"
    field = key + "_id"
    target = c.keys[key]
    rows = page(
        c,
        role,
        WARD if ward else UNIT,
        sites,
        ["name", "institution"] + ([] if ward else ["code"]),
        4,
    )
    by_id = index(rows)
    root = by_id[target]
    twin = pick(
        rows,
        lambda r: r["name"] == root["name"] and r["institution"] != root["institution"],
    )
    other = pick(
        rows, lambda r: r["institution"] == root["institution"] and r["id"] != target
    )

    def handoff(r):
        return {
            field: r["id"],
            "institution": r["institution"],
            "campus": sites[r["institution"]],
        }

    if ward:
        # Re-query the index by the returned parent. Do not echo the input key.
        reverse = read(
            c,
            role,
            WARD,
            [["institution", "=", root["institution"]]],
            ["name", "institution"],
        )
        hit = pick(reverse, lambda r: r["id"] == target)
        a = dict(handoff(root), reverse_ward_id=hit["id"])
        foils = score.ward_cases(
            a, dict(handoff(twin), reverse_ward_id=twin["id"]), handoff(other)
        )
        truth = ward_sql(c)
        checks = {
            "reverse_pages_match_sql": len(reverse) == 2
            and reverse
            == [
                {
                    "id": r["ward_id"],
                    "name": r["label"],
                    "institution": r["institution"],
                }
                for r in truth
                if r["institution"] == root["institution"]
            ],
            "reverse_original_and_sibling_only": {r["id"] for r in reverse}
            == {target, other["id"]},
        }
    else:
        wings = read(c, role, WARD, [["unit", "=", target]], ["institution", "unit"])
        require(len(wings) == 1, "missing_unit_link")
        a = dict(handoff(root), unit_code=root["code"])
        foils = score.unit_cases(
            a,
            dict(handoff(twin), unit_code=twin["code"]),
            dict(handoff(other), unit_code=other["code"]),
            str(wings[0]["id"]),
        )
        truth = unit_sql(c)
        checks = {
            "distinct_unit_codes": len({r["code"] for r in rows}) == 4,
            "ward_number_and_unit_link_match_sql": wings[0]
            == {
                "id": index(truth, field)[target]["ward_number"],
                "unit": target,
                "institution": root["institution"],
            },
        }
    evidence = index(truth, field)
    gold = {
        k: v for k, v in evidence[target].items() if k not in ("label", "ward_number")
    }
    checks.update(
        {
            "read_only_grants_verified": True,
            "all_links_and_campus_codes_match_sql": set(evidence) == set(by_id)
            and all(
                handoff(r)
                | {"label": r["name"]}
                | ({"unit_code": r["code"]} if not ward else {})
                == {
                    k: v
                    for k, v in evidence[r["id"]].items()
                    if k not in ("reverse_ward_id", "ward_number")
                }
                for r in rows
            ),
            "same_name_distinct_institution": twin["id"] != target
            and sites[root["institution"]] != sites[twin["institution"]],
            "target_after_first_page": rows[0] != root,
        }
    )
    return measure(task, a, gold, foils, checks)


WORK = {
    score.BED: bed,
    score.WARD: partial(relation, task=score.WARD),
    score.UNIT: partial(relation, task=score.UNIT),
}


def run(project, evidence, tracking):
    check_pins()
    require(
        SITES
        == tuple("dx24/gnuhealth/" + s for s in ("com", "mch", "sec", "tcm", "ter"))
        and len(SITES) == 5
        and len(set(Review.protected_tables)) == 21
        and list(ROSTER) == list(WORK) == list(PLEDGE),
        "invalid_scope",
    )
    return run_grid(
        project,
        evidence,
        tracking,
        sites=SITES,
        tasks=WORK,
        version=VERSION,
        mode=MODE,
        execute=partial(
            one_site, factory=Review, work=WORK, roles=ROSTER, setup=fixture, mode=MODE
        ),
        protected_tables=Review.protected_tables,
        review_rule_pins=PLEDGE,
        # The chart counts sites. Do not duplicate the last point at export step 1.
        repeat_totals_at_export=False,
    )
