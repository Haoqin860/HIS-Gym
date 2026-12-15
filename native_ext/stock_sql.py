"""Reconcile main-store events with a separately persisted on-hand quantity.

Drivers first validate movement provenance and joins, then supply an SQL
subquery over *all* eligible movements of the configured inventory group.
The reference route has no dependency on this module or the stored balance.
"""


def _check(ok):
    if not ok:
        raise ValueError("stock_native_ledger")


def reconcile(query, source, rows, balance):
    item = query["item"]
    lo, hi = query["start"], query["through"]
    prior = f"day<'{lo}'"
    during = f"day BETWEEN '{lo}' AND '{hi}'"

    def total(pred):
        return f"COALESCE(SUM(CASE WHEN {pred} THEN quantity ELSE 0 END),0)"

    def net(pred):
        return f"COALESCE(SUM(CASE WHEN {pred} THEN CASE WHEN direction='receive' THEN quantity ELSE -quantity END ELSE 0 END),0)"

    where = f" FROM ({source}) sale WHERE item='{item}'"
    sums = rows(
        "SELECT "
        + ",".join(
            [
                net(prior),
                total(during + " AND direction='receive'"),
                total(during + " AND direction='issue'"),
                net(f"day>'{hi}'"),
                net(f"day<'{hi}'"),
                net("1=1"),
                net(f"day>='{lo}'"),
            ]
        )
        + where
    )
    _check(len(sums) == 1 and len(sums[0]) == 7)
    _check(all(str(int(x)) == str(x) for x in sums[0]))
    earlier, received, issued, later, before, all_net, since = map(int, sums[0])
    _check(type(balance) is int and balance == all_net and later < 0 and received > 0 and issued > 0)
    # Work back from native closing stock, excluding later movements.
    opening, closing = balance - since, balance - later
    _check(earlier == opening and opening + received - issued == closing)
    target = rows("SELECT document,quantity,direction" + where + f" AND day='{hi}'")
    original = rows("SELECT document,direction" + where + " AND " + prior)
    ids = rows("SELECT document" + where + " AND " + during + " ORDER BY document")
    _check(len(target) == len(original) == 1 and target[0][2] == original[0][1] == "receive")
    delta = int(target[0][1])
    _check(str(delta) == str(target[0][1]) and closing - before == delta)
    return dict(
        store="MAIN",
        item=item,
        start=lo,
        through=hi,
        prior=original[0][0],
        opening=opening,
        received=received,
        issued=issued,
        closing=closing,
        documents=sorted(r[0] for r in ids),
        document=target[0][0],
        before=before,
        after=closing,
        delta=delta,
    )
