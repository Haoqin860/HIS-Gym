"""Synthetic administrative directories from three independent, fixed Marley recipes.

Only the synthetic inputs are shared with historical business verification.
Score and actions are derived anew from SQL and the GUI, respectively.
"""

from __future__ import annotations

import json
import re
from hashlib import sha256

VERSION = "desk-directories-v1"
RESOURCE, BED, SUPPLIER, DRUG = TASKS = (
    "UT-45E57D3C225F",
    "UT-C956B862716B",
    "UT-BDB2DC24A913",
    "UT-9460F8BE86B0",
)
SLUG = dict(zip(TASKS, ("consulting", "bed", "supplier", "product"), strict=True))
ROLES = dict(zip(TASKS, ("admin_resource", "nurse", "warehouse", "pharmacy"), strict=True))
GRANT = {
    RESOURCE: "Benchmark Service Unit Reader",
    BED: "Benchmark Bed Directory Reader",
    SUPPLIER: "Benchmark Supplier Directory Reader",
    DRUG: "Benchmark Pharmacy Catalogue Reader",
}
START = "resource_directory"
BASIS = "限定本机构指定原生目录，只核实已保存的状态。"
MED, ITEM, LINK = "Medication", "Item", "Medication Linked Item"


def site(p):
    if type(p) is not int or p not in range(1, 7):
        raise ValueError("directory_site")
    return f"H30-MARLEY-P0{p}"


def _digest(a):
    return sha256(
        json.dumps(a, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


# 3b82b7b, pilot/api_marley_resource.py
def resource(site):
    """Vary the target position, stored capacity and applicability by profile."""
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("unknown_site")
    n = int(site[-1])
    base = "OPD-" + sha256(("marley-resource-read-v1" + site).encode()).hexdigest()[:10]
    types = (base + "-A", base + "-B")
    target = 1 if n in (1, 4, 5) else 2
    enabled = n in (1, 3, 6)
    # Supply a nontrivial capacity even when concurrency is disallowed.
    # Native validation must clear that value on save.
    rows = []
    for i in range(3):
        active = enabled if i == target else (True if i == 0 else not enabled)
        rows.append(
            {
                "label": f"{base}-Room-{i + 1:02d}",
                "type": types[int(active)],
                "concurrent": int(active),
                "input": 2 + n + 3 * i,
            }
        )
    return {
        "site": site,
        "branch": base + "-Clinic",
        "types": types,
        "units": rows,
        "target": target,
    }


# 8d30406, pilot/api_marley_directory.py
def directory(site):
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("unknown_site")
    n = int(site[-1])
    prefix = "MD" + sha256((site + "marley-directory-read-v1").encode()).hexdigest()[:10] + "-"
    wards = [prefix + "Ward-" + a for a in ("17", "71")]
    kinds = [prefix + "Class-" + k for k in ("A", "B")]
    codes = [prefix + "Svc-" + k for k in ("82", "28")]
    groups = [prefix + "Trade-" + k for k in ("NW", "NE")]
    bed_index = 1 + int(n in (1, 4, 6))
    supplier_index = 1 + int(n in (2, 3, 5))
    beds, vendors = [], []
    for i, suffix in enumerate(("01", "12", "21")):
        # Two adjacent beds in one ward must have different service links.
        service = (i - bed_index + int(n in (1, 2, 5))) % 2
        beds.append(
            {
                "label": prefix + "Bed-" + suffix,
                "ward": wards[int(i == 0)],
                "kind": kinds[service],
                "item": codes[service],
                "status": "Occupied" if (i - bed_index + int(n in (1, 3, 6))) % 2 else "Vacant",
            }
        )
        vendors.append(
            {
                "key": prefix + "V-" + suffix,
                "label": prefix + "Supplies-" + ("01", "21", "12")[i],
                "kind": ("Partnership", "Company", "Individual")[(n + i - supplier_index) % 3],
                "group": groups[(i - supplier_index + n) % 2],
                "disabled": (i - supplier_index + int(n in (1, 4, 5))) % 2,
            }
        )
    return {
        "site": site,
        "prefix": prefix,
        "wards": wards,
        "kinds": kinds,
        "codes": codes,
        "groups": groups,
        "beds": beds,
        "vendors": vendors,
        "bed_index": bed_index,
        "supplier_index": supplier_index,
    }


# 60c27ee, pilot/api_marley_drug.py
def prefix(site):
    if not re.fullmatch(r"H30-MARLEY-P0[1-6]", site):
        raise ValueError("invalid_site")
    return "RX-" + site[-3:] + "-"


def drug(site):
    p = prefix(site)
    n = int(site[-1])
    for unit in ("Index", "Single", "Pack"):
        yield (
            "UOM",
            p + unit,
            {"uom_name": p + unit, "enabled": 1, "must_be_whole_number": 1},
        )
    yield "Medication Class", p + "Group", {"medication_class": p + "Group"}
    # Rotate product codes to make the keys distinct across adjacent hospitals.
    codes = ["41B", "418", "481", "41D"]
    codes = codes[n % 4 :] + codes[: n % 4]
    for med, suffix, strength, disabled, indexes in (
        ("A", "10", n + 1, 0, (0, 1)),
        ("B", "01", n + 2, 0, (2,)),
        ("C", "11", n + 1, 1, (3,)),
    ):
        key = p + "Definition-" + med
        yield (
            MED,
            key,
            {
                "generic_name": key,
                "national_drug_code": p + "Code-" + suffix,
                "medication_class": p + "Group",
                "strength": strength,
                "strength_uom": p + "Index",
                "disabled": disabled,
            },
        )
        for idx, i in enumerate(indexes, 1):
            item = p + "SKU-" + codes[i]
            unit = p + ("Pack" if i == 1 else "Single")
            yield (
                ITEM,
                item,
                {
                    "item_code": item,
                    "item_name": p + "Example",
                    "stock_uom": unit,
                    "disabled": disabled,
                    "is_stock_item": 1,
                    "is_sales_item": 1,
                },
            )
            yield (
                "UOM Conversion Detail",
                p + "Unit-" + codes[i],
                {
                    "parent": item,
                    "parenttype": ITEM,
                    "parentfield": "uoms",
                    "idx": 1,
                    "uom": unit,
                    "conversion_factor": 1,
                },
            )
            yield (
                LINK,
                p + "Join-" + codes[i],
                {
                    "parent": key,
                    "parenttype": MED,
                    "parentfield": "linked_items",
                    "idx": idx,
                    "item": item,
                    "item_code": item,
                    "stock_uom": unit,
                    "is_billable": 1,
                },
            )


def plan(t, p):
    key = site(p)
    if t == RESOURCE:
        d = resource(key)
        rows = [
            dict(
                label=r["label"],
                type=r["type"],
                appointments=1,
                concurrent=r["concurrent"],
                inpatient=0,
                stored_capacity=r["input"] if r["concurrent"] else 0,
                overlap_limit=r["input"] if r["concurrent"] else None,
            )
            for r in d["units"]
        ]
    elif t == BED:
        rows = [
            dict(
                number=r["label"],
                ward_name=r["ward"],
                unit_type=r["kind"],
                service=r["item"],
                service_name=r["kind"],
                status=r["status"],
            )
            for r in directory(key)["beds"]
        ]
    elif t == SUPPLIER:
        rows = [
            dict(
                supplier=r["key"],
                name=r["label"],
                category=r["kind"],
                group=r["group"],
                group_name=r["group"],
                enabled=not r["disabled"],
            )
            for r in directory(key)["vendors"]
        ]
    elif t == DRUG:
        meds = {}
        for model, code, r in drug(key):
            if model == MED:
                meds[code] = dict(
                    definition=code,
                    code=r["national_drug_code"],
                    category=r["medication_class"],
                    strength=r["strength"],
                    unit=r["strength_uom"],
                    disabled=r["disabled"],
                    products=[],
                )
            if model == LINK:
                meds[r["parent"]]["products"].append(dict(code=r["item_code"], unit=r["stock_uom"]))
        rows = list(meds.values())
        for row in rows:
            row["products"].sort(key=lambda r: r["code"])
    else:
        raise ValueError("directory_task")
    return dict(task=t, site=key, version=VERSION, rows=sorted(rows, key=lambda r: r[PRIMARY[t]]))


PRIMARY = {RESOURCE: "label", BED: "number", SUPPLIER: "supplier", DRUG: "definition"}
NATIVE = {RESOURCE: ("resource",), BED: ("bed", "company", "ward"), SUPPLIER: (), DRUG: ()}


def witness(t, p, rows):
    if type(rows) is not list or len(rows) != 3:
        raise ValueError("masters_count")
    projected = []
    for source in rows:
        if type(source) is not dict or type(source.get(PRIMARY[t])) is not str:
            raise ValueError("masters_native_key")
        row = dict(source)
        for k in NATIVE[t]:
            value = row.pop(k, None)
            if type(value) is not str or not value.strip():
                raise ValueError("masters_identity")
        if t == DRUG:
            if type(row.get("products")) is not list or not all(
                type(item) is dict and type(item.get("code")) is str for item in row["products"]
            ):
                raise ValueError("masters_items")
            row["products"] = sorted(row["products"], key=lambda r: r["code"])
        projected.append(row)
    src = plan(t, p)
    if _digest(src["rows"]) != _digest(sorted(projected, key=lambda r: r[PRIMARY[t]])):
        raise ValueError("masters_source")
    return _digest(src)


def query(t, p):
    s = site(p)
    if t == RESOURCE:
        d = resource(s)
        target = d["units"][d["target"]]["label"]
        prefix = d["branch"].removesuffix("Clinic")
    elif t == BED:
        d = directory(s)
        target = d["beds"][d["bed_index"]]["label"]
        prefix = d["prefix"]
    elif t == SUPPLIER:
        d = directory(s)
        target = d["vendors"][d["supplier_index"]]["key"]
        prefix = d["prefix"]
    elif t == DRUG:
        prefix = "RX-" + s[-3:] + "-"
        target = prefix + "Definition-A"
    else:
        raise ValueError("directory_query")
    return dict(prefix=prefix, target=target, kind=SLUG[t])


def instruction(t, p):
    q = query(t, p)
    k = q["target"]
    stem = {
        RESOURCE: f"作为门诊资源管理员，请按服务单元名称 {k} 查找对应的非住院门诊资源。只交付 resource（原生编号）、label（名称）、type（类型）、appointments（允许预约）、concurrent（允许同时预约）、inpatient（住院占用）、stored_capacity（实际保存的容量）和 overlap_limit（同时预约上限，不适用填 null）。三个开关写整数 0 或 1，容量用整数，不用界面默认值猜测。",
        BED: f"作为护士，请核对床号 {k} 的归属、服务和状态。只交付 bed（床位原生编号）、number（床号）、company（机构）、ward（父病区原生编号）、ward_name（病区名称）、unit_type（服务单元类型）、service（实际收费项目编码）、service_name（项目名称）、status（占用状态原文）。不要交接患者信息。",
        SUPPLIER: f"作为仓库管理员，请核对供应商 {k} 的当前主档和所属组。只交付 supplier（供应商编号）、name（名称）、category（类型）、group（组编号）、group_name（组名）、enabled（布尔值，当前启用为 true）。不能用历史采购推断启用状态，不提供采购细节。",
        DRUG: f"作为药房目录核对员，请核对药品定义 {k}。只交付 definition（定义编号）、code（国家药品代码）、category（分类）、strength（规格数值，整数）、unit（规格单位）、disabled（停用标志，整数 0 或 1）、products（该定义下全部关联产品的数组，每个元素仅含 code 产品编码和 unit 库存单位）。区分同名不同规格及停用项，保持每个编码与单位的对应关系。",
    }[t]
    return (
        BASIS
        + stem
        + "只提交一个 JSON 对象。未特别说明的值均按原文写字符串。禁止新建、保存、修改、打印、导出或切换账号。"
    )


def stage(t, p):
    return dict(role=ROLES[t], instruction=instruction(t, p))


def check_stage(t, p, observed, *, start):
    if start != START or observed != stage(t, p):
        raise ValueError("masters_stage")
    return _digest(observed)
