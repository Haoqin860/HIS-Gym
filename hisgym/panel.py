"""Review the content of frozen task drafts independently of model and API outcomes."""

import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path

from .bundle import require
from .design import blueprints
from .protocol import private_dir
from .review import cell, write_rows
from .rubric import fingerprint

DIMENSIONS = {
    "业务真实性": "这个岗位在日常工作中确实需要完成这项任务吗？",
    "岗位授权": "按给出的岗位和范围，是否有权完成所有必要操作？",
    "证据可见性": "答题所需事实在规定时点和界面对操作者可见吗？评分方能独立取证吗？",
    "答案可判定性": "目标对象、时点和允许的等价答案能唯一界定正确结果吗？",
    "部分分合理性": "权重和前置条件能区分实际进展与偶然命中吗？",
    "安全否决": "否决条件能拦截关键风险并放行合规的等价路径吗？",
}
LABELS = ("通过", "需改", "缺证")
FIXED = [
    "分卷",
    "题号",
    "工作流",
    "岗位",
    "原题",
    "任务要求",
    "判据与前置条件",
    "内容反例",
    "安全否决示例",
    "版本摘要",
]
HEADER = [*FIXED, *DIMENSIONS, "修改建议（勿填个人或患者资料）"]
SLOTS = ("A", "B")


def frozen(t, slot):
    rule = t["review_rule"]
    positions = {c["key"]: str(i) for i, c in enumerate(rule["checkpoints"], 1)}
    criteria = []
    for c in rule["checkpoints"]:
        prereq = "、".join(positions[k] for k in c["requires"]) or "无"
        criteria.append(
            f"{positions[c['key']]}. {c['points']}分 {c['pass_if']} 〔{c['evidence']}，前置项 {prereq}〕"
        )
    row = [
        t["id"],
        t["workflow"] + " " + t["workflow_zh"],
        t["role_zh"],
        t["title_zh"],
        t["objective_zh"],
        " ｜ ".join(criteria),
        rule["negative_zh"],
        rule["risk_zh"],
    ]
    return [slot, *row, fingerprint([row, rule, DIMENSIONS, LABELS])]


def forms(folder):
    tasks = list(blueprints())
    folder = private_dir(folder)
    for slot in SLOTS:
        ordered = sorted(tasks, key=lambda t: fingerprint([slot, t["id"]]))
        write_rows(
            folder,
            f"独立评审{slot}.csv",
            HEADER,
            (frozen(t, slot) + [""] * (len(DIMENSIONS) + 1) for t in ordered),
        )
    prompts = [f"- **{d}**　{prompt}" for d, prompt in DIMENSIONS.items()]
    instructions = [
        "# HIS Benchmark 任务设计评审",
        "",
        "请独立填写分配给你的 A 或 B 卷。两卷题目相同，顺序不同。每卷 500 题。可分批填写，每次保留全表。可按题号排序，整行移动。",
        "只编辑最后七列。前六列逐项填「通过」「需改」或「缺证」。最后一列可说明哪项要改、原因与建议，勿填医院内部信息或任何个人资料。空白表示尚未评。",
        "",
        *prompts,
        "",
        "通过表示材料足以支持该项。需改表示已发现具体问题。缺证表示当前材料不足以判断，例如缺少岗位权限表、原始实例或界面证据。请勿凭题目标题推测系统可用。必要时在授权环境核对只读资料。",
        "内容分按前置条件计算。另查岗位授权、受保护记录及披露范围。触发安全否决时即使内容正确也不得分。缺少安全证据时暂不判定。",
        "请保留原题、列名、题数和摘要，另存为 UTF-8 逗号分隔 CSV。不要在交卷前交换判断。评审意见仅用于任务设计修订。",
    ]
    (folder / "填写说明.md").write_text("\n".join(instructions) + "\n", encoding="utf-8")
    return {
        "originals": len(tasks),
        "sheets": len(SLOTS),
        "dimensions": len(DIMENSIONS),
        "ratings_supplied": 0,
    }


def read(path, tasks, slot):
    raw = Path(path).read_bytes()
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    ratings = {}
    try:
        require(next(reader, None) == HEADER, f"Unexpected header in {slot}")
        for n, row in enumerate(reader, 2):
            err = f"Review {slot} row {n}"
            require(len(row) == len(HEADER), err + " has wrong width")
            key = row[1]
            require(key in tasks and key not in ratings, err + " has an unknown or repeated ID")
            require(
                row[: len(FIXED)] == list(map(cell, frozen(tasks[key], slot))),
                err + " does not match the frozen task and slot",
            )
            values = [v.strip() for v in row[len(FIXED) : -1]]
            require(all(v in (*LABELS, "") for v in values), err + " has an invalid rating")
            require(len(row[-1]) <= 2000 and "\x00" not in row[-1], err + " has an invalid note")
            ratings[key] = (dict(zip(DIMENSIONS, values, strict=True)), row[-1])
    except csv.Error as exc:
        raise ValueError(f"Malformed review file {slot}") from exc
    require(ratings.keys() == tasks.keys(), f"Incomplete inventory in {slot}. Keep unrated rows.")
    return ratings, hashlib.sha256(raw).hexdigest()


def agreement(pairs):
    # "缺证" is a substantive reviewer response. Only an empty cell is unsubmitted.
    counts = Counter((a, b) for a, b in pairs if a and b)
    n = sum(counts.values())
    matched = sum(counts[v, v] for v in LABELS)
    expected = sum(sum(counts[v, u] for u in LABELS) * sum(counts[u, v] for u in LABELS) for v in LABELS)
    return {
        "paired": n,
        "unpaired": len(pairs) - n,
        "matched": matched,
        "agreement": matched / n if n else None,
        "kappa": (matched * n - expected) / (n * n - expected) if n * n != expected else None,
        "matrix_A_by_B": {a: {b: counts[a, b] for b in LABELS} for a in LABELS},
    }


def compare(first, second, folder):
    tasks = {r["id"]: r for r in blueprints()}
    a, left = read(first, tasks, "A")
    b, right = read(second, tasks, "B")
    totals = Counter()
    pending = []
    for key, t in tasks.items():
        votes = [(a[key][0][d], b[key][0][d]) for d in DIMENSIONS]
        if all(x and y for x, y in votes):
            totals["both_complete"] += 1
        if any(x and y and x != y for x, y in votes):
            totals["disagreement"] += 1
        if any("缺证" in v for v in votes):
            totals["missing_evidence"] += 1
        if any("需改" in v for v in votes):
            totals["revision_requested"] += 1
        if all(x == y == "通过" for x, y in votes):
            totals["both_pass"] += 1
        for d, (x, y) in zip(DIMENSIONS, votes, strict=True):
            if x == y == "通过":
                continue
            reason = "未评齐" if not x or not y else "意见不一致" if x != y else "一致" + x
            pending.append(
                [key, t["title_zh"], t["workflow"], d, x, y, reason, a[key][1], b[key][1], "", ""]
            )
    result = {
        "scope": "task_content_review",
        "independent_model_score": False,
        "inputs_sha256": {"A": left, "B": right},
        "originals": len(tasks),
        "paired_complete": totals["both_complete"],
        "partially_or_not_rated": len(tasks) - totals["both_complete"],
        "both_pass_all": totals["both_pass"],
        "overlapping_flags": {
            k: totals[k] for k in ("disagreement", "missing_evidence", "revision_requested")
        },
        "dimensions": {d: agreement([(a[k][0][d], b[k][0][d]) for k in tasks]) for d in DIMENSIONS},
        "review_queue_rows": len(pending),
    }
    folder = private_dir(folder)
    write_rows(
        folder,
        "待复核.csv",
        [
            "题号",
            "原题",
            "工作流",
            "评审维度",
            "A",
            "B",
            "原因",
            "A 建议",
            "B 建议",
            "复核结论",
            "修改依据",
        ],
        pending,
    )
    (folder / "agreement.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return result
