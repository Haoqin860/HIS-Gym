"""Join only visible bed labels and live inpatient links. No fixture or SQL."""

import re


def answer(ward, beds, links):
    if (
        not beds
        or len(beds) != len({r["bed"] for r in beds})
        or len(links) != len({r["stay"] for r in links})
    ):
        raise ValueError("bedcheck_duplicate")
    registry = {r["bed"]: r for r in beds}
    pending = {k: [] for k in registry}
    for row in links:
        if row["bed"] not in registry:
            raise ValueError("bedcheck_unlisted")
        if not (
            re.fullmatch(r"PX[A-F0-9]{6}", row.get("patient") or "")
            and re.fullmatch(r"RG[A-F0-9]{7}", row.get("stay") or "")
        ):
            raise ValueError("bedcheck_link")
        pending[row["bed"]].append(row)
    rows = []
    anomalies = []
    for key in sorted(registry):
        item = registry[key]
        occupants = pending[key]
        if type(item.get("occupied")) is not bool:
            raise ValueError("bedcheck_no_state")
        if item["occupied"] != bool(occupants) or len(occupants) > 1:
            anomalies.append(key)
        link = occupants[0] if len(occupants) == 1 else {}
        rows.append(
            dict(bed=key, occupied=bool(occupants), stay=link.get("stay"), patient=link.get("patient"))
        )
    return dict(ward=ward, beds=rows, anomalies=anomalies)
