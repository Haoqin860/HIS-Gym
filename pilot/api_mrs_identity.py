"""S017. One original objective on an isolated Ozone synthetic legacy cohort."""

import sys

from . import api_mrs_link as launch
from . import mrs_identity_worker as worker
from . import s017_scorer

MODE = "api_mrs_identity"
TASK = worker.paired.TASK
RULE = worker.paired.RUBRIC
ROLE = KIND = "identity"
VERSION = worker.VERSION
SITES = (worker.SITE,)
STAGES = (*launch.STAGES[:6], *worker.STAGES, "verification")
CONTROL_COUNTS = worker.COUNTS
CHECKS = set(CONTROL_COUNTS) | worker.EXTRA
SETUP = {
    "synthetic_setup": True,
    "source": "derived_legacy_charts_on_local_g02_copy",
    "original_patient_records": False,
    "service_role_provisioned": True,
    "scope": "given_name_active_patients_only",
    "groups": 5,
    "inactive_namesakes": 5,
    "identifier_type": worker.CHART,
    "phone_attribute": worker.PHONE,
    "controls": "answer_copies",
}
MODULES = {
    "/native_role_worker.py": "mrs_identity_worker.py",
    "/mrs_link_worker.py": "mrs_link_worker.py",
    "/api_marley_identity.py": "api_marley_identity.py",
    "/s017_scorer.py": "s017_scorer.py",
    "/period_common.py": "api_marley_sites.py",
}


def fixture_pin(site):
    launch.require(site in SITES)
    return launch.fixture_pin(site)


def evidence_pins(site):
    return {
        "fixture_sha256": fixture_pin(site),
        "input_sha256": launch.canonical(launch.PINS["sites"][site]),
        "derived_scenario_sha256": launch.canonical(worker.groups(site)),
        "setup_sha256": launch.canonical(
            [
                VERSION,
                SETUP,
                worker.ROLE,
                worker.PRIVILEGES,
                CONTROL_COUNTS,
                RULE,
                {f: launch.digest(launch.ROOT / f) for f in MODULES.values()},
            ]
        ),
    }


def bind_task(source, assets, site, folder):
    launch.require(site in SITES)
    cfg, mounts = launch.bind_task(source, assets, site, folder)
    launch.require(set(cfg) == {"visit_template"})
    return {**cfg, "scenario": VERSION}, {
        **mounts,
        **{path: launch.ROOT / name for path, name in MODULES.items()},
    }


def run(project, evidence, tracking):
    launch.require(TASK == "S017" and s017_scorer.fingerprint(s017_scorer.RULE) == RULE)
    launch.require(len(set(STAGES)) == len(STAGES))
    return launch.run(project, evidence, tracking, bank=sys.modules[__name__])
