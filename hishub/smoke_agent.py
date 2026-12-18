"""Scripted integration test for the public desk. Deliberately not a model."""

import base64
import json
import struct
import sys


def action(message, case, negative):
    png = base64.b64decode(message["png_base64"], validate=True)
    if png[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack(">II", png[16:24]) != (1200, 768):
        raise ValueError("Unexpected frame")

    def click(x, y):
        return {"type": "click", "x": x, "y": y}

    def finish(answer=""):
        return {"type": "finish", "answer": answer}

    wrong_chart = negative and case in ("contact", "lab")
    actions = [click(203, 306 if wrong_chart else 407)]
    if message["role"] == "Doctor":
        actions += [finish("MISSED" if negative else "ARRIVED")]
    elif case == "dedup":
        actions += [click(203, 306), finish("MERGE" if negative else "REVIEW")]
    elif case == "identity":
        actions += [finish("A115/0111" if negative else "B204/0162")]
    else:
        value = {
            "contact": "555-0136",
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
    print(json.dumps(action(json.load(sys.stdin), sys.argv[1], sys.argv[2] == "wrong")))
