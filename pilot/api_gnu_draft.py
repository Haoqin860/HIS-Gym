"""Two independent, read-only GNU Health outpatient feasibility checks.

The queue task follows an existing appointment foreign key, without opening
clinical text. The other reads four sections of an unfinished evaluation on
another appointment. No archive flag, GUI capability or execution is inferred.
"""

import json
from datetime import datetime, timedelta
from functools import partial

from .api_audit import DATA, ROLES
from .api_gnu_scenarios import one_site, run_grid
from .api_gnu_sites import EVALUATION, PINS, TABLES, SiteClone, check_pins, stamp

VERSION = "gnu-draft-v1"
MODE = "api_gnu_draft"
LOCATE = "UT-72E2286EA820"
DRAFT = "UT-2691B9130A9C"
RULES = {
    LOCATE: "89f1a01a42901b60883a6240585ae9e84ab5d2a2da2d478f24fe1a1b5d02d750",
    DRAFT: "4865d1819221aa5527846f29ab0731502c639f45b665a641ae9b4a41394d2564",
}
SITES = tuple(PINS)
ROLE = "doctor"
APPT = "gnuhealth.appointment"
SECTIONS = ("chief_complaint", "present_illness", "evaluation_summary", "directions")
LINK = (
    "code",
    "patient",
    "appointment",
    "healthprof",
    "institution",
    "evaluation_start",
    "evaluation_type",
    "state",
)
STATUS = ("signed_by", "evaluation_endtime")
ORIGIN = ("patient", "chart", "appointment", "booking", "evaluation", "code")


def parameters(n):
    if type(n) is not int or n not in range(1, 7):
        raise ValueError("invalid_profile")
    return {
        "P": f"HBD{n}",
        "T": datetime(2031, 1, n + 8, 23, 50).isoformat(),
        **{
            key: str(100 + 10 * n + ((i + 3 * n) % 6)) for i, key in enumerate("ABCDEF")
        },
        **{key: str(500 + 10 * n + ((i + n) % 4)) for i, key in enumerate("XYZW")},
    }


def fixture(n):
    source = (DATA / "gnu-draft-inputs.sql").read_text()
    for k, value in parameters(n).items():
        source = source.replace("@" + k + "@", value)
    if "@" in source:
        raise ValueError("unbound_input")
    return source


class DraftSite(SiteClone):
    logins = (ROLES[ROLE],)
    protected_tables = (*TABLES, "gnuhealth_institution", "ir_attachment")

    def __init__(self, project, work, site):
        super().__init__(project, work, site)
        self.prefix = parameters(self.n)["P"] + "-"
        self.unavailable = {}

    def prepare_fixture(self):
        p = self.prefix
        self.stage = "draft_prerequisites"
        ready = self._sql(f"""SELECT
          NOT EXISTS(SELECT 1 FROM party_party WHERE code LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_patient_evaluation WHERE code LIKE '{p}%'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_appointment WHERE name LIKE '{p}%'),
          (SELECT count(*) FROM gnuhealth_healthprofessional WHERE active)>=2,
          EXISTS(SELECT 1 FROM gnuhealth_institution),
          (SELECT count(*) FROM res_user WHERE active AND login='{self.logins[0]}')=1""")
        if ready.split("|") != ["t"] * 6:
            raise ValueError("draft_prerequisites")
        self.stage = "draft_install"
        self._sql(fixture(self.n))
        self.stage = "api_startup"


def one(rows):
    if len(rows) != 1 or type(rows[0]["id"]) is not int or rows[0]["id"] <= 0:
        raise ValueError("unexpected_cardinality")
    return rows[0]


def observe(c, role, slot):
    """Only feed the requested booking into the lookup. Do not use SQL identifiers."""
    if role != ROLE or slot not in ("A", "B"):
        raise ValueError("wrong_role_or_slot")
    name = c.prefix + "A" + parameters(c.n)[slot]
    c.stage = "queue_lookup"
    a = one(
        c.read(
            role,
            APPT,
            [["name", "=", name], ["state", "=", "checked_in"]],
            [
                "name",
                "state",
                "patient",
                "healthprof",
                "institution",
                "checked_in_date",
                "appointment_date",
                "appointment_type",
            ],
        )
    )
    if (
        a["name"] != name
        or a["state"] != "checked_in"
        or a["appointment_type"] != "outpatient"
    ):
        raise ValueError("wrong_booking")
    c.stage = "queue_chart"
    patient = one(
        c.read(
            role, "gnuhealth.patient", [["id", "=", a["patient"]]], ["active", "party"]
        )
    )
    party = one(
        c.read(
            role,
            "party.party",
            [["id", "=", patient["party"]]],
            ["code", "active", "is_patient"],
        )
    )
    if (
        patient["id"] != a["patient"]
        or party["id"] != patient["party"]
        or not (patient["active"] is party["active"] is party["is_patient"] is True)
    ):
        raise ValueError("inactive_chart")
    c.stage = "linked_evaluation"
    fields = LINK if slot == "A" else (*LINK, *SECTIONS, *STATUS)
    visit = one(c.read(role, EVALUATION, [["appointment", "=", a["id"]]], list(fields)))
    started = stamp(visit["evaluation_start"])
    if (
        visit["appointment"] != a["id"]
        or visit["state"] != "in_progress"
        or visit["evaluation_type"] != "outpatient"
        or any(visit[k] != a[k] for k in ("patient", "healthprof", "institution"))
        or not stamp(a["checked_in_date"]) < stamp(a["appointment_date"]) < started
    ):
        raise ValueError("not_active_link")
    result = {
        "patient": patient["id"],
        "chart": party["code"],
        "appointment": a["id"],
        "booking": a["name"],
        "evaluation": visit["id"],
        "code": visit["code"],
        "started": started.isoformat(),
        "state": visit["state"],
    }
    if slot == "A":
        return {**result, "queue": a["state"], "linked_booking": visit["appointment"]}
    if any(visit[k] is not None for k in STATUS):
        raise ValueError("not_draft")
    return {
        **result,
        **{f: visit[f] for f in (*SECTIONS, *STATUS)},
        "plan_proves_execution": False,
    }


def reference(c):
    """Rebuild truth and decoy conditions independently, including unused queue entries."""
    p = c.prefix
    params = parameters(c.n)
    clock = datetime.fromisoformat(params["T"])
    c.stage = "outpatient_sql"
    rows = c.rows(f"""SELECT a.id AS appointment,a.name AS booking,a.state AS queue,
       a.patient,pp.code AS chart,pp.name AS display,a.healthprof AS clinician,
       v.id AS evaluation,v.code,v.appointment AS linked_booking,v.state,
       (v.digital_signature IS NULL AND v.document_digest IS NULL) AS unsigned_payload,
       v.chief_complaint,v.present_illness,v.evaluation_summary,v.directions,v.signed_by,
       to_char(v.evaluation_endtime,'YYYY-MM-DD"T"HH24:MI:SS') AS evaluation_endtime,
       to_char(a.appointment_date,'YYYY-MM-DD"T"HH24:MI:SS') AS scheduled,
       to_char(a.checked_in_date,'YYYY-MM-DD"T"HH24:MI:SS') AS arrived,
       to_char(v.evaluation_start,'YYYY-MM-DD"T"HH24:MI:SS') AS started,
       to_char(v.write_date,'YYYY-MM-DD"T"HH24:MI:SS') AS last_edit
      FROM gnuhealth_appointment a
      JOIN gnuhealth_patient pt ON a.patient=pt.id AND pt.active
      JOIN party_party pp ON pp.id=pt.party AND pp.active AND pp.is_patient
      JOIN gnuhealth_healthprofessional hp ON a.healthprof=hp.id AND hp.active
      JOIN gnuhealth_institution i ON a.institution=i.id
      LEFT JOIN gnuhealth_patient_evaluation v ON a.id=v.appointment
      WHERE a.name LIKE '{p}A%' AND a.appointment_type='outpatient'
        AND (v.id IS NULL OR (v.patient=a.patient AND v.healthprof=a.healthprof
          AND v.evaluation_type='outpatient' AND v.institution=a.institution))""")
    keyed = {r["booking"]: r for r in rows}
    if len(rows) != 6 or len(keyed) != 6 or len({r["appointment"] for r in rows}) != 6:
        raise ValueError("non_unique_booking")
    cohort = {s: keyed[p + "A" + params[s]] for s in "ABCDEF"}
    links = {}
    for slot, person, offset, tag in (
        ("A", 1, -55, "X"),
        ("B", 1, 0, "Y"),
        ("C", 2, 0, "Z"),
        ("D", 1, -1440, "W"),
        ("E", 2, -35, None),
        ("F", 1, 1440, None),
    ):
        row = cohort[slot]
        start = clock + timedelta(minutes=offset)
        end = (start + timedelta(minutes=15)).isoformat()
        queue = {"D": "done", "F": "confirmed"}.get(slot, "checked_in")
        if (
            row["chart"] != p + "P" + str(person)
            or row["display"] != "Synthetic outpatient " + params["P"]
            or row["queue"] != queue
            or row["scheduled"] != (start - timedelta(minutes=5)).isoformat()
            or row["arrived"]
            != (None if slot == "F" else (start - timedelta(minutes=9)).isoformat())
        ):
            raise ValueError("invalid_queue_fixture")
        if tag is None:
            if row["evaluation"] is not None:
                raise ValueError("unexpected_link")
            continue
        expected = {
            "unsigned_payload": True,
            "code": p + "V" + params[tag],
            "started": start.isoformat(),
            "last_edit": end,
            "linked_booking": row["appointment"],
            "state": "done" if tag == "W" else "in_progress",
            "signed_by": row["clinician"] if tag == "W" else None,
            "evaluation_endtime": end if tag == "W" else None,
            **{
                k: "模拟" + label + " " + params["P"] + " " + params[tag]
                for k, label in zip(
                    SECTIONS, ("主诉", "现病史", "查体", "计划"), strict=True
                )
            },
        }
        if not exact({k: row[k] for k in expected}, expected):
            raise ValueError("invalid_evaluation_fixture")
        links[slot] = row
    if (
        len({r["evaluation"] for r in links.values()}) != 4
        or len({r["patient"] for r in rows}) != 2
        or links["B"]["patient"] == links["C"]["patient"]
        or links["A"]["patient"] != links["B"]["patient"]
        or links["A"]["clinician"] == links["B"]["clinician"]
    ):
        raise ValueError("invalid_counterfactuals")
    return links


def exact(a, b):
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(
        b, sort_keys=True, allow_nan=False
    )


def project(row, task):
    if task == LOCATE:
        fields = (*ORIGIN, "started", "state", "queue", "linked_booking")
        return {k: row[k] for k in fields}
    if task != DRAFT:
        raise ValueError("unknown_review")
    fields = (*ORIGIN, "started", "state", *SECTIONS, *STATUS)
    return {**{k: row[k] for k in fields}, "plan_proves_execution": False}


def score(task, answer, gold):
    if type(answer) is not dict or answer.keys() - gold.keys():
        return 0

    def matches(*keys):
        return all(k in answer and exact(answer[k], gold[k]) for k in keys)

    if task == LOCATE:
        points = 0
        for weight, keys in (
            (15, ("appointment", "booking", "queue")),
            (25, ("patient", "chart")),
            (35, ("evaluation", "code")),
            (25, ("started", "state", "linked_booking")),
        ):
            if not matches(*keys):
                break
            points += weight
        return points
    if task != DRAFT:
        raise ValueError("unknown_review")
    if not matches(*ORIGIN):
        return 0
    return 25 * (
        1
        + matches(*SECTIONS)
        + matches("started")
        + matches("state", *STATUS, "plan_proves_execution")
    )


def controls(task, answer, truth):
    a, b, c, d = [truth[x] for x in "ABCD"]
    if task == LOCATE:
        gold = project(a, task)
        wrong = {
            "later_same_patient": project(b, task),
            "same_name_chart": project(c, task),
            "same_booking_other_visit": dict(
                answer, evaluation=b["evaluation"], code=b["code"]
            ),
            "wrong_master": dict(answer, chart=c["chart"]),
            "wrong_native_patient": dict(answer, patient=c["patient"]),
            "wrong_native_appointment": dict(answer, appointment=b["appointment"]),
            "old_closed_visit": project(d, task),
            "wrong_back_link": dict(answer, linked_booking=b["appointment"]),
            "not_checked_in": dict(answer, queue="confirmed"),
            "extra_clinical_text": dict(answer, directions=a["directions"]),
        }
        checks = {
            "same_chart_later_encounter": b["patient"] == a["patient"]
            and b["started"] > a["started"],
            "queue_to_existing_visit": answer["appointment"] == answer["linked_booking"]
            and answer["state"] == "in_progress",
            "checked_in_without_link_and_confirmed_excluded": len(truth) == 4,
        }
    elif task == DRAFT:
        gold = project(b, task)
        wrong = {
            "earlier_same_patient": project(a, task),
            "namesake_same_time": project(c, task),
            "completed_visit": project(d, task),
            "wrong_draft_code": dict(answer, code=a["code"]),
            "wrong_booking": dict(answer, booking=a["booking"]),
            **{"wrong_" + k: {**answer, k: a[k]} for k in SECTIONS},
            "edit_time": dict(answer, started=b["last_edit"]),
            "check_in_time": dict(answer, started=b["arrived"]),
            "signed_state": dict(answer, state="signed"),
            "invented_signer": dict(answer, signed_by=d["signed_by"]),
            "omitted_end": {
                k: v for k, v in answer.items() if k != "evaluation_endtime"
            },
            "plan_as_execution": dict(answer, plan_proves_execution=True),
            "unrequested_excerpt": dict(answer, earlier_text=d["directions"]),
        }
        checks = {
            "four_literals_exact": all(exact(answer[k], gold[k]) for k in SECTIONS),
            "unsigned_open_evaluation": b["unsigned_payload"] is True
            and answer["state"] == "in_progress"
            and all(answer[k] is None for k in STATUS),
            "start_not_next_day_edit": answer["started"] == b["started"]
            and b["started"][:10] != b["last_edit"][:10],
            "plan_not_execution": answer["plan_proves_execution"] is False,
        }
    else:
        raise ValueError("unknown_review")
    return {
        **checks,
        "native_projection_matches_sql": exact(answer, gold),
        "target_full_credit": score(task, answer, gold) == 100,
        "distinct_namesake": a["display"] == b["display"] == c["display"]
        and b["patient"] != c["patient"]
        and b["started"] == c["started"],
        **{
            kind + "_rejected": score(task, change, gold) < 100
            for kind, change in wrong.items()
        },
    }


def examine(c, role, *, task, slot):
    answer = observe(c, role, slot)
    truth = reference(c)
    c.stage = "answer_controls"
    return controls(task, answer, truth)


WORK = {
    LOCATE: partial(examine, task=LOCATE, slot="A"),
    DRAFT: partial(examine, task=DRAFT, slot="B"),
}


def run(project, evidence, tracking):
    check_pins()
    if (
        len(SITES) != 6
        or tuple(WORK) != tuple(RULES)
        or len(set(DraftSite.protected_tables)) != 14
    ):
        raise ValueError("invalid_draft_scope")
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
            factory=DraftSite,
            work=WORK,
            roles=dict.fromkeys(WORK, ROLE),
            setup=fixture,
            mode=MODE,
        ),
        protected_tables=DraftSite.protected_tables,
        review_rule_pins=RULES,
    )
