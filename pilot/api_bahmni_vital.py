"""Five derived Bahmni handoffs. The historical P03 original is outside this batch."""

import sys

from . import api_mrs_link as launch
from . import api_mrs_vital_p01 as outpatient
from . import mrs_bahmni_vital_worker as worker

MODE = "api_bahmni_vital"
TASK, RULE, ROLE, KIND = (
    outpatient.TASK,
    outpatient.RULE,
    outpatient.ROLE,
    outpatient.KIND,
)
VERSION, SITES, STAGES = worker.VERSION, worker.SITES, outpatient.STAGES
SETUP = {
    **outpatient.SETUP,
    "encounter_type": "Consultation",
    "temperature_scale": "F",
}
HANDOFF_POINTS = {
    "target": 100,
    "adjacent_group": 0,
    "namesake_group": 0,
    "adjacent_pressures": 25,
    "namesake_pressures": 25,
}
CHECKS = (outpatient.CHECKS - {"equivalent_celsius_accepted"}) | {
    "equivalent_fahrenheit_accepted"
}


def fixture_pin(site):
    launch.require(site in SITES)
    return launch.fixture_pin(site)


def evidence_pins(site):
    active = worker.profile(site)
    return {
        "fixture_sha256": fixture_pin(site),
        "input_sha256": launch.canonical(launch.PINS["sites"][site]),
        "derived_scenario_sha256": launch.canonical(worker.shared.scenario(active)),
        "setup_sha256": launch.canonical(
            [VERSION, SETUP, worker.ROLE, worker.PRIVILEGES, worker.CODES, RULE]
        ),
    }


def bind_task(source, assets, site, folder):
    launch.require(site in SITES)
    extra, mounts = launch.bind_task(source, assets, site, folder)
    launch.require(set(extra) == {"visit_template"})
    return {**extra, "scenario": VERSION}, {
        **mounts,
        "/native_role_worker.py": launch.ROOT / "mrs_bahmni_vital_worker.py",
        **{
            "/" + name: launch.ROOT / name
            for name in (
                "mrs_vital_p01_worker.py",
                "mrs_link_worker.py",
                "mrs_vital_worker.py",
                "vital_review.py",
            )
        },
    }


def run(project, evidence, tracking):
    launch.require(
        len(SITES) == 5
        and "H30-BAHMNI-P03" not in SITES
        and len(set(STAGES)) == len(STAGES)
        and len({evidence_pins(s)["derived_scenario_sha256"] for s in SITES})
        == len(SITES)
    )
    return launch.run(project, evidence, tracking, bank=sys.modules[__name__])
