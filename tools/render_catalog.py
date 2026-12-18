"""Regenerate the bilingual GitHub index and both site maps with python -m tools.render_catalog."""

from itertools import groupby
from pathlib import Path
from xml.sax.saxutils import escape

from hishub.catalog import AXES, by_id, check, group, load, tasks_with_labels


def render():
    check()
    rows = sorted(tasks_with_labels(), key=lambda r: r["workflow"])
    cats = by_id("categories.csv", "code")
    lines = [
        '<a id="index"></a>',
        "",
        "# HIS-Hub · Task index / 任务索引",
        "",
        "[Overview](../README.md) · [中文首页](../README.zh-CN.md) · [CSV](../hishub/data/tasks.csv) · "
        "[Assignments](../hishub/data/conditions.csv) · [Scoring](scoring.md)",
        "",
        "**500 tasks · 12 categories · 73 workflows · 54 virtual hospitals · 1,856 conditions**",
        "",
        "English titles are navigation aids. The original Chinese task IDs and titles are preserved. "
        "The level is a design label. Sites count distinct hospitals. Runs count planned conditions, "
        "including variants at a site. Each task contributes 1/500 of the primary score.",
        "",
        "中文题目及编号沿用原题库，英文题名供检索。难度为设计初标。院数按虚拟医院去重，条件数包含院内变体。"
        "每道题在主指标中占 1/500。原生后台包括原生界面和连接该后台的岗位工作台。",
        "",
        "| Category / 分类 | Workflows / 流程 | Tasks / 题数 | Runs / 条件 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for code, c in cats.items():
        lines.append(
            f"| [{code} · {c['short']} / {c['name_zh']}](#cat-{code.lower()}) "
            f"| {c['workflows']} | {c['tasks']} | {c['conditions']} |"
        )
    lines.append("")
    for code, block in groupby(rows, key=lambda r: r["category"]):
        c = cats[code]
        lines.extend(
            [
                f'<a id="cat-{code.lower()}"></a>',
                "",
                f"## {code} · {c['name']} / {c['name_zh']}",
                "",
                f"**{c['tasks']} tasks** · {c['workflows']} workflows · {c['conditions']} conditions",
                "",
            ]
        )
        for workflow, entries in groupby(block, key=lambda r: r["workflow"]):
            tasks = list(entries)
            lines.extend(
                [
                    f"### {workflow} · {tasks[0]['workflow_zh']} ({len(tasks)})",
                    "",
                    f"{tasks[0]['workflow_en']}",
                    "",
                    "| ID | Title / 原题 | Level | Sites | Runs | Backend |",
                    "| --- | --- | :---: | ---: | ---: | --- |",
                ]
            )
            for t in tasks:
                backend = "Native" if t["backend_group"] == "native_backend" else "Extension"
                lines.append(
                    f"| `{t['id']}` | {t['title_zh']}<br>{t['title_en']} | "
                    f"{t['difficulty']} | {t['sites']} | {t['conditions']} | {backend} |"
                )
            lines.append("")
        lines.extend(["[Back to categories / 返回分类](#index)", ""])
    return "\n".join(lines)


def heatmap(zh=False):
    """Each tile counts distinct task IDs assigned to that virtual hospital."""

    def tr(en, cn):
        return cn if zh else en

    groups = group(load("conditions.csv"), ("deployment",))
    sites = by_id("hospitals.csv", "site")
    envs = load("environments.json")
    title = tr("Distinct tasks per virtual hospital", "每家虚拟医院覆盖的独立任务数")
    desc = tr(
        "Nine deployments by six hospital types. The final two columns count "
        "unique tasks and evaluation conditions per deployment.",
        "九套部署分别配置六类医院。末两列按部署列出去重题数和评测条件数。",
    )
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="610" viewBox="0 0 1120 610" '
        'role="img" aria-labelledby="title desc">',
        f'<title id="title">{title}</title><desc id="desc">{desc}</desc>',
        '<rect width="1120" height="610" rx="14" fill="#f3f8f8"/>',
        '<g font-family="Arial, Helvetica, PingFang SC, Microsoft YaHei, Noto Sans CJK SC, sans-serif" '
        'style="font-variant-numeric:tabular-nums">',
    ]

    def label(x, y, word, sz=19, weight=500, fill="#12324a", anchor="middle"):
        out.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" fill="{fill}" '
            f'font-size="{sz}" font-weight="{weight}">{escape(str(word))}</text>'
        )

    def rect(x, y, w, h, color, r=4):
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{color}"/>')

    colors = ["#e1f2f0", "#b8e8dc", "#87d8c9", "#45bba9", "#0c796e", "#11506a", "#102f48"]
    rect(31, 34, 24, 8, "#007b70", 0)
    rect(39, 26, 8, 24, "#007b70", 0)
    label(69, 47, title, 26, 700, anchor="start")
    counts = [int(v["goals"]) for v in sites.values()]
    low, high = min(counts), max(counts)
    label(788, 44, low, 18, 600, anchor="end")
    for j, color in enumerate(colors):
        rect(802 + 35 * j, 29, 32, 18, color, 2)
    label(1060, 44, high, 18, 600)
    label(32, 99, tr("HIS deployment", "HIS 部署"), 17, 600, "#436077", "start")
    names = [
        ("Community", "一级／社区"),
        ("Secondary", "二级综合"),
        ("Tertiary", "三级综合"),
        ("TCM", "中医"),
        ("MCH", "妇幼"),
        ("Rehab", "康复"),
    ]
    for j, t in enumerate(names):
        label(292 + 107 * j, 99, tr(*t), 16, 600, "#436077")
    label(957, 99, tr("Tasks", "去重题数"), 17, 600, "#436077")
    label(1055, 99, tr("Runs", "条件数"), 17, 600, "#436077")
    rect(904, 79, 2, 484, "#c9dedf", 0)
    for i, (key, env) in enumerate(envs.items()):
        cells = {sites[s]["profile"]: sites[s] for s in env["sites"]}
        product = env["product"]
        y = 115 + 49 * i
        if product == "OpenHIS":
            product += " · " + key.split("/")[0].upper()
        label(32, y + 28, product, 19, 650, anchor="start")
        for j, profile in enumerate(AXES):
            n = int(cells[profile]["goals"])
            idx = min(len(colors) - 1, (n - low) * len(colors) // (high - low + 1))
            rect(241 + 107 * j, y, 102, 44, colors[idx])
            label(292 + 107 * j, y + 29, n, 21, 700, "#ffffff" if idx >= 4 else "#0c3445")
        subset = groups[key,]
        label(957, y + 29, len({r["task"] for r in subset}), 20, 700)
        label(1055, y + 29, len(subset), 20, 650, "#006e65")
    label(
        32,
        588,
        tr(
            "Each cell is one hospital. A task can run at more than one hospital or in several variants.",
            "每格代表一家虚拟医院。同一道题可分配到多家医院，同一医院也可有多个评测变体。",
        ),
        17,
        400,
        "#486779",
        "start",
    )
    return "\n".join(out + ["</g>", "</svg>", ""])


if __name__ == "__main__":
    for name, payload in [
        ("tasks.md", render()),
        ("assets/hospitals-en.svg", heatmap()),
        ("assets/hospitals-zh.svg", heatmap(True)),
    ]:
        (Path("docs") / name).write_text(payload, encoding="utf-8", newline="\n")
