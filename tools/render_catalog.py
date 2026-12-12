"""Generate the static GitHub index from the checked data without native assets."""

from itertools import groupby
from pathlib import Path

from hisgym.catalog import check, load


def render():
    check()
    rows = sorted(load("tasks.csv"), key=lambda r: r["workflow"])
    labels = {"api": "API 有证", "business_only": "仅业务有证", "pending": "待补业务"}
    lines = [
        "# 任务索引 · Task index",
        "",
        ("[首页](../README.zh-CN.md) · [English](../README.md) · [机器可读目录](../hisgym/data/tasks.csv) · "
        "[评分设计](../hisgym/data/rubrics.jsonl) · [原生用例表](../hisgym/data/native_cases.csv)"),
        "",
        ("500 道原题按 12 个一级类别、73 个工作流列出。API 有证和仅业务有证合计 336 道。"
        "最后一列为原生 GUI 用例数，同一题可对应多个院区。难度为设计初标。"),
        "",
    ]
    for code, group in groupby(rows, key=lambda r: r["category"]):
        items = list(group)
        title = items[0]["category_zh"]
        count = sum(r["evidence"] != "pending" for r in items)
        lines.extend([f"## {code} · {title}", "", f"{len(items)} 道原题，{count} 道业务有证。", ""])
        for workflow, block in groupby(items, key=lambda r: r["workflow"]):
            tasks = list(block)
            lines.extend(
                [
                    f"### {workflow} · {tasks[0]['workflow_zh']}（{len(tasks)}）",
                    "",
                    "| 原题号 | 题目 | 难度 | 证据 | GUI |",
                    "| --- | --- | --- | --- | ---: |",
                ]
            )
            for t in tasks:
                lines.append(
                    f"| `{t['id']}` | {t['title_zh']} | {t['difficulty']} | "
                    f"{labels[t['evidence']]} | {t['native_gui_cases']} |"
                )
            lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    Path("docs/tasks.md").write_text(render(), encoding="utf-8")
