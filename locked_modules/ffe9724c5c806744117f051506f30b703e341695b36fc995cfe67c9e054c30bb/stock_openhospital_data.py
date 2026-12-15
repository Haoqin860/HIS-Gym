"""Seed a new inventory in the disposable stock station and audit its ledger."""

from __future__ import annotations

import re

from pilot import openhospital as oh
from pilot.runner import EpisodeError

from . import stock_events as events
from . import stock_sql
from .clinic_openhospital_data import check_delta

MASTER = "oh_medicaldsr"
LOT = "oh_medicaldsrlot"
MOVEMENT = "oh_medicaldsrstockmov"
TYPE = "oh_medicaldsrstockmovtype"
CATEGORY = "oh_medicaldsrtype"
WAREHOUSE = "YH8"
AUDITOR = "stk_seed"


def check(ok, code):
    if not ok:
        raise EpisodeError("stock_" + code)


def _quoted(value):
    check(type(value) is str and re.fullmatch(r"[A-Za-z0-9:+ ._-]+", value), "literal")
    return "'" + value + "'"


def _template(rows, table, cols):
    keys = list(rows[0])
    check(all(list(row) == keys for row in rows) and set(keys) <= set(cols), "columns_" + table)
    values = ",".join("(" + ",".join(map(_quoted, row.values())) + ")" for row in rows)
    return (
        "INSERT INTO "
        + oh.identifier(table)
        + " ("
        + ",".join(map(oh.identifier, keys))
        + ") VALUES "
        + values
    )


def demo(profile):
    ledger = events.events(profile)
    # For this station only, one new stock card and one native lot per item.
    # The destination is a non-pharmacy ward. Only the main-store side is scored.
    items = sorted({r["item"] for r in ledger})
    ids = {k: str(86000 + profile * 10 + i) for i, k in enumerate(items)}
    days = events.scope(profile)
    kind = "Z"
    ward = dict(
        WRD_ID_A=WAREHOUSE,
        WRD_NAME="Receiving Unit",
        WRD_NBEDS="0",
        WRD_NQUA_NURS="2",
        WRD_NDOC="2",
        WRD_IS_OPD="0",
        WRD_IS_PHARMACY="0",
    )
    types = [
        dict(MMVT_ID_A=code, MMVT_DESC=title, MMVT_TYPE=sign, MMVT_CATEGORY="operational", MMVT_ACTIVE="1")
        for code, title, sign in [("XIN", "In", "+"), ("XOUT", "Out", "-")]
    ]
    cards = []
    lots = []
    moves = []
    for item in items:

        def qty(direction):
            return str(
                sum(r["quantity"] for r in ledger if r["item"] == item and r["direction"] == direction)
            )

        cards.append(
            dict(
                MDSR_ID=ids[item],
                MDSR_CODE=item,
                MDSR_DESC="Unit " + item,
                MDSR_MDSRT_ID_A=kind,
                MDSR_INI_STOCK_QTI="0",
                MDSR_PCS_X_PCK="1",
                MDSR_IN_QTI=qty("receive"),
                MDSR_OUT_QTI=qty("issue"),
                MDSR_MIN_STOCK_QTI="0",
                MDSR_LOCK="0",
                MDSR_ACTIVE="1",
                MDSR_DELETED="N",
            )
        )
        lots.append(
            dict(
                LT_ID_A="L" + item,
                LT_MDSR_ID=ids[item],
                LT_PREP_DATE=days["first"] + " 00:00:00",
                LT_DUE_DATE="2035-12-31 00:00:00",
                LT_LOCK="0",
                LT_ACTIVE="1",
            )
        )
    for i, r in enumerate(ledger):
        moves.append(
            dict(
                MMV_ID=str(93000 + profile * 100 + i),
                MMV_MDSR_ID=ids[r["item"]],
                MMV_MMVT_ID_A="XIN" if r["direction"] == "receive" else "XOUT",
                MMV_LT_ID_A="L" + r["item"],
                MMV_REFNO=r["document"],
                MMV_DATE=r["day"] + f" {8 + i:02}:00:00",
                MMV_QTY=str(r["quantity"]),
                MMV_ACTIVE="1",
            )
        )
    return {
        "oh_ward": [ward],
        CATEGORY: [dict(MDSRT_ID_A=kind, MDSRT_DESC="Training", MDSRT_ACTIVE="1", MDSRT_DELETED="N")],
        TYPE: types,
        MASTER: cards,
        LOT: lots,
        MOVEMENT: moves,
    }


def rows(reader, query):
    return [line.split("\t") for line in reader._sql(query, readonly=True).decode().splitlines()]


def install(reader, source):
    fields = reader.fields
    tables = demo(reader.profile)
    check(set(tables) <= fields.keys(), "schema")
    # An existing movement population or overlapping identifiers would
    # invalidate the zero-opening contract and the unfiltered window.
    lo, hi = reader.query["first"], reader.query["last"]
    check(
        rows(reader, f"SELECT COUNT(*) FROM {MOVEMENT} WHERE DATE(MMV_DATE) BETWEEN '{lo}' AND '{hi}'")
        == [["0"]],
        "prior_movement",
    )
    for table, records in tables.items():
        for row in records:
            for col in fields[table]:
                if col.endswith(("_CREATED_BY", "_LAST_MODIFIED_BY")):
                    row[col] = AUDITOR
                if col.endswith(("_CREATED_DATE", "_LAST_MODIFIED_DATE")):
                    row[col] = row.get("MMV_DATE", lo + " 07:00:00")
        statement = _template(records, table, fields[table])
        # Inspect synthetic fields only. A strict server can reject a value
        # that another server silently truncates. Either must stop calibration.
        limits = rows(
            reader,
            f"""SELECT COLUMN_NAME,CHARACTER_MAXIMUM_LENGTH
              FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()
                AND TABLE_NAME='{table}' AND CHARACTER_MAXIMUM_LENGTH IS NOT NULL""",
        )
        for column, limit in limits:
            if column in records[0]:
                check(all(len(r[column]) <= int(limit) for r in records), "length_" + column.lower())
        try:
            reader._sql(statement)
            if table == MOVEMENT:
                reader._sql(
                    f"UPDATE {MOVEMENT} SET MMV_WRD_ID_A='{WAREHOUSE}' WHERE MMV_MMVT_ID_A='XOUT' AND "
                    "MMV_ID IN (" + ",".join(r["MMV_ID"] for r in records) + ")"
                )
        except Exception:
            raise EpisodeError("stock_insert_" + table) from None
    current = reader._snapshot()
    check_delta(fields, source, current, tables)
    return current


def observe(reader):
    q = reader.query
    item = q["item"]
    lo, hi = q["first"], q["last"]
    source = f"""SELECT m.MDSR_CODE AS item,v.MMV_REFNO AS document,
          DATE_FORMAT(v.MMV_DATE,'%Y-%m-%d') AS day,
          CASE WHEN t.MMVT_TYPE='+' THEN 'receive' ELSE 'issue' END AS direction,
          v.MMV_QTY AS quantity
        FROM {MOVEMENT} v JOIN {MASTER} m ON v.MMV_MDSR_ID=m.MDSR_ID
        JOIN {LOT} l ON l.LT_ID_A=v.MMV_LT_ID_A AND l.LT_MDSR_ID=m.MDSR_ID
        JOIN {TYPE} t ON t.MMVT_ID_A=v.MMV_MMVT_ID_A
        JOIN {CATEGORY} c ON m.MDSR_MDSRT_ID_A=c.MDSRT_ID_A
        WHERE m.MDSR_ACTIVE=1 AND m.MDSR_DELETED='N' AND t.MMVT_ACTIVE=1
          AND m.MDSR_PCS_X_PCK=1 AND l.LT_ACTIVE=1 AND v.MMV_ACTIVE=1 AND v.MMV_QTY>0
          AND m.MDSR_INI_STOCK_QTI=0 AND c.MDSRT_DESC='Training' AND c.MDSRT_ACTIVE=1
          AND m.MDSR_DESC=CONCAT('Unit ',m.MDSR_CODE) AND l.LT_ID_A=CONCAT('L',m.MDSR_CODE)
          AND ((t.MMVT_TYPE='+' AND t.MMVT_DESC='In' AND v.MMV_WRD_ID_A IS NULL)
            OR (t.MMVT_TYPE='-' AND t.MMVT_DESC='Out' AND v.MMV_WRD_ID_A='{WAREHOUSE}'))"""
    raw = rows(reader, f"SELECT item,document,day,direction,quantity FROM ({source}) m")
    projection = [
        dict(item=k, document=d, day=day, direction=op, quantity=int(value)) for k, d, day, op, value in raw
    ]
    seal = events.witness(reader.profile, projection)
    n = rows(
        reader,
        f"""SELECT COUNT(*) FROM {MOVEMENT} v JOIN {MASTER} m ON m.MDSR_ID=v.MMV_MDSR_ID
          WHERE DATE(v.MMV_DATE) BETWEEN '{lo}' AND '{hi}' OR m.MDSR_MDSRT_ID_A='Z'""",
    )
    check(n == [[str(len(raw))]], "full_ledger")
    balances = rows(
        reader,
        f"""SELECT m.MDSR_CODE, m.MDSR_INI_STOCK_QTI+m.MDSR_IN_QTI-m.MDSR_OUT_QTI,
        m.MDSR_IN_QTI,m.MDSR_OUT_QTI FROM {MASTER} m WHERE m.MDSR_MDSRT_ID_A='Z'""",
    )
    check(len(balances) == 2 and {a[0] for a in balances} == {r["item"] for r in projection}, "cards")
    for key, _, received, issued in balances:
        for op, value in (("receive", received), ("issue", issued)):
            check(
                value
                == str(sum(r["quantity"] for r in projection if r["item"] == key and r["direction"] == op)),
                "card_totals",
            )
    stock = next(int(line[1]) for line in balances if line[0] == item)
    return seal, stock_sql.reconcile(q, source, lambda query: rows(reader, query), stock)
