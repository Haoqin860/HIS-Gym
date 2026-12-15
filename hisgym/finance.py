"""Synthetic, read-only finance exercises. Only the two released registers inform the answer."""

from .variants import number

WORKSPACES = {
    name: ((title, "West", "Desk"), (title, "East", "Desk"), (title, "East", "Annex"))
    for name, title in (
        ("aging", "Purchasing"),
        ("contract-gap", "Group screening"),
        ("journal", "Finance"),
    )
}

MONEY = " Amounts are integer cents. Return plain integer strings without a plus sign."


def cases(case, panel):
    return {
        "reversal": case(
            "L08",
            "Billing reviewer",
            "Posted reversals",
            "Use the latest Issued invoice, ignoring drafts. Only include Posted entries linked to this invoice. "
            "Give its ID, currency, sum of charges (posted), sum of reversal magnitudes (reversal), "
            "and net_charge = posted minus reversal. Release day controls availability, not service day."
            + MONEY,
            (
                ("invoice", 15, "Latest issued invoice", (0,)),
                ("currency", 10, "Invoice currency", (0,), "invoice"),
                ("posted", 20, "Posted charges for this invoice", (0, 1), "invoice"),
                ("reversal", 25, "Only posted reversals for the issued invoice", (0, 1), "invoice"),
                (
                    "net_charge",
                    20,
                    "Net after same-invoice reversals",
                    (0, 1),
                    "currency",
                    "posted",
                    "reversal",
                ),
            ),
            (
                panel(
                    "Invoices",
                    ("Invoice", "Currency", "State"),
                    ((1, "I1", "CNY", "Issued"), (4, "I2", "USD", "Draft"), (7, "I2", "USD", "Issued")),
                ),
                panel(
                    "Entries",
                    ("Entry", "Invoice", "Service", "Kind", "Cents", "State"),
                    (
                        (1, "E1", "I1", "1", "Charge", "12000", "Posted"),
                        (2, "E2", "I1", "2", "Charge", "650", "Posted"),
                        (4, "E3", "I1", "2", "Reversal", "1300", "Posted"),
                        (5, "E4", "I1", "3", "Reversal", "650", "Draft"),
                        (7, "E5", "I2", "6", "Charge", "9200", "Posted"),
                        (8, "E6", "I1", "3", "Reversal", "650", "Posted"),
                        (9, "E7", "I2", "7", "Reversal", "600", "Posted"),
                    ),
                ),
            ),
        ),
        "aging": case(
            "EXP-CC-5E5E522B",
            "Payables clerk",
            "Payable aging",
            "For vendor Lake, age each open bill by cutoff day minus due day. Subtract only Paid amounts linked to "
            "each bill. Exclude settled bills. Return the oldest unpaid bill ID and the outstanding cents in each "
            "bucket (current if age <= 0, recent if 1 to 3, older if 4 or more), then total outstanding."
            + MONEY,
            (
                ("oldest", 15, "Oldest open bill of the named vendor", (0, 1)),
                ("current", 20, "Outstanding through due day", (0, 1)),
                ("recent", 20, "Outstanding one through three days overdue", (0, 1)),
                ("older", 15, "Balances at least four days overdue", (0, 1)),
                (
                    "total",
                    20,
                    "All three buckets sum to open payables",
                    (0, 1),
                    "current",
                    "recent",
                    "older",
                ),
            ),
            (
                panel(
                    "Bills",
                    ("Bill", "Vendor", "Due day", "Cents"),
                    (
                        (1, "B1", "Lake", "1", "1000"),
                        (1, "B2", "Lake", "2", "900"),
                        (1, "B3", "Hill", "1", "750"),
                        (4, "B4", "Lake", "5", "800"),
                        (7, "B5", "Lake", "7", "500"),
                        (9, "B6", "Lake", "11", "700"),
                    ),
                ),
                panel(
                    "Payments",
                    ("Transfer", "Bill", "Cents", "State"),
                    (
                        (2, "P1", "B1", "400", "Paid"),
                        (3, "P2", "B2", "100", "Paid"),
                        (4, "P3", "B4", "300", "Draft"),
                        (6, "P4", "B1", "600", "Paid"),
                        (8, "P5", "B5", "150", "Paid"),
                        (9, "P6", "B4", "300", "Paid"),
                    ),
                ),
            ),
        ),
        "contract-gap": case(
            "OHX-707b1786359d",
            "Screening clerk",
            "Contract settlement",
            "Use the contract on the latest Completed screening. Count only Completed screenings on this contract. "
            "Return contract ID, completed count, sum of their agreed fees, net paid (Posted receipts minus Posted "
            "refunds for the contract), and gap (fees minus paid)." + MONEY,
            (
                ("contract", 15, "Contract of latest completed visit", (0,)),
                ("count", 15, "Only completed visits in scope", (0,), "contract"),
                ("fees", 20, "Contract fees for completed visits", (0,), "count"),
                ("paid", 20, "Valid receipts net of posted refunds", (0, 1), "contract"),
                ("gap", 20, "Fees less paid", (0, 1), "fees", "paid"),
            ),
            (
                panel(
                    "Screenings",
                    ("Visit", "Contract", "State", "Fee"),
                    (
                        (1, "V1", "C1", "Completed", "1200"),
                        (3, "V2", "C1", "Completed", "900"),
                        (4, "V3", "C1", "Absent", "900"),
                        (5, "V4", "C2", "Booked", "850"),
                        (7, "V4", "C2", "Completed", "850"),
                        (8, "V5", "C2", "Completed", "900"),
                        (9, "V6", "C1", "Absent", "1200"),
                    ),
                ),
                panel(
                    "Receipts",
                    ("Event", "Contract", "Kind", "Cents", "State"),
                    (
                        (1, "R1", "C1", "Receipt", "1750", "Posted"),
                        (2, "R2", "C1", "Refund", "100", "Posted"),
                        (5, "R3", "C2", "Receipt", "500", "Posted"),
                        (7, "R4", "C2", "Receipt", "500", "Void"),
                        (8, "R5", "C2", "Receipt", "1400", "Posted"),
                        (9, "R6", "C2", "Refund", "100", "Draft"),
                    ),
                ),
            ),
        ),
        "fee-cover": case(
            "EXP-MH-FD7A1D42",
            "Service clerk",
            "Follow-up entitlement",
            "For this stay, find the Paid ENT entitlement active on the cutoff day (both endpoints inclusive). "
            "Report its payment ID, start and end days, the one Used visit ID against that payment inside the "
            "valid window, used count and visits remaining under its limit. Ignore cancellations.",
            (
                ("payment", 20, "Paid ENT entitlement active on cutoff", (0,)),
                ("start", 10, "First valid day", (0,), "payment"),
                ("end", 10, "Last valid day", (0,), "payment"),
                ("visit", 20, "Only valid used visit in this window", (0, 1), "start", "end"),
                ("used", 10, "Usage count supported by visit", (0, 1), "visit"),
                ("remaining", 20, "Paid limit minus usage", (0, 1), "used"),
            ),
            (
                panel(
                    "Coverage",
                    ("Payment", "Dept", "From", "To", "Limit", "State"),
                    (
                        (1, "F1", "ENT", "1", "5", "3", "Paid"),
                        (2, "F2", "Eye", "2", "12", "5", "Paid"),
                        (5, "F3", "ENT", "5", "12", "8", "Void"),
                        (6, "F4", "ENT", "6", "11", "4", "Paid"),
                    ),
                ),
                panel(
                    "Visits",
                    ("Visit", "Payment", "Seen day", "State"),
                    (
                        (2, "V1", "F2", "2", "Used"),
                        (3, "V2", "F1", "3", "Cancelled"),
                        (5, "V3", "F1", "5", "Used"),
                        (7, "V4", "F4", "5", "Used"),
                        (8, "V5", "F4", "8", "Used"),
                        (9, "V6", "F4", "9", "Cancelled"),
                    ),
                ),
            ),
        ),
        "invoice-gap": case(
            "UT-07E3F327D6AD",
            "Cashier",
            "Invoice discrepancy",
            "Use the bill containing the newest charge line. Give bill ID, total charges, net receipts "
            "(Paid receipts minus Paid refunds on that bill), balance due, and flag. Return MISMATCH if "
            "the bill's displayed balance differs from calculated due, otherwise MATCH." + MONEY,
            (
                ("bill", 15, "Correct bill from latest charge", (0,)),
                ("charges", 20, "All lines on this bill", (0,), "bill"),
                ("receipts", 20, "Net valid collections", (0, 1), "bill"),
                ("due", 20, "Charges less collections", (0, 1), "charges", "receipts"),
                ("flag", 15, "Compare computed due with displayed balance", (0, 1), "due"),
            ),
            (
                panel(
                    "Charges",
                    ("Line", "Bill", "Cents", "Bill balance"),
                    (
                        (1, "L1", "B1", "1700", "500"),
                        (2, "L2", "B1", "900", "500"),
                        (6, "L3", "B2", "1300", "100"),
                        (8, "L4", "B2", "300", "100"),
                    ),
                ),
                panel(
                    "Collections",
                    ("Event", "Bill", "Kind", "Cents", "State"),
                    (
                        (3, "R1", "B1", "Receipt", "2200", "Paid"),
                        (4, "R2", "B1", "Refund", "100", "Paid"),
                        (5, "R3", "B1", "Receipt", "500", "Void"),
                        (7, "R4", "B2", "Receipt", "1500", "Paid"),
                        (8, "R5", "B1", "Receipt", "500", "Paid"),
                        (9, "R6", "B2", "Refund", "200", "Paid"),
                    ),
                ),
            ),
        ),
        "journal": case(
            "UT-BCC885639638",
            "Accounting clerk",
            "Journal check",
            "Find the latest Posted voucher in journal AR. For its only debit and credit lines give voucher ID, "
            "debit account, credit account, amount on each side (one amount), and the debit reconciliation batch "
            "or NONE if unassigned." + MONEY,
            (
                ("voucher", 20, "Latest posted AR voucher", (0,)),
                ("debit", 15, "Account on its debit line", (0, 1), "voucher"),
                ("credit", 15, "Account on its credit line", (0, 1), "voucher"),
                ("amount", 20, "Identical debit and credit amounts", (0, 1), "voucher"),
                ("batch", 20, "Reconciliation of debit line alone", (0, 1), "debit"),
            ),
            (
                panel(
                    "Vouchers",
                    ("Voucher", "Journal", "State"),
                    (
                        (1, "J1", "AR", "Posted"),
                        (2, "J2", "AP", "Posted"),
                        (4, "J3", "AR", "Draft"),
                        (7, "J3", "AR", "Posted"),
                        (9, "J4", "AR", "Draft"),
                    ),
                ),
                panel(
                    "Lines",
                    ("Line", "Voucher", "Side", "Account", "Cents", "Batch"),
                    (
                        (1, "L1", "J1", "Dr", "Cash", "800", "K1"),
                        (1, "L2", "J1", "Cr", "Due", "800", "K2"),
                        (2, "L3", "J2", "Dr", "Stock", "800", "K3"),
                        (2, "L4", "J2", "Cr", "Bank", "800", "K3"),
                        (7, "L5", "J3", "Dr", "Due", "900", "NONE"),
                        (7, "L6", "J3", "Cr", "Sales", "900", "K4"),
                    ),
                ),
            ),
        ),
    }


# Financial perturbations are applied before rendering. Opposite journal legs move together.
ADJUSTMENTS = {
    "reversal": ({"E1", "E5"}, 5),
    "aging": ({"B2", "B5"}, 4),
    "contract-gap": ({"V1", "V4"}, 4),
    "invoice-gap": ({"L1", "L3"}, 3),
    "journal": ({"L1", "L2", "L5", "L6"}, 5),
    "fee-cover": ({"F1", "F4"}, 5),
}


def perturb(seed, case, row):
    if not seed:
        return row
    keys, col = ADJUSTMENTS[case]
    fields = list(row)
    delta = 1 + number(seed, case) % (3 if case == "fee-cover" else 83)
    if row[1] in keys:
        fields[col] = str(int(fields[col]) + delta)
    if case == "invoice-gap" and row[1].startswith("L"):
        # The first bill reconciles, while the later one keeps its original discrepancy.
        fields[4] = str(int(fields[4]) + delta)
    return tuple(fields)


def one(rows):
    (r,) = rows
    return r


def collections(rows, key, status):
    signs = {"Receipt": 1, "Refund": -1}
    return sum(
        signs[kind] * int(amount)
        for _, _, parent, kind, amount, state in rows
        if parent == key and state == status
    )


def reconcile(case, a, b, day):
    if case == "reversal":
        _, invoice, currency, _ = max(row for row in a if row[-1] == "Issued")

        def subtotal(kind):
            return sum(
                int(row[5]) for row in b if row[2] == invoice and row[4] == kind and row[6] == "Posted"
            )

        charges, refunds = subtotal("Charge"), subtotal("Reversal")
        return {
            "invoice": invoice,
            "currency": currency,
            "posted": str(charges),
            "reversal": str(refunds),
            "net_charge": str(charges - refunds),
        }
    if case == "aging":
        buckets = {"current": 0, "recent": 0, "older": 0}
        due_dates = []
        for _, bill, vendor, due, amount in a:
            if vendor != "Lake":
                continue
            balance = int(amount) - sum(int(r[3]) for r in b if r[2] == bill and r[4] == "Paid")
            if balance < 0:
                raise ValueError("Overpayment in synthetic payables")
            if balance:
                age = day - int(due)
                buckets["current" if age <= 0 else "recent" if age <= 3 else "older"] += balance
                due_dates.append((int(due), bill))
        return dict(
            oldest=min(due_dates)[1],
            **{k: str(v) for k, v in buckets.items()},
            total=str(sum(buckets.values())),
        )
    if case == "contract-gap":
        visits = {row[1]: row for row in a}
        valid = [r for r in visits.values() if r[3] == "Completed"]
        contract = max(valid)[2]
        fees = [int(r[4]) for r in valid if r[2] == contract]
        paid = collections(b, contract, "Posted")
        return {
            "contract": contract,
            "count": str(len(fees)),
            "fees": str(sum(fees)),
            "paid": str(paid),
            "gap": str(sum(fees) - paid),
        }
    if case == "fee-cover":
        _, payment, _, start, end, limit, _ = one(
            r for r in a if r[-1] == "Paid" and r[2] == "ENT" and int(r[3]) <= day <= int(r[4])
        )
        used = [
            r[1]
            for r in b
            if r[2] == payment and r[4] == "Used" and int(start) <= int(r[3]) <= min(day, int(end))
        ]
        return {
            "payment": payment,
            "start": start,
            "end": end,
            "visit": one(used),
            "used": str(len(used)),
            "remaining": str(int(limit) - len(used)),
        }
    if case == "invoice-gap":
        bill = max(a)[2]
        lines = [r for r in a if r[2] == bill]
        total = sum(int(r[3]) for r in lines)
        reported = one({int(r[4]) for r in lines})
        paid = collections(b, bill, "Paid")
        due = total - paid
        return {
            "bill": bill,
            "charges": str(total),
            "receipts": str(paid),
            "due": str(due),
            "flag": "MATCH" if due == reported else "MISMATCH",
        }
    if case == "journal":
        vouchers = {row[1]: row for row in a}
        voucher = max(row for row in vouchers.values() if row[2:] == ("AR", "Posted"))[1]
        debit, credit = (one(r for r in b if r[2] == voucher and r[3] == side) for side in ("Dr", "Cr"))
        if debit[5] != credit[5]:
            raise ValueError("Unbalanced synthetic voucher")
        return {
            "voucher": voucher,
            "debit": debit[4],
            "credit": credit[4],
            "amount": debit[5],
            "batch": debit[6],
        }
    raise ValueError("Unknown finance task")
