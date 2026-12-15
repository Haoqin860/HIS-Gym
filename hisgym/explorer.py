"""Build an offline, self-contained data viewer from the package, without network calls."""

import json

from .catalog import DATA, by_id, load
from .design import blueprints


def export(path):
    payload = {
        "tasks": load("tasks.csv"),
        "designs": {
            r["id"]: {
                k: r[k]
                for k in (
                    "bind_zh",
                    "foil_zh",
                    "evidence_update",
                    "boundary_zh",
                    "preserve_zh",
                    "observe_zh",
                    "process_foil_zh",
                    "practice_rule",
                    "practice_selector",
                    "review_rule",
                    "foil_keys",
                )
            }
            for r in blueprints()
        },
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
