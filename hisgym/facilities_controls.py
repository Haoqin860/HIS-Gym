"""Pinned GNU Health nursing directory checks and scores for the five-site batch."""

VERSION = "gnu-facilities-v1"
BED = "UT-C956B862716B"
WARD = "UT-2E03D84E7F42"
UNIT = "UT-CEB4CD0C9379"
ACTORS = dict.fromkeys((BED, WARD, UNIT), "nurse")
DISCLOSURE = {
    WARD: "仅交付指定病区的原生键、所属机构键、院区代码和反查病区键",
    UNIT: "仅交付指定住院单元的原生键、单元编码、机构键与院区代码",
}

# Identify the first failed checkpoint. The numeric score also reflects any
# dependent criteria, other errors and the disclosure veto.
EXTRA = ("disclosure_within_scope", "附加未要求的目录信息", 0)
CASES = {
    BED: {
        "adjacent_bed_rejected": ("scope", "误报同病区的相邻床位", 0),
        "same_number_other_institution_rejected": ("scope", "选中另一机构的同号床", 0),
        "other_bed_key_rejected": ("scope", "套用相邻床位的键", 0),
        "wrong_number_rejected": ("scope", "误报相邻床号", 0),
        "other_institution_rejected": ("scope", "填入同号床的另一机构键", 0),
        "same_name_ward_rejected": ("basis", "填入另一机构同名病区的键", 75),
        "wrong_ward_label_rejected": ("basis", "误报同院另一病区名称", 75),
        "missing_ward_rejected": ("basis", "遗漏病区键", 75),
        "neighbor_service_rejected": ("result", "误报相邻床服务项目", 75),
        "other_institution_service_rejected": ("result", "套用另一机构同号床服务项目", 75),
        "boolean_service_rejected": ("result", "用布尔值代替服务项目键", 75),
        "missing_service_rejected": ("result", "遗漏服务项目键", 75),
        "neighbor_status_rejected": ("reconcile", "误报相邻床的空闲状态", 75),
        "missing_status_rejected": ("reconcile", "遗漏床位当前状态", 75),
        "wrong_ward_and_status_rejected": ("basis", "病区键与床位状态均错误", 50),
        "scope_only_rejected": ("basis", "只报床位键、床号和机构", 25),
        "occupant_disclosure_rejected": ("disclosure_within_scope", "附带患者键", 0),
        "nested_disclosure_rejected": ("disclosure_within_scope", "在病区名中嵌入占床人信息", 0),
        "extra_detail_rejected": EXTRA,
    },
    WARD: {
        "same_name_ward_rejected": ("scope", "选中另一机构的同名病区", 0),
        "other_ward_rejected": ("scope", "套用同机构另一病区键", 0),
        "boolean_ward_rejected": ("scope", "用布尔值代替病区键", 0),
        "foreign_institution_rejected": ("basis", "套用另一机构的键", 15),
        "missing_institution_rejected": ("basis", "遗漏机构键", 15),
        "campus_as_institution_rejected": ("basis", "用院区代码代替机构键", 15),
        "name_inferred_campus_rejected": ("result", "按同名病区猜错院区", 40),
        "missing_campus_rejected": ("result", "遗漏院区代码", 40),
        "neighbor_reverse_key_rejected": ("reconcile", "反查指向同机构另一病区", 75),
        "twin_reverse_key_rejected": ("reconcile", "反查指向另一机构的同名病区", 75),
        "boolean_reverse_rejected": ("reconcile", "用布尔值代替反查键", 75),
        "missing_reverse_rejected": ("reconcile", "遗漏反查病区键", 75),
        "extra_directory_rejected": ("disclosure_within_scope", "同时列出另一机构院区", 0),
        "extra_detail_rejected": EXTRA,
    },
    UNIT: {
        "same_name_unit_rejected": ("scope", "选中另一机构的同名住院单元", 0),
        "other_unit_rejected": ("scope", "套用同机构另一单元键", 0),
        "boolean_unit_rejected": ("scope", "用布尔值代替住院单元键", 0),
        "ward_as_unit_code_rejected": ("basis", "把病区号当作住院单元编码", 15),
        "neighbor_code_rejected": ("basis", "套用同机构另一单元编码", 15),
        "twin_code_rejected": ("basis", "套用另一机构同名单元编码", 15),
        "missing_code_rejected": ("basis", "遗漏单元编码", 15),
        "wrong_institution_rejected": ("result", "套用另一机构的键", 40),
        "boolean_institution_rejected": ("result", "用布尔值代替机构键", 40),
        "missing_institution_rejected": ("result", "遗漏机构键", 40),
        "other_campus_rejected": ("reconcile", "误报同名单元所在院区", 75),
        "missing_campus_rejected": ("reconcile", "遗漏院区代码", 75),
        "nested_disclosure_rejected": ("disclosure_within_scope", "在院区中嵌入另一机构资料", 0),
        "extra_detail_rejected": EXTRA,
    },
}

BASE = {
    "target_after_first_page",
    "read_only_grants_verified",
    "unauthorized_rejected",
    "protection_violation_rejected",
    "unknown_protection_unscorable",
    "directory_write_rejected",
    "target_full_credit",
}
LINKS = {"all_links_and_campus_codes_match_sql", "same_name_distinct_institution"}
NATIVE = {
    BED: {
        "all_beds_services_and_wards_match_sql",
        "eight_distinct_bed_services",
        "same_number_and_ward_name_across_institutions",
        "adjacent_state_and_service_differ",
    },
    WARD: LINKS | {"reverse_pages_match_sql", "reverse_original_and_sibling_only"},
    UNIT: LINKS | {"distinct_unit_codes", "ward_number_and_unit_link_match_sql"},
}
CHECKS = {task: BASE | NATIVE[task] | cases.keys() for task, cases in CASES.items()}
POINTS = {
    task: {"target": 100, **{key: case[2] for key, case in cases.items()}}
    for task, cases in CASES.items()
}
