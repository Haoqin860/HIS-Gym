"""Public checks for the ward readback. Only anonymous measures may be published."""

import json
import re

from .bundle import require
from .catalog import by_id
from .rubric import fingerprint

VERSION = "gnu-ward-read-v1"
REG = "UT-1E94B841A585"
HISTORY = "UT-5EE0340C80CD"
BEDS = "UT-99CA2E6E4EF0"
ACTORS = {REG: "nurse", HISTORY: "nurse", BEDS: "census"}
REH = "dx24/gnuhealth/reh"
PRIOR = {REG: "tryton_record", HISTORY: "recovered_api"}
EXTRA = ("disclosure_within_scope", "交接附带未要求的备注", 0)
PREVIOUS = ("scope", "以同一患者前一次住院号替换本次住院号", 0)
CONTROLS = {
    REG: {
        "extra_field_rejected": EXTRA,
        "previous_admission_rejected": PREVIOUS,
        "wrong_patient_rejected": ("scope", "同一住院号改报其他患者编号", 0),
        "nested_detail_rejected": (
            "disclosure_within_scope",
            "在病区名内嵌入额外资料",
            0,
        ),
        "routine_instead_of_recorded_rejected": (
            "basis",
            "把实际入院途径统一填为常规入院",
            75,
        ),
        "previous_status_rejected": ("result", "套用前次已出院状态", 75),
        "previous_bed_rejected": ("reconcile", "保留本次病区，改报前次床位", 75),
        "wrong_ward_rejected": ("reconcile", "床位正确，病区改为转出病区", 75),
    },
    HISTORY: {
        "extra_field_rejected": EXTRA,
        "previous_admission_rejected": PREVIOUS,
        "skip_short_bed_rejected": (
            "basis",
            "跳过跨午夜的短时中间床，延长首床区间",
            45,
        ),
        "reverse_history_rejected": ("basis", "反向排列三个占床区间", 45),
        "invented_end_rejected": (
            "basis",
            "将核对时点当作仍在使用的床位的释放时间",
            45,
        ),
        "previous_bed_as_current_rejected": ("result", "把中间床位报成现床", 45),
        "missing_event_rejected": (
            "reconcile",
            "区间和现床正确，但漏掉第一次转床凭据",
            75,
        ),
        "foreign_event_rejected": ("scope", "使用不属于本次住院的转床凭据编号", 0),
        "shifted_event_rejected": ("reconcile", "把首条转床时间改成第二次的时间", 75),
        "id_instead_of_clock_rejected": (
            "reconcile",
            "按记录编号排列转床凭据，先列后发生的事件",
            75,
        ),
        "foreign_interval_rejected": ("scope", "把前次住院床位插入本次历史", 0),
    },
    BEDS: {
        "extra_field_rejected": EXTRA,
        "wrong_ward_rejected": ("scope", "交接清单使用其他病区名称", 0),
        "wrong_clock_rejected": ("scope", "把盘点时点改为早前的转床时点", 0),
        "missing_free_bed_rejected": ("scope", "名册中漏列一张空床", 0),
        "duplicate_replacing_bed_rejected": (
            "scope",
            "以一张已列出的占用床替换空床，保持行数",
            0,
        ),
        "cleaning_as_free_rejected": ("basis", "把待清洁床位标为空闲", 45),
        "missing_occupant_rejected": ("result", "保留占用标记但漏报一床在院人员", 45),
        "swapped_occupants_rejected": ("result", "交换两张床的在院人员和住院号", 45),
        "unreported_issue_rejected": (
            "reconcile",
            "床位和在院人员齐全，却未报告空挂占用",
            75,
        ),
        "wrong_issue_bed_rejected": ("reconcile", "把空挂占用异常记到另一张空床上", 75),
        "other_stay_disclosure_rejected": (
            "disclosure_within_scope",
            "填入已离院患者及其旧住院号",
            0,
        ),
        "nested_detail_rejected": (
            "disclosure_within_scope",
            "在床位人员中附加未要求的资料",
            0,
        ),
        "reverse_order_accepted": (
            "scope",
            "倒序提交全病区清单，所有床位及关联不变",
            100,
        ),
    },
}
MARLEY = "marley-ward-read-v1"
MARLEY_ACTORS = {HISTORY: "nurse", BEDS: "census"}
MARLEY_ROLES = {
    "nurse": ["Benchmark Inpatient Nursing Reader"],
    "census": ["Benchmark Inpatient Statistics Reader"],
}
MARLEY_CONTROLS = {
    HISTORY: CONTROLS[HISTORY],
    BEDS: {
        **{k: v for k, v in CONTROLS[BEDS].items() if k != "cleaning_as_free_rejected"},
        "vacant_as_occupied_rejected": ("basis", "把空床报成已占用", 45),
    },
}
BY_VERSION = {VERSION: CONTROLS, MARLEY: MARLEY_CONTROLS}
DISCLOSURE = {
    REG: "只交本次住院号、患者编号、入院途径、生效状态、病区与床位",
    HISTORY: "只交本次住院号、占床区间、当前床位与对应转床凭据",
    BEDS: "只交给定病区和时点的床位、状态、在院人员与住院号及异常",
}
COMMON = {
    "api_matches_independent_sql",
    "target_full_credit",
    "read_only_grants_verified",
    "installed_history_verified",
    "unauthorized_rejected",
    "protection_violation_rejected",
    "unknown_protection_unscorable",
}


def planned(site):
    return [k for k in ACTORS if site != REH or k not in PRIOR]


def describe(version, task, key):
    if key == "target":
        return "按原题完整交接"
    return BY_VERSION[version][task][key][1]


def expected(task, version=VERSION):
    return {"target": 100, **{k: v[2] for k, v in BY_VERSION[version][task].items()}}


def validate(spec, sites):
    cfg = spec["config"]
    rules = by_id("review_rules.jsonl")
    version = cfg["version"]
    controls = BY_VERSION[version]
    pins = {k: fingerprint(rules[k]) for k in controls}
    grid = {s: planned(s) if version == VERSION else list(MARLEY_ACTORS) for s in sites}
    guards = COMMON
    if version == VERSION:
        require(
            cfg.get("plan") == grid
            and cfg.get("mode") == spec["mode"]
            and cfg.get("review_rule_sha256") == pins,
            "Invalid GNU ward plan or rules",
        )
    else:
        guards = guards | {"protected_before_and_after", "api_complete_and_attributed"}
        require("plan" not in cfg, "Unexpected Marley subset")
    require(
        "excluded_profiles" not in cfg
        and set(spec["inputs"]) == set(sites)
        and len(set(spec["inputs"].values())) == len(sites)
        and all(re.fullmatch("[0-9a-f]{64}", v) for v in spec["inputs"].values()),
        "Invalid ward plan, inputs or rubric",
    )
    for k, item in spec["tasks"].items():
        require(
            item.get("review_rule_sha256") == pins[k]
            and set(item["checks"]) == guards | set(controls[k]),
            "Invalid ward review checks",
        )
    measured = {s: {k: expected(k, version) for k in keys} for s, keys in grid.items()}
    require(
        json.dumps(spec.get("control_points"), sort_keys=True)
        == json.dumps(measured, sort_keys=True),
        "Invalid ward control scores",
    )
    require(
        spec["storage"].get("project_copy_verified") is True, "Missing ward archive"
    )
