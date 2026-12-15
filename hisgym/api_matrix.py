"""Offline provider planning. No browser, requests, credentials, binding, or private plan."""

import argparse
import json
import sys
from itertools import combinations
from pathlib import Path

from . import qualification, study_plan, vision
from .bundle import require
from .portable import store
from .protocol import decode

SCHEMA = "his/provider-matrix/1"
TRACKS = ("portable", "native")
_LIMIT = 16384


def _parse(path):
    require(path.is_file() and not path.is_symlink(), "Expected a configuration file")
    with path.open("rb") as source:
        raw = source.read(_LIMIT)
    require(len(raw) < _LIMIT, "Oversize configuration")
    # Validate both targets independently using the same static settings
    # as the live client. Do not call read_config or inspect the environment.
    cfg = vision._settings(decode(raw), native=False, allow_remote=True)
    try:
        vision._settings(cfg, native=True, allow_remote=False)
    except ValueError:
        native = False
    else:
        native = True
    return cfg, native


def _sizes(tracks):
    # A single repeat, both guide conditions, all stations. No holdout is drawn.
    result = {}
    if "portable" in tracks:
        result["portable"] = (
            2 * len(study_plan.PUBLIC["portable-101"]) * len(study_plan.PROFILES) * len(store.LAYOUTS)
        )
    if "native" in tracks:
        result["native"] = 2 * len(qualification.inventory())
    return result


def inspect(configs, *, track="both"):
    """Only emit ordinal identifiers, protocol settings and limited status codes."""
    paths = list(configs)
    require(track in (*TRACKS, "both") and 1 <= len(paths) <= 64, "Invalid matrix")
    tracks = TRACKS if track == "both" else (track,)
    counts = _sizes(tracks)
    providers = []
    identities = {}
    for number, path in enumerate(paths, 1):
        try:
            cfg, native = _parse(Path(path))
            deployment = vision.deployment(cfg)
        except (TypeError, ValueError, OSError, RecursionError, OverflowError):
            providers.append(dict(index=number, issues=["invalid_config"], tracks=[]))
            continue
        problems = []
        if not cfg["revision"]:
            problems.append("missing_revision")
        if "native" in tracks and not native:
            problems.append("native_requires_loopback")
        available = [t for t in tracks if cfg["revision"] and (t == "portable" or native)]
        budget = vision.api_budget(cfg)
        identities[number] = deployment
        providers.append(
            dict(
                index=number,
                issues=problems,
                tracks=available,
                budget=budget,
                requires_remote_opt_in=not native,
                requires_bearer=cfg["auth"],
                prices_declared=cfg["usd_per_million"] is not None,
                http_request_ceiling={
                    t: counts[t] * study_plan.BUDGET["steps"] * (1 + budget["retries"]) for t in available
                },
            )
        )
    pairs = []
    for a, b in combinations(providers, 2):
        left, right = a["index"], b["index"]
        issues = []
        shared = [t for t in a["tracks"] if t in b["tracks"]]
        if not shared:
            issues.append("no_common_track")
        if left in identities and right in identities:
            if identities[left] == identities[right]:
                issues.append("same_deployment")
            issues.extend(k for k, v in a["budget"].items() if b["budget"][k] != v)
        pairs.append(dict(left=left, right=right, issues=issues, tracks=[] if issues else shared))
    ok = all(not r["issues"] for r in providers + pairs)
    return dict(
        schema=SCHEMA,
        mode="offline",
        ok=ok,
        requests=0,
        credential_checks=0,
        repeats=1,
        guide_conditions=2,
        episode_budget=dict(study_plan.BUDGET),
        planned_per_provider=counts,
        providers=providers,
        pairs=pairs,
    )


class _Args(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid arguments. See python -m hisgym.api_matrix --help\n")


def main(argv=None):
    p = _Args(prog="python -m hisgym.api_matrix", description=__doc__, allow_abbrev=False)
    p.add_argument(
        "--config",
        action="append",
        required=True,
        type=Path,
        help="JSON settings without credentials. Repeat for each deployment, in report order.",
    )
    p.add_argument("--track", choices=("both", *TRACKS), default="both")
    args = p.parse_args(argv)
    if len(args.config) > 64:
        p.error("Too many configurations")
    try:
        result = inspect(args.config, track=args.track)
    except Exception:
        print('{"mode":"offline","ok":false,"reason":"matrix_error"}', file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
