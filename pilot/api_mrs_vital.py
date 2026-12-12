"""Reopen original G06 Ozone measurement cards on the four as-yet unverified sites."""

import gzip
import hashlib
import json
import re
import sys

from . import api_mrs_link as launch
from . import mrs_vital_worker as worker
from . import vital_review as review

ROLE = "nurse"
MODE = "api_mrs_vital"
KIND = "vital"
VERSION = "mrs-vital-ozone-g06-v1"
TASK, RULE = review.TASK, review.RULE
SITES = tuple(f"H30-OZONE-P0{i}" for i in (2, 3, 5, 6))
PINS = json.loads((launch.ROOT / "data/ozone-vital-assets.json").read_bytes())
STAGES = (*launch.STAGES[:6], *worker.STAGES, "verification")
SETUP = {
    "synthetic_setup": False,
    "source": "original_two_layer_g06",
    "service_role_provisioned": True,
    "scope": "given_visit_and_utc_minute",
    "unit_source": "fixed_concept_map_checked_against_native_sql",
    "recorded_zero_control": "synthetic_scorer_only",
}
EXAMPLE = {
    review.CHART: "DEMO",
    review.CLOCK: "2020-01-02 12:34",
    "values": {
        "temperature": {"value": "36.0", "unit": "°C"},
        "respiratory_rate": {"value": "17", "unit": "breaths/min"},
    },
    "missing": ["systolic_bp", "diastolic_bp"],
}
CHECKS = set(review.controls(EXAMPLE, EXAMPLE)) | worker.FIXTURE_CHECKS


def fixture_pin(site):
    return PINS[site]["raw"]


def evidence_pins(site):
    stable = {
        k: v
        for k, v in launch.PINS["sites"][site].items()
        if k in ("driver", "native-files.tar.gz", "restore-config-private.tar.gz")
    }
    return {
        "fixture_sha256": fixture_pin(site),
        "input_sha256": launch.canonical([stable, PINS[site]]),
        "source_oracle_sha256": PINS[site]["oracle"],
        "setup_sha256": launch.canonical(
            [SETUP, worker.ROLE, worker.PRIVILEGES, worker.CODES]
        ),
    }


def original_lookup(site, card, pin):
    review.require(
        card["hospital_id"] == site
        and card["task_id"] == site + "--G06-CONTEXT-VITALS-COMPLETENESS-REVIEW--C001"
    )
    review.require(
        card["sql_layers"] == pin["layers"] and card["raw_hash"] == pin["raw"]
    )
    events = card["events"]
    review.require(
        len(events) == 7
        and all(e["method"] == "GET" and e["http_status"] == 200 for e in events)
    )
    visit = worker.uid(card["workflow"]["variables"]["fixture_uuid_1"]["value"])
    original = events[-1]["response"]
    patient = original["patient"]["uuid"]
    chart = card["answer"]
    clock = chart[review.CLOCK]
    review.require(
        events[3]["response"]["uuid"] == visit == original["visit"]["uuid"]
        and events[2]["response"]["uuid"] == patient
    )
    review.require(worker.minute(worker.utc(original["encounterDatetime"])) == clock)
    review.require(len(original["obs"]) == len(chart["values"]))
    signature = worker.signature(
        chart,
        visit,
        patient,
        original["uuid"],
        {
            worker.CODES[obs["concept"]["uuid"]][0]: obs["uuid"]
            for obs in original["obs"]
        },
    )
    return {"lookup": [visit, clock], "original_signature": signature}


def bind_task(source, assets, site, folder):
    review.require(site in SITES)
    base = assets / "openmrs-bulk"
    pin = PINS[site]
    review.require(
        re.fullmatch(r"[a-f0-9]{22}\.json", pin["source"]) and len(pin["layers"]) == 2
    )
    card = json.loads(
        launch.bound(
            base / "oracles-private" / pin["source"], pin["oracle"]
        ).read_bytes()
    )
    extra = original_lookup(site, card, pin)
    paths = []
    for digest in pin["layers"]:
        review.require(re.fullmatch("[a-f0-9]{64}", digest))
        paths.append(launch.bound(base / "inputs" / (digest + ".sql.gz"), digest))
    # Reproduce the source loader's exact separator, checking uncompressed
    # bytes before any process sees them. No new records are seeded.
    chunks = []
    for path in paths:
        with gzip.open(path) as stream:
            chunks.append(stream.read(64 * 1024 * 1024))
            review.require(not stream.read(1))
    raw = b"\n".join(chunks)
    review.require(hashlib.sha256(raw).hexdigest() == pin["raw"])
    checkpoint = folder / "measurement.sql.gz"
    with checkpoint.open("xb") as output:
        output.write(gzip.compress(raw, compresslevel=1, mtime=0))
    return extra, {
        "/cold/input.gz": checkpoint,
        "/native_role_worker.py": launch.ROOT / "mrs_vital_worker.py",
        "/mrs_link_worker.py": launch.ROOT / "mrs_link_worker.py",
        "/vital_review.py": launch.ROOT / "vital_review.py",
    }


def run(project, evidence, tracking):
    review.require(set(PINS) == set(SITES) and len(set(STAGES)) == len(STAGES))
    return launch.run(project, evidence, tracking, bank=sys.modules[__name__])
