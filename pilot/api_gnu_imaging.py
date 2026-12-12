"""Trace a numbered study result to the original order line in five GNU sites.

Only the configured doctor service account requests native business records.
All task clocks use naive UTC as in the native Tryton API. Comments contain
synthetic text. The reader never fetches attachments or revision history.
"""

import json
from datetime import datetime, timedelta
from functools import partial

from .api_audit import DATA, ROLES
from .api_gnu_scenarios import one_site, run_grid
from .api_gnu_sites import PINS, TABLES, SiteClone, check_pins, stamp

VERSION = "gnu-imaging-v1"
MODE = "api_gnu_imaging"
TASK = "UT-43E9BAC04DDA"
RULE = "03184148b023867874099d75aaed7bc31dbae1adb0b9957d637b087cd8278dec"
SKIP = "dx24/gnuhealth/ter"
SITES = tuple(s for s in PINS if s != SKIP)
ROLE = "doctor"
REQUEST = "gnuhealth.imaging.test.request"
RESULT = "gnuhealth.imaging.test.result"
QFIELDS = (
    "request",
    "request_line",
    "patient",
    "date",
    "requested_test",
    "doctor",
    "state",
)
RFIELDS = (
    "request",
    "number",
    "order",
    "patient",
    "requested_test",
    "date",
    "request_date",
    "doctor",
    "comment",
    "report_style",
)
FIELDS = {
    "criterion_1": ("patient", "order", "line", "order_time"),
    "criterion_2": ("request_id", "result_id", "test_id"),
    "criterion_3": ("number",),
    "criterion_4": ("reader", "text", "reported_at"),
}


def parameters(n):
    if type(n) is not int or n not in range(1, 6):
        raise ValueError("unplanned_site")
    return {
        "P": f"HBI{n}",
        "LINE": "01" if n % 2 else "02",
        "OTHER": "02" if n % 2 else "01",
        "DAY": str(n + 9),
        "ACCESS": "081" if n % 2 else "108",
        "NEAR": "108" if n % 2 else "081",
    }


def fixture(n):
    text = (DATA / "gnu-imaging-inputs.sql").read_text()
    for k, v in parameters(n).items():
        text = text.replace("@" + k + "@", v)
    if "@" in text:
        raise ValueError("unbound_setup")
    return text


class Imaging(SiteClone):
    logins = (ROLES[ROLE],)
    protected_tables = (
        *TABLES,
        "gnuhealth_imaging_test_request",
        "gnuhealth_imaging_test_result",
        "gnuhealth_imaging_test_type",
        "gnuhealth_imaging_test",
        "product_template",
        "product_product",
        "ir_attachment",
    )

    def __init__(self, project, work, site):
        if site not in SITES:
            raise ValueError("unplanned_profile")
        super().__init__(project, work, site)
        self.prefix = parameters(self.n)["P"] + "-"
        self.unavailable = {}

    def prepare_fixture(self):
        p = self.prefix
        self.stage = "imaging_inputs"
        flags = self._sql(f"""SELECT
          NOT EXISTS(SELECT 1 FROM party_party WHERE code LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_imaging_test_request WHERE request LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_imaging_test_result WHERE number LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_imaging_test WHERE code LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_imaging_test_type WHERE code LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM product_template WHERE code LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM product_product WHERE code LIKE '{p}%'),
          EXISTS(SELECT 1 FROM product_uom WHERE active),
          EXISTS(SELECT 1 FROM gnuhealth_healthprofessional WHERE active),
          EXISTS(SELECT 1 FROM res_user WHERE active AND login='{ROLES[ROLE]}')""")
        if flags.split("|") != ["t"] * 10:
            raise ValueError("preconditions")
        self.stage = "imaging_setup"
        self._sql(fixture(self.n))
        self.stage = "api_startup"


def index(records, fields):
    result = {}
    for record in records:
        k = record["id"]
        if type(k) is not int or k in result:
            raise ValueError("ambiguous_native_record")
        result[k] = {
            f: stamp(record[f]) if f in ("date", "request_date") else record[f]
            for f in fields
        }
    return result


def observe(c, role):
    if role != ROLE:
        raise ValueError("wrong_role")
    c.stage = "request_lines"
    q = index(
        c.read(role, REQUEST, [["request", "like", c.prefix + "O-%"]], list(QFIELDS)),
        QFIELDS,
    )
    c.stage = "study_results"
    r = index(
        c.read(role, RESULT, [["number", "like", c.prefix + "R-%"]], list(RFIELDS)),
        RFIELDS,
    )
    return q, r


def recover(q, r):
    """Join only on the native request relation. A shared order code is ambiguous."""
    reports = {}
    for result_id, z in r.items():
        request_id = z["request"]
        row = q[request_id]
        if (
            row["state"] != "done"
            or row["request"] != z["order"]
            or row["patient"] != z["patient"]
            or row["requested_test"] != z["requested_test"]
            or row["date"] != z["request_date"]
            or z["date"] <= row["date"]
            or z["report_style"] != "no_images"
            or z["number"] in reports
        ):
            raise ValueError("mismatched_report")
        reports[z["number"]] = {
            "patient": row["patient"],
            "order": row["request"],
            "line": row["request_line"],
            "order_time": row["date"].isoformat(),
            "request_id": request_id,
            "result_id": result_id,
            "test_id": z["requested_test"],
            "number": z["number"],
            "reader": z["doctor"],
            "text": z["comment"],
            "reported_at": z["date"].isoformat(),
        }
    if {x["request_id"] for x in reports.values()} != {
        k for k, row in q.items() if row["state"] == "done"
    }:
        raise ValueError("incomplete_results")
    return reports


def reference(c):
    c.stage = "independent_report_join"
    p = c.prefix
    rows = c.rows(f"""SELECT r.patient,r.request AS "order",r.request_line AS line,
        to_char(r.date,'YYYY-MM-DD"T"HH24:MI:SS') AS order_time,
        r.id AS request_id,z.id AS result_id,t.id AS test_id,z.number,
        z.doctor AS reader,z.comment AS text,
        to_char(z.date,'YYYY-MM-DD"T"HH24:MI:SS') AS reported_at,
        a.name AS display_name,a.code AS chart,t.code AS study
      FROM gnuhealth_imaging_test_result z
      JOIN gnuhealth_imaging_test_request r ON r.id=z.request AND r.patient=z.patient
         AND r.requested_test=z.requested_test AND r.date=z.request_date
         AND r.request=z."order" AND r.state='done'
      JOIN gnuhealth_imaging_test t ON t.id=z.requested_test AND t.active
      JOIN gnuhealth_patient h ON h.id=z.patient AND h.active
      JOIN party_party a ON h.party=a.id AND a.active AND a.is_patient
      JOIN gnuhealth_healthprofessional hp ON hp.id=z.doctor AND hp.active
      WHERE z.number LIKE '{p}R-%' AND z.report_style='no_images'""")
    pending = c.rows(f"""SELECT r.id,r.patient,r.requested_test FROM gnuhealth_imaging_test_request r
        WHERE r.request='{p}O-13' AND r.state='requested'
        AND NOT EXISTS(SELECT 1 FROM gnuhealth_imaging_test_result z WHERE z.request=r.id)""")
    if (
        len(rows) != 4
        or len(pending) != 1
        or len({r["display_name"] for r in rows}) != 1
    ):
        raise ValueError("invalid_cohort")
    v = parameters(c.n)
    clock = datetime(2030, 11, int(v["DAY"]), 23, 43)
    expected = {
        "018": ("P1", "11-01-01", "A", -1, "prior"),
        v["ACCESS"]: ("P1", "12-02-" + v["LINE"], "A", 0, "selected"),
        v["NEAR"]: ("P1", "12-02-" + v["OTHER"], "B", 0, "other-line"),
        "180": ("P2", "21-01-01", "A", 0, "namesake"),
    }
    truth = {}
    for row in rows:
        person, line, study, delta, text = expected[
            row["number"].removeprefix(p + "R-")
        ]
        at = clock + timedelta(days=delta)
        if (
            row.pop("chart") != p + person
            or row.pop("study") != p + "Study-" + study
            or row.pop("display_name") != "Synthetic imaging pair " + v["P"]
            or row["line"] != p + "O-" + line
            or row["text"] != p + "Text-" + text
            or row["order"] != p + "O-" + line[:2]
            or row["order_time"] != at.isoformat()
            or row["reported_at"] != (at + timedelta(minutes=30)).isoformat()
        ):
            raise ValueError("wrong_installed_input")
        truth[row["number"]] = row
    if len(truth) != 4:
        raise ValueError("duplicate_result_number")
    return truth, pending[0]


def exact(x, y):
    return json.dumps(x, sort_keys=True) == json.dumps(y, sort_keys=True)


def score(response, truth):
    if type(response) is not dict or response.keys() - truth.keys():
        return 0
    checks = [
        all(exact(response.get(k), truth[k]) for k in names)
        for names in FIELDS.values()
    ]
    return 25 * sum(checks) if checks[0] else 0


def controls(c, reports, truth):
    p = c.prefix + "R-"
    v = parameters(c.n)
    target = p + v["ACCESS"]
    a = reports[target]
    old, other, peer = [reports[p + s] for s in ("018", v["NEAR"], "180")]
    gold = truth[target]
    wrong = {
        "prior_study": old,
        "same_name_report": peer,
        "other_order_line": other,
        "wrong_line_id": dict(a, request_id=other["request_id"]),
        "same_order_other_test": dict(a, test_id=other["test_id"]),
        "wrong_patient": dict(a, patient=peer["patient"]),
        "old_study_number": dict(a, number=old["number"]),
        "prior_text": dict(a, text=old["text"]),
        "wrong_result_id": dict(a, result_id=other["result_id"]),
        "order_clock_as_report_clock": dict(a, reported_at=a["order_time"]),
        "shifted_utc": dict(
            a,
            reported_at=(
                datetime.fromisoformat(a["reported_at"]) + timedelta(hours=8)
            ).isoformat(),
        ),
        "missing_reader": {k: v for k, v in a.items() if k != "reader"},
        "out_of_scope_attachment": dict(a, attachment_ref="out_of_scope"),
    }
    return {
        "target_report_and_line": score(a, gold) == 100,
        "namesake_different_chart": a["patient"] != peer["patient"]
        and a["test_id"] == peer["test_id"],
        "two_studies_one_order": a["order"] == other["order"]
        and a["line"] != other["line"]
        and a["test_id"] != other["test_id"],
        "prior_same_test_different_order": old["patient"] == a["patient"]
        and old["test_id"] == a["test_id"]
        and old["order"] != a["order"]
        and old["reported_at"] < a["reported_at"],
        **{
            name + "_rejected": score(response, gold) < 100
            for name, response in wrong.items()
        },
    }


def examine(c, role):
    q, r = observe(c, role)
    c.stage = "link_result_to_request"
    reports = recover(q, r)
    truth, pending = reference(c)
    c.stage = "imaging_controls"
    later = q[pending["id"]]
    wanted = truth[c.prefix + "R-" + parameters(c.n)["ACCESS"]]
    return {
        "all_report_projections_match_sql": len(q) == 5
        and len(r) == 4
        and exact(reports, truth),
        "pending_request_excluded": later["state"] == "requested"
        and later["request"] == c.prefix + "O-13"
        and later["patient"] == pending["patient"] == wanted["patient"]
        and later["requested_test"] == pending["requested_test"] == wanted["test_id"]
        and later["date"] > datetime.fromisoformat(wanted["reported_at"]),
        **controls(c, reports, truth),
    }


WORK = {TASK: examine}


def run(project, evidence, tracking):
    check_pins()
    if (
        len(SITES) != 5
        or SITES != tuple(PINS)[:5]
        or len(set(Imaging.protected_tables)) != 19
    ):
        raise ValueError("wrong_scope")
    return run_grid(
        project,
        evidence,
        tracking,
        sites=SITES,
        tasks=WORK,
        version=VERSION,
        mode=MODE,
        execute=partial(
            one_site,
            factory=Imaging,
            work=WORK,
            roles={TASK: ROLE},
            setup=fixture,
            mode=MODE,
        ),
        protected_tables=Imaging.protected_tables,
        review_rule_pins={TASK: RULE},
    )
