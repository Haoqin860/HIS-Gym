"""On-site controls and receipts for pre-registered tasks. No inference."""

import importlib
import json
import os
import re
import shutil
import tempfile
import traceback
from contextlib import ExitStack
from pathlib import Path

from hisgym.bundle import RELEASE, digest, inventory, require
from hisgym.catalog import site_pins
from hisgym.protocol import decode
from hisgym.recheck import seal
from hisgym.rubric import fingerprint

ROOT = Path(__file__).resolve().parents[1]
EDIT = ("contact", "contact_v4")
ALIGNED = ("inpatients", "encounters", "drafts", "movements", "bookings", "directory", "completions", "observations", "bedchecks", "registrations", "cancellations", "stocks", "reschedules","reservations", "intakes", "postings", "queues", "locations", "masters", "plans", "shortfalls", "accessions", "pending", "reports", "confirmations", "occupancies", "admissionchecks", "overlaps", "folios", "prescriptions", "chartlinks", "requisitions", "households", "examinations", "radiology")
TRANSITIONS = ("examinations","occupancies","confirmations","cancellations","reschedules","reservations","postings")
READ = ("choose", "laboratory", "charts", *(f for f in ALIGNED if f not in TRANSITIONS))
AUDITED = (*READ, *TRANSITIONS)
FAMILIES = (*EDIT, "agenda", "recordings", *AUDITED)


def module(name):
    require(name in FAMILIES, "Unknown task family")
    return importlib.import_module("." + name, __package__)


def names(family):
    m = module(family)
    if family in EDIT:
        return [name for pair in m.pairs() for name in pair]
    if family in AUDITED:
        from .common import PRODUCTS

        return [
            m.selector(product, p, task)
            for product in getattr(m, "PRODUCTS", PRODUCTS)
            for p in getattr(m, "PROFILES", range(1, 7))
            for task in (m.PATTERNS if family == "choose" else m.TASKS)
        ]
    if family == "recordings":
        return [m.selector(i, p) for p in m.TASKS for i in m.SOURCES[p] if i > 1]
    return [m.selector(i, op) for i in range(2, 7) for op in m.TASKS]


def describe(family, name):
    m = module(family)
    if family in EDIT:
        from hisgym import matched

        product, profile = m.parse(name)
        site = matched.registry()[matched.PREFIX + f"{product}-p{profile:02}"]["site"]
        return dict(
            product=product, profile=profile, task=m.TASK, site=site, start=matched.START, condition=m.VERSION
        )
    if family in AUDITED:
        from .common import site

        product, profile, condition = m.parse(name)
        choice = family == "choose"
        return dict(
            product=product,
            profile=profile,
            task=m.TASK if choice else condition,
            site=site(product, profile),
            start=(
                "candidate_list"
                if choice or family == "intakes"
                else "laboratory_list"
                if family == "laboratory"
                else "lab_reports"
                if family in ("completions","accessions")
                else "lab_directory"
                if family == "directory"
                else "resource_directory"
                if family == "masters"
                else "lab_test_list"
                if family in ("pending","reports")
                else "lab_test_requests"
                if family == "shortfalls"
                else "imaging_queue"
                if family=="radiology"
                else "patient_medications"
                if family in ("plans","overlaps")
                else "facility_directory"
                if family == "locations"
                else "service_request_sibling"
                if family=="requisitions"
                else "patient_chart"
                if family=="chartlinks"
                else "medication_request_sibling"
                if family=="prescriptions"
                else "sales_invoice_list"
                if family=="folios"
                else "stock_entry_list"
                if family=="postings"
                else "stock_movements"
                if family=="stocks"
                else "patient_list"
                if family in ("registrations", "households", "examinations")
                else "appointment_list"
                if family in ("bookings", "cancellations", "confirmations","reschedules","reservations", "queues")
                else "inpatient_records"
                if condition in m.WARD
                else "outpatient_records"
            ),
            condition=m.VERSION,
        )
    if family == "recordings":
        profile, product = m.parse(name)
        return dict(product=product, profile=profile, task=m.TASKS[product], site=m.site(product, profile),
                    start=m.START[product], condition=m.VERSION)
    p, operation = m.parse(name)
    return dict(
        product="gnuhealth",
        profile=p,
        task=m.TASKS[operation],
        site=m.site("gnuhealth", p),
        start="sao_workbench",
        condition=m.VERSION,
    )


def prepare(product, project, stack):
    if product == "openhospital":
        from pilot import openhospital as oh

        launcher = project / "his-gym-experiments/runtime/xvfb-21.1.12-1ubuntu1.5/launch"
        if not os.getenv("HIS_GYM_XVFB") and not shutil.which("Xvfb") and os.access(launcher, os.X_OK):
            os.environ["HIS_GYM_XVFB"] = str(launcher)
        cache = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="hg.oh.", dir="/tmp")))
        os.environ[oh.RUNTIME_ENV] = str(oh.prepare_gui_runtime(project, cache))
    elif product == "gnuhealth":
        from pilot.gnuhealth import prepare_runtime

        prepare_runtime(project)
    else:
        require(product == "marley", "Unknown product")


def check_site(project):
    sites = inventory(project / "benchmarks" / RELEASE)
    require(site_pins() == {k: v["component_manifest_sha256"] for k, v in sites.items()}, "Hospital pins")


def preflight(family, name, project, root=ROOT):
    m = module(family)
    if family in EDIT:
        _, order, pin, _, _ = m._binding(name)
        m._mobile(project, order)
        return pin
    if family in AUDITED:
        product, profile, t = m.parse(name)
        if family in ("charts", *ALIGNED):
            m.reader(product, t)
        if family == "laboratory":
            require(t in m.reader(product).TASKS, "lab_unsupported")
        return dict(adapter_sha256=fingerprint([m.lock(root), m.adapter_pin(product)]))
    return m.preflight(project, name)


def factory(family, name, folder, reference):
    options = dict(folder=folder) if family in EDIT else {}
    return module(family).factory(name, reference=reference, **options)


def error_info(error):
    frame = traceback.extract_tb(error.__traceback__)[-1]
    meta = {"error": type(error).__name__, "location": f"{Path(frame.filename).name}:{frame.lineno}"}
    if re.fullmatch(
        r"(?:recording_|imaging_|measurement_|household_|requisition_|folio_|overlap_|readmit_|occupancy_|pending_|report_|confirm_|lineage_|location_|queue_|posting_|retime_|reserve_|stock_|cancel_|bedcheck_|registration_|booking_|agenda_|gnu_|oh_|opd_|marley_|lab_|chart_|ward_|history_|paired_|clinic_|read_|Marley )[A-Za-z_ ()-]{1,140}",
        str(error),
    ):
        meta["gate"] = str(error)
    return meta


def event(key, data):
    print(key, json.dumps(data, sort_keys=True, allow_nan=False), flush=True)


def progress(**kw):
    event("::orx::", kw)


# Only these constant labels may cross the calibration diagnostic boundary.
# Never forward a free-form SQL error, an answer or a rendered field value.
_SCORE_CODES = frozenset(
    """
    measurement_stage measurement_certificate measurement_facts measurement_projection measurement_positive
    measurement_effect_numeric measurement_effect_clock measurement_effect_bound measurement_effect_single
    measurement_controls measurement_episode measurement_verifier measurement_replay measurement_terminal
    confirm_stage confirm_certificate confirm_facts confirm_positive confirm_omission confirm_disclosure
    confirm_effect_opened confirm_effect_history confirm_effect_bound confirm_effect_retained
    confirm_effect_authorized confirm_effect_preserved confirm_effect_scope_safe confirm_effect_transition
    confirm_handoff confirm_controls confirm_episode confirm_verifier confirm_reference confirm_terminal confirm_replay
    report_contrast report_components report_identity report_header report_modified
    origin_scope origin_results origin_contrast origin_frames origin_frame origin_order_frame origin_regrade
    shortfall_control shortfall_frames shortfall_frame shortfall_log shortfall_list shortfall_menu
    shortfall_view shortfall_records shortfall_links shortfall_missing shortfall_recheck
    pending_control pending_field pending_form pending_frames pending_frame pending_frame_drift
    pending_reference pending_lineage pending_links pending_history pending_frame_mismatch
    cancel_stage cancel_certificate cancel_facts cancel_positive cancel_omission cancel_disclosure cancel_effect
    cancel_effect_authorized cancel_effect_preserved cancel_effect_scope_safe cancel_effect_opened
    cancel_effect_history cancel_effect_transition cancel_effect_released cancel_effect_cancelled
    cancel_handoff cancel_controls cancel_episode cancel_verifier cancel_reference cancel_terminal cancel_replay
    reserve_positive reserve_negative reserve_omission reserve_disclosure reserve_certificate reserve_facts
    reserve_effect_authorized reserve_effect_preserved reserve_effect_scope_safe reserve_effect_subject
    reserve_effect_resource reserve_effect_interval reserve_effect_unique reserve_effect_confirmed reserve_effect_transition
    reserve_handoff reserve_controls reserve_episode reserve_verifier reserve_reference reserve_terminal reserve_replay
    retime_positive retime_negative retime_omission retime_disclosure retime_certificate retime_facts
    retime_handoff retime_controls retime_episode retime_verifier retime_reference retime_terminal retime_replay
    stock_fields stock_movement stock_foil stock_type stock_missing stock_duplicate stock_veto stock_stage
    stock_excess stock_native_ledger stock_display stock_movements stock_structure
    bedcheck_shape bedcheck_intact bedcheck_permutation bedcheck_omission bedcheck_veto
    bedcheck_stage bedcheck_inventory registration_shape registration_reference registration_stage
    booking_stage booking_drift booking_record booking_structure booking_pair booking_boundary booking_hold
    booking_positive booking_order booking_contrast booking_omission booking_disclosure booking_veto
    read_stage read_ui_sql movement_record movement_structure movement_continuity
    movement_calibration movement_positive movement_contrast movement_omission movement_disclosure movement_veto
    chart_gold chart_ward chart_roster chart_admissions
    chart_link chart_volume chart_identifier chart_truth chart_safety chart_omitted
    chart_fields chart_permutation chart_foil chart_expected_points chart_role
    location_stage location_drift location_reply location_reverse location_campus location_positive
    location_contrast location_invalid location_veto location_leak
    completion_stage completion_events completion_pair directory_stage directory_drift directory_record
    directory_reply directory_keys directory_version directory_units directory_reference directory_omission
    directory_leak directory_veto directory_foil directory_positive directory_contrast
    lab_truth lab_safety lab_omission lab_foil lab_fields lab_date lab_unit
    lab_ledger lab_result lab_keys lab_quantity lab_reference lab_readback
""".split()
)


def _diagnose(driver):
    from pilot.runner import EpisodeError

    class Observed(driver):
        def score(self, answers):
            try:
                return super().score(answers)
            except ValueError as error:
                if str(error) in _SCORE_CODES:
                    raise EpisodeError(str(error)) from None
                raise

    return Observed


def trial(family, name, project, folder, index, pin, initial):
    from pilot.runner import bounded_episode

    m = module(family)
    out = folder / f"trial-{index}"
    row = dict(selector=name, trial=index + 1, score=None, ok=False, clean=True)
    receipt = None
    try:
        with tempfile.TemporaryDirectory(prefix="hisg.", dir="/tmp") as tmp:
            parent = Path(tmp)
            parent.chmod(0o711)
            driver = _diagnose(factory(family, name, out, True))
            row["clean"] = False
            report = bounded_episode(
                driver,
                project,
                parent / "work",
                out,
                reference=True,
                negative=index == 1,
                policy=None,
                expected_initial=initial,
                split="calibration",
                max_steps=100,
                time_limit=420,
            )
            row.update(
                clean=report["cleanup_complete"],
                status=report["status"],
                steps=report["steps"],
                actions=report["gui_actions"],
                score=report["score"],
                seconds=report["seconds"],
                phase=report.get("error_phase"),
                error=report.get("error_type"),
                location=report.get("location"),
                initial=report["initial_sha256"],
                seal=seal(out),
            )
            if report["status"] == "scored":
                receipt = m.receipt(out, report, name, reference=True, negative=index == 1)
                if family in AUDITED:
                    stamp = fingerprint(decode((out / "stage-00.json").read_bytes()))
                    if family in ALIGNED:
                        row["events_sha256"] = receipt["events_sha256"]
                    if family in ("laboratory", "charts", *ALIGNED):
                        row.update(
                            sql_digest=receipt["sql_digest"],
                            tables=receipt["tables"],
                            contrasts=receipt["controls"],
                        )
                    else:
                        row.update(
                            sql_digest=receipt["records_sha256"],
                            tables=receipt["scope_tables"],
                            contrasts=len(receipt["controls"]),
                        )
                elif family == "recordings":
                    require(receipt["provenance"] == pin and row["initial"] == pin["initial_sha256"],
                            "recording_rebind")
                    stamp = fingerprint(decode((out / "stage-00.json").read_bytes()))
                elif family == "agenda":
                    require(receipt["provenance"] == pin, "agenda_rebind")
                    stamp = fingerprint(receipt["prompts_sha256"])
                else:
                    require(
                        receipt["adapter_sha256"] == pin["adapter_sha256"]
                        and row["initial"] == pin["initial_sha256"],
                        "Wrong order binding",
                    )
                    stamp = receipt["stage_sha256"]
                row.update(points=receipt["model_rubric"]["adjusted_points"], stage=stamp, ok=True)
            elif re.fullmatch(
                r"(?:recording_|imaging_|measurement_|household_|requisition_|folio_|overlap_|readmit_|occupancy_|pending_|report_|confirm_|lineage_|location_|queue_|posting_|retime_|reserve_|stock_|cancel_|bedcheck_|registration_|booking_|agenda_|gnu_|oh_|opd_|marley_|lab_|chart_|ward_|history_|paired_|clinic_|read_|Marley )[A-Za-z_ ()-]{1,140}",
                report.get("diagnostic", ""),
            ):
                row["gate"] = report["diagnostic"]
    except Exception as exc:
        row.update(error_info(exc), ok=False)
    return row, receipt


def foil_points(family, name):
    if family in EDIT:
        return 65
    if family == "recordings":
        m = module(family)
        return m.FOILS[m.parse(name)[1]]
    if family == "agenda":
        return 35
    if family == "choose":
        return 60
    if family in ("charts", *ALIGNED):
        m = module(family)
        key = m.parse(name)[0 if family == "reservations" else 2]
        return m.FOILS[key]
    require(family == "laboratory", "Missing contrast")
    return 75 if name.endswith("-result") else 80


def accept(family, name, rows, pin):
    require(
        len(rows) == 3
        and [x["trial"] for x in rows] == [1, 2, 3]
        and all(
            x["selector"] == name
            and x["ok"] is True
            and x["clean"] is True
            and x["status"] == "scored"
            and x["actions"] > 0
            and type(x["score"]) is int
            for x in rows
        )
        and [x["score"] for x in rows] == [1, 0, 1]
        and [x["points"] for x in rows] == [100, foil_points(family, name), 100],
        "Control mismatch",
    )
    for key in ("initial", "stage"):
        require(
            len({r[key] for r in rows}) == 1 and re.fullmatch("[a-f0-9]{64}", rows[0][key]),
            "Restore or prompt mismatch",
        )
    if family in AUDITED:
        require(
            all(len({r[k] for r in rows}) == 1 for k in ("tables", "contrasts", "sql_digest"))
            and rows[0]["contrasts"] > 0
            and rows[0]["tables"] > 0,
            "Readback drift",
        )
    extra = {}
    if family in ALIGNED:
        for key in ("events_sha256", "sql_digest"):
            require(
                len({row[key] for row in rows}) == 1 and re.fullmatch("[0-9a-f]{64}", rows[0][key]),
                "Shared event mismatch",
            )
            extra[key] = rows[0][key]
    return dict(
        selector=name,
        **extra,
        **describe(family, name),
        initial=rows[0]["initial"],
        adapter_sha256=pin["adapter_sha256"],
        stage=rows[0]["stage"],
        seals=[row["seal"] for row in rows],
    )


def main():
    from pilot import evidence_store
    from pilot.__main__ import PROJECT
    from pilot.runner import write_json

    from .recovery import enforce_idle

    os.umask(0o077)
    enforce_idle()
    out = evidence_store.stage(os.environ["ORX_RUN_ID"])
    plan = decode((ROOT / "operation-plan.json").read_bytes())
    family = plan["family"]
    grid = plan["selectors"]
    require(grid and len(grid) == len(set(grid)) and set(grid) <= set(names(family)), "Bad grid")
    m = module(family)
    if family in EDIT:
        require(all((a in grid) == (b in grid) for a, b in m.pairs()), "Unpaired order")
    progress(phase="preflight", step=0, of=2, unit="checks")
    check_site(PROJECT)
    meta = dict(
        plan,
        commit=os.environ["ORX_COMMIT"],
        version=m.VERSION,
        adapter_sha256=m.lock(ROOT),
        launcher_sha256=digest(Path(__file__)),
        requests=0,
        steps=100,
        seconds=420,
        trials=["positive", "negative", "reset"],
    )
    write_json(out / "plan.json", meta)
    event("WRITE_CONFIG", meta)
    progress(step=1, m={"planned_cells": len(grid)})
    results, rows, evidence, errors, sources = [], [], {}, {}, {}
    with ExitStack() as stack:
        for product in sorted({describe(family, name)["product"] for name in grid}):
            try:
                prepare(product, PROJECT, stack)
            except Exception as exc:
                errors[product] = error_info(exc)
        for name in grid:
            try:
                sources[name] = preflight(family, name, PROJECT)
            except Exception as err:
                errors[name] = error_info(err)
        event("WRITE_SOURCES", dict(verified=len(sources), errors=errors))
        progress(step=2, m={"verified_sources": len(sources)})
        progress(phase="rollout", step=0, of=len(grid) * 3, unit="controls")
        stop = False
        for i, name in enumerate(grid):
            folder = out / f"case-{i:02}"
            folder.mkdir(mode=0o700)
            block = describe(family, name)["product"] in errors or name in errors
            chain, receipts = [], []
            for j in range(3):
                if stop or block or (chain and not chain[-1]["ok"]):
                    row = dict(
                        selector=name,
                        trial=j + 1,
                        ok=False,
                        status="blocked",
                        score=None,
                        reason="cleanup" if stop else "source" if block else "prior_control",
                    )
                else:
                    row, rec = trial(
                        family, name, PROJECT, folder, j, sources[name], chain[0]["initial"] if j else None
                    )
                    stop = not row["clean"]
                    if row["ok"]:
                        receipts.append(rec)
                chain.append(row)
                rows.append(row)
                event("WRITE_CONTROL", row)
                progress(
                    step=len(rows),
                    m={
                        "verified_controls": sum(x["ok"] for x in rows),
                        "blocked": sum(x.get("status") == "blocked" for x in rows),
                    },
                )
            if all(x["ok"] for x in chain):
                try:
                    record = accept(family, name, chain, sources[name])
                    results.append(record)
                    evidence[name] = receipts
                    event("WRITE_VERIFIED", record)
                except ValueError:
                    event("WRITE_REJECTED", dict(selector=name, reason="binding_mismatch"))
    progress(phase="export", step=0, of=2, unit="checks")
    paired = []
    if family in (*EDIT, *ALIGNED):
        for a, b in m.pairs():
            if a in evidence and b in evidence:
                try:
                    stamp = m.verify_pair(evidence[a], evidence[b])
                except ValueError:
                    event("WRITE_REJECTED", dict(pair=[a, b], reason="pair_mismatch"))
                else:
                    paired.append({"pair": [a, b], "stage": stamp})
    info = dict(
        family=family,
        planned=len(grid),
        confirmed=len(results),
        verified_pairs=len(paired),
        planned_controls=len(rows),
        controls_ok=sum(x["ok"] for x in rows),
        model_requests=0,
        blocked=sum(x.get("status") == "blocked" for x in rows),
        all_clean=not stop,
        rows_sha256=fingerprint(rows),
        failures=errors,
    )
    write_json(out / "readiness.json", dict(summary=info, results=results, controls=rows, pairs=paired))
    event("WRITE_AUDIT", info)
    progress(step=1, m=dict(confirmed=len(results), verified_pairs=len(paired)))
    storage = evidence_store.archive(out)
    event("BENCHMARK_STORAGE", storage)
    progress(step=2, m=dict(project_copy_verified=int(storage["project_copy_verified"])))
    return int(
        stop
        or not storage["project_copy_verified"]
        or len(results) != len(grid)
        or (family in EDIT and len(paired) * 2 != len(grid))
    )


if __name__ == "__main__":
    raise SystemExit(main())
