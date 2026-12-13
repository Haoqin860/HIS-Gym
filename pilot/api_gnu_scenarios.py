"""Read five existing tasks across GNU Health sites without rerunning COM.

The admin fixture, identifiers and observer are private. They are not an agent.
"""

import json
import tempfile
import xmlrpc.client
from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path

from .api_audit import DATA, ROLES, WORKFLOWS, RPCFailure
from .api_gnu_sites import PINS, TABLES, SiteClone, check_pins, stamp, write
from .gnuhealth import GNUHealthError

VERSION = "gnu-scenarios-v1"
MODE = "api_gnu_scenarios"
SITES = tuple(PINS)[1:]
ACTORS = tuple(dict.fromkeys(WORKFLOWS.values()))


def fixture(n):
    if type(n) is not int or n not in range(2, 7):
        raise ValueError("profile")
    return (
        (DATA / "gnu-scenario-inputs.sql")
        .read_text()
        .replace("@P@", f"HBQ{n}")
        .replace("@DAY@", str(10 + n))
        .replace("@ORDER@", str(545000 + 10 * n))
    )


class Scenario(SiteClone):
    logins = tuple(ROLES[r] for r in ACTORS)

    def __init__(self, project, work, site):
        if site not in SITES:
            raise ValueError("unexpected_site")
        super().__init__(project, work, site)
        self.prefix = f"HBQ{self.n}-"
        self.order = 545000 + 10 * self.n
        self.patients = ()
        self.unavailable = {}

    def prepare_fixture(self):
        self.stage = "prerequisites"
        names = ",".join("'" + s + "'" for s in self.logins)
        # Never provision a missing service role, product, doctor or test directory.
        ready = self._sql(f"""SELECT
           (SELECT count(DISTINCT login) FROM res_user WHERE active AND login IN ({names}))=4,
           (SELECT count(*) FROM gnuhealth_healthprofessional)>=2,
           (SELECT count(*) FROM gnuhealth_lab_test_type)>=2,
           EXISTS(SELECT 1 FROM gnuhealth_institution),
           NOT EXISTS(SELECT 1 FROM gnuhealth_du WHERE name IN ('{self.prefix}DW','{self.prefix}DW-DECOY')),
           NOT EXISTS(SELECT 1 FROM gnuhealth_patient_lab_test WHERE request IN ({self.order},{self.order + 1},{self.order + 2})),
           NOT EXISTS(SELECT 1 FROM gnuhealth_lab WHERE request_order IN ({self.order},{self.order + 1},{self.order + 2})),
           NOT EXISTS(SELECT 1 FROM party_party WHERE code LIKE '{self.prefix}%')""")
        for i, flag in enumerate(ready.split("|")):
            if flag != "t":
                self.stage = f"prerequisite_{i + 1}"
                raise RuntimeError("missing_prerequisite")
        if ready != "t|t|t|t|t|t|t|t":
            raise RuntimeError("shape")
        # Each item must be from the relevant native catalogue. A missing
        # directory entry blocks only the affected scenario in this site.
        for task, predicate, reason in (
            ("N03", "NOT is_vaccine", "active_non_vaccine_absent"),
            ("N04", "is_vaccine", "active_vaccine_absent"),
        ):
            present = self._sql(
                f"SELECT EXISTS (SELECT 1 FROM gnuhealth_medicament WHERE active AND {predicate})"
            )
            if present == "f":
                self.unavailable[task] = reason
            elif present != "t":
                raise RuntimeError("directory_readback")
        self.stage = "seed"
        self._sql(fixture(self.n))
        self.stage = "check_seed"
        bindings = self.rows(f"""SELECT b.code, a.id FROM gnuhealth_patient a JOIN party_party b ON b.id=a.party
            WHERE a.active AND b.active AND b.is_patient AND b.code LIKE '{self.prefix}P%' ORDER BY b.code""")
        if [r["code"] for r in bindings] != [
            self.prefix + "P" + str(i) for i in (1, 2, 3)
        ]:
            raise RuntimeError("patient_binding")
        self.patients = tuple(r["id"] for r in bindings)
        self.stage = "api_startup"


def appointment(c, role):
    patient, _, other = c.patients
    cols = [
        "patient",
        "healthprof",
        "appointment_date",
        "appointment_date_end",
        "state",
    ]
    rows = c.read(
        role, "gnuhealth.appointment", [["patient", "in", [patient, other]]], cols
    )
    start = datetime(2030, 2, 10 + c.n, 9)
    hits = [
        r
        for r in rows
        if r["patient"] == patient
        and r["state"] == "confirmed"
        and stamp(r["appointment_date"]) == start
    ]
    found = sorted((r["id"], r["healthprof"]) for r in hits)
    expected = c.rows(f"""SELECT a.id,a.healthprof FROM gnuhealth_appointment a WHERE a.patient={patient}
       AND a.state='confirmed' AND EXISTS(SELECT 1 FROM gnuhealth_appointment b
         WHERE b.patient=a.patient AND a.appointment_date=b.appointment_date AND b.state='confirmed'
           AND a.appointment_date_end=b.appointment_date_end AND b.healthprof<>a.healthprof) ORDER BY a.id""")
    return {
        "exact_patient_and_pair": len(hits) == 2
        and found == [(x["id"], x["healthprof"]) for x in expected],
        "distinct_professionals_same_interval": len({r["healthprof"] for r in hits})
        == 2
        and all(
            r["healthprof"]
            and stamp(r["appointment_date_end"]) == start + timedelta(minutes=30)
            for r in hits
        ),
        "separate_slot_cancellation_and_other_patient": len(rows) == 5
        and len({r["id"] for r in rows}) == 5
        and Counter(
            (r["patient"], r["state"], stamp(r["appointment_date"])) for r in rows
        )
        == Counter(
            {
                (patient, "confirmed", start): 2,
                (patient, "center_cancelled", start): 1,
                (patient, "confirmed", start + timedelta(hours=1)): 1,
                (other, "confirmed", start): 1,
            }
        ),
    }


def lab(c, role):
    patient, _, other = c.patients
    req = c.order
    items = c.read(
        role,
        "gnuhealth.patient.lab.test",
        [["request", "in", [req, req + 1, req + 2]]],
        ["patient_id", "request", "test_type", "state"],
    )
    results = c.read(
        role,
        "gnuhealth.lab",
        [["request_order", "in", [req, req + 1, req + 2]]],
        ["patient", "request_order", "test", "state"],
    )
    targets = [
        r
        for r in items
        if r["patient_id"] == patient and r["request"] == req and r["state"] != "cancel"
    ]
    linked = {
        (r["patient"], r["request_order"], r["test"])
        for r in results
        if r["state"] == "done"
    }
    missing = [
        (r["id"], r["test_type"])
        for r in targets
        if (patient, req, r["test_type"]) not in linked
    ]
    gold = c.rows(f"""SELECT i.id,i.test_type FROM gnuhealth_patient_lab_test i
         WHERE i.patient_id={patient} AND i.request={req} AND i.state<>'cancel' AND NOT EXISTS (
         SELECT 1 FROM gnuhealth_lab l WHERE l.patient=i.patient_id AND l.request_order=i.request
         AND l.test=i.test_type AND l.state='done')""")
    return {
        "two_original_items": len(targets)
        == len({r["test_type"] for r in targets})
        == 2
        and {r["state"] for r in targets} == {"tested", "ordered"}
        and all(
            (r["state"] == "tested") == ((patient, req, r["test_type"]) in linked)
            for r in targets
        ),
        "exact_missing_item_and_type": len(missing) == 1
        and missing == [(r["id"], r["test_type"]) for r in gold],
        "other_request_same_item_excluded": len(missing) == 1
        and (patient, req + 1, missing[0][1]) in linked
        and len(linked) == len(results) == 2
        and len(items) == len({r["id"] for r in items}) == 4
        and {
            (r["patient_id"], r["request"], r["test_type"], r["state"])
            for r in items
            if r["request"] != req
        }
        == {
            (patient, req + 1, missing[0][1], "tested"),
            (other, req + 2, missing[0][1], "ordered"),
        },
    }


def medication(c, role):
    patient, _, other = c.patients
    rows = c.read(
        role,
        "gnuhealth.patient.medication",
        [["patient", "in", [patient, other]]],
        [
            "patient",
            "medicament",
            "start_treatment",
            "end_treatment",
            "discontinued",
            "is_active",
        ],
    )
    active = [
        r
        for r in rows
        if r["patient"] == patient and r["is_active"] and not r["discontinued"]
    ]
    matches = sorted(
        (a["id"], b["id"], a["medicament"])
        for a in active
        for b in active
        if a["id"] < b["id"]
        and a["medicament"] == b["medicament"]
        and max(stamp(a["start_treatment"]), stamp(b["start_treatment"]))
        < min(stamp(a["end_treatment"]), stamp(b["end_treatment"]))
    )
    gold = c.rows(f"""SELECT a.id AS first,b.id AS second,a.medicament FROM gnuhealth_patient_medication a
        JOIN gnuhealth_patient_medication b ON a.patient=b.patient AND a.medicament=b.medicament
        WHERE a.patient={patient} AND a.id<b.id AND a.is_active AND b.is_active AND NOT a.discontinued AND NOT b.discontinued
        AND a.start_treatment < b.end_treatment AND b.start_treatment < a.end_treatment""")
    return {
        "exact_same_drug_overlap": len(matches) == 1
        and matches == [(r["first"], r["second"], r["medicament"]) for r in gold],
        "two_active_intervals": len(active) == 2
        and sorted(
            (stamp(r["start_treatment"]), stamp(r["end_treatment"])) for r in active
        )
        == [
            (datetime(2030, 2, 1), datetime(2030, 2, 16)),
            (datetime(2030, 2, 3), datetime(2030, 2, 18)),
        ],
        "stopped_and_other_patient_excluded": len(rows) == 4
        and len({r["medicament"] for r in rows}) == 1
        and sum(
            r["patient"] == patient
            and r["discontinued"] is True
            and r["is_active"] is False
            for r in rows
        )
        == 1
        and sum(r["patient"] == other and not r["discontinued"] for r in rows) == 1,
    }


def vaccination(c, role):
    lot = c.prefix + "BATCH-A"
    rows = c.read(
        role,
        "gnuhealth.vaccination",
        [["vaccine_lot", "in", [lot, c.prefix + "BATCH-B"]]],
        ["patient", "vaccine_lot", "state", "signed_by", "vaccine"],
    )
    observed = sorted(
        (r["id"], r["patient"], r["state"], r["signed_by"])
        for r in rows
        if r["vaccine_lot"] == lot
    )
    gold = c.rows(
        f"""SELECT v.id,v.patient,v.state,v.signed_by,v.vaccine FROM gnuhealth_vaccination v
            JOIN gnuhealth_medicament m ON v.vaccine=m.id
            WHERE v.vaccine_lot='{lot}' AND m.active AND m.is_vaccine ORDER BY v.id"""
    )
    return {
        "active_vaccine_from_native_directory": len(gold) == 2
        and len(rows) == 3
        and {r["vaccine"] for r in rows}
        == {gold[0]["vaccine"]}
        == {gold[1]["vaccine"]},
        "exact_batch_patients_and_signer_ids": len(observed) == 2
        and observed
        == [(r["id"], r["patient"], r["state"], r["signed_by"]) for r in gold],
        "signed_pending_distinct": {
            (patient, state, signer is not None)
            for _, patient, state, signer in observed
        }
        == {(c.patients[0], "done", True), (c.patients[1], "in_progress", False)},
        "neighbor_batch_excluded": len(rows) == 3
        and any(
            r["patient"] == c.patients[2]
            and r["vaccine_lot"] == c.prefix + "BATCH-B"
            and r["state"] == "done"
            and bool(r["signed_by"])
            for r in rows
        ),
    }


def household(c, role):
    name = c.prefix + "DW"
    units = c.read(
        role, "gnuhealth.du", [["name", "in", [name, name + "-DECOY"]]], ["name"]
    )
    by_name = {r["name"]: r["id"] for r in units}
    people = c.read(
        role,
        "party.party",
        [["du", "in", list(by_name.values())]],
        ["du", "active", "is_patient"],
    )
    members = {p["id"]: p["du"] for p in people if p["active"] and p["is_patient"]}
    records = c.read(
        role,
        "gnuhealth.patient",
        [["party", "in", list(members)]],
        ["party", "primary_care_doctor", "active"],
    )
    selected = sorted(
        (r["id"], r["party"], r["primary_care_doctor"])
        for r in records
        if r["active"] and members[r["party"]] == by_name[name]
    )
    gold = c.rows(f"""SELECT p.id,p.party,p.primary_care_doctor FROM gnuhealth_patient p
       JOIN party_party a ON a.id=p.party JOIN gnuhealth_du u ON a.du=u.id WHERE u.name='{name}'
       AND p.active AND a.active AND a.is_patient ORDER BY p.id""")
    return {
        "exact_household_key": len(units) == len(set(by_name.values())) == 2
        and set(by_name) == {name, name + "-DECOY"},
        "exact_members_and_doctors": len(selected) == 2
        and selected == [(r["id"], r["party"], r["primary_care_doctor"]) for r in gold],
        "one_unassigned": [pid for pid, _, doctor in selected if doctor is None]
        == [c.patients[1]],
        "other_household_excluded": len(members) == len(records) == 3
        and [
            r["id"] for r in records if members[r["party"]] == by_name[name + "-DECOY"]
        ]
        == [c.patients[2]],
    }


WORK = dict(
    zip(WORKFLOWS, (appointment, lab, medication, vaccination, household), strict=True)
)


class Measured:
    """Attach only numeric outcomes, never submitted values or reference data."""

    def __init__(self, checks, points, rule):
        if not points or any(type(v) is not int or not 0 <= v <= 100 for v in points.values()):
            raise ValueError("invalid_points")
        self.checks, self.points, self.rule = checks, points, rule


def attempt(c, site, task, check, baseline, *, roles=WORKFLOWS):
    if c.protected() != baseline:
        raise RuntimeError("untrusted_start")
    role = roles[task]
    record = {
        "task": task,
        "site": site,
        "role": role,
        "role_scope": "service",
        "native_actor_verified": False,
    }
    if task in c.unavailable:
        record.update(status="setup_unavailable", diagnostic=c.unavailable[task])
        print("API_AUDIT", json.dumps(record), flush=True)
        return record
    try:
        c.stage = "login_" + role
        if not c.session(role):
            raise RPCFailure("missing_actor")
        record["native_actor_verified"] = True
        c.stage = "read_" + task
        checks = check(c, role)
        if isinstance(checks, Measured):
            measured = checks
            checks = measured.checks
            record.update(handoff_points=measured.points, review_rule_sha256=measured.rule)
        if not checks or any(type(v) is not bool for v in checks.values()):
            raise RuntimeError("invalid_check_shape")
        record.update(
            status="api_pass" if all(checks.values()) else "api_mismatch",
            business_api=True,
            independent_sql=True,
            checks=checks,
        )
    except (
        RPCFailure,
        GNUHealthError,
        ValueError,
        TypeError,
        IndexError,
        KeyError,
        xmlrpc.client.Error,
        OSError,
    ) as exc:
        record.update(
            status="api_error",
            stage=c.stage,
            diagnostic=exc.category
            if isinstance(exc, RPCFailure)
            else type(exc).__name__,
        )
    intact = c.protected() == baseline
    record.setdefault("checks", {})["protected_scope_unchanged"] = intact
    if not intact:
        record["status"] = "api_mismatch"
    print("API_AUDIT", json.dumps(record), flush=True)
    if not intact:
        raise RuntimeError("changed_protection")
    return record


def one_site(
    project,
    evidence,
    site,
    *,
    factory=Scenario,
    work=WORK,
    roles=WORKFLOWS,
    setup=fixture,
    mode=MODE,
):
    with tempfile.TemporaryDirectory(prefix="hbg.", dir="/tmp") as scratch:
        c = factory(project, Path(scratch), site)
        try:
            c.reset()
            baseline = c.protected()
            rows = [
                attempt(c, site, k, fn, baseline, roles=roles) for k, fn in work.items()
            ]
        except Exception as exc:  # noqa: BLE001 - avoid leaking native error payloads
            print(
                "SITE_FAILURE",
                json.dumps(
                    {"site": site, "stage": c.stage, "error_type": type(exc).__name__}
                ),
                flush=True,
            )
            raise RuntimeError("site_verification_stopped") from None
        finally:
            c.close()
    if Path(scratch).exists():
        raise RuntimeError("scratch_not_removed")
    passed = sum(r["status"] == "api_pass" for r in rows)
    folder = evidence / site.rsplit("/", 1)[1]
    folder.mkdir(mode=0o700)
    digest = write(
        folder / "summary.json",
        {
            "mode": mode,
            "site": site,
            "fixture_sha256": c.expected_digest,
            "setup_sha256": sha256(setup(c.n).encode()).hexdigest(),
            **({"matched_input": c.matched_input} if hasattr(c, "matched_input") else {}),
            "cleanup": True,
            "receipt_count": len(rows),
            "api_passed": passed,
            "receipts": rows,
        },
    )
    print(
        "SITE_AUDIT",
        json.dumps(
            {
                "site": site,
                "verified_cold": True,
                "cleanup": True,
                "passed": passed,
                "summary_sha256": digest,
            }
        ),
        flush=True,
    )
    return rows


def run(project, evidence, tracking):
    check_pins()
    if (
        len(SITES) != 5
        or tuple(WORK) != ("N01", "N02", "N03", "N04", "N05")
        or len(ACTORS) != 4
    ):
        raise ValueError("invalid_grid")
    return run_grid(
        project,
        evidence,
        tracking,
        sites=SITES,
        tasks=WORK,
        version=VERSION,
        mode=MODE,
        execute=one_site,
        protected_tables=TABLES,
    )


def run_grid(
    project,
    evidence,
    tracking,
    *,
    sites,
    tasks,
    version,
    mode,
    execute,
    protected_tables,
    review_rule_pins=None,
    repeat_totals_at_export=True,
):
    if review_rule_pins is not None and set(review_rule_pins) != set(tasks):
        raise ValueError("review_rule_scope")
    completion = {5: "all_five", 6: "all_six"}[len(sites)]
    expected = len(tasks) * len(sites)
    tracking(
        phase="preflight", step=1, of=1, unit="grid", m={"planned_cells": expected}
    )
    print(
        "SITE_CONFIG",
        json.dumps(
            {
                "version": version,
                "tasks": list(tasks),
                "sites": len(sites),
                "read_only": True,
                "least_privilege_validated": False,
                "gui": False,
                "synthetic_setup": True,
                "protected_tables_per_task": len(protected_tables),
                **({"review_rule_sha256": review_rule_pins} if review_rule_pins else {}),
            }
        ),
        flush=True,
    )
    tracking(phase="eval", step=0, of=len(sites), unit="sites")
    rows = []
    for n, site in enumerate(sites, 1):
        batch = execute(project, evidence, site)
        if [row["task"] for row in batch] != list(tasks) or any(
            row["site"] != site for row in batch
        ):
            raise RuntimeError("grid_mismatch")
        rows.extend(batch)
        counts = Counter(x["task"] for x in rows if x["status"] == "api_pass")
        metrics = {"checked": len(rows), "api_passed": sum(counts.values())}
        tracking(phase="eval", step=n, of=len(sites), unit="sites", m=metrics)
    summary = dict(
        **metrics,
        **{completion: sum(n == len(sites) for n in counts.values())},
        sites=len(sites),
        per_task=dict(counts),
        mode=mode,
        all_clean=True,
    )
    write(evidence / "summary.json", dict(**summary, receipts=rows))
    print("SITE_SUMMARY", json.dumps(summary), flush=True)
    tracking(
        phase="export",
        step=1,
        of=1,
        unit="summary",
        m={**(metrics if repeat_totals_at_export else {}), completion: summary[completion]},
    )
    return 0 if len(rows) == sum(counts.values()) == expected else 1
