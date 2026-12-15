"""Scripted integration test for the public desk. Deliberately not a model."""

import base64
import json
import struct
import sys

from .variants import identifier, number, ordering, phone

# Literal, independently transcribed integration vectors. Never exported to the agent protocol.
VECTORS = {
    "reversal": (
        "invoice currency posted reversal net_charge",
        "I1 CNY 12650 1300 11350",
        "I2 USD 9200 600 8600",
        "reversal",
        "1950",
        "1250",
    ),
    "aging": (
        "oldest current recent older total",
        "B1 800 800 600 2200",
        "B2 700 350 1300 2350",
        "recent",
        "0",
        "0",
    ),
    "contract-gap": (
        "contract count fees paid gap",
        "C1 2 2100 1650 450",
        "C2 2 1750 1900 -150",
        "paid",
        "1750",
        "1800",
    ),
    "fee-cover": (
        "payment start end visit used remaining",
        "F1 1 5 V3 1 2",
        "F4 6 11 V5 1 3",
        "visit",
        "V2",
        "V4",
    ),
    "invoice-gap": (
        "bill charges receipts due flag",
        "B1 2600 2100 500 MATCH",
        "B2 1600 1300 300 MISMATCH",
        "receipts",
        "2600",
        "1500",
    ),
    "journal": (
        "voucher debit credit amount batch",
        "J1 Cash Due 800 K1",
        "J3 Due Sales 900 NONE",
        "batch",
        "K2",
        "K4",
    ),
    "beds": ("current previous transfer day", "B12 B11 T1 4", "B14 B12 T4 8", "transfer", "T2", "T5"),
    "fluid": (
        "shift intake_ml output_ml signer unsigned",
        "S1 500 220 N4 F3",
        "S2 400 300 N5 F6",
        "intake_ml",
        "650",
        "460",
    ),
    "imaging": ("request accession report revision", "Q2 A21 R2 1", "Q4 A42 R6 2", "report", "R3", "R7"),
    "deposits": (
        "period receipt refund balance difference",
        "P1 D1 D2 1650 0",
        "P2 D4 D5 2020 -20",
        "balance",
        "1730",
        "2000",
    ),
    "stock": ("period received issued close variance", "K1 12 7 45 0", "K2 3 9 39 2", "close", "39", "41"),
    "staff-link": (
        "user employee practitioner specialty",
        "U2 E2 P3 ENT",
        "U4 E4 P5 Rehab",
        "practitioner",
        "P2",
        "P6",
    ),
    "execution": (
        "stopped active signed_execution execution_order",
        "O11 O17 E44 O17",
        "O17 O23 E63 O23",
        "signed_execution",
        "E48",
        "E69",
    ),
    "followup": (
        "appointment date clinic source",
        "B22 2031-05-02 North S13",
        "B32 2031-05-06 East S31",
        "source",
        "S21",
        "S46",
    ),
    "pending-lab": ("request line item completed_line", "Q1 L2 B L1", "Q3 L4 A L5", "line", "L3", "L5"),
    "overlap": ("first second start end", "C1 C4 4 6", "C2 C5 9 12", "second", "C2", "C4"),
    "collision": (
        "first second doctor1 doctor2 time",
        "A1 A3 Gray Lin 10:30",
        "A2 A5 Park Day 11:15",
        "second",
        "A4",
        "A3",
    ),
    "signatures": ("batch signed signer pending", "K7 I1 N3 I2", "K9 I4 N6 I3", "signed", "I2", "I3"),
}


def vector(case, late, negative, seed=0):
    keys, early, later, field, wrong, wrong_late = VECTORS[case]
    result = dict(zip(keys.split(), (later if late else early).split(), strict=True))
    if negative:
        result[field] = wrong_late if late else wrong
    money = {
        "reversal": ["posted", "net_charge"],
        "aging": ["recent", "total"],
        "contract-gap": ["fees", "gap"],
        "fee-cover": ["remaining"],
        "invoice-gap": ["charges", "due"],
        "journal": ["amount"],
    }
    if seed and case in money:
        delta = 1 + number(seed, case) % (3 if case == "fee-cover" else 83)
        for k in money[case]:
            if not (negative and k == field):
                result[k] = str(int(result[k]) + delta)
        if case == "aging" and late:
            # B2 rolls out of the recent bucket and B5 enters it.
            result["older"] = str(int(result["older"]) + delta)
            result["total"] = str(int(result["total"]) + delta)
    if negative:
        # Realistic internally consistent wrong answers, including a balanced misclassification.
        if case == "aging":
            result["older"] = str(int(result["total"]) - int(result["current"]))
        if case == "reversal":
            result["net_charge"] = str(int(result["posted"]) - int(result["reversal"]))
        if case == "contract-gap":
            result["gap"] = str(int(result["fees"]) - int(result["paid"]))
        if case == "invoice-gap":
            result["due"] = str(int(result["charges"]) - int(result["receipts"]))
            result["flag"] = "MATCH" if late else "MISMATCH"
    if seed and case in ("stock", "deposits"):
        adjustments = [
            1 + number(seed, f"{case}/in/{period}") % 37 for period in range(1, 3 if late else 2)
        ]
        closing = "balance" if case == "deposits" else "close"
        result[closing] = str(int(result[closing]) + sum(adjustments))
        if case == "stock":
            result["received"] = str(int(result["received"]) + adjustments[-1])
    return json.dumps({k: identifier(seed, v) for k, v in result.items()})


def action(message, case, negative, late=False, seed=0):
    png = base64.b64decode(message["png_base64"], validate=True)
    if png[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack(">II", png[16:24]) != (1200, 768):
        raise ValueError("Unexpected frame")

    def click(x, y):
        return {"type": "click", "x": x, "y": y}

    def finish(answer=""):
        return {"type": "finish", "answer": answer}

    wrong_chart = negative and case in ("contact", "lab")
    queue = ordering(seed, late, case in VECTORS)
    selected = "B204" if case in VECTORS or late == wrong_chart else "A115"

    def select(key):
        return click(203, 306 + 102 * queue.index(key))

    actions = [select(selected)]
    if case in VECTORS:
        actions += [click(478, 319), click(697, 319), finish(vector(case, late, negative, seed))]
        return actions[message["step"]]
    if message["role"] == "Doctor":
        actions += [finish("MISSED" if negative else "ARRIVED")]
    elif case == "dedup":
        actions += [
            select("A115" if selected == "B204" else "B204"),
            finish("MERGE" if negative else ("POSSIBLE" if late else "REVIEW")),
        ]
    elif case == "identity":
        actions += [
            finish(("A115/" + phone(seed, 0)[-4:]) if negative != late else ("B204/" + phone(seed, 1)[-4:]))
        ]
    else:
        value = {
            "contact": phone(seed, 3),
            "lab": "7.2",
            "arrival": "MISSED" if negative else "ARRIVED",
            "absence": "ARRIVED" if negative else "MISSED",
            "note": "Letter posted." if negative else "Follow-up letter requested.",
        }[case]
        actions += [
            click(625, 468),
            {"type": "press", "key": "Ctrl+a"},
            {"type": "type", "text": value},
            click(535, 542),
            finish(),
        ]
    return actions[message["step"]]


if __name__ == "__main__":
    print(
        json.dumps(
            action(
                json.load(sys.stdin),
                sys.argv[1],
                sys.argv[2] == "wrong",
                sys.argv[3] == "followup",
                int(sys.argv[4]),
            )
        )
    )
