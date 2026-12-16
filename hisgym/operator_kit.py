"""Offline source verification. The public wheel contains digests, never native databases."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import qualification
from .bundle import digest, require
from .native import REVISION
from .protocol import decode
from .rubric import fingerprint

RECORD = Path(__file__).with_name("operator_sources.json")
PIN = "66535b9432d31bdd0eb7d84ac013d7f8120e1232b509662747c75120ba89619a"
SCHEMA = "his/operator-sources/1"


def key(case):
    return fingerprint(
        [case["commit"], case["family"], None if case["family"] == "legacy" else case["product"]]
    )


def validate_tree(path, record):
    path = Path(path)
    require(path.is_dir() and path.resolve() == path.absolute(), "Missing or linked source folder")
    table = {}
    for f in path.rglob("*"):
        require(not f.is_symlink(), "Unexpected link in native source")
        if not f.is_dir():
            require(f.is_file(), "Unexpected native source")
            table[f.relative_to(path).as_posix()] = digest(f)
    sha = hashlib.sha256(json.dumps(table, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    require(len(table) == record["files"] and sha == record["tree_sha256"], "Source inventory changed")
    return sha


def confirm(case, proof):
    require(
        proof["pilot_revision"] == REVISION
        and proof["revision"] == case["commit"]
        and proof["family"] == case["family"]
        and proof["lock"] == case["lock"],
        "Wrong operator revision",
    )
    if case["family"] != "legacy":
        require(
            proof["version"] == case["condition"] and proof["product"] == case["product"], "Wrong product"
        )
        if case["family"] not in ("contact_v4", "agenda", "recordings"):
            expected = proof["adapter_pin"]
            if case["family"] != "index":
                expected = fingerprint([case["lock"], expected])
            require(case["adapter_sha256"] == expected, "Wrong adapter pin")
        else:
            require(case["adapter_sha256"] == case["lock"], "Wrong write task lock")
    else:
        require(proof["product"] is proof["version"] is proof["adapter_pin"] is None, "Wrong legacy source")
    return True


def inventory():
    require(not RECORD.is_symlink() and digest(RECORD) == PIN, "Missing or edited source inventory")
    reference = decode(RECORD.read_bytes())
    require(
        reference["schema"] == SCHEMA and reference["registry"] == qualification.PIN,
        "Source registry conflict",
    )
    bindings = qualification.inventory()
    require(reference["groups"].keys() == {key(x) for x in bindings.values()}, "Source coverage mismatch")
    for case in bindings.values():
        confirm(case, reference["groups"][key(case)])
    return reference


def verify(folder, case=None):
    folder = Path(folder)
    meta = inventory()
    require(
        not (folder / "manifest.json").is_symlink() and digest(folder / "manifest.json") == PIN,
        "Wrong source kit manifest",
    )
    ids = [key(case)] if case is not None else list(meta["groups"])
    for i in ids:
        validate_tree(folder / i, meta["groups"][i])
    return (folder / ids[0]) if case is not None else len(ids)
