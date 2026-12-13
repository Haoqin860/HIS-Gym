"""On five disposable sites, separate native order lines, study types and billing links."""

import json
from functools import partial
from types import MappingProxyType

from . import imaging_review as score
from .api_audit import DATA, ROLES, Clone
from .api_gnu_imaging import REQUEST, SITES, Imaging, parameters
from .api_gnu_scenarios import Measured, one_site, run_grid
from .api_gnu_sites import PINS, check_pins

VERSION = "gnu-imaging-review-v1"
MODE = "api_gnu_imaging_review"
STUDY = "gnuhealth.imaging.test"
CATEGORY = "gnuhealth.imaging.test.type"
PERMITTED = {"doctor": (REQUEST, STUDY), "imaging": (CATEGORY, STUDY)}
ROSTER = {score.ORDER: "doctor", score.KIND: "imaging", score.ITEM: "imaging"}
LOGIN = "bench_imaging_catalog_v1"
GROUP = "Benchmark Imaging Catalogue Reader"
PLEDGE = json.loads((DATA / "gnu-imaging-review-scope.json").read_text())


def require(condition, diagnostic):
    if not condition:
        raise ValueError(diagnostic)


def fixture(n):
    text = (DATA / "gnu-imaging-review.sql").read_text()
    for k, v in {**parameters(n), "LOGIN": LOGIN, "GROUP": GROUP}.items():
        text = text.replace("@" + k + "@", v)
    require("@" not in text, "unbound_variable")
    return text


class Review(Imaging):
    role_logins = MappingProxyType({"doctor": ROLES["doctor"], "imaging": LOGIN})
    logins = tuple(role_logins.values())
    protected_tables = (
        *Imaging.protected_tables,
        "ir_model_access",
        "res_group",
        '"res_user-res_group"',
    )

    def prepare_fixture(self):
        self.stage = "review_prerequisites"
        p = self.prefix
        exists = self._sql(f"""SELECT
            NOT EXISTS(SELECT 1 FROM party_party WHERE code LIKE '{p}%'),
            NOT EXISTS(SELECT 1 FROM gnuhealth_imaging_test_request WHERE request LIKE '{p}%'),
            NOT EXISTS(SELECT 1 FROM gnuhealth_imaging_test_result WHERE number LIKE '{p}%'),
            NOT EXISTS(SELECT 1 FROM gnuhealth_imaging_test WHERE code LIKE '{p}%'),
            NOT EXISTS(SELECT 1 FROM gnuhealth_imaging_test_type WHERE code LIKE '{p}%'),
            NOT EXISTS(SELECT 1 FROM product_template WHERE code LIKE '{p}%'),
            NOT EXISTS(SELECT 1 FROM product_product WHERE code LIKE '{p}%'),
            NOT EXISTS(SELECT 1 FROM res_user WHERE login='{LOGIN}'),
            NOT EXISTS(SELECT 1 FROM res_group WHERE name='{GROUP}'),
            (SELECT count(*) FROM res_user WHERE active AND login='dxqa_front')=1,
            (SELECT count(*) FROM res_user WHERE active AND login='{ROLES["doctor"]}')=1,
            EXISTS(SELECT 1 FROM product_uom WHERE active),
            EXISTS(SELECT 1 FROM gnuhealth_healthprofessional WHERE active)""")
        require(exists.split("|") == ["t"] * 13, "invalid_start")
        self.stage = "review_install"
        self._sql(fixture(self.n))
        self.stage = "directory_role_binding"
        grants = self.rows(f"""SELECT m.model,g.name,a.perm_read,a.perm_create,a.perm_write,a.perm_delete
            FROM res_user u JOIN "res_user-res_group" ug ON ug."user"=u.id
            JOIN res_group g ON ug."group"=g.id AND g.active
            LEFT JOIN ir_model_access a ON a."group"=g.id AND a.active
            LEFT JOIN ir_model m ON a.model=m.id
            WHERE u.active AND u.login='{LOGIN}'""")
        require(
            len(grants) == 2
            and {r["model"] for r in grants} == set(PERMITTED["imaging"])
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
                if role == "doctor" and action != "read":
                    continue  # Existing account. No general read-only claim for this role.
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
    for offset in range(6):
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


def order_sql(c):
    p = c.prefix
    return c.rows(f"""SELECT r.id,r.request,r.request_line,r.patient,r.state,r.requested_test,
          t.code,a.code AS chart,a.name,z.number,to_char(r.date,'YYYY-MM-DD HH24:MI') AS clock
        FROM gnuhealth_imaging_test_request r
        JOIN gnuhealth_imaging_test t ON r.requested_test=t.id AND t.active
        JOIN gnuhealth_patient h ON r.patient=h.id AND h.active
        JOIN party_party a ON h.party=a.id AND a.active AND a.is_patient
        JOIN gnuhealth_healthprofessional d ON d.id=r.doctor AND d.active
        LEFT JOIN gnuhealth_imaging_test_result z ON z.request=r.id
        WHERE r.request LIKE '{p}O-%' ORDER BY r.id""")


def order(c, role):
    require(role == "doctor", "order_actor")
    c.verify_access(role)
    p = c.prefix
    target = p + "O-12"
    cols = ("request", "request_line", "patient", "requested_test", "state")
    records = read(c, role, REQUEST, [["request", "=", target]], cols)
    require(
        len(records) == 2 and records[0]["patient"] == records[1]["patient"],
        "bad_request",
    )
    tests = read(
        c, role, STUDY, [["id", "in", [r["requested_test"] for r in records]]], ["code"]
    )
    codes = {r["id"]: r["code"] for r in tests}
    a = {
        "order": records[0]["request"],
        "patient": records[0]["patient"],
        "lines": [
            {
                "line": r["request_line"],
                "study_id": r["requested_test"],
                "study_code": codes[r["requested_test"]],
                "state": r["state"],
            }
            for r in records
        ],
    }
    c.stage = "independent_request_lines"
    rows = order_sql(c)
    v = parameters(c.n)
    index = {r["request_line"]: r for r in rows}
    require(
        len(index) == len(rows) == 5 and len({r["id"] for r in rows}) == 5,
        "order_count",
    )

    def line(s):
        return index[p + "O-" + s]

    done = line("12-02-" + v["LINE"])
    pending = line("12-02-" + v["OTHER"])
    old, peer, later = map(line, ["11-01-01", "21-01-01", "13-01-01"])
    expected = [done, pending]
    gold = {
        "order": target,
        "patient": done["patient"],
        "lines": [
            {
                "line": r["request_line"],
                "study_id": r["requested_test"],
                "study_code": r["code"],
                "state": r["state"],
            }
            for r in expected
        ],
    }
    checks = {
        "request_pages_and_sql_match": score.same(
            records,
            [{k: r[k] for k in ("id", *cols)} for r in rows if r["request"] == target],
        ),
        "study_links_and_sql_match": len(tests) == 2
        and score.same(codes, {r["requested_test"]: r["code"] for r in expected}),
        "same_request_distinct_native_states": all(
            r["request"] == target and r["chart"] == p + "P1" for r in expected
        )
        and done["code"] == p + "S-017"
        and pending["code"] == p + "S-071"
        and done["state"] == "done"
        and pending["state"] == "requested"
        and done["number"] == p + "R-" + v["ACCESS"]
        and pending["number"] is None,
        "same_name_same_time_other_chart": peer["name"] == done["name"]
        and peer["chart"] == p + "P2"
        and peer["patient"] != done["patient"]
        and peer["clock"] == done["clock"] == pending["clock"]
        and peer["requested_test"] == done["requested_test"]
        and peer["request"] == p + "O-21",
        "prior_and_later_same_patient": old["patient"]
        == done["patient"]
        == later["patient"]
        and old["requested_test"] == done["requested_test"] == later["requested_test"]
        and old["clock"] < done["clock"] < later["clock"]
        and old["state"] == "done"
        and later["state"] == "requested"
        and old["request"] == p + "O-11"
        and later["request"] == p + "O-13",
    }
    return measure(
        score.ORDER,
        a,
        gold,
        score.order_cases(
            a, old["request"], peer["patient"], later["request"], done["number"]
        ),
        checks,
    )


def category_sql(c):
    return c.rows(f"""SELECT id,name,code FROM gnuhealth_imaging_test_type
          WHERE code LIKE '{c.prefix}T-%' ORDER BY id""")


def item_sql(c):
    return c.rows(f"""SELECT t.id,t.code,t.test_type,t.product,t.active,k.code AS category,
                  p.code AS billing,p.active AS enabled,u.code AS template
        FROM gnuhealth_imaging_test t
        JOIN gnuhealth_imaging_test_type k ON t.test_type=k.id
        JOIN product_product p ON t.product=p.id
        JOIN product_template u ON p.template=u.id AND u.type='service'
        WHERE t.code LIKE '{c.prefix}S-%' ORDER BY t.id""")


def kind(c, role):
    require(role == "imaging", "category_actor")
    c.verify_access(role)
    p = c.prefix
    label = p[:-1] + " Series 71"
    entries = read(
        c, role, CATEGORY, [["name", "like", p[:-1] + " Series %"]], ["name", "code"]
    )
    (selected,) = [r for r in entries if r["name"] == label]
    (reverse,) = read(
        c, role, CATEGORY, [["code", "=", selected["code"]]], ["name", "code"]
    )
    a = {
        "directory": CATEGORY,
        "label": selected["name"],
        "code": selected["code"],
        "reverse_id": reverse["id"],
    }
    c.stage = "independent_category_links"
    rows = category_sql(c)
    (target,) = [r for r in rows if r["code"] == p + "T-071"]
    (neighbor,) = [r for r in rows if r["code"] == p + "T-017"]
    (study,) = [r for r in item_sql(c) if r["code"] == p + "S-071"]
    gold = {
        "directory": CATEGORY,
        "label": target["name"],
        "code": target["code"],
        "reverse_id": target["id"],
    }
    checks = {
        "category_pages_match_sql": score.same(entries, rows),
        "reverse_lookup_matches_sql": score.same(reverse, target),
        "two_distinct_labels_and_codes": len(rows) == 2
        and target["name"] == label
        and neighbor["name"] == p[:-1] + " Series 17"
        and neighbor["id"] != target["id"],
        "study_key_links_to_type": study["test_type"] == target["id"]
        and study["code"] != target["code"],
        "read_only_grants_verified": True,
    }
    return measure(score.KIND, a, gold, score.kind_cases(a, neighbor, study), checks)


def item(c, role):
    require(role == "imaging", "study_actor")
    c.verify_access(role)
    p = c.prefix
    target = p + "S-107"
    fields = ["code", "test_type", "product", "active"]
    entries = read(
        c,
        role,
        STUDY,
        [["code", "like", p + "S-%"], ["active", "in", [True, False]]],
        fields,
    )
    (entry,) = [r for r in entries if r["code"] == target]
    (link,) = read(
        c, role, CATEGORY, [["id", "=", entry["test_type"]]], ["code", "name"]
    )
    a = {
        "code": entry["code"],
        "category_id": entry["test_type"],
        "product_id": entry["product"],
        "enabled": entry["active"],
    }
    c.stage = "independent_product_links"
    rows = item_sql(c)
    (retired,) = [r for r in rows if r["code"] == target]
    (other,) = [r for r in rows if r["code"] == p + "S-017"]
    (category,) = [r for r in category_sql(c) if r["code"] == p + "T-071"]
    gold = {
        "code": retired["code"],
        "category_id": retired["test_type"],
        "product_id": retired["product"],
        "enabled": retired["active"],
    }
    checks = {
        "item_pages_match_sql": score.same(
            entries, [{k: r[k] for k in ("id", *fields)} for r in rows]
        ),
        "linked_category_matches_sql": score.same(link, category)
        and category["id"] == retired["test_type"],
        "inactive_item_active_product": retired["active"] is False
        and retired["enabled"] is True,
        "target_beyond_first_page": entries.index(entry) > 0,
        "three_distinct_product_links": len(rows)
        == len({r["product"] for r in rows})
        == 3
        and all(r["billing"] == r["template"] and r["enabled"] is True for r in rows)
        and {(r["code"], r["category"], r["billing"], r["active"]) for r in rows}
        == {
            (p + "S-" + s, p + "T-" + t, p + "Product-" + b, on)
            for s, t, b, on in [
                ("017", "017", "B", True),
                ("071", "071", "A", True),
                ("107", "071", "C", False),
            ]
        },
        "read_only_grants_verified": True,
    }
    return measure(score.ITEM, a, gold, score.item_cases(a, other, category), checks)


WORK = {score.ORDER: order, score.KIND: kind, score.ITEM: item}


def run(project, evidence, tracking):
    check_pins()
    require(
        SITES == tuple(PINS)[:5]
        and len(SITES) == 5
        and len(set(Review.protected_tables)) == 22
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
    )
