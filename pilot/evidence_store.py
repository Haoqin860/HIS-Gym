"""Stage API benchmark evidence on the compute host, then verify the project copy.

To retry a pending archive on that host, pass the run ID and the original logged
tree_sha256 to this script. The staging tree is always retained. Only aggregate
metadata may go to the log.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path

ARCHIVE = Path(
    "/data/L202500121/qinhao/Hospital_Sandboxes/qinhao/his-gym-experiments/evidence"
)
LOCAL = Path("/var/tmp") / f"his-benchmark-api-evidence-{os.geteuid()}"
CAPACITY_ERRORS = {errno.ENOSPC, errno.EDQUOT}


def _private(path, *, local=False):
    info = path.lstat()
    if (
        path.resolve() != path
        or not stat.S_ISDIR(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o700
        or (local and info.st_uid != os.geteuid())
    ):
        raise ValueError("Unsafe private evidence directory")


def _run_path(parent, run_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", run_id):
        raise ValueError("Invalid evidence identifier")
    return parent / run_id


def stage(run_id, root=LOCAL):
    path = _run_path(root, run_id)
    root.mkdir(mode=0o700, exist_ok=True)
    _private(root, local=True)
    path.mkdir(mode=0o700)
    # A shared filesystem can report free blocks while denying file creation.
    # Exercise the same create/fsync/rename pattern as the eventual receipts.
    with tempfile.TemporaryDirectory(dir=path) as tmp:
        probe = Path(tmp) / "probe.tmp"
        with probe.open("xb") as stream:
            stream.write(os.urandom(8192))
            stream.flush()
            os.fsync(stream.fileno())
        probe.rename(Path(tmp) / "probe")
    return path


def _inventory(root):
    """Never ignore walk errors or traverse links, even for an existing copy."""
    count = size = 0
    digest = hashlib.sha256()

    def visit(folder):
        nonlocal count, size
        for path in sorted(folder.iterdir()):
            info = path.lstat()
            name = path.relative_to(root).as_posix()
            if stat.S_ISDIR(info.st_mode):
                digest.update(json.dumps([name, "dir"]).encode() + b"\n")
                visit(path)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                with path.open("rb") as stream:
                    value = hashlib.file_digest(stream, "sha256").hexdigest()
                digest.update(json.dumps([name, info.st_size, value]).encode() + b"\n")
                count += 1
                size += info.st_size
            else:
                raise ValueError("Unexpected file type in evidence")

    visit(root)
    if not count:
        raise ValueError("Empty evidence tree")
    return {"tree_sha256": digest.hexdigest(), "files": count, "bytes": size}


def _copy_tree(source, dest):
    # Keep the original errno and stop at the first failure. Force delayed
    # write errors to surface before publishing the completed run.
    dest.mkdir(mode=0o700)
    for src in source.iterdir():
        dst = dest / src.name
        info = src.lstat()
        if stat.S_ISDIR(info.st_mode):
            _copy_tree(src, dst)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            with src.open("rb") as reader, dst.open("xb") as writer:
                shutil.copyfileobj(reader, writer)
                writer.flush()
                os.fsync(writer.fileno())
        else:
            raise ValueError("Unexpected file type in evidence")


def _copy(source, dest, expected):
    # Only remove a temporary directory created by this invocation. Prior
    # runs, including partial runs, are never reused as staging directories.
    try:
        dest.lstat()
    except FileNotFoundError:
        with tempfile.TemporaryDirectory(prefix=".api-stage-", dir=dest.parent) as tmp:
            pending = Path(tmp) / "payload"
            _copy_tree(source, pending)
            _private(pending)
            if _inventory(pending) != expected:
                raise ValueError("Archive verification failed")
            if os.path.lexists(dest):
                raise FileExistsError("Evidence destination appeared during copy")
            pending.rename(dest)
    _private(dest)
    if _inventory(dest) != expected:
        raise ValueError("Existing evidence differs from staged run")


def archive(source, output=ARCHIVE, *, expected_sha256=None):
    _private(source.parent, local=True)
    _private(source, local=True)
    _private(output)
    dest = _run_path(output, source.name)
    expected = _inventory(source)
    if expected_sha256 is not None and expected["tree_sha256"] != expected_sha256:
        raise ValueError("Staged tree no longer matches the logged digest")
    try:
        _copy(source, dest, expected)
    except OSError as exc:
        if exc.errno not in CAPACITY_ERRORS:
            raise
        return {
            **expected,
            "project_copy_verified": False,
            "reason": "archive_capacity",
        }
    return {**expected, "project_copy_verified": True}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    parser.add_argument("tree_sha256")
    args = parser.parse_args()
    os.umask(0o077)
    result = archive(_run_path(LOCAL, args.run_id), expected_sha256=args.tree_sha256)
    print(json.dumps(result))
    raise SystemExit(0 if result["project_copy_verified"] else 1)
