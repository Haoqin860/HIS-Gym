"""Negative evidence for period reports. A denied directory read supplies no task score."""

import re

from . import period
from .bundle import require
from .role_diagnostic import same_record
from .site_contracts import OZONE_SITES

BATCH = "mrs-g11-ozone-period-v1"
PROBE = "mrs-period-directory-only-v1"
ROLE = "Benchmark Period Report Reader"
GRANTS = ["Run Reports", "View Report Objects", "View Reports"]
VIEWS = ["full", "default"]
PLAN = tuple(
    (task, OZONE_SITES[i - 1])
    for task, indices in (
        (period.VISIT, (2, 3, 5)),
        (period.PATIENT, (2, 4, 5)),
        (period.ENCOUNTER, (2, 4, 5, 6)),
        (period.CODED, (2, 4, 5)),
    )
    for i in indices
)
PROBED = period.VISIT, OZONE_SITES[1]
FINDING = "报表专岗读取完整目录时收到 HTTP 403，未进入预览。未判定报表内容或模型表现。"
FOLLOWUP = "同院同题另测完整和默认目录，均返回 403。复核时 221 张受保护表保持一致。"
ACTION = "核对报表岗位授权与原生目录要求，再按原卡核验预览及独立计数"


def validate(record):
    """Pin the nonrectangular plan and keep both probe views on exactly one original."""
    batch, diagnostic = dict(record["batch"]), dict(record["diagnostic"])
    pins = [
        item.pop(name, "")
        for item in (batch, diagnostic)
        for name in ("summary_sha256", "log_sha256")
    ]
    pins.append(diagnostic.pop("receipt_sha256", ""))
    require(
        set(record) == {"batch", "diagnostic"}
        and all(type(pin) is str and re.fullmatch("[0-9a-f]{64}", pin) for pin in pins)
        and len(set(pins)) == len(pins),
        "Missing or reused report digest",
    )
    expected = {
        "mode": "api_mrs_period",
        "version": BATCH,
        "stage": "definitions",
        "view": "full",
        "http_status": 403,
        "planned_cells": len(PLAN),
        "checked": len(PLAN),
        "api_passed": 0,
        "per_task": {},
        "failed_cells": [{"task": k, "site": h.split("/")[1]} for k, h in PLAN],
        "skipped_cells": [],
        "sites": len({h for _, h in PLAN}),
        "all_clean": False,
        "receipts": [],
    }
    require(same_record(batch, expected), "Changed report plan or outcome")
    probe = {
        "mode": "api_mrs_report_access",
        "version": PROBE,
        "task": PROBED[0],
        "site": PROBED[1].split("/")[1],
        "views": VIEWS,
        "role": ROLE,
        "grants": GRANTS,
        "preview": False,
        "benchmark_credit": False,
        "gui": False,
        "full_status": 403,
        "default_status": 403,
        "responses": 2,
        "denied": 2,
        "listed": 0,
        "catalogue_access": [
            {
                "view": v,
                "status": 403,
                "title_match": None,
                "response_labels": ["authorization_error", "user"],
                "server_labels": [],
            }
            for v in VIEWS
        ],
        "verified_cold": True,
        "cleanup": True,
        "protected_scope_unchanged": True,
    }
    require(same_record(diagnostic, probe), "Changed report access diagnostic")


def observations(record):
    validate(record)
    for key in PLAN:
        yield (
            key,
            {
                "batch": BATCH,
                "role": ROLE,
                "history": FINDING + (FOLLOWUP if key == PROBED else ""),
                "diagnosis": record["diagnostic"]["receipt_sha256"]
                if key == PROBED
                else "",
            },
        )
