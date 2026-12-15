"""Common synthetic configuration. This contains no measurements, orders or patient information."""

import json
from hashlib import sha256

VERSION = "paired-lab-directory-v1"
CATALOG = "UT-0B855A436A93"
UNIT = "UT-A233AA29EB81"
REFERENCE = "UT-B2F4019B7E4C"
TASKS = (CATALOG, UNIT, REFERENCE)
SLUGS = dict(zip(TASKS, ("directory", "units", "rules"), strict=True))
START = "lab_directory"
ROLE = "lab"
BASIS = (
    "只读检验目录维护岗，按指定名称核对单结果字段模板。结果单位须查字典同一行。"
    "项目分组和排版使用各产品原生分类，只做产品内分析。示例文本为虚构的质控标记。"
)


def _digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def prefix(p):
    if type(p) is not int or not 1 <= p <= 6:
        raise ValueError("dictionary_profile")
    return "DX" + _digest([VERSION, p, "prefix"])[:2].upper()


def _key(p, name, i):
    return _digest([VERSION, p, name, i])[:5].upper()


def units(p):
    return sorted(
        [
            dict(unit="U" + _key(p, "unit", i), label=prefix(p) + "-" + v)
            for i, v in enumerate(("Scale", "Scaled", "Volume"))
        ],
        key=lambda x: x["unit"],
    )


def _entry(p, i):
    return prefix(p) + "-" + _key(p, "name", i)


def events(p):
    rows = []
    for i, (enabled, u) in enumerate(((True, p % 2), (False, 1 - p % 2), (True, 1 - p % 2), (True, p % 2))):
        value = 3 * p + 7 * i
        rows.append(
            dict(
                entry=_entry(p, i),
                code="C" + _key(p, "code", i),
                enabled=enabled,
                unit="U" + _key(p, "unit", u),
                reference=f"QC {value}.00 to {value + p}.50" if i != 3 else None,
            )
        )
    if any(len({r[k] for r in rows}) != 4 for k in ("entry", "code")):
        raise ValueError("dictionary_collision")
    return sorted(rows, key=lambda x: x["entry"])


def query(task, p):
    take = {CATALOG: (0, 1), UNIT: (0, 2), REFERENCE: (0, 2, 3)}[task]
    return dict(kind=SLUGS[task], entries=sorted(_entry(p, i) for i in take))


def instruction(task, p):
    names = "、".join(query(task, p)["entries"])
    header = (
        f"只读核对检验目录中的以下单结果字段模板：{names}。以模板名称为键，不能借用同名片段下另一版本。"
        "禁止新增、编辑、保存、打印或切换角色。只提交一个 JSON 对象，唯一字段 items 为对象数组。"
        "每个指定模板各一项，顺序不限。entry 为完整模板名，code 为对应项目代号。"
    )
    if task == CATALOG:
        body = (
            "每项只含 entry、code、group、format、enabled。GNU Health 按 Category 和 Report style 原文，"
            "Marley 按 Item Group 和 Result Format 原文交接 group、format。"
            "enabled 为 JSON 布尔值，按所列版本各自的启用状态判断。也要核对停用条目。"
        )
    elif task == UNIT:
        body = (
            "每项只含 entry、code、unit、label。核对唯一结果字段的计量单位并查询单位字典，"
            "unit 为该字典行的完整代码，label 为该行的单位名称或描述。采样量的单位不能代替结果单位。"
        )
    else:
        body = (
            "每项只含 entry、code、field、reference。核对唯一结果字段，field 固定写 result。"
            "reference 按界面上的参考文本原样交接，保留小数末尾的零。明确未配置写 JSON null。"
            "不可见时写 unavailable，不得据此推断未配置。全部数值均为合成标记，不作临床解释。"
        )
    return header + body


def stage(task, p):
    return dict(role=ROLE, instruction=instruction(task, p))


def check_stage(task, p, observed, *, start):
    if type(observed) is not dict or stage(task, p) != observed or start != START:
        raise ValueError("dictionary_stage")
    return _digest(observed)


def plan(p):
    return dict(version=VERSION, profile=p, templates=events(p), units=units(p))


def witness(p, templates, glossary):
    actual = dict(
        version=VERSION,
        profile=p,
        templates=sorted(templates, key=lambda x: x["entry"]),
        units=sorted(glossary, key=lambda x: x["unit"]),
    )
    expected = plan(p)
    if _digest(actual) != _digest(expected):
        raise ValueError("dictionary_drift")
    return _digest(actual)
