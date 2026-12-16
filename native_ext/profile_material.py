"""Bind only the two legacy tasks to the frozen six-profile H30 receipts. File-only."""

from __future__ import annotations

import json
import re
from datetime import datetime
from hashlib import sha256
from urllib.parse import unquote

from hisgym.bundle import MANIFEST, RELEASE, digest, inventory, require
from hisgym.catalog import site_pins
from hisgym.rubric import fingerprint

PRIOR = "593ba55d6ceff6ff70bbc6bc034bf0771f233a9a89d976c3df6e9f527c4b3f00"
OLD = "his-gym-unified-20261201"
FROZEN = "five-his-six-profiles-expansion-20261125"
SOURCE = "30院API操作训练卡-精简版.jsonl"
BOOK = "exports/api-training-cards-compact-20261128T122944Z"
M = "marley"
O = "openhospital"
TASKS = {M: "UT-AE1BBAEEC438", O: "UT-2188DC1CD77F"}


def archive(root, expected):
    manifest = (root / "SHA256SUMS").read_bytes()
    require(sha256(manifest).hexdigest() == expected, "manifest")
    lines = manifest.decode().splitlines()
    table = {k: h for h, k in (line.split("  ", 1) for line in lines)}
    require(len(table) == len(lines), "manifest_entries")

    def read(name):
        path = root / name
        require(path.resolve().is_relative_to(root.resolve()), "path")
        content = path.read_bytes()
        require(sha256(content).hexdigest() == table[name], "input_pin")
        return list(map(json.loads, content.splitlines()))

    return read


def sources(project):
    bench = project / "benchmarks"
    base = bench / RELEASE
    require({k: v["component_manifest_sha256"] for k, v in inventory(base).items()} == site_pins(), "sites")
    read = archive(base, MANIFEST)
    old = archive((base if (base / OLD).is_dir() else bench) / OLD, PRIOR)
    mapping = read("delivery/all-instance-mapping.jsonl")
    index = read("delivery/evidence-index.jsonl")
    cache = {}
    selected = {}
    for product, t in TASKS.items():
        for i in range(1, 7):
            h = f"H30-{product.upper()}-P{i:02d}"
            key = "h30/" + h
            (entry,) = (r for r in mapping if r["task_id"] == t and r["hospital_key"] == key)
            (link,) = (r for r in index if r["instance_key"] == entry["instance_key"])
            require(
                entry["native_three_way_pass"] is True
                and link["scores"] == [1, 0, 1]
                and all(entry[k] == link[k] for k in ("task_id", "hospital_key", "source_card")),
                "link",
            )
            name, n = link["evidence_file"], link["evidence_line"]
            prefix = "../" + OLD + "/"
            if name not in cache:
                cache[name] = (old if name.startswith(prefix) else read)(name.removeprefix(prefix))
            require(type(n) is int and n > 0, "ordinal")
            receipt = cache[name][n - 1]
            require(
                receipt["passed"] is True
                and receipt["hospital_key"] == key
                and (receipt.get("instance_key") or receipt.get("task_key")) == entry["instance_key"],
                "receipt",
            )
            pin = receipt["fixture_sha256" if product == M else "snapshot_sha256"]
            require(re.fullmatch("[0-9a-f]{64}", pin), "snapshot")
            selected[product, i] = (entry, pin, receipt)
    cards = {}
    for product in TASKS:
        if product == M:
            file = project.parent / "yangwang" / FROZEN / BOOK / SOURCE
        else:
            folder = bench / "his-task-library-20261201/sources/h30"
            found = sorted(folder.rglob(SOURCE))
            require(found and len({digest(f) for f in found}) == 1, "book_count")
            file = found[0]
        raw = file.read_bytes()
        cards[product] = (sha256(raw).hexdigest(), raw.splitlines())
    return selected, cards


def match(project, product, i, materials):
    from pilot import marley_note as m
    from pilot import openhospital_lab as o

    sites, books = materials
    mapping, pin, receipt = sites[product, i]
    book, lines = books[product]
    h = f"H30-{product.upper()}-P{i:02d}"
    names = {mapping[k].removeprefix("h30/") for k in ("source_card", "instance_key")}
    rows = []
    for line, blob in enumerate(lines, 1):
        d = json.loads(blob)
        if d.get("task_id") in names:
            rows.append((line, blob, d))
    require(len(rows) == 1, "card_count")
    line, blob, card = rows[0]
    key = card["task_id"]
    grant = sha256(blob).hexdigest()
    require(card.get("hospital_id", h) == h and key.startswith(h + "-"), "hospital")
    given = card["learner_input"]["public_instruction"]["given"]
    details = dict(
        line=mapping.get("source_line") == line,
        same_id=mapping["source_card"] == mapping["instance_key"],
        receipt_runs=type(receipt.get("runs")) is dict,
    )
    if product == M:
        note = dict(
            patient=given["patient_id"],
            practitioner=given["practitioner"],
            reference_doc="Patient Encounter",
            reference_name=given["source_encounter"],
            note=given["note_text"],
        )
        step = card["api_workflow"]["steps"][0]
        require(
            step["method"] == "POST"
            and unquote(step["path"]) == "/api/resource/Clinical Note"
            and step["body"] == note
            and len(note["note"].splitlines()) == 1
            and note["note"] != m.WRONG_NOTE,
            "note_flow",
        )
        if i == 1:
            require(line == 889 and key == m.SOURCE and grant == m.CARD_SHA, "control_card")
        release = project.parent / "yangwang" / FROZEN / "runtime"
        paths = []
        candidates = []
        aliases = 0
        skipped = 0
        waves = sorted(release.glob("marley-w[0-9]*"), key=lambda f: (f.name != "marley-w5", f.name))
        for base in waves:
            if not re.fullmatch("marley-w[0-9]+", base.name):
                continue
            folder = base / "operator-private/fixtures" / h
            if not folder.is_dir():
                continue
            for f in sorted(folder.glob("*/native.sql.gz")):
                # A different wave may contain a link to the original site folder.
                # Skip unrelated links without reading them. A binding still needs
                # both the exact historical receipt and the exact card identity.
                target = f.resolve()
                owned = target.is_relative_to(folder.resolve()) and target.is_relative_to(release.resolve())
                same_site = (
                    target.is_relative_to(release.parent.resolve())
                    and h in target.parts
                    and target.name == "native.sql.gz"
                )
                addressed = target.name == pin and target.is_relative_to(project.parent.resolve())
                if not (owned or same_site or addressed) or not target.is_file():
                    skipped += 1
                    continue
                candidates.append(f)
                if digest(target) == pin:
                    if any(existing.samefile(target) for existing in paths):
                        aliases += 1
                    else:
                        paths.append(f)
        blob_file = (
            project / "benchmarks/his-gym-preflight-assets-20261201/source-material/objects" / pin[:2] / pin
        )
        obj = blob_file.is_file() and digest(blob_file) == pin
        details.update(
            has_source=bool(candidates),
            aliases=aliases,
            skipped=skipped,
            candidates=len(candidates),
            one_cold=len(paths) == 1,
            archive_object=obj,
            wave5=any(f.parents[4].name == "marley-w5" for f in paths),
        )
        if not paths and obj:
            paths = [blob_file]
            details["one_cold"] = True
        if not paths:
            return (
                details,
                fingerprint([book, grant, pin, line, key, mapping["instance_key"], None]),
                None,
                card,
            )
        path = paths[0]
        with path.open("rb") as archive:
            require(archive.read(2) == b"\x1f\x8b", "cold_compression")
        if i == 1:
            require(
                pin == m.COLD_SHA and path.parent.name == "g03-community-opd-finalized-encounter-native-v1",
                "control_note_dump",
            )
    else:
        if i == 1:
            require("h30/" + key == o.SOURCE and grant == o.CARD, "control_card")
        require(card["fixture"]["initial_state"]["SQL_sha256"] == pin, "lab_binding")
        if i == 1:
            require(pin == o.DUMP, "control_lab_dump")
        path = (
            project / "benchmarks/his-gym-preflight-assets-20261201/source-material/objects" / pin[:2] / pin
        )
        require(path.is_file() and digest(path) == pin, "lab_dump")
        require(
            not re.search(rb"(?im)^\s*(?:use\s|(?:create|drop)\s+database)", path.read_bytes()), "lab_sql"
        )
        require(
            int(given["patient_code"]) > 0
            and set(("patient_name", "lab_datetime", "result", "exam_name", "exam_code", "material"))
            <= given.keys(),
            "lab_keys",
        )
        stamp = datetime.fromisoformat(given["lab_datetime"])
        details.update(
            time=not stamp.second and not stamp.microsecond,
            ascii=given["exam_name"].isascii(),
            original_material=given["material"] == "Blood",
        )
    stamp = fingerprint([book, grant, pin, line, key, mapping["instance_key"], path.parent.name])
    return details, stamp, path, card


def main():
    import os

    from pilot.__main__ import PROJECT, emit

    emit(phase="preflight", step=0, of=1, unit="checks")
    print(
        "PROFILE_CONFIG",
        json.dumps(dict(version=3, revision=os.environ["ORX_COMMIT"], planned=12, services=0, requests=0)),
    )
    try:
        materials = sources(PROJECT)
    except Exception as exc:
        import traceback

        print(
            "PROFILE_PREFLIGHT",
            type(exc).__name__,
            [t.lineno for t in traceback.extract_tb(exc.__traceback__) if t.filename == __file__],
        )
        raise SystemExit(1)
    emit(step=1, m={"scheduled": 12})
    emit(phase="rollout", step=0, of=12, unit="bindings")
    seen = []
    rows = []
    for product in TASKS:
        marks = []
        for i in range(1, 7):
            row = dict(product=product, profile=i, passed=False)
            try:
                details, pin, *_ = match(PROJECT, product, i, materials)
                marks.append(pin)
                row.update(details, binding=pin)
                row["passed"] = all(
                    details[k]
                    for k in (("time", "ascii", "original_material") if product == O else ("one_cold",))
                )
            except Exception as exc:
                import traceback

                row.update(
                    error=type(exc).__name__,
                    at=[t.lineno for t in traceback.extract_tb(exc.__traceback__) if t.filename == __file__],
                )
            rows.append(row)
            print("PROFILE_ROW", json.dumps(row, sort_keys=True))
            emit(
                step=len(rows),
                m={
                    "matched": sum(r["passed"] for r in rows),
                    "unresolved": sum(not r["passed"] for r in rows),
                },
            )
        seen.append((product, fingerprint(marks)))
    emit(phase="export", step=0, of=1, unit="checks")
    print(
        "PROFILE_AUDIT",
        json.dumps(
            dict(
                groups=seen,
                verified=sum(r["passed"] for r in rows),
                planned=len(rows),
                summary=fingerprint(rows),
                services=0,
                requests=0,
            )
        ),
    )
    emit(step=1, m={"complete": sum(r["passed"] for r in rows)})


if __name__ == "__main__":
    main()
