"""Offline, formula-safe exports for blinded task design review. No answers or grades from models."""

import csv
from itertools import groupby

from .design import blueprints
from .protocol import private_dir
from .rubric import fingerprint, grade

COLUMNS = {
    "id": "题号",
    "title_zh": "原题",
    "category": "大类编号",
    "category_zh": "大类",
    "workflow": "工作流编号",
    "workflow_zh": "工作流",
    "role_zh": "岗位",
    "operation_zh": "操作类型",
    "difficulty": "预估难度",
    "objective_zh": "业务目标或原题",
    "issue_zh": "既有问题记录（空白不代表通过）",
    "native_gui_cases": "已登记原生GUI用例数",
    "practice_selector": "合成练习入口",
    "bind_zh": "工作流需绑定",
    "foil_zh": "工作流反例",
    "boundary_zh": "工作流边界",
    "preserve_zh": "工作流需保护",
    "observe_zh": "操作类取证方式",
    "process_foil_zh": "操作类误判示例",
}
LABELS = {"api": "API有证", "business_only": "其他业务有证", "pending": "待补业务证据"}


def cell(v):
    if isinstance(v, str) and v and (v.lstrip().startswith(("=", "+", "-", "@")) or v[0] in "\r\n\t"):
        return "'" + v
    return v


def write_rows(folder, name, headings, rows):
    with (folder / name).open("x", encoding="utf-8-sig", newline="") as stream:
        w = csv.writer(stream)
        w.writerow(headings)
        for row in rows:
            w.writerow([cell(v) for v in row])


def export(folder):
    folder = private_dir(folder)
    rows = sorted(blueprints(), key=lambda t: (t["workflow"], t["id"]))
    tasks, points, categories = [], [], []
    negatives = []
    coverage = []
    for t in rows:
        original = (
            {"specific": "专门设计", "template": "模板"}[t["rule_design"]]
            if t["catalog_rule"]
            else "未提供"
        )
        rule = t["review_rule"]
        update = t["evidence_update"]
        tasks.append(
            [
                *(t[k] for k in COLUMNS),
                LABELS[t["evidence"]],
                original,
                "草案待审" if rule else "",
                update["prior_issue_zh"] + "。" + update["note_zh"] + "最小权限、原生 GUI 及三轮复位未验。"
                if update
                else "",
            ]
        )
        selected = rule or t["catalog_rule"]
        for c in selected["checkpoints"]:
            coverage.append(
                [
                    t["id"],
                    t["title_zh"],
                    t["workflow"],
                    t["role_zh"],
                    LABELS[t["evidence"]],
                    {
                        "review-4-evidence-draft": "原专门设计补证",
                        "review-5-identity-draft": "同名档案分流规则补全",
                        "review-4-task-draft": "模板逐题细化",
                        "review-4-reversal-draft": "冲正核对细化",
                    }.get(selected["version"], "既有逐题草案"),
                    c["key"],
                    c["points"],
                    c["pass_if"],
                    c.get("evidence", ""),
                    " / ".join(c.get("requires", [])),
                    " / ".join(selected["safety_gates"]),
                    selected["version"],
                    fingerprint(selected),
                ]
            )

        if not rule:
            continue
        # Isolate the named content error. The safety scenario is a separate counterfactual.
        facts = {c["key"]: c["key"] not in t["foil_keys"] for c in rule["checkpoints"]}
        safe = dict.fromkeys(rule["safety_gates"], True)
        preview = grade(rule, facts, safe, verified=True)
        blocked = [c["key"] for c in preview["criteria"] if c["raw"] and not c["met"]]
        negatives.append(
            [
                t["id"],
                t["title_zh"],
                t["workflow"],
                LABELS[t["evidence"]],
                rule["negative_zh"],
                " / ".join(t["foil_keys"]),
                " / ".join(blocked),
                preview["adjusted_points"],
                preview["strict"],
                rule["risk_zh"],
                fingerprint(rule),
            ]
        )
        for c in rule["checkpoints"]:
            points.append(
                [
                    t["id"],
                    t["title_zh"],
                    t["category_zh"],
                    t["workflow_zh"],
                    t["role_zh"],
                    LABELS[t["evidence"]],
                    c["key"],
                    c["points"],
                    c["pass_if"],
                    c["evidence"],
                    " / ".join(c["requires"]),
                    rule["negative_zh"],
                    rule["risk_zh"],
                    " / ".join(rule["safety_gates"]),
                    rule["version"],
                    fingerprint(rule),
                ]
            )
    for cat, group in groupby(rows, key=lambda t: t["category"]):
        batch = list(group)
        categories.append(
            [
                cat,
                batch[0]["category_zh"],
                len(batch),
                len({t["workflow"] for t in batch}),
                *(sum(t["evidence"] == status for t in batch) for status in LABELS),
                sum(bool(t["catalog_rule"]) for t in batch),
                sum(bool(t["review_rule"]) for t in batch),
                sum(bool(t["practice_selector"]) for t in batch),
                sum(int(t["native_gui_cases"]) > 0 for t in batch),
                sum(int(t["native_gui_cases"]) for t in batch),
            ]
        )
    write_rows(
        folder,
        "500题审阅表.csv",
        [*COLUMNS.values(), "业务证据", "目录规则", "专门评审草案", "历史问题与复验范围"],
        tasks,
    )
    write_rows(
        folder,
        "500题评分总表.csv",
        [
            "题号",
            "原题",
            "工作流编号",
            "岗位",
            "业务证据",
            "审阅来源",
            "判据",
            "分值",
            "得分条件",
            "证据来源",
            "前置判据",
            "安全检查项",
            "规则版本",
            "规则摘要",
        ],
        coverage,
    )
    write_rows(
        folder,
        "逐题反例试算.csv",
        [
            "题号",
            "原题",
            "工作流编号",
            "业务证据",
            "反例描述",
            "模拟未满足判据",
            "依赖阻断判据",
            "其余满足时模拟分",
            "模拟严格通过",
            "单独安全否决示例",
            "规则摘要",
        ],
        negatives,
    )
    write_rows(
        folder,
        f"{len(negatives)}题评分细则.csv",
        [
            "题号",
            "原题",
            "大类",
            "工作流",
            "岗位",
            "业务证据",
            "判据",
            "分值",
            "得分条件",
            "证据来源",
            "前置判据",
            "本题反例",
            "本题安全否决示例",
            "安全检查项",
            "规则版本",
            "规则摘要",
        ],
        points,
    )
    write_rows(
        folder,
        "分类与覆盖.csv",
        [
            "编号",
            "大类",
            "原题数",
            "工作流数",
            *LABELS.values(),
            "原目录规则数",
            "另附草案题数",
            "合成练习题数",
            "原生GUI题号数",
            "原生GUI用例数",
        ],
        categories,
    )
    return {"entries": len(tasks), "draft_criteria": len(points), "categories": len(categories)}
