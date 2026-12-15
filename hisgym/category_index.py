"""Group task evidence without counting hospital variants as new tasks."""

from collections import defaultdict
from pathlib import Path

from .bundle import require


def _counts(level, code, label, group):
    return {
        "层级": level,
        "编号": code,
        "名称": label,
        "原题数": len(group),
        "API有证": sum(r["API 有证"] > 0 for r in group),
        "仅其他业务有证": sum(r["有业务证据"] > 0 and not r["API 有证"] for r in group),
        "待补业务证据": sum(not r["有业务证据"] for r in group),
        "API至少两款产品": sum(r["API有证产品数"] >= 2 for r in group),
        "API至少两款各齐六院": sum(r["API六院齐全产品数"] >= 2 for r in group),
        "API至少三款各齐六院": sum(r["API六院齐全产品数"] >= 3 for r in group),
        "API至少四款各齐六院": sum(r["API六院齐全产品数"] >= 4 for r in group),
        "API至少五款各齐六院": sum(r["API六院齐全产品数"] >= 5 for r in group),
        "API至少六款各齐六院": sum(r["API六院齐全产品数"] >= 6 for r in group),
        "有原生GUI登记": sum(r["原生GUI登记院区格"] > 0 for r in group),
        "题院API组合数": sum(r["API 有证"] for r in group),
        "原题号": "、".join(r["原题号"] for r in group),
    }


def write_index(out: Path, tasks, rows):
    """Return separate category and workflow totals and link each to its members."""
    index = {row["原题号"]: row for row in rows}
    require(
        len(rows) == len(index) and index.keys() == tasks.keys(), "Category membership"
    )
    categories, workflows = defaultdict(list), defaultdict(list)
    for key, task in tasks.items():
        row = index[key]
        require(
            row["类别"] == task["category_zh"] and row["工作流"] == task["workflow_zh"],
            "Task taxonomy mismatch",
        )
        categories[task["category"]].append(row)
        workflows[task["category"], task["workflow"]].append(row)

    header = [
        "# HIS Benchmark · 按类别查原题",
        "",
        ("每道原题只归入一个工作流。点击类别查看所有题号和题名。"
        "同一题在多个院区重复验证仍算一道。下表前三个证据列互斥，其余列可重叠。"),
        "",
        ("“跨产品”要求至少两款产品各有一院 API 有证。"
        "“各齐六院”要求每款产品分别有一套部署六院齐全。原生 GUI 登记仅指已收录测试入口。"),
        "",
        "| 类别 | 原题 | API 有证 | 仅其他业务有证 | 待补业务证据 | 跨产品 | 两款以上各齐六院 | 三款以上各齐六院 | 四款以上各齐六院 | 五款以上各齐六院 | 六款以上各齐六院 | GUI 登记 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    summary, sections = [], []

    def add_counts(title, record):
        columns = (
            "原题数",
            "API有证",
            "仅其他业务有证",
            "待补业务证据",
            "API至少两款产品",
            "API至少两款各齐六院",
            "API至少三款各齐六院",
            "API至少四款各齐六院",
            "API至少五款各齐六院",
            "API至少六款各齐六院",
            "有原生GUI登记",
        )
        header.append(
            "| " + title + " | " + " | ".join(str(record[k]) for k in columns) + " |"
        )

    for code, group in sorted(categories.items()):
        category = group[0]["类别"]
        record = _counts("类别", code, category, group)
        summary.append(record)
        anchor = "group-" + code.lower()
        add_counts(f"[{code} · {category}](#{anchor})", record)
        sections.extend(
            [
                "",
                f'<a id="{anchor}"></a>',
                "",
                f"## {code} · {category}（{len(group)} 题）",
            ]
        )
        for (parent, workflow), members in sorted(workflows.items()):
            if parent != code:
                continue
            name = members[0]["工作流"]
            summary.append(_counts("工作流", workflow, name, members))
            sections.extend(
                [
                    "",
                    f"### {workflow} · {name}（{len(members)} 题）",
                    "",
                    "| 题号 | 题名 | 设计范围 | 证据 | API 院区数 | 六院 API 齐全的产品 | GUI 登记院区数 |",
                    "|---|---|---|---|---:|---|---:|",
                ]
            )
            for r in members:
                proof = (
                    "API"
                    if r["API 有证"]
                    else "其他业务"
                    if r["有业务证据"]
                    else "待补"
                )
                fields = [
                    r["原题号"],
                    r["题名"],
                    r["类型"],
                    proof,
                    r["API 有证"],
                    r["API六院齐全产品"] or "—",
                    r["原生GUI登记院区格"],
                ]
                sections.append(
                    "| " + " | ".join(str(x).replace("|", r"\|") for x in fields) + " |"
                )
    add_counts("合计", _counts("合计", "", "", rows))
    header.extend(
        [
            "",
            ("在[离线题库](跨院题库.html)搜索题号可查看评分要点、反例与院区状态。"
            "[分类统计](分类与工作流.csv)可按层级筛选，同一题分别出现在所属类别和工作流的汇总中，两个层级请分开求和。"),
        ]
    )
    header.extend([
        "",
        "## 跨产品证据覆盖多少种业务",
        "",
        ("每款产品至少有一套部署的六院分别通过 API 核验。各行按最低门槛筛选，不能相加。"
         "末列将 Bahmni 和 Ozone 共用的 OpenMRS 计一次，重新按同一门槛统计原题。"),
        "",
        f"| 至少几款产品 | 原题 / {len(rows)} | 类别 / {len(categories)} | 工作流 / {len(workflows)} | 合并后原题 |",
        "|---:|---:|---:|---:|---:|",
    ])
    for minimum in range(1, 9):
        matches = [r for r in rows if r["API六院齐全产品数"] >= minimum]
        members = [tasks[r["原题号"]] for r in matches]
        groups = {t["category"] for t in members}
        flows = {(t["category"], t["workflow"]) for t in members}
        merged = sum(r["API合并OpenMRS后六院齐全产品数"] >= minimum for r in matches)
        header.append(
            f"| {minimum} | {len(matches)} | {len(groups)} | {len(flows)} | {merged} |"
        )
    # A condensed view of the broadest tasks with the denominator on each axis.
    header.extend([
        "",
        "## 哪些题已经在至少四款产品上各验过六院",
        "",
        ("下表按产品去重。合并列把共用 OpenMRS 的 Bahmni 和 Ozone 计一次，"
        "每款产品仍须先在同一套部署内通过六院。院区列含部分通过的部署。"
        "题号链接到所属类别。按部署查[API 通过院区数](九环境API有证院区数.csv)，逐院状态见[院区矩阵](五十四院区矩阵.csv)。"),
        "",
        "| 原题 | 题名 | 产品数 / 8 | 合并后 / 7 | 齐六院部署 / 9 | API 有证院区 / 54 | 六院齐全产品 |",
        "|---|---|---:|---:|---:|---:|---|",
    ])
    for r in sorted(rows, key=lambda x: (-x["API六院齐全产品数"], -x["API 有证"], x["原题号"])):
        if r["API六院齐全产品数"] < 4:
            break
        key = r["原题号"]
        anchor = tasks[key]["category"].lower()
        name = r["题名"].replace("|", r"\|")
        header.append(
            f"| [{key}](#group-{anchor}) | {name} | {r['API六院齐全产品数']} | "
            f"{r['API合并OpenMRS后六院齐全产品数']} | {r['API六院齐全环境数']} | "
            f"{r['API 有证']} | {r['API六院齐全产品']} |"
        )
    (out / "分类题目索引.md").write_text(
        "\n".join(header + sections) + "\n", encoding="utf-8"
    )
    return summary
