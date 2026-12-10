"""Replay the frozen original chart export through the native endpoint."""

from importlib import import_module
from pathlib import Path
import sys

from . import api_openhis as core

SOURCE = {"OH-COM-11-04": "UT-0C45F03F662A"}
READS_SHA = "d3ce8a866eff339a7d0e6aa1a90aefb2fcd071c787d7476d4c67d3e5ec1b3d7a"
ROLES_SHA = "6c3c42766bf85efe752dd7429096bbeb639aef5a6724117365dc0e3d0355d20a"
PARSER_SHA = "65b9b207de3b64a7a44582dddb2a69580487e4d87cea73e42b83f5ca127666b3"


def verify_episode(reads, clone, card, task, passwords, native_error):
    receipt = {"task": task, "role": card["api_workflow"]["steps"][-1]["role"]}
    try:
        case, patient, encounter = (int(card["fixture"][k]) for k in ("case_id", "patient_id", "encounter_id"))
        archived = clone.sql("baseline", f"SELECT COUNT(*) FROM mrms_case_record WHERE id={case} "
                             f"AND patient_id={patient} AND encounter_id={encounter} "
                             "AND status_code='ARCHIVED' AND NOT is_deleted") == "1"
        if not archived:
            return receipt | {"status": "api_error", "diagnostic": "archived_source_case_not_bound"}
        roles = {account: {"credentials": [password]} for account, password in passwords.items()}
        native = reads.sample(clone, "baseline", card, "11-04", roles, False)
        checks = {
            "original_case_is_archived_patient_encounter_and_chart_match": archived
                and native["independent_sql_fixture_matches"] is True,
            "native_one_page_pdf_contains_bound_chart_number": native["source_goal_and_observation_match"] is True,
            "case_and_homepage_unchanged_across_all_rows": native["all_rows_in_evaluated_business_tables_preserved"] is True,
        }
        return receipt | {"status": "api_pass" if all(checks.values()) else "api_mismatch",
                          "business_api": True, "independent_sql": True, "checks": checks,
                          "archived_pdf_parser_sha256": PARSER_SHA}
    except (native_error, OSError, ValueError, KeyError, TypeError) as exc:
        return receipt | {"status": "api_error", "diagnostic": type(exc).__name__}


def run(project: Path, evidence, emit):
    runners = project / "benchmarks" / core.RELEASE / "dx" / "runners"
    core.sealed(runners / "replay_openhis_reads.py", READS_SHA)
    core.sealed(runners / "check_postgres_roles.py", ROLES_SHA)
    core.runner(project)
    parser = project / "his-gym-experiments" / "runtime" / f"pdf-parser-{PARSER_SHA}.zip"
    core.sealed(parser, PARSER_SHA)
    sys.path[:0] = [str(runners), str(parser)]
    try:
        pdf = import_module("pypdf")
        if not pdf.__file__.startswith(str(parser) + "/"):
            raise core.AuditFailure("pinned_pdf_parser_not_selected")
        reads = import_module("replay_openhis_reads")
    finally:
        del sys.path[:2]

    def evaluate(clone, card, task, passwords, native_error):
        return verify_episode(reads, clone, card, task, passwords, native_error)

    return core.run(project, evidence, emit, SOURCE, evaluate, "api_openhis_archive")
