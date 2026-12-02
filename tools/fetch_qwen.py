"""Resume and verify the pinned official Qwen3.8-27B files."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys


BASE = Path("/data/L202500121/qinhao/Hospital_Sandboxes/qinhao/models") / "Qwen3.8-27B"
CURL = ["curl", "--location", "--fail", "--silent", "--show-error",
        "--connect-timeout", "15", "--speed-limit", "16384", "--speed-time", "60",
        "--retry", "4", "--retry-delay", "4", "--retry-max-time", "600"]


def sha256(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def main(manifest):
    model = manifest["model"]
    files = manifest["files"]
    if model != "Qwen/Qwen3.8-27B" or not re.fullmatch(r"[0-9a-f]{40}", manifest["hf_weight_revision"]):
        raise RuntimeError("Unexpected model identifier")
    dest = BASE / manifest["hf_weight_revision"]
    if dest.resolve() != dest:
        raise RuntimeError("Model destination has an unexpected symlink")
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = dest / ".fetching"
    lock.mkdir()
    try:
        print("download_pinned", model, dest.name, "files", len(files),
              "bytes", sum(f["size"] for f in files.values()), flush=True)

        def fetch(item):
            name, file = item
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) or not re.fullmatch(r"[0-9a-f]{40}", file["revision"]):
                raise RuntimeError("Unsafe model file entry")
            target = dest / name
            temp = dest / f".{name}.partial"
            if target.is_symlink() or temp.is_symlink():
                raise RuntimeError("Unexpected symlink in model directory")
            check = target if target.is_file() else temp
            if not check.exists() or check.stat().st_size < file["size"]:
                if check == target:
                    raise RuntimeError(f"Unexpected incomplete final file: {name}")
                source = (f"https://www.modelscope.cn/api/v1/models/{model}/repo"
                          f"?Revision={file['revision']}&FilePath={name}")
                subprocess.run([*CURL, "-C", "-", "--output", str(temp), source], check=True)
            if check.stat().st_size != file["size"] or sha256(check) != file["sha256"]:
                raise RuntimeError(f"Model integrity mismatch: {name}")
            if check == temp:
                temp.replace(target)
            print("verified", name, file["size"], flush=True)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(fetch, files.items()))
        shards = json.loads((dest / "model.safetensors.index.json").read_text())["weight_map"]
        if set(shards.values()) != {f for f in files if f.endswith(".safetensors")}:
            raise RuntimeError("Weight index and verified shards differ")
        receipt_tmp = dest / ".verified.json.tmp"
        receipt_tmp.write_text(json.dumps(manifest, indent=2) + "\n")
        receipt_tmp.replace(dest / "verified.json")
        print("download_verified", len(files), len(set(shards.values())), flush=True)
    finally:
        lock.rmdir()


if __name__ == "__main__":
    main(json.loads(Path(sys.argv[1]).read_text()))
