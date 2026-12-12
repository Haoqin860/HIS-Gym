"""Connectivity check. Finish immediately without attempting the task."""

import base64
import json
import sys

obs = json.load(sys.stdin)
if obs["protocol"] != "hisgym/1" or not base64.b64decode(obs["png_base64"]).startswith(b"\x89PNG"):
    raise ValueError("Invalid observation")
print(json.dumps({"type": "finish", "answer": ""}))
