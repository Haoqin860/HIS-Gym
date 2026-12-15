"""Use only the movement rows read on screen. No seeded cases or SQL helpers."""

import re
from datetime import date


def _check(ok):
    if not ok:
        raise ValueError("stock_display")


def read(query, rows):
    _check(rows and len({r["document"] for r in rows}) == len(rows))
    selected = []
    for row in rows:
        _check(
            set(row) == {"document", "day", "item", "quantity", "direction"}
            and type(row["quantity"]) is int
            and row["quantity"] > 0
            and row["direction"] in ("receive", "issue")
            and re.fullmatch("K[A-F0-9]{4}", row["item"])
            and re.fullmatch("S[A-F0-9]{3}", row["document"])
            and date.fromisoformat(row["day"]).isoformat() == row["day"]
            and query["first"] <= row["day"] <= query["last"]
        )
        if row["item"] == query["item"]:
            selected.append(row)
    before, period, later = [], [], []
    source = []
    for r in selected:
        if r["day"] < query["start"]:
            before.append(r)
        elif r["day"] > query["through"]:
            later.append(r)
        else:
            period.append(r)
        if r["day"] == query["through"]:
            source.append(r)
    _check(len(source) == 1 and source[0]["direction"] == "receive" and before and later)
    _check(len(before) == 1 and before[0]["direction"] == "receive" and len(selected) < len(rows))
    opening = before[0]["quantity"]
    received = sum(r["quantity"] for r in period if r["direction"] == "receive")
    issued = sum(r["quantity"] for r in period if r["direction"] == "issue")
    _check(received > 0 and issued > 0)
    closing = opening + received - issued
    qty = source[0]["quantity"]
    return dict(
        store=query["store"],
        item=query["item"],
        start=query["start"],
        through=query["through"],
        prior=before[0]["document"],
        opening=opening,
        received=received,
        issued=issued,
        closing=closing,
        documents=sorted(r["document"] for r in period),
        document=source[0]["document"],
        before=closing - qty,
        after=closing,
        delta=qty,
    )
