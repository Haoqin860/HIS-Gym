"""Historical fixture and observed-state overlap, independent of channel eligibility."""

from collections import Counter, defaultdict

from .bundle import require
from .catalog import by_id, load


def audit():
    sites = by_id("hospitals.csv", "site")
    expected = defaultdict(dict)
    for r in load("frozen_bindings.csv"):
        expected[r["id"], sites[r["site"]]["environment"]][r["site"]] = int(r["instances"])
    groups = {}
    for r in load("frozen_inputs.csv"):
        key = r["id"], r["environment"]
        require(key in expected and key not in groups, "Unmatched or repeated fixture audit")
        n = len(expected[key])
        count = sum(expected[key].values())
        receipts = int(r["receipts"])
        require(receipts >= count >= n, "Incomplete control receipts")
        field = r["input_field"]
        require(
            field
            in {
                "site_dump_sha256",
                "snapshot_sha256",
                "fixture_sha256",
                "cold_fixture_sha256",
                "mixed",
            },
            "Unknown input source",
        )
        item = {"sites": n, "instances": count, "receipts": receipts, "field": field}
        for what, distinct, pairs in (
            ("inputs", "inputs", "input_pairs"),
            ("projections", "projections", "projection_pairs"),
        ):
            require(bool(r[distinct]) == bool(r[pairs]), "Incomplete overlap pair")
            item[what] = item[pairs] = None
            if r[distinct]:
                size, shared = int(r[distinct]), int(r[pairs])
                possible = n * (n - 1) // 2
                require(
                    1 <= size <= receipts
                    and 0 <= shared <= possible
                    and (shared > 0 or size >= n)
                    and (size > 1 or shared == possible)
                    and (size < receipts or shared == 0),
                    "Invalid fixture overlap",
                )
                item[what], item[pairs] = size, shared
        require((field == "mixed") == (item["inputs"] is None), "Mixed input representation")
        groups[key] = item
    require(groups.keys() == expected.keys(), "Missing fixture audit")
    return groups


def summary(groups):
    full = [v for v in groups.values() if v["sites"] == 6]
    result = {
        "tasks": len({k for k, _ in groups}),
        "groups": len(groups),
        "sites_by_task": sum(v["sites"] for v in groups.values()),
        "instances": sum(v["instances"] for v in groups.values()),
        "receipts": sum(v["receipts"] for v in groups.values()),
        "full_groups": len(full),
        "full_with_overlap": sum(bool(v["input_pairs"] or v["projection_pairs"]) for v in full),
    }
    for k in ("input_pairs", "projection_pairs"):
        result[k] = dict(
            Counter("unknown" if v[k] is None else "shared" if v[k] else "disjoint" for v in full)
        )
    return result


def sheet(groups):
    tasks = by_id("tasks.csv")
    for (k, env), v in groups.items():
        flags = []
        if v["input_pairs"]:
            flags.append("核查共用备份及各院加载的数据")
        if v["projection_pairs"]:
            flags.append("比对原题观察字段与干扰记录")
        if v["field"] == "mixed":
            flags.append("先统一摘要计算方式")
        if v["projection_pairs"] is None:
            flags.append("补齐同口径业务初态")
        yield {
            "原题号": k,
            "题名": tasks[k]["title_zh"],
            "部署": env,
            "封存院区数": v["sites"],
            "实例数": v["instances"],
            "三路回执数": v["receipts"],
            "备份字段": v["field"],
            "不同备份摘要数": v["inputs"],
            "共享备份的院区对数": v["input_pairs"],
            "不同业务初态摘要数": v["projections"],
            "共享业务初态的院区对数": v["projection_pairs"],
            "建议复核": "、".join(flags) or "核查任务相关字段是否确有变化",
        }
