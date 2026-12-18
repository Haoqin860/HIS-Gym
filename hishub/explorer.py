"""Render the checked-in study as a standalone, network-free document."""

import json

from .catalog import AXES, DATA, by_id, load, tasks_with_labels


def export(path):
    data = {
        "tasks": tasks_with_labels(),
        "categories": load("categories.csv"),
        "profiles": AXES,
        "sites": by_id("hospitals.csv", "site"),
        "conditions": load("conditions.csv"),
        "rules": by_id("rubrics.jsonl", "rule"),
        "edition": load("release.json"),
    }
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    template = (DATA / "explorer.html").read_text(encoding="utf-8")
    with path.open("x", encoding="utf-8", newline="\n") as out:
        out.write(template.replace("/*PAYLOAD*/null", encoded))
