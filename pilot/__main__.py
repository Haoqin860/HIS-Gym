"""Fixed entry point for reference calibration and model sampling."""
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import ExitStack
import hashlib
import importlib
import json
import os
from pathlib import Path
import multiprocessing
import random
import re
import shutil
import signal
import tempfile

from .runner import bounded_episode, export_rollouts, stop, write_json
from .study import resolve_study_config


PROJECT = Path("/data/L202500121/qinhao/Hospital_Sandboxes/qinhao")


def emit(**fields):
    print("::orx:: " + json.dumps(fields, ensure_ascii=False), flush=True)


def load_adapters(selectors):
    """Resolve reference and model cases from the same pinned module inventory."""
    if (not isinstance(selectors, list) or not selectors
            or any(not isinstance(name, str) or not re.fullmatch(
                r"[a-z][a-z0-9_]*(?::[a-z][a-z0-9_-]*)?", name
            ) for name in selectors)
            or len(set(selectors)) != len(selectors)):
        raise SystemExit("Invalid adapter inventory")

    modules = {}
    factories = {}
    for selector in selectors:
        module_name, _, variant = selector.partition(":")
        if module_name not in modules:
            modules[module_name] = importlib.import_module(f"pilot.{module_name}")
        module = modules[module_name]
        if variant:
            try:
                factory = module.VARIANTS[variant]
            except (AttributeError, KeyError):
                raise SystemExit(f"Unknown task variant: {selector}") from None
        else:
            factory = module.Adapter
        factories[selector] = factory
    if len({factory.case_id for factory in factories.values()}) != len(factories):
        raise SystemExit("Selected task variants have duplicate case identities")
    return modules, factories


# Runtime assets, not every file with a matching product prefix. In particular
# API-only checks may ship beside a GUI adapter without changing its calibration.
GUI_RESOURCES = {
    "gnuhealth": ("gnuhealth-server.py",),
    "marley": (),
    "marley_note": (),
    "openhospital": ("openhospital-SwingView.java", "openhospital-swing-view.jar"),
    "openhospital_identity": ("openhospital_identity-SwingView.java", "openhospital_identity-swing-view.jar"),
    "openhospital_lab": ("openhospital_lab-LabView.java", "openhospital_lab-view.jar"),
    "openhospital_dedup": (),  # shared jars and sources declared in PROVENANCE_FILES
    "contact_pair": ("openhospital-SwingView.java", "openhospital-swing-view.jar"),
}


def adapter_digests(modules, selectors):
    module_pins = {}
    for name, module in modules.items():
        source = Path(module.__file__)
        if name not in GUI_RESOURCES:
            raise ValueError(f"Undeclared GUI dependencies for {name}")
        resources = [source.with_name("data") / path for path in GUI_RESOURCES[name]]
        dependencies = [source.parent / name for name in getattr(module, "PROVENANCE_FILES", ())]
        files = [source, *resources, *dependencies]
        if any(item.is_symlink() or not item.is_file() or
               not item.resolve().is_relative_to(source.parent.resolve()) for item in files):
            raise ValueError("Missing or unsafe GUI dependency")
        if len({item.name for item in files}) != len(files):
            raise ValueError("Adapter provenance filenames collide")
        encoded = json.dumps({item.name: hashlib.sha256(item.read_bytes()).hexdigest()
                              for item in files}, sort_keys=True).encode()
        module_pins[name] = hashlib.sha256(encoded).hexdigest()
    return {name: module_pins[name.partition(":")[0]] for name in selectors}


def calibration_initial_states(output, config, adapters, provenance):
    """Bind each selected case to a completed reference triplet."""
    run_ids = config.get("calibration_runs")
    if run_ids is None:
        run_ids = dict.fromkeys(adapters, config.get("calibration_run"))
    if not isinstance(run_ids, dict) or run_ids.keys() != adapters.keys():
        raise SystemExit("Every selected case requires exactly one calibration run")
    runs = {}
    initial = {}
    for name, run_id in run_ids.items():
        if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", run_id):
            raise SystemExit("Invalid calibration identity")
        if run_id not in runs:
            result = json.loads((output / run_id / "summary.json").read_text())
            if result["release"] != config["release"] or result["mode"] != "reference":
                raise SystemExit("A calibration receipt for this release is required")
            runs[run_id] = result["cases"]
        parent = runs[run_id].get(name, {})
        fingerprint = parent.get("initial_sha256")
        if (parent.get("ready") is not True or parent.get("scores") != [1, 0, 1]
                or not all(type(score) is int for score in parent["scores"])
                or parent.get("adapter_sha256") != provenance[name]
                or parent.get("case_id") != adapters[name].case_id
                or not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", fingerprint)):
            raise SystemExit(f"Case differs from verified calibration: {name}")
        initial[name] = fingerprint
    return initial


def write_seed_evidence(output, evidence, config, cohort_bytes):
    from tools.build_seed_data import build_examples

    cohort = json.loads(cohort_bytes)
    if cohort["release"] != config["release"]:
        raise SystemExit("Seed cohort does not match the release")
    rows = build_examples(output, cohort)
    data = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode()
    emit(phase="export", step=0, of=2, unit="files")
    (evidence / "seed-examples.jsonl").write_bytes(data)
    emit(step=1)
    summary = {
        "mode": "seed_data", "release": config["release"],
        "cohort_sha256": hashlib.sha256(cohort_bytes).hexdigest(),
        "examples_sha256": hashlib.sha256(data).hexdigest(),
        "training_cases": len(cohort["training_seed"]), "examples": len(rows),
        "held_out_sites": len(cohort["held_out_sites"]),
    }
    write_json(evidence / "summary.json", summary)
    emit(step=2, m={"training_cases": summary["training_cases"], "examples": summary["examples"]})
    print("SEED_SUMMARY " + json.dumps(summary))
    return 0


def main():
    requested = json.loads(Path(__file__).with_name("config.json").read_text())
    registry = None
    if "benchmark" in requested:
        from . import benchmark
        config, registry = benchmark.resolve(requested)
    else:
        config = resolve_study_config(requested)
    run_id = os.environ.get("ORX_RUN_ID", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", run_id):
        raise SystemExit("Start via the configured experiment entry point")
    if config["mode"] in {"api_audit", "api_supplement", "api_marley", "api_followup", "api_reports",
                          "api_marley_business", "api_gnu_timeline", "api_openhis", "api_openhis_prescribing",
                          "api_openhis_lab_config"}:
        from . import api_audit, api_followup, api_gnu_timeline, api_marley, api_marley_business, api_openhis
        from . import api_openhis_lab_config, api_openhis_prescribing, api_reports, api_supplement

        output = PROJECT / "his-gym-experiments" / "evidence"
        if not output.is_dir() or output.is_symlink():
            raise SystemExit("Invalid private evidence directory")
        evidence = output / run_id
        evidence.mkdir(mode=0o700)
        audit = {"api_audit": api_audit, "api_supplement": api_supplement,
                 "api_marley": api_marley, "api_followup": api_followup, "api_reports": api_reports,
                 "api_marley_business": api_marley_business, "api_gnu_timeline": api_gnu_timeline,
                 "api_openhis": api_openhis, "api_openhis_prescribing": api_openhis_prescribing,
                 "api_openhis_lab_config": api_openhis_lab_config}[config["mode"]]
        return audit.run(PROJECT, evidence, emit)
    seed_data = config["mode"] == "seed_data"
    training = config["mode"] in {"train", "continue_train"}
    readiness = config["mode"] == "study_preflight"
    reference = config["mode"] == "reference"
    if config["mode"] not in {"reference", "seed_data", "model", "train", "continue_train", "study_preflight"}:
        raise SystemExit("Unknown policy mode")
    budgets = [] if seed_data or training or readiness else [config["max_steps"], config["episode_seconds"]]
    if config["mode"] == "model":
        budgets.append(config["attempts"])
    if training or config["mode"] == "model":
        budgets.extend((config["model"]["max_new_tokens"], config["model"]["minimum_free_mib"]))
        if type(config["seed"]) is not int or not 0 <= config["seed"] < 2**32:
            raise SystemExit("A recorded nonnegative seed is required")
    if any(type(value) is not int or value <= 0 for value in budgets):
        raise SystemExit("Run budgets must be positive integers")
    output = PROJECT / "his-gym-experiments" / "evidence"
    if registry is None:
        output.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not output.is_dir() or output.resolve() != output or output.stat().st_mode & 0o077:
        raise SystemExit("Invalid private evidence directory")
    if registry is not None:
        from . import evidence_store

        evidence = evidence_store.stage(run_id)
        print("GUI_STORAGE stage=host_private probe=passed", flush=True)
    else:
        evidence = output / run_id
        evidence.mkdir(mode=0o700)
    manifest = PROJECT / "benchmarks" / config["release"] / "SHA256SUMS"
    checks = 1 if seed_data else 3 if training else 2
    emit(phase="preflight", step=0, of=checks, unit="checks",
         **({"m": {"matched_cases": 0}} if registry is not None else {}))
    if hashlib.sha256(manifest.read_bytes()).hexdigest() != config["manifest_sha256"]:
        raise SystemExit("The release manifest differs from the pinned snapshot")
    if registry is None:
        emit(step=1)
    if readiness:
        from tools.check_study_ready import check

        report = check(PROJECT)
        emit(step=2)
        emit(phase="export", step=0, of=1, unit="file")
        write_json(evidence / "summary.json", {"mode": config["mode"], **report})
        emit(step=1, m={"registered_cases_verified": report["registered_cases_verified"],
                        "seed_examples_verified": report["seed_examples_verified"],
                        "heldout_cases_verified": report["heldout_cases_verified"]})
        print("READINESS_SUMMARY " + json.dumps(report), flush=True)
        return 0
    if seed_data:
        cohort_bytes = Path(__file__).with_name("data").joinpath("contact-transfer-cohort.json").read_bytes()
        return write_seed_evidence(output, evidence, config, cohort_bytes)
    if training:
        from .training import continue_train, train

        write_json(evidence / "config.json", {**config, "orx_commit": os.environ.get("ORX_COMMIT")})
        print(f"pilot mode={config['mode']} release={config['release']} "
              f"smoke={config['training'].get('smoke', False)}", flush=True)
        operation = train if config["mode"] == "train" else continue_train
        print("TRAIN_SUMMARY " + json.dumps(operation(PROJECT, output, evidence, config, emit), ensure_ascii=False),
              flush=True)
        return 0
    names = config["adapters"]
    if any(n.partition(":")[0] == "contact_pair" for n in names) and config.get("benchmark") != "chart-pair-v1":
        raise SystemExit("Chart-only variants require their own registered calibration")
    modules, adapters = load_adapters(names)
    provenance = adapter_digests(modules, names)
    parents = {}
    if registry is not None:
        if config["benchmark"] == "lab-reference-v1":
            # First native GUI calibration. No scores are inherited from API records.
            parents = {n: factory.initial_pin() for n, factory in adapters.items()}
        elif config["benchmark"] == "chart-pair-v1":
            # A derived case must pass its own triplet. Import only the verified
            # native source state here, never a ready flag for a new start page.
            source_names = [case["source_selector"] for case in registry["cases"].values()]
            original_modules, original = load_adapters(source_names)
            source_config = {"release": config["release"], "calibration_runs": {
                case["source_selector"]: case["calibration_run"] for case in registry["cases"].values()}}
            original_pins = adapter_digests(original_modules, source_names)
            if any(original_pins[c["source_selector"]] != c["source_adapter_sha256"]
                   for c in registry["cases"].values()):
                raise SystemExit("Chart-only source differs from its registered calibration")
            original_states = calibration_initial_states(output, source_config, original, original_pins)
            parents = {n: original_states[case["source_selector"]] for n, case in registry["cases"].items()}
        else:
            parents = calibration_initial_states(output, config, adapters, provenance)
        benchmark.verify_pins(registry, parents, provenance)
        emit(step=1, m={"matched_cases": len(parents)})
        if "gnuhealth" in modules:
            modules["gnuhealth"].prepare_runtime(PROJECT)
    uses_openhospital = any(name in modules for name in (
        "openhospital", "openhospital_identity", "openhospital_dedup", "contact_pair", "openhospital_lab"))
    if uses_openhospital and not (os.getenv("HIS_GYM_XVFB") or shutil.which("Xvfb")):
        from .display import prepare_xvfb

        os.environ["HIS_GYM_XVFB"] = str(prepare_xvfb(PROJECT))
    if uses_openhospital:
        from . import openhospital as app

        cache = Path("/var/tmp") / ("his-gym-openhospital-" + app.RUNTIME_SHA[:16])
        cache.mkdir(mode=0o700, exist_ok=True)
        if cache.resolve() != cache or cache.stat().st_uid != os.geteuid() or cache.stat().st_mode & 0o077:
            raise SystemExit("Invalid OpenHospital host-local runtime directory")
        os.environ[app.RUNTIME_ENV] = str(app.prepare_gui_runtime(PROJECT, cache))
    common_code = [Path(__file__).with_name(name) for name in (
        "__main__.py", "model.py", "runner.py", "study.py", "training.py",
    )]
    if registry is not None:
        from . import observations, rubric
        from tools import audit_gui_runs
        common_code.extend(Path(module.__file__) for module in
                           (benchmark, audit_gui_runs, observations, rubric, evidence_store))
    contract = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in common_code}
    write_json(evidence / "config.json", {
        **config, "orx_commit": os.environ.get("ORX_COMMIT"), "adapter_source_sha256": provenance,
        "policy_contract_sha256": hashlib.sha256(json.dumps(contract, sort_keys=True).encode()).hexdigest(),
    })
    print(f"pilot mode={config['mode']} release={config['release']} "
          f"adapters={','.join(names)} step_budget={config['max_steps']}")

    policy = None
    controls = [False, True, False] if reference else [False] * config["attempts"]
    if not reference:
        from .model import QwenPolicy

        parents = calibration_initial_states(output, config, adapters, provenance)
        random.seed(config["seed"])
        policy = QwenPolicy(PROJECT, config["model"], config["seed"], output_root=output, release=config["release"])

    emit(step=2)
    summary = {"release": config["release"], "mode": config["mode"], "cases": {}, "planned": len(names) * len(controls)}
    accepted = []
    attempts = {name: [] for name in names}
    first = dict(parents)
    done = scored = independently_scored = successes = 0
    signal.signal(signal.SIGTERM, stop)
    emit(phase="rollout", step=0, of=summary["planned"], unit="episodes")

    def collect(name, index, directory, report):
        nonlocal done, scored, independently_scored, successes
        if reference and index == 1 and registry is None:
            first[name] = report["initial_sha256"]
        attempts[name].append((directory, report))
        safe = {k: report[k] for k in ("status", "score", "steps", "seconds", "stop_reason", "error_phase",
                                      "model_seconds", "input_tokens", "generated_tokens",
                                      "error_type", "location", "diagnostic") if k in report}
        print("episode " + json.dumps({"adapter": name, "trial": index, **safe}, ensure_ascii=False), flush=True)
        done += 1
        scored += report["score"] is not None
        independently_scored += report["status"] == "scored"
        successes += report["status"] == "scored" and report["score"] == 1
        emit(step=done, m={"scored": scored, "independent_scores": independently_scored, "successes": successes})

    with ExitStack() as resources:
        scratch = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix="hisg.", dir="/tmp")))
        scratch.chmod(0o711)
        pool = None
        if reference:
            pool = resources.enter_context(ProcessPoolExecutor(
                max_workers=min(3, len(names)), mp_context=multiprocessing.get_context("spawn")
            ))
        for index, negative in enumerate(controls, 1):
            pending = {}
            for name, factory in adapters.items():
                # Colon is a temporary-directory list separator in MariaDB.
                directory = f"{name.replace(':', '--')}-{index:02d}"
                if reference and index > 1 and attempts[name][-1][1]["status"] != "scored":
                    receipt = {
                        "case_id": factory.case_id, "mode": "reference", "negative_control": negative,
                        "split": config.get("split", "calibration"),
                        "status": "skipped_after_unscorable", "score": None, "steps": 0,
                        "initial_sha256": None, "cleanup_complete": False, "seconds": 0,
                    }
                    episode = evidence / directory
                    episode.mkdir(mode=0o700)
                    write_json(episode / "episode.json", receipt)
                    collect(name, index, directory, receipt)
                    continue
                args = (factory, PROJECT, scratch / directory, evidence / directory)
                opts = dict(reference=reference, negative=negative, max_steps=config["max_steps"],
                            time_limit=config["episode_seconds"], policy=policy,
                            expected_initial=first.get(name), split=config.get("split", "calibration"),
                            benchmark_selector=name if registry is not None else None)
                if pool is None:
                    collect(name, index, directory, bounded_episode(*args, **opts))
                else:
                    pending[pool.submit(bounded_episode, *args, **opts)] = (name, directory)
            for future in as_completed(pending):
                name, directory = pending[future]
                collect(name, index, directory, future.result())

    for name, factory in adapters.items():
        cases = attempts[name]
        baseline = first.get(name)
        scores = [report["score"] for _, report in cases]
        eligible = all(r["cleanup_complete"] and r["initial_sha256"] == baseline for _, r in cases)
        if reference:
            ready = bool(baseline and eligible and scores == [1, 0, 1] and
                         all(r["status"] == "scored" and r["gui_actions"] > 0 for _, r in cases))
        else:
            ready = bool(baseline and eligible and all(a is not None for a in scores))
        summary["cases"][name] = {
            "case_id": factory.case_id, "scores": scores, "initial_sha256": baseline,
            "adapter_sha256": provenance[name], "ready": ready,
        }
        if ready:
            accepted.extend(cases)
    feedback_rollout = config.get("study_arm") == "feedback-rollout"
    if registry is not None:
        emit(phase="export", step=0, of=4, unit="checks")
    else:
        emit(phase="export", step=0, of=3 if feedback_rollout else 2, unit="files")
    summary["all_cases_ready"] = all(c["ready"] for c in summary["cases"].values())
    summary["exported"] = export_rollouts(evidence, accepted)
    emit(step=1)
    summary["scored"] = scored
    summary["independent_scores"] = independently_scored
    summary["successes"] = successes
    write_json(evidence / "summary.json", summary)
    emit(step=2, m={"ready_cases": sum(c["ready"] for c in summary["cases"].values()),
                    "exported_rollouts": summary["exported"]})
    print("PILOT_SUMMARY " + json.dumps(summary, ensure_ascii=False), flush=True)
    if registry is not None:
        report = benchmark.audit(evidence, registry)
        write_json(evidence / "benchmark-audit.json", report)
        emit(step=3, m=report["metrics"])
        print("BENCHMARK_AUDIT " + json.dumps(report["metrics"]), flush=True)
        storage = evidence_store.archive(evidence, output)
        print("BENCHMARK_STORAGE " + json.dumps(storage), flush=True)
        emit(step=4, m={"project_copy_verified": int(storage["project_copy_verified"]),
                        "sealed_files": storage["files"]})
        return 0 if summary["all_cases_ready"] and report["qualified"] else 1
    if feedback_rollout:
        from .feedback import select_feedback

        _, selection = select_feedback(output, run_id, config["model"]["checkpoint"], config["release"])
        write_json(evidence / "feedback-selection.json", selection)
        emit(step=3, m={"eligible_feedback_episodes": selection["eligible_episodes"]})
        print("FEEDBACK_SUMMARY " + json.dumps(selection, ensure_ascii=False), flush=True)
    return 0 if summary["all_cases_ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
