"""Read the fifteen remaining GNU Health lab-directory cells.

Only synthetic directory inputs are added during setup. A native lab login reads
the directory, criterion and unit models. SQL does not select IDs for the login.
The three existing recovered API cells remain outside this audit.
"""

import json
from collections import Counter

from . import api_marley_catalog as paired
from .api_audit import DATA, ROLES
from .api_gnu_history import unique
from .api_gnu_identity import partner
from .api_gnu_scenarios import one_site
from .api_gnu_sites import PINS, TABLES, SiteClone, check_pins, write

MODE = "api_gnu_catalog"
VERSION = "gnu-catalog-v1"
DIRECTORY, UNIT, REFERENCE = paired.CATALOG, paired.UNIT, paired.REFERENCE
PREVIOUS = {DIRECTORY: "com", UNIT: "reh", REFERENCE: "sec"}
ACTORS = dict.fromkeys(PREVIOUS, "lab")
TYPE = "gnuhealth.lab.test_type"
FIELD = "gnuhealth.lab.test.critearea"
UOM = "gnuhealth.lab.test.units"
STYLE = "tbl_h_r_u_nr"
MAIN, PRIOR, ALT, EMPTY = paired.KEYS


def literal(text):
    # Only versioned, internal fixture values are rendered here.
    if text is None:
        return "NULL"
    return "'" + text.replace("'", "''") + "'"


def inputs(n):
    """Keep task-level identifiers and QC strings paired by hospital profile."""
    target = partner(n)
    units, items = {}, {}
    for model, key, row in paired.fixture(target):
        if model == paired.UOM:
            units[key] = row["uom_description"]
        if model == paired.TEST:
            items[key] = {
                "code": row[paired.CODE],
                "active": not row["disabled"],
                "unit": row[paired.RESULT],
                "reference": row[paired.RANGE],
            }
    if len(units) != 3 or len(items) != 4:
        raise ValueError("directory_input")
    return units, items


def fixture(n):
    units, items = inputs(n)
    statements = ["BEGIN;"]
    for code, label in units.items():
        statements.append(
            f"INSERT INTO gnuhealth_lab_test_units(code,name) VALUES ({literal(code)},{literal(label)});"
        )
    for key, values in items.items():
        # Product is an existing native service reference. No orders, billing
        # rows, specimens or patient results are created by this setup.
        statements.append(f"""
        INSERT INTO gnuhealth_lab_test_type(name,code,active,category,product_id,report_style)
        SELECT {literal(key)},{literal(values["code"])},{values["active"]},'others',product_id,'{STYLE}'
        FROM gnuhealth_lab_test_type WHERE active ORDER BY id LIMIT 1;
        INSERT INTO gnuhealth_lab_test_critearea
            (test_type_id,units,name,code,normal_range,sequence,excluded)
        SELECT t.id,u.id,{literal(key + "-value")},{literal(values["code"] + "-result")},
            {literal(values["reference"])},1,FALSE
        FROM gnuhealth_lab_test_type t CROSS JOIN gnuhealth_lab_test_units u
        WHERE t.name={literal(key)} AND u.code={literal(values["unit"])};
        """)
    return "\n".join([*statements, "COMMIT;"])


class DirectorySite(SiteClone):
    logins = (ROLES["lab"],)
    protected_tables = (
        *TABLES,
        "gnuhealth_lab_test_type",
        "gnuhealth_lab_test_critearea",
        "gnuhealth_lab_test_units",
    )

    def __init__(self, project, work, site):
        super().__init__(project, work, site)
        self.unavailable = {}
        self.prefix = paired.prefix(partner(self.n))
        self.matched_input = {
            "partner_site": "h30/" + partner(self.n),
            "partner_setup_sha256": paired.setup_digest(partner(self.n)),
            "review_rule_sha256": {k: paired.RULES[k] for k in planned(site)},
        }

    def prepare_fixture(self):
        self.stage = "directory_conditions"
        units, items = inputs(self.n)
        codes = ",".join(literal(r["code"]) for r in items.values())
        labels = ",".join(map(literal, units.values()))
        flags = self._sql(f"""SELECT
            (SELECT count(*) FROM res_user WHERE active AND login='{self.logins[0]}')=1,
            EXISTS (SELECT 1 FROM gnuhealth_lab_test_type WHERE active AND product_id IS NOT NULL),
            NOT EXISTS (SELECT 1 FROM gnuhealth_lab_test_type WHERE name LIKE '{self.prefix}%' OR code IN ({codes})),
            NOT EXISTS (SELECT 1 FROM gnuhealth_lab_test_units WHERE code LIKE '{self.prefix}%' OR name IN ({labels}))""")
        if flags != "t|t|t|t":
            raise ValueError("directory_preconditions")
        self.stage = "directory_seed"
        self._sql(fixture(self.n))
        self.stage = "directory_binding"
        rows = sql_rows(self, paired.KEYS)
        if not matches_setup(rows, self.n):
            raise ValueError("invalid_directory_fixture")
        self.stage = "api_startup"


def sql_rows(c, keys):
    names = ",".join(literal(c.prefix + k) for k in keys)
    c.stage = "directory_sql"
    data = c.rows(f"""SELECT t.id,t.name,t.code,t.active,t.category,t.report_style,
        f.id AS field_id,f.code AS field_code,f.normal_range AS reference,
        u.id AS unit_id,u.code AS unit,u.name AS label
        FROM gnuhealth_lab_test_type t JOIN gnuhealth_lab_test_critearea f ON f.test_type_id=t.id
        JOIN gnuhealth_lab_test_units u ON f.units=u.id
        WHERE t.name IN ({names}) AND NOT f.excluded AND f.gnuhealth_lab_id IS NULL""")
    return unique(data, "name", len(keys))


def matches_setup(rows, n):
    units, items = inputs(n)
    return (
        set(rows) == set(items)
        and len({r["id"] for r in rows.values()})
        == len({r["field_id"] for r in rows.values()})
        == 4
        and len({r["unit_id"] for r in rows.values()}) == 2
        and all(
            r["active"] is items[key]["active"]
            and r["code"] == items[key]["code"]
            and r["category"] == "others"
            and r["report_style"] == STYLE
            and r["field_code"] == r["code"] + "-result"
            and r["reference"] == items[key]["reference"]
            and r["unit"] == items[key]["unit"]
            and r["label"] == units[r["unit"]]
            for key, r in rows.items()
        )
    )


def same(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def read_types(c, role, keys):
    names = [c.prefix + k for k in keys]
    c.stage = "template_read"
    # Explicit active predicate includes the requested inactive entry.
    found = c.read(
        role,
        TYPE,
        [["name", "in", names], ["active", "in", [True, False]]],
        ["name", "code", "category", "report_style", "active"],
    )
    types = unique(found, "name", len(keys))
    if set(types) != set(names) or len({r["id"] for r in found}) != len(keys):
        raise ValueError("template_keys")
    return types


def read_values(c, role, keys):
    types = read_types(c, role, keys)
    c.stage = "field_read"
    fields = unique(
        c.read(
            role,
            FIELD,
            [
                ["test_type_id", "in", [t["id"] for t in types.values()]],
                ["excluded", "=", False],
                ["gnuhealth_lab_id", "=", None],
            ],
            ["test_type_id", "code", "units", "normal_range"],
        ),
        "test_type_id",
        len(keys),
    )
    c.stage = "unit_read"
    unit_ids = sorted({r["units"] for r in fields.values()})
    units = unique(
        c.read(role, UOM, [["id", "in", unit_ids]], ["code", "name"]),
        "id",
        len(unit_ids),
    )
    values = {}
    for name, t in types.items():
        f = fields[t["id"]]
        u = units[f["units"]]
        values[name] = {
            **{
                k: t[k]
                for k in ("id", "name", "code", "active", "category", "report_style")
            },
            "field_id": f["id"],
            "field_code": f["code"],
            "reference": f["normal_range"],
            "unit_id": u["id"],
            "unit": u["code"],
            "label": u["name"],
        }
    return values


def select(rows, prefix, keys, columns):
    return [{k: rows[prefix + tag][k] for k in columns} for tag in keys]


def rejects(answers, expected, i, **change):
    modified = list(answers)
    modified[i] = {**answers[i], **change}
    return same(answers, expected) and not same(modified, expected)


def directory(c, role):
    keys = (MAIN, PRIOR)
    observed = read_types(c, role, keys)
    target = sql_rows(c, keys)
    cols = ("id", "name", "code", "category", "report_style", "active")
    a, b = (select(rows, c.prefix, keys, cols) for rows in (observed, target))
    current, old = a
    return {
        "both_templates_match_sql": same(a, b),
        "distinct_codes_and_keys": current["code"] != old["code"]
        and current["id"] != old["id"],
        "category_and_style": all(
            t["category"] == "others" and t["report_style"] == STYLE for t in a
        ),
        "both_active_states": current["active"] is True and old["active"] is False,
        "duplicate_current_rejected": rejects(a, b, 1, **current),
        "near_code_rejected": rejects(a, b, 0, code=old["code"]),
        "wrong_category_rejected": rejects(a, b, 0, category=current["report_style"]),
        "stale_status_rejected": rejects(a, b, 0, active=old["active"]),
    }


def unit(c, role):
    keys = (MAIN, ALT)
    observed = read_values(c, role, keys)
    target = sql_rows(c, keys)
    cols = ("id", "field_id", "field_code", "unit_id", "unit", "label")
    a, b = (select(rows, c.prefix, keys, cols) for rows in (observed, target))
    one, two = a
    return {
        "two_fields_match_sql": same(observed, target),
        "both_units_linked": same(a, b) and one["unit_id"] != two["unit_id"],
        "distinct_codes_and_labels": one["unit"] != two["unit"]
        and one["label"] != two["label"],
        "wrong_result_field_rejected": rejects(a, b, 0, field_code=two["field_code"]),
        "description_swap_rejected": rejects(a, b, 0, label=two["label"]),
        "other_result_unit_rejected": rejects(a, b, 0, unit=two["unit"]),
        "displaced_unit_link_rejected": rejects(
            a, b, 0, unit_id=two["unit_id"], unit=two["unit"], label=two["label"]
        ),
    }


def reference(c, role):
    observed = read_values(c, role, paired.KEYS)
    target = sql_rows(c, paired.KEYS)
    keys = (MAIN, ALT, EMPTY)
    cols = ("id", "field_code", "report_style", "unit", "reference")
    a, b = (select(rows, c.prefix, keys, cols) for rows in (observed, target))
    old = select(observed, c.prefix, (PRIOR,), cols)[0]
    omitted = dict(a[-1])
    del omitted["reference"]
    return {
        "all_rows_match_sql": same(observed, target) and matches_setup(target, c.n),
        "three_active_fields": same(a, b)
        and all(observed[c.prefix + k]["active"] is True for k in keys),
        "distinct_reference_text": bool(a[0]["reference"] and a[1]["reference"])
        and a[0]["reference"] != a[1]["reference"],
        "explicit_unconfigured": a[2]["reference"] is None
        and b[2]["reference"] is None,
        "disabled_version_rejected": rejects(a, b, 0, **old),
        "foreign_range_rejected": rejects(a, b, 0, reference=a[1]["reference"]),
        "inferred_range_rejected": rejects(a, b, 2, reference=a[0]["reference"]),
        "omitted_reference_rejected": same(a, b) and not same([*a[:2], omitted], b),
    }


WORK = {DIRECTORY: directory, UNIT: unit, REFERENCE: reference}


def planned(site):
    if site not in PINS:
        raise ValueError("unknown_site")
    return {k: fn for k, fn in WORK.items() if site.rsplit("/", 1)[1] != PREVIOUS[k]}


def run(project, evidence, tracking):
    check_pins()
    if (
        json.loads((DATA / paired.SCOPE).read_bytes()) != paired.RULES
        or Counter(k for site in PINS for k in planned(site))
        != Counter(dict.fromkeys(WORK, 5))
        or len(set(PREVIOUS.values())) != 3
    ):
        raise ValueError("catalog_plan")
    tracking(phase="preflight", step=1, of=1, unit="grid", m={"planned_cells": 15})
    config = {
        "version": VERSION,
        "tasks": list(WORK),
        "sites": len(PINS),
        "read_only": True,
        "gui": False,
        "synthetic_setup": True,
        "least_privilege_validated": False,
        "excluded_profiles": PREVIOUS,
        "review_rule_sha256": paired.RULES,
        "protected_tables_per_task": len(DirectorySite.protected_tables),
    }
    print("SITE_CONFIG", json.dumps(config), flush=True)
    tracking(phase="eval", step=0, of=len(PINS), unit="sites")
    rows = []
    for i, site in enumerate(PINS, 1):
        tasks = planned(site)
        records = one_site(
            project,
            evidence,
            site,
            factory=DirectorySite,
            work=tasks,
            roles=ACTORS,
            setup=fixture,
            mode=MODE,
        )
        if [r["task"] for r in records] != list(tasks) or any(
            r["site"] != site for r in records
        ):
            raise RuntimeError("unexpected_grid")
        rows.extend(records)
        counts = Counter(r["task"] for r in rows if r["status"] == "api_pass")
        metrics = {"checked": len(rows), "api_passed": sum(counts.values())}
        tracking(phase="eval", step=i, of=6, unit="sites", m=metrics)
    summary = dict(
        **metrics,
        all_five=sum(n == 5 for n in counts.values()),
        sites=6,
        per_task=dict(counts),
        mode=MODE,
        all_clean=True,
    )
    write(evidence / "summary.json", dict(**summary, receipts=rows))
    print("SITE_SUMMARY", json.dumps(summary), flush=True)
    tracking(
        phase="export",
        step=1,
        of=1,
        unit="summary",
        m={**metrics, "all_five": summary["all_five"]},
    )
    return 0 if summary["all_five"] == 3 and len(rows) == 15 else 1


def retry_partner_copy(root, output):
    """Attempt an idempotent copy of the original seal, never rerun the parent."""
    from .evidence_store import archive

    source = root / "b3ada3f1-96d8-45b9-abc9-27a53f4a48f7"
    expected = "9d1fb92af4a3b4a057136923f854b8f58e6612f0f63a886f6749145d5ba5e272"
    try:
        return archive(source, output, expected_sha256=expected)
    except FileNotFoundError:
        return {"project_copy_verified": False, "reason": "partner_path_unavailable"}
