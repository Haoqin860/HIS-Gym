"""Private replay of the failed startup checks. No calls to a live application."""
import json
import os
from pathlib import Path
import re

from hisgym.bundle import digest, require
from hisgym.matched import pairs
from hisgym.protocol import decode

TREES = {
    "19f2fc8b-7816-4b93-9621-62a7a232aa71": "1438c5cce403a7c622529930687fd4af02b930d7a8fa7807cc35d7a2b82a26d7",
    "1ea799dc-5ce4-43bd-aa32-d7fad7535c71": "10b01fc50315c73bae7639a55a46a2aefdb97ff5ef0325436830c91f480f4d9d",
}


def residuals(scratch=Path("/tmp"), processes=Path("/proc")):
    """Read-only check for this operator's isolated S017 scratch/worker, excluding unrelated jobs."""
    def own(path):
        return path.lstat().st_uid == os.geteuid() and not path.is_symlink()
    remains = running = 0
    for path in scratch.glob("hisg.*"):
        try:
            if own(path) and not (path / "work").is_symlink():
                remains += sum(own(child) for child in (path/"work").glob("reader-*"))
        except FileNotFoundError:
            continue
    for path in processes.iterdir():
        if not path.name.isdigit():
            continue
        try:
            if not own(path):
                continue
            arguments = (path/"cmdline").read_bytes().split(b"\x00")
            if b"/reader.py" in arguments and (b"--die-with-parent" in arguments or b"-Bu" in arguments):
                running += 1
        except (FileNotFoundError, ProcessLookupError):
            continue
    return {"reader_scratch": remains, "reader_workers": running}


def audit(storage):
    bridge, failed = [storage.ARCHIVE / key for key in TREES]
    for folder in [bridge, failed]:
        storage._private(folder)
        require(storage._inventory(folder)["tree_sha256"] == TREES[folder.name], "Archive integrity")
    stages = {}
    for i, row in enumerate(decode((bridge / "audit.json").read_bytes())["controls"], 1):
        if row.get("setup"):
            path = bridge / f"episode-{i:03d}" / "episode" / "stage-00.json"
            require(digest(path) == row["setup"]["instruction_sha256"], "Stage mismatch")
            stages[row["selector"]] = decode(path.read_bytes())
    require(len(stages) == 12, "Incomplete pair evidence")
    result = {"roles_equal": 0, "instructions_equal": 0, "templates_equal": 0, "number_width_equal": 0}
    for a, b in pairs():
        left, right = stages[a], stages[b]
        result["roles_equal"] += left["role"] == right["role"]
        x, y = left["instruction"], right["instruction"]
        result["instructions_equal"] += x == y
        result["templates_equal"] += re.sub("[0-9]+", "#", x) == re.sub("[0-9]+", "#", y)
        result["number_width_equal"] += len(x) == len(y)
    episode = decode((failed/"case-000"/"stage-0"/"episode.json").read_bytes())
    detail = episode.get("diagnostic", "")
    result.update(oh_visible_timeout="all original OpenHospital identity fields" in detail,
                  oh_no_phone="telephone" in detail, oh_no_date="birthDate" in detail,
                  oh_no_code="code" in detail)
    mountinfo = Path("/proc/self/mountinfo").read_text(errors="replace")
    result["reader_mounts"] = len(re.findall(r"/tmp/hisg[.][^ /]+/work/reader-", mountinfo))
    return result | residuals()


def openhospital_sessions(scratch=Path("/tmp"), processes=Path("/proc")):
    """Match this operator's transient OpenHospital session locations without cleanup or disclosure."""
    pattern = re.compile(r"/tmp/hisg[.][A-Za-z0-9_-]+/work/openhospital-[a-f0-9]{10}(?![a-f0-9])")
    owned=live=mounts=0
    for parent in scratch.glob("hisg.*"):
        try:
            if (parent.lstat().st_uid == os.geteuid() and not parent.is_symlink()
                    and not (parent/"work").is_symlink()):
                owned+=sum(1 for child in (parent/"work").glob("openhospital-*")
                           if re.fullmatch("openhospital-[a-f0-9]{10}",child.name))
        except FileNotFoundError:
            continue
    for item in processes.iterdir():
        if not item.name.isdigit():
            continue
        try:
            if item.lstat().st_uid != os.geteuid():
                continue
            found=pattern.search((item/"cmdline").read_bytes().decode(errors="replace"))
            if not found and (item/"cwd").is_symlink():
                found=pattern.search(os.readlink(item/"cwd"))
            if not found and (item/"fd").is_dir():
                for link in (item/"fd").iterdir():
                    try:
                        found=pattern.search(os.readlink(link))
                    except (FileNotFoundError,ProcessLookupError):
                        continue
                    if found:
                        break
            if found:
                live+=1
        except (FileNotFoundError,ProcessLookupError):
            continue
    mountinfo=(processes/"self"/"mountinfo").read_text(errors="replace")
    mounts=len(pattern.findall(mountinfo))
    return dict(session_paths=owned,related_processes=live,related_mounts=mounts)


def enforce_idle():
    report=openhospital_sessions()
    print("DISPOSABLE_SCOPE",json.dumps(report,sort_keys=True),flush=True)
    require(not any(report.values()),"Unresolved private session")
