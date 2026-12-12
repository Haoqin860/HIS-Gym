"""Build an offline, self-contained data viewer from the package, without network calls."""

import json

from .catalog import DATA, by_id, load


def export(path):
    payload = {
        "tasks": load("tasks.csv"),
        "sites": load("hospitals.csv"),
        "envs": load("environments.json"),
        "cases": load("native_cases.csv"),
        "cards": by_id("cards.jsonl"),
        "rules": by_id("rubrics.jsonl"),
        "bindings": load("frozen_bindings.csv"),
        "issues": by_id("issues.csv"),
        "sources": by_id("attribution.csv"),
        "alternates": load("alternates.jsonl"),
    }
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    template = (DATA / "explorer.html").read_text(encoding="utf-8")
    with path.open("x", encoding="utf-8") as out:
        out.write(template.replace("/*PAYLOAD*/null", encoded))
