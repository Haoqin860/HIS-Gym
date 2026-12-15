"""Check the paired role probe separately from the API evidence ledger."""

import json
import re

from .bundle import require
from .site_contracts import GNU_HISTORY, GNU_SITES, VISIT, validate_scope

CHECKS = (
    "all_fields_match_sql",
    "same_name_distinct_chart_same_start",
    "institution_and_visit_categories",
    "completed_utc_crosses_midnight",
    "ongoing_utc_end_explicitly_empty",
    "wrong_same_name_patient_rejected",
    "wrong_status_rejected",
    "invented_end_rejected",
    "missing_institution_rejected",
)
MODE = "api_gnu_visit_roles"
FINDING = (
    "同院同输入复核时，前台服务账号无门诊评估读取权，搜索返回 native_fault。"
    "医生对照通过九项核验，仅用于诊断。原题要求门诊登记员，需另查等价入口。"
)


def same_record(observed, expected):
    """JSON comparison that does not conflate 1 with True."""
    return json.dumps(observed, sort_keys=True) == json.dumps(expected, sort_keys=True)


def validate(probe, parent):
    """The frozen contrast cannot supply task success under either account."""
    validate_scope(GNU_HISTORY, parent)
    base = {"mode": MODE, "task": VISIT, "benchmark_credit": False}
    shared = {
        "native_actor_verified": True,
        "diagnostic_only": True,
        "protected_scope_unchanged": True,
    }
    expected = {
        "parent_batch": GNU_HISTORY,
        "parent_summary_sha256": parent["summary_sha256"],
        "config": {
            **base,
            "roles": ["front", "doctor"],
            "sites": len(GNU_SITES),
            "read_only": True,
            "diagnostic_only": True,
            "protected_tables": 14,
        },
        "summary": {
            **base,
            "checked_sites": len(GNU_SITES),
            "front_sql_verified": 0,
            "front_read_disabled": len(GNU_SITES),
            "doctor_sql_verified": len(GNU_SITES),
            "matched_role_contrasts": len(GNU_SITES),
            "all_clean": True,
            "diagnosis_complete": True,
        },
        "roles": [
            {
                **shared,
                "role": "front",
                "read_permission": False,
                "outcome": "read_disabled_and_fault",
                "stage": "evaluation_search",
                "diagnostic": "native_fault",
            },
            {
                **shared,
                "role": "doctor",
                "read_permission": True,
                "outcome": "sql_verified",
                "checks": dict.fromkeys(CHECKS, True),
            },
        ],
    }
    remaining = dict(probe)
    sites = remaining.pop("sites", {})
    pins = [remaining.pop(key, "") for key in ("log_sha256", "summary_sha256")]
    require(
        same_record(remaining, expected), "Unexpected role contrast or benchmark credit"
    )
    require(set(sites) == set(GNU_SITES), "Incomplete role contrast")
    for site in GNU_SITES:
        row = sites[site]
        require(
            set(row) == {"input", "parent", "receipt"}
            and row["input"] == parent["inputs"][site]
            and row["parent"] == parent["sites"][site],
            "Wrong role diagnosis input or site",
        )
        pins.extend(row.values())
    require(
        all(isinstance(pin, str) and re.fullmatch("[a-f0-9]{64}", pin) for pin in pins)
        and len(pins) == len(set(pins)),
        "Invalid or duplicated role probe digest",
    )
