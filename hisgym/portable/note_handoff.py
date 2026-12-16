"""A synthetic authoring exercise with an existing document and a withdrawn slip.

The historical rows are staged in dependency order. Their position in this
exercise does not establish a timestamp or a real clinical workflow.
"""

from dataclasses import replace

from ..bundle import require
from . import charting

TASK = charting.NOTE
DESKS = (
    ("接诊登记员", "接诊凭证", "确认接诊", "接诊簿"),
    ("文书资料员", "原件凭证", "登记原件", "文书簿"),
    ("交接复核员", "撤回凭证", "登记撤回单", "交接单"),
    ("交接签发员", "签发凭证", "签发交接单", "交接单"),
)


def orders(case):
    """Reconstruct the four prerequisites and rule out a pre-written answer."""
    tables, scope = case.tables, case.private
    require(
        case.task == TASK
        and case.role == "临床记录医师"
        and case.edits == {"接诊簿": {"正文": []}}
        and list(tables) == ["接诊簿", "交接单", "文书簿"]
        and set(scope) == {"患者号", "接诊时间", "类型"},
        "Unexpected document workspace",
    )
    visits, slips, notes = tables.values()
    require(
        [len(rows) for rows in tables.values()] == [3, 4, 3]
        and all(len({r["uid"] for r in rows}) == len(rows) for rows in tables.values()),
        "Changed authoring cohort",
    )
    (visit,) = (row for row in visits if all(row[k] == v for k, v in scope.items()))
    require(
        all(row["状态"] == "接诊中" for row in visits)
        and sum(row["患者号"] == visit["患者号"] for row in visits) == 2
        and sum(row["接诊时间"] == visit["接诊时间"] for row in visits) == 2,
        "Visit contrast lost",
    )
    keys = {x["uid"]: x for x in visits}
    require(
        {doc["接诊号"] for doc in notes} == keys.keys()
        and all(
            all(doc[k] == keys[doc["接诊号"]][k] for k in ("患者号", "类型", "医师号"))
            and doc["作者"] == case.role
            and doc["状态"] == "有效"
            and doc["正文"] == "登记表已归档。"
            for doc in notes
        ),
        "Existing document changed or new text present before release",
    )
    require(
        {r["接诊号"] for r in slips if r["状态"] == "已核准"} == keys.keys()
        and sum(r["状态"] == "已核准" for r in slips) == 3,
        "Missing or ambiguous approval",
    )
    (old,) = (d for d in notes if d["接诊号"] == visit["uid"])
    (active,) = (s for s in slips if s["接诊号"] == visit["uid"] and s["状态"] == "已核准")
    (withdrawn,) = (s for s in slips if s["接诊号"] == visit["uid"] and s["状态"] == "已撤回")
    require(
        withdrawn["渠道"] != active["渠道"] and all(r["渠道"] and r["资料"] for r in slips), "Ambiguous slip"
    )
    return visit, old, withdrawn, active


def solution(case, *, negative):
    """A reference may read the old document, even from an already positioned start."""
    route = charting.solve(case, negative=negative)
    _, old, *_ = orders(case)
    return replace(route, visits=[("文书簿", old["uid"]), *route.visits])
