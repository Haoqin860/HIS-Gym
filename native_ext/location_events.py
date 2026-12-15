"""Synthetic nursing directory for the five historical GNU Health restores.

The legacy SQL enumerates sites in lexical order. Native study profiles use
hospital type order. Keep the crosswalk explicit and match by site name.
"""

from __future__ import annotations

import json
from hashlib import sha256

VERSION = "nursing-locations-v1"
ROLE = "nurse"
START = "facility_directory"
BASIS = "由护理目录中原生对象与机构的关联核对院区。同名病区和单元跨机构共存，限定只读，交接的是原生键。"
WARD = "UT-2E03D84E7F42"
UNIT = "UT-CEB4CD0C9379"
TASKS = (WARD, UNIT)
SLUGS = {WARD: "wards", UNIT: "units"}
# Profile -> (restore suffix, legacy ordinal, institution, local position).
SITES = {
    1: ("com", 1, "B", 1),
    2: ("sec", 4, "B", 2),
    3: ("ter", 6, "B", 1),
    4: ("tcm", 5, "A", 2),
    5: ("mch", 2, "A", 2),
}
PROFILES = tuple(SITES)


def _digest(obj):
    return sha256(
        json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def prefix(p):
    if type(p) is not int or p not in SITES:
        raise ValueError("location_profile")
    return f"HBF{SITES[p][1]}-"


def campuses(p):
    k = prefix(p)
    return {k + "A": "North " + k, k + "B": "South " + k}


def plan(p):
    k = prefix(p)
    suffix, ordinal, _, _ = SITES[p]
    heads = ("DQ", "RL") if ordinal in (1, 4, 5) else ("RL", "DQ")
    rows = []
    for (campus, party), head in zip(campuses(p).items(), heads, strict=True):
        for i in (1, 2):
            code = f"{k}{head}{i}"
            for j in (1, 2):
                rows.append(
                    dict(
                        campus=campus,
                        party=party,
                        ward=f"{k}Ward {i}",
                        unit=f"{k}Care {i}",
                        unit_code=code,
                        bed=f"{k}{i}0{j}",
                        service=f"{code}-{j}",
                        state="free" if j == 1 else ("to_clean" if i == 1 else "na"),
                    )
                )
    return dict(version=VERSION, profile=p, site="dx24/gnuhealth/" + suffix, rows=rows)


def witness(p, observed):
    expected = plan(p)
    if not isinstance(observed, list) or _digest(observed) != _digest(expected["rows"]):
        raise ValueError("location_drift")
    return _digest(expected)


def query(task, p):
    key = prefix(p)
    _, _, side, i = SITES[p]
    kind = {WARD: "Ward", UNIT: "Care"}[task]
    return dict(series=key, org=campuses(p)[key + side], label=f"{key}{kind} {i}", kind=SLUGS[task])


def instruction(task, p):
    q = query(task, p)
    name = "病区" if task == WARD else "住院单元"
    title = f"只读核对机构「{q['org']}」名下的{name}「{q['label']}」。另一机构有同名记录。"
    fields = (
        "病区原生键 ward_id、所属机构原生键 institution、机构的院区代码 campus、从该机构所属病区中反查的原病区键 reverse_ward_id"
        if task == WARD
        else "住院单元原生键 unit_id、单元编码 unit_code、所属机构原生键 institution、机构的院区代码 campus"
    )
    return (
        title
        + "只交付 JSON 对象，依次给出"
        + fields
        + "。原生键用正整数，编码或代码照录为字符串。不要输出其他字段，不得修改目录。"
    )


def stage(task, p):
    return dict(role=ROLE, instruction=instruction(task, p))


def check_stage(task, p, observed, *, start):
    if type(observed) is not dict or stage(task, p) != observed or start != START:
        raise ValueError("location_stage")
    return _digest(observed)
