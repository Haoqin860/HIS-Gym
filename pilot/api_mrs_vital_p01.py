"""One derived Ozone outpatient scenario, kept distinct from the four original cards."""

import sys

from . import api_mrs_link as launch
from . import api_mrs_vital as original
from . import mrs_vital_p01_worker as worker

ROLE, KIND = original.ROLE, original.KIND
TASK, RULE = original.TASK, original.RULE
MODE = "api_mrs_vital_p01"
VERSION, SITES = worker.VERSION, (worker.SITE,)
STAGES = (*launch.STAGES[:6], *worker.STAGES, "verification")
SETUP = {
    "synthetic_setup": True,
    "source": "derived_on_local_g02_outpatient_template",
    "original_g06_card": False,
    "service_role_provisioned": True,
    "scope": "given_visit_and_utc_minute",
    "unit_source": "fixed_concept_map_checked_against_native_sql",
    "groups": ["target", "same_visit_next_measurement", "same_name_same_minute"],
    "recorded_zero_control": "synthetic_scorer_only",
}
CHECKS = (
    set(original.review.controls(original.EXAMPLE, original.EXAMPLE))
    | worker.FIXTURE_CHECKS
    | worker.FOILS
)


def fixture_pin(site):
    launch.require(site in SITES)
    return launch.fixture_pin(site)


def evidence_pins(site):
    return {
        "fixture_sha256": fixture_pin(site),
        "input_sha256": launch.canonical(launch.PINS["sites"][site]),
        "derived_scenario_sha256": launch.canonical(worker.scenario()),
        "setup_sha256": launch.canonical(
            [VERSION, SETUP, worker.ROLE, worker.PRIVILEGES, worker.vital.CODES, RULE]
        ),
    }


def bind_task(source, assets, site, folder):
    launch.require(site in SITES)
    extra, mounts = launch.bind_task(source, assets, site, folder)
    launch.require(set(extra) == {"visit_template"})
    return {**extra, "scenario": VERSION}, {
        **mounts,
        "/native_role_worker.py": launch.ROOT / "mrs_vital_p01_worker.py",
        "/mrs_link_worker.py": launch.ROOT / "mrs_link_worker.py",
        "/mrs_vital_worker.py": launch.ROOT / "mrs_vital_worker.py",
        "/vital_review.py": launch.ROOT / "vital_review.py",
    }


def run(project, evidence, tracking):
    launch.require(
        worker.SITE not in original.SITES and len(set(STAGES)) == len(STAGES)
    )
    return launch.run(project, evidence, tracking, bank=sys.modules[__name__])
