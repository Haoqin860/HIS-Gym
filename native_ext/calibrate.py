"""Reference-only 1/0/1 calibration on fresh native installations. No inference."""

import json
import os
import re
import shutil
import tempfile
import traceback
from contextlib import ExitStack
from pathlib import Path

from hisgym.bundle import RELEASE, inventory
from hisgym.catalog import site_pins
from hisgym.recheck import seal
from pilot import evidence_store
from pilot.__main__ import PROJECT
from pilot.runner import bounded_episode, write_json

from .common import PRODUCTS, TASK, VERSION, fingerprint, prompt, require, site
from .engine import adapter_pin, factory, lock, parse, receipt

ROOT = Path(__file__).resolve().parents[1]


def progress(**kw):
    print("::orx:: " + json.dumps(kw), flush=True)


def event(key, data):
    print(key, json.dumps(data, sort_keys=True), flush=True)


def runtime(product, root, stack):
    if product == "openhospital":
        from pilot import openhospital as oh
        launcher = root / "his-gym-experiments/runtime/xvfb-21.1.12-1ubuntu1.5/launch"
        if not os.getenv("HIS_GYM_XVFB") and not shutil.which("Xvfb") and os.access(launcher, os.X_OK):
            os.environ["HIS_GYM_XVFB"] = str(launcher)
        cache = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="hg.oh.", dir="/tmp")))
        os.environ[oh.RUNTIME_ENV] = str(oh.prepare_gui_runtime(root, cache))
    elif product == "gnuhealth":
        from pilot.gnuhealth import prepare_runtime
        prepare_runtime(root)


def failure(exc):
    """No responses, arbitrary exception text, paths, queries or raw identifiers in logs."""
    last = traceback.extract_tb(exc.__traceback__)[-1]
    return {"error": type(exc).__name__, "location": f"{Path(last.filename).name}:{last.lineno}"}


def qualify(name, reports):
    require(len(reports) == 3 and [r["score"] for r in reports] == [1, 0, 1] and
            all(x.get("ok") and x["clean"] for x in reports), "Three trials required")
    for key in ("initial", "sql_digest", "tables", "controls"):
        require(len({r[key] for r in reports}) == 1, "Inconsistent restore")
    product, profile, pattern = parse(name)
    return {"selector": name, "site": site(product, profile), "initial": reports[0]["initial"],
            "instruction": fingerprint(prompt(profile, pattern)), "task": TASK,
            "product_pin": adapter_pin(product), "tables": reports[0]["tables"],
            "receipts": [r["seal"] for r in reports]}


def trial(name, folder, number, initial):
    i = number + 1
    code = {"case": name, "trial": i, "ok": False, "clean": False, "score": None}
    out = folder / f"stage-{number}"
    try:
        with tempfile.TemporaryDirectory(prefix="hisg.", dir="/tmp") as tmp:
            parent = Path(tmp)
            parent.chmod(0o711)
            report = bounded_episode(factory(name, True), PROJECT, parent / "work", out, reference=True,
                                     negative=i == 2, policy=None, expected_initial=initial,
                                     max_steps=100, time_limit=420, split="calibration")
            code.update(clean=report["cleanup_complete"], steps=report["steps"], status=report["status"],
                        score=report["score"], initial=report["initial_sha256"], seconds=report["seconds"],
                        phase=report.get("error_phase"), location=report.get("location"),
                        error=report.get("error_type"))
            why = report.get("diagnostic", "")
            if re.fullmatch(r"(?:oh_|gnu_|marley_|Marley )[a-zA-Z_ ()-]{1,110}", why):
                code["gate"] = why
            if report["status"] == "scored":
                facts = receipt(out, report, name, reference=True, negative=i == 2)
                code.update(tables=facts["scope_tables"], sql_digest=facts["records_sha256"],
                            points=facts["model_rubric"]["adjusted_points"], controls=len(facts["controls"]),
                            ok=True)
            code["seal"] = seal(out)
    except Exception as exc:
        code.update(failure(exc), ok=False)
    return code


def main():
    from .recovery import enforce_idle
    os.umask(0o077)
    enforce_idle()
    out = evidence_store.stage(os.environ["ORX_RUN_ID"])
    plan = json.loads((ROOT / "station-grid.json").read_bytes())
    names = plan["names"]
    require(names and len(names) == len(set(names)) and all(parse(n) for n in names), "Invalid grid")
    progress(phase="preflight", step=0, of=2, unit="checks")
    if plan.get("reconcile"):
        from .recovery import audit
        previous = audit(evidence_store)
        event("PREVIOUS_EVIDENCE", previous)
        require(all(previous[k] == 0 for k in ("reader_scratch","reader_workers","reader_mounts")),
                "Reader cleanup not verified")
    pin = lock(ROOT)
    versions = inventory(PROJECT / "benchmarks" / RELEASE)
    require(site_pins() == {k: v["component_manifest_sha256"] for k, v in versions.items()}, "Hospital pins")
    meta = dict(task=TASK, version=VERSION, pin=pin, commit=os.environ["ORX_COMMIT"],
                products={p: adapter_pin(p) for p in PRODUCTS}, names=names, reference=True,
                scope="synthetic_native", steps=100, seconds=420, requests=0, trials=["positive", "flip", "reset"])
    write_json(out / "plan.json", meta)
    event("INDEX_CONFIG", meta)
    progress(step=1, m={"planned_cells": len(names)})
    results, rows, failures = [], [], {}
    with ExitStack() as stack:
        for product in {parse(n)[0] for n in names}:
            try:
                runtime(product, PROJECT, stack)
            except Exception as exc:
                failures[product] = failure(exc)
        progress(step=2, m={"runtime_errors": len(failures)})
        progress(phase="rollout", step=0, of=len(names)*3, unit="controls")
        unsafe = False
        for order, name in enumerate(names):
            folder = out / f"case-{order:03}"
            folder.mkdir(mode=0o700)
            product = parse(name)[0]
            chain = []
            for n in range(3):
                if unsafe or product in failures or any(not row.get("ok") for row in chain):
                    row = dict(case=name, trial=n+1, ok=False, status="blocked", score=None,
                               reason="cleanup" if unsafe else "runtime" if product in failures else "prior_control")
                else:
                    row = trial(name, folder, n, chain[0]["initial"] if n else None)
                    unsafe = not row["clean"]
                chain.append(row)
                rows.append(row)
                event("INDEX_CONTROL", row)
                progress(step=len(rows), m={"verified_controls": sum(r["ok"] for r in rows),
                                            "blocked": sum(r.get("status") == "blocked" for r in rows)})
            if all(x["ok"] for x in chain):
                try:
                    result = qualify(name, chain)
                    results.append(result)
                    event("INDEX_VERIFIED", result)
                except ValueError:
                    event("INDEX_REJECTED", {"selector": name, "reason": "reset_mismatch"})
    progress(phase="export", step=0, of=2, unit="checks")
    passed = {p: sum(parse(r["selector"])[0] == p for r in results) for p in PRODUCTS}
    info = dict(planned=len(names), confirmed=len(results), planned_controls=len(rows),
                confirmed_controls=sum(r["ok"] for r in rows), by_product=passed, runtime_errors=failures,
                blocked=sum(r.get("status")=="blocked" for r in rows), rows_sha256=fingerprint(rows),
                all_clean=not unsafe, model_requests=0)
    write_json(out / "readiness.json", {"results": results, "controls": rows, "summary": info})
    event("INDEX_AUDIT", info)
    progress(step=1, m={"confirmed": len(results), "products": sum(v>0 for v in passed.values())})
    storage = evidence_store.archive(out)
    event("BENCHMARK_STORAGE", storage)
    progress(step=2, m={"project_copy_verified": int(storage["project_copy_verified"])})
    return int(unsafe or not results or not storage["project_copy_verified"])


if __name__ == "__main__":
    raise SystemExit(main())
