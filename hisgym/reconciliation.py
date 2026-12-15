"""Six public two-register exercises. These are synthetic projections of catalog objectives."""

from . import finance

# Nonclinical queues reuse the desk's list/detail layout but carry no patient demographics.
WORKSPACES = {
    **finance.WORKSPACES,
    "stock": (
        ("Harbor stores", "West", "Main"),
        ("Harbor stores", "East", "Main"),
        ("Harbor stores", "East", "Annex"),
    ),
    "staff-link": (
        ("Access roster", "West", "Day"),
        ("Access roster", "East", "Day"),
        ("Access roster", "East", "Night"),
    ),
}


def cases(case, panel):
    return {
        "beds": case(
            "UT-5EE0340C80CD",
            "Ward nurse",
            "Bed history",
            "Find the current occupancy and its immediate predecessor for this stay. "
            "Use the posted transfer ending that predecessor at the current start. Ignore reservations and drafts. "
            "Return the transfer ID, previous bed, current bed and handoff day.",
            (
                ("current", 20, "Current bed on open occupancy", (0,)),
                ("previous", 20, "Closed bed ending when current stay began", (0,), "current"),
                ("transfer", 30, "Posted transfer links both occupancy IDs", (0, 1), "previous"),
                ("day", 20, "Boundary matches both periods and transfer", (0, 1), "transfer"),
            ),
            (
                panel(
                    "Occupancy",
                    ("Period", "Bed", "From", "Until", "State"),
                    (
                        (1, "P1", "B11", "1", "-", "Open"),
                        (4, "P1", "B11", "1", "4", "Closed"),
                        (4, "P2", "B12", "4", "-", "Open"),
                        (5, "P3", "B18", "7", "-", "Reserved"),
                        (8, "P2", "B12", "4", "8", "Closed"),
                        (8, "P4", "B14", "8", "-", "Open"),
                    ),
                ),
                panel(
                    "Transfers",
                    ("Transfer", "Old", "New", "At", "State"),
                    (
                        (4, "T1", "P1", "P2", "4", "Posted"),
                        (5, "T2", "P2", "P3", "7", "Draft"),
                        (7, "T2", "P2", "P3", "7", "Cancelled"),
                        (8, "T4", "P2", "P4", "8", "Posted"),
                        (9, "T5", "P4", "P3", "10", "Draft"),
                    ),
                ),
            ),
        ),
        "fluid": case(
            "UT-B8DF94F49B4A",
            "Ward nurse",
            "Fluid ledger",
            "For the latest shift in the fluid register, count only lines with a current Signed attestation. "
            "Report the shift, total intake and output as integer mL (1 L = 1000 mL), "
            "the signing staff ID on the signed output and the unsigned input line.",
            (
                ("shift", 15, "Most recently released shift", (0,)),
                ("intake_ml", 25, "Signed intake normalized to mL", (0, 1), "shift"),
                ("output_ml", 20, "Signed output normalized to mL", (0, 1), "shift"),
                ("signer", 15, "Staff on signed output", (0, 1), "output_ml"),
                ("unsigned", 15, "Draft input line excluded", (0, 1), "shift"),
            ),
            (
                panel(
                    "Fluid entries",
                    ("Line", "Shift", "Flow", "Value", "Unit"),
                    (
                        (4, "F1", "S1", "In", "0.5", "L"),
                        (4, "F2", "S1", "Out", "220", "mL"),
                        (5, "F3", "S1", "In", "150", "mL"),
                        (8, "F4", "S2", "Out", "0.3", "L"),
                        (8, "F5", "S2", "In", "400", "mL"),
                        (9, "F6", "S2", "In", "60", "mL"),
                    ),
                ),
                panel(
                    "Attestations",
                    ("Line", "State", "Staff"),
                    (
                        (4, "F1", "Signed", "N2"),
                        (4, "F2", "Signed", "N4"),
                        (5, "F3", "Draft", "N2"),
                        (6, "F3", "Signed", "N2"),
                        (8, "F4", "Signed", "N5"),
                        (8, "F5", "Signed", "N6"),
                        (9, "F6", "Draft", "N6"),
                    ),
                ),
            ),
        ),
        "imaging": case(
            "UT-43E9BAC04DDA",
            "Imaging review",
            "Report linkage",
            "For the newest completed XR request, link the current Final report by request ID AND accession. "
            "Return the request ID, accession, report ID and revision number. Ignore withdrawn and draft reports.",
            (
                ("request", 20, "Latest completed XR request", (0,)),
                ("accession", 20, "Accession from that request", (0,), "request"),
                ("report", 30, "Final report linked by both identifiers", (0, 1), "accession"),
                ("revision", 20, "Final revision on the linked report", (1,), "report"),
            ),
            (
                panel(
                    "Requests",
                    ("ID", "Type", "Access", "State"),
                    (
                        (1, "Q1", "XR", "A10", "Complete"),
                        (3, "Q2", "XR", "A21", "Complete"),
                        (4, "Q3", "US", "A37", "Complete"),
                        (7, "Q4", "XR", "A42", "Complete"),
                        (9, "Q5", "XR", "A51", "Pending"),
                    ),
                ),
                panel(
                    "Reports",
                    ("ID", "Request", "Access", "Rev", "State"),
                    (
                        (2, "R1", "Q1", "A10", "1", "Final"),
                        (3, "R2", "Q2", "A21", "1", "Final"),
                        (4, "R3", "Q2", "A21", "2", "Draft"),
                        (5, "R4", "Q3", "A37", "1", "Final"),
                        (7, "R5", "Q4", "A42", "1", "Withdrawn"),
                        (8, "R6", "Q4", "A42", "2", "Final"),
                        (10, "R7", "Q4", "A42", "3", "Draft"),
                    ),
                ),
            ),
        ),
        "deposits": case(
            "UT-DF8E64CEAD85",
            "Deposit cashier",
            "Deposit reconciliation",
            "Reconcile the latest period. Use only Posted entries for that period. "
            "Return the period ID, receipt ID, refund ID, calculated closing balance in cents "
            "(opening plus receipt less refund), and the signed difference in cents (reported minus calculated). "
            "Use integer strings with no plus sign.",
            (
                ("period", 10, "Current period in the balance register", (0,)),
                ("receipt", 20, "Single posted receipt in period", (0, 1), "period"),
                ("refund", 20, "Single posted refund in period", (0, 1), "period"),
                (
                    "balance",
                    25,
                    "Recomputed cents, excluding void and draft items",
                    (0, 1),
                    "receipt",
                    "refund",
                ),
                ("difference", 15, "Reported balance less calculated balance", (0, 1), "balance"),
            ),
            (
                panel(
                    "Balances",
                    ("Period", "Open ¢", "Reported ¢"),
                    ((5, "P1", "1000", "1650"), (10, "P2", "1650", "2000")),
                ),
                panel(
                    "Transactions",
                    ("ID", "Period", "Kind", "Cents", "State"),
                    (
                        (1, "D1", "P1", "Receipt", "800", "Posted"),
                        (3, "D2", "P1", "Refund", "150", "Posted"),
                        (4, "D3", "P1", "Receipt", "80", "Void"),
                        (6, "D4", "P2", "Receipt", "550", "Posted"),
                        (8, "D5", "P2", "Refund", "180", "Posted"),
                        (9, "D6", "P2", "Refund", "20", "Draft"),
                    ),
                ),
            ),
        ),
        "stock": case(
            "UT-2732EBB59FEB",
            "Stock auditor",
            "Stock reconciliation",
            "For the latest count of item Z, total posted inbound and outbound units in its period. "
            "Exclude void entries and other items. Return the period, received, issued, "
            "calculated close (opening plus received less issued), and variance (count minus calculated close). "
            "Use integer strings for quantities, without plus signs.",
            (
                ("period", 10, "Latest Z count period", (0,)),
                ("received", 20, "Posted inbound units of Z in period", (0, 1), "period"),
                ("issued", 20, "Posted outbound units of Z in period", (0, 1), "period"),
                ("close", 20, "Recomputed closing quantity", (0, 1), "received", "issued"),
                ("variance", 20, "Count minus calculated close", (0, 1), "close"),
            ),
            (
                panel(
                    "Counts",
                    ("Period", "Item", "Opening", "Count"),
                    ((5, "K1", "Z", "40", "45"), (10, "K2", "Z", "45", "41")),
                ),
                panel(
                    "Movements",
                    ("ID", "Period", "Item", "Flow", "Qty", "State"),
                    (
                        (1, "M1", "K1", "Z", "In", "12", "Posted"),
                        (2, "M2", "K1", "Z", "Out", "7", "Posted"),
                        (4, "M3", "K1", "Y", "Out", "6", "Posted"),
                        (6, "M4", "K2", "Z", "In", "3", "Posted"),
                        (7, "M5", "K2", "Z", "Out", "9", "Posted"),
                        (9, "M6", "K2", "Z", "In", "2", "Void"),
                    ),
                ),
            ),
        ),
        "staff-link": case(
            "UT-5AC21DEB6E4F",
            "Access administrator",
            "Practitioner mapping",
            "For login lake, locate the only enabled user and its linked employee. "
            "Report the user ID, employee ID, the unique Active practitioner on that employee and its specialty. "
            "Do not modify access or report any other accounts.",
            (
                ("user", 20, "Only enabled user for specified login", (0,)),
                ("employee", 20, "Employee linked to that user", (0,), "user"),
                (
                    "practitioner",
                    30,
                    "Unique active practitioner linked by employee ID",
                    (0, 1),
                    "employee",
                ),
                ("specialty", 20, "Specialty of the active practitioner", (1,), "practitioner"),
            ),
            (
                panel(
                    "Accounts",
                    ("User", "Login", "Employee", "State"),
                    (
                        (1, "U1", "lake", "E1", "Disabled"),
                        (2, "U2", "lake", "E2", "Enabled"),
                        (3, "U3", "lakes", "E3", "Enabled"),
                        (7, "U2", "lake", "E2", "Disabled"),
                        (8, "U4", "lake", "E4", "Enabled"),
                    ),
                ),
                panel(
                    "Practitioners",
                    ("ID", "Employee", "Specialty", "State"),
                    (
                        (1, "P1", "E1", "ENT", "Active"),
                        (2, "P2", "E2", "Neuro", "Expired"),
                        (2, "P3", "E2", "ENT", "Active"),
                        (3, "P4", "E3", "Neuro", "Active"),
                        (8, "P5", "E4", "Rehab", "Active"),
                        (9, "P6", "E4", "ENT", "Pending"),
                    ),
                ),
            ),
        ),
    }


def reconcile(name, a, b):
    """Reconstruct one answer from released rows in the two independent registers."""
    from decimal import Decimal

    def only(values):
        (value,) = values
        return value

    def latest(rows):
        return {r[1]: r for r in rows}

    if name == "beds":
        periods = latest(a)
        current = only(r for r in periods.values() if r[5] == "Open")
        _, key, old, new, day, _ = only(
            r for r in latest(b).values() if r[5] == "Posted" and r[3] == current[1]
        )
        previous = periods[old]
        if previous[5] != "Closed" or previous[4] != day or periods[new][3] != day:
            raise ValueError("Inconsistent handoff boundary")
        return {"current": current[2], "previous": previous[2], "transfer": key, "day": day}
    if name == "fluid":
        shift = max(a)[2]
        events = latest(b)
        rows = [r for r in a if r[2] == shift]

        def total(flow):
            value = sum(
                Decimal(v) * {"L": 1000, "mL": 1}[unit]
                for _, ref, _, side, v, unit in rows
                if side == flow and events[ref][2] == "Signed"
            )
            return str(int(value))

        out = only(r[1] for r in rows if r[3] == "Out" and events[r[1]][2] == "Signed")
        missing = only(r[1] for r in rows if r[3] == "In" and events[r[1]][2] == "Draft")
        return {
            "shift": shift,
            "intake_ml": total("In"),
            "output_ml": total("Out"),
            "signer": events[out][3],
            "unsigned": missing,
        }
    if name == "imaging":
        _, req, _, acc, _ = max(r for r in a if r[2] == "XR" and r[4] == "Complete")
        _, report, _, _, rev, _ = only(
            r for r in latest(b).values() if r[2:4] == (req, acc) and r[5] == "Final"
        )
        return {"request": req, "accession": acc, "report": report, "revision": rev}
    if name == "deposits":
        _, period, opening, reported = max(a)
        rows = [r for r in b if r[2] == period and r[5] == "Posted"]
        receipt = only(r for r in rows if r[3] == "Receipt")
        refund = only(r for r in rows if r[3] == "Refund")
        balance = int(opening) + int(receipt[4]) - int(refund[4])
        return {
            "period": period,
            "receipt": receipt[1],
            "refund": refund[1],
            "balance": str(balance),
            "difference": str(int(reported) - balance),
        }
    if name == "stock":
        _, period, _, opening, count = max(r for r in a if r[2] == "Z")

        def total(flow):
            return sum(int(r[5]) for r in b if r[2:5] == (period, "Z", flow) and r[6] == "Posted")

        inbound, outbound = total("In"), total("Out")
        close = int(opening) + inbound - outbound
        return {
            "period": period,
            "received": str(inbound),
            "issued": str(outbound),
            "close": str(close),
            "variance": str(int(count) - close),
        }
    if name == "staff-link":
        _, user, _, emp, _ = only(r for r in latest(a).values() if r[2] == "lake" and r[4] == "Enabled")
        _, practitioner, _, specialty, _ = only(
            r for r in latest(b).values() if r[2] == emp and r[4] == "Active"
        )
        return {"user": user, "employee": emp, "practitioner": practitioner, "specialty": specialty}
    raise ValueError("Unregistered reconciliation")
