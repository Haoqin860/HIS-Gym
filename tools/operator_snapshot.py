"""Rebuild a pinned native source kit on an offline host.

Only previously reviewed source modules can differ between revisions. A
recipe lists relative paths and source hashes. Assembly is independent of a
network, repository metadata, private hospital data, or provider credentials.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from hisgym import operator_kit as kit
from hisgym.bundle import digest, require
from hisgym.protocol import private_dir
from hisgym.study_plan import read, write

VERSION = "his/operator-snapshot/1"


def _file(root, name):
    rel = Path(name)
    require(
        rel.parts
        and rel.parts[0] in {"native_ext", "pilot", "hisgym", "tools"}
        and rel.suffix in {".py", ".json", ".jsonl", ".csv", ".jar", ".java"}
        and rel.as_posix() == name
        and ".." not in rel.parts,
        "Bad source path",
    )
    full = root / rel
    require(full.resolve() == full.absolute(), "Indirect module path")
    return full


def _source(root, modules, name, pin):
    require(type(pin) is str and re.fullmatch("[0-9a-f]{64}", pin), "Bad file digest")
    current = _file(root, name)
    if current.is_file() and digest(current) == pin:
        return current
    require(name.startswith("native_ext/") and name.endswith(".py"), "Non-adapter source mismatch")
    item = modules / pin / Path(name).name
    require(item.resolve() == item.absolute(), "Indirect versioned source")
    return item


def pack(trusted, checkout, dest):
    """Build in a new experiment checkout which already contains the pinned pilot."""
    trusted, checkout = map(lambda p: Path(p).resolve(), (trusted, checkout))
    kit.verify(trusted)
    dest = private_dir(dest).resolve()
    revisions = {}
    for k in kit.inventory()["groups"]:
        folder = trusted / k
        revisions[k] = table = {}
        for f in sorted(folder.rglob("*")):
            if not f.is_file():
                continue
            name = f.relative_to(folder).as_posix()
            pin = digest(f)
            item = _source(checkout, dest, name, pin)
            if not item.exists():
                require(item.is_relative_to(dest), "Missing base source")
                item.parent.mkdir(exist_ok=True)
                shutil.copyfile(f, item)
            require(digest(item) == pin, "Mixed staged versions")
            table[name] = pin
    write(dest / "recipe.json", dict(schema=VERSION, source_manifest=kit.PIN, groups=revisions))
    return len(revisions)


def rebuild(checkout, modules, dest):
    """Copy only the exact expected source files. Check each tree before import."""
    checkout, modules = map(lambda p: Path(p).resolve(), (checkout, modules))
    rows = read(modules / "recipe.json")
    expected = kit.inventory()["groups"]
    require(
        rows["schema"] == VERSION
        and rows["source_manifest"] == kit.PIN
        and rows["groups"].keys() == expected.keys(),
        "Wrong source set",
    )
    dest = private_dir(dest).resolve()
    for k, table in rows["groups"].items():
        target = private_dir(dest / k)
        require(len(table) == expected[k]["files"], "Missing source inventory")
        for name, pin in table.items():
            item = _source(checkout, modules, name, pin)
            require(item.is_file() and digest(item) == pin, "Changed module")
            out = _file(target, name)
            out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with out.open("xb") as new:
                new.write(item.read_bytes())
        kit.validate_tree(target, expected[k])
    shutil.copyfile(kit.RECORD, dest / "manifest.json")
    require(kit.verify(dest) == len(expected), "Changed operator inventory")
    return dest
