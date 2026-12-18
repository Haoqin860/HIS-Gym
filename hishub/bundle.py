"""Read-only inventory check. No service starts or credential reads."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RELEASE = "his-gym-preflight-r81455a73371a9c08-20261201"
MANIFEST = "81455a73371a9c08220b530427ccaa9de2dbfbd99dcc68dcb97e75758b6f96f4"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(bundle):
    raw = (bundle / "SHA256SUMS").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == MANIFEST, "Wrong frozen release")
    pins = {name: sha for sha, name in (line.split("  ", 1) for line in raw.decode().splitlines())}

    def read(name):
        filename = f"recovery/{name}.jsonl"
        content = (bundle / filename).read_bytes()
        require(hashlib.sha256(content).hexdigest() == pins[filename], "Manifest entry differs")
        rows = [json.loads(line) for line in content.splitlines()]
        indexed = {row["hospital_key"]: row for row in rows}
        require(len(indexed) == len(rows) == 54, "Unexpected site count")
        return indexed

    launch = read("hospital-launch-bindings")
    versions = read("versions-by-hospital")
    require(launch.keys() == versions.keys(), "Site lists disagree")
    for key, site in launch.items():
        version = versions[key]
        require(site["registry_sha256"] == version["registry_sha256"], "Registry pins disagree")
        require(
            site["restore_inputs"] and site["restore_inputs"] == version["frozen_initials"],
            "Restore bindings disagree",
        )
    return versions


def audit(bundle, full=False, expected=None):
    versions = inventory(bundle)
    manifest = {key: row["component_manifest_sha256"] for key, row in versions.items()}
    require(expected is None or manifest == expected, "Hospital component pins disagree")
    objects = {}
    for row in versions.values():
        for item in row["frozen_initials"] + row["verified_components"]:
            path = Path(item["path"])
            spec = (item["sha256"], item.get("bytes"))
            require(
                path.is_absolute() and objects.setdefault(path, spec) == spec,
                "Inconsistent object bindings",
            )

    def inspect(item):
        path, (sha, size) = item
        try:
            if not path.is_file():
                return "missing", 0
            length = path.stat().st_size
            if size is not None and length != size:
                return "size_mismatch", 0
            if full:
                if digest(path) != sha:
                    return "hash_mismatch", 0
            else:
                with path.open("rb") as stream:
                    stream.read(1)
            return "ok", length
        except OSError:
            return "unreadable", 0

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = dict(zip(objects, pool.map(inspect, objects.items())))
    counts = {
        k: sum(state == k for state, _ in results.values())
        for k in ("ok", "missing", "unreadable", "size_mismatch", "hash_mismatch")
    }
    sites = sum(
        all(
            results[Path(o["path"])][0] == "ok" for o in r["verified_components"] + r["frozen_initials"]
        )
        for r in versions.values()
    )
    return dict(
        full_hash=full,
        sites_checked=len(versions),
        sites_intact=sites,
        files=len(objects),
        bytes_checked=sum(n for _, n in results.values()),
        site_manifest_digest=hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest(),
        **counts,
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--hash", action="store_true")
    args = parser.parse_args()
    result = audit(args.bundle, args.hash)
    print(json.dumps(result))
    raise SystemExit(int(result["sites_intact"] != 54))
