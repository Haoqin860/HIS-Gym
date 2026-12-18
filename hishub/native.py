"""Adapter bridge for operators of the original isolated deployment."""

import json
import os
import shutil
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

from .bundle import MANIFEST, RELEASE, digest, inventory, require
from .catalog import by_id, load, site_pins
from .protocol import BadAction, Policy, private_dir

REVISION = "92019e258f1367b84896cb6d3e8d9113632c90a2"


def adapters(source):
    """Check the pinned files before loading any native modules."""
    source = source.resolve()
    pins = load("adapter-lock.json")
    # Caller keeps this context open for an episode, including native helper launches.
    for name, sha in pins.items():
        path = source / name
        require(
            path.resolve() == path and path.is_file() and digest(path) == sha,
            "Missing or changed native component " + name,
        )
    registry = {}
    for name in ("benchmark-gui-v1.json", "benchmark-lab-v1.json"):
        doc = json.loads((source / "pilot/data" / name).read_bytes())
        require(doc["release"] == RELEASE and doc["manifest_sha256"] == MANIFEST, "Release pin")
        require(not registry.keys() & doc["cases"].keys(), "Duplicate selector")
        registry.update(doc["cases"])
    public = by_id("native_cases.csv", "selector")
    require(public.keys() == registry.keys(), "Selector coverage")
    for name, row in registry.items():
        item = public[name]
        require(
            (item["task"], item["site"], item["start"])
            == (row["task_id"], row["site"], row["start_surface"]),
            "Public mapping",
        )
    return registry


def load_source(source, stack):
    """Use a private directory for the exact adapter inventory."""
    dest = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="hg.src.")))
    for rel in load("adapter-lock.json"):
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / rel, dest / rel)
    (dest / "tools/__init__.py").touch()
    registry = adapters(dest)
    require(
        not any(k in sys.modules for k in ("pilot", "tools.audit_gui_runs", "tools")),
        "Use a clean CLI process for the native adapter bridge",
    )
    sys.path.insert(0, str(dest))
    stack.callback(sys.path.remove, str(dest))
    from pilot.__main__ import adapter_digests, load_adapters

    selectors = list(registry)
    modules, factories = load_adapters(selectors)
    hashes = adapter_digests(modules, selectors)
    for name, row in registry.items():
        require(
            row["adapter_sha256"] == hashes[name] and row["case_id"] == factories[name].case_id,
            "Unmatched native calibration " + name,
        )
    return registry, factories


def run_native(args):
    require(sys.platform == "linux", "Native GUI episodes require an approved Linux installation")
    root = args.root.resolve()
    versions = inventory(root / "benchmarks" / RELEASE)
    require(
        site_pins() == {k: v["component_manifest_sha256"] for k, v in versions.items()},
        "Wrong native hospital bindings",
    )
    with ExitStack() as stack:
        registry, factories = load_source(args.source, stack)
        name = args.case
        require(name in registry, "Unknown native selector")
        factory = factories[name]
        pin = registry[name]
        from pilot.runner import InvalidAction, bounded_episode
        from tools.audit_gui_runs import protected_state

        class External(Policy):
            def choose(self, *values):
                try:
                    return super().choose(*values)
                except BadAction:
                    raise InvalidAction("External action rejected") from None

        policy = External(args.agent)
        if name.startswith("openhospital"):
            from pilot import openhospital as oh

            local_display = root / "his-gym-experiments/runtime/xvfb-21.1.12-1ubuntu1.5/launch"
            if (
                not os.getenv("HIS_GYM_XVFB")
                and not shutil.which("Xvfb")
                and os.access(local_display, os.X_OK)
            ):
                os.environ["HIS_GYM_XVFB"] = str(local_display)
            require(
                os.getenv("HIS_GYM_XVFB") or shutil.which("Xvfb"), "Set HIS_GYM_XVFB or install Xvfb"
            )
            cache = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="hg.oh.", dir="/tmp")))
            os.environ[oh.RUNTIME_ENV] = str(oh.prepare_gui_runtime(root, cache))
        if name.startswith("gnuhealth"):
            from pilot.gnuhealth import prepare_runtime

            prepare_runtime(root)
        parent = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="hisg.", dir="/tmp")))
        parent.chmod(0o711)
        out = private_dir(args.out)
        evidence = out / "episode"
        policy.deadline = time.monotonic() + args.seconds
        report = bounded_episode(
            factory,
            root,
            parent / "episode",
            evidence,
            reference=False,
            negative=False,
            policy=policy,
            split="development",
            max_steps=args.steps,
            time_limit=args.seconds,
            expected_initial=pin["initial_sha256"],
        )
        protection = "unknown"
        veto = None
        if report["status"] == "scored":
            receipt = json.loads((evidence / "verifier.json").read_bytes())
            require(
                receipt["score"] == report["score"] and report["cleanup_complete"],
                "Native evidence mismatch",
            )
            protection = protected_state(name, receipt)
            veto = receipt.get("integrity", {}).get("safety_veto")
            if protection == "changed":
                veto = True
            if veto is True:
                require(report["score"] != 1, "Inconsistent safety outcome")
        summary = {
            k: report[k]
            for k in ("status", "score", "steps", "gui_actions", "cleanup_complete", "seconds")
        }
        summary.update(
            track="native",
            selector=name,
            revision=REVISION,
            task=pin["task_id"],
            site=pin["site"],
            protected_state=protection,
            safety_veto=veto,
            independent_score=report["status"] == "scored",
            step_budget=args.steps,
            seconds_budget=args.seconds,
        )
        (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        return summary
