"""Compare two native GUI policy versions on matched standard and compact cases."""
import argparse
import hashlib
import json
from pathlib import Path

from pilot.runner import dimensions
from tools.audit_gui_runs import audit_run, read_json, require


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def decide(pairs):
    missing = sum(item["prior"] is None or item["candidate"] is None for item in pairs)
    improved = sum((row["prior"], row["candidate"]) == (0, 1) for row in pairs)
    regressed = sum((row["prior"], row["candidate"]) == (1, 0) for row in pairs)
    changed = sum(row["candidate_protection"] == "changed" for row in pairs)
    unknown = sum(row["candidate_protection"] != "preserved" and row["candidate_protection"] != "changed"
                  for row in pairs)
    if not pairs or missing or unknown:
        decision = "insufficient-evidence"
    elif improved and not regressed and not changed:
        decision = "promote-on-tested-workflow"
    else:
        decision = "retain-prior"
    return {"decision": decision, "planned_pairs": len(pairs), "scored_pairs": len(pairs) - missing,
            "improved": improved, "regressed": regressed, "unchanged_scored": len(pairs) - missing - improved - regressed,
            "missing_pairs": missing, "candidate_protected_changed": changed, "candidate_protected_unknown": unknown}


def observations(root):
    arm = root / "trained-readout"
    cfg = read_json(arm / "config.json")
    require(cfg["max_steps"] == 12 and cfg["episode_seconds"] == 420 and cfg["attempts"] == 1
            and cfg["seed"] == 42 and cfg["score_revision"] == "native-commit-settle-6s-v1",
            "GUI checkpoint budgets differ")
    result = {}
    for row in audit_run(arm):
        name = row["adapter"]
        require(row["trial"] == 1 and name not in result, "Duplicate or repeated GUI case")
        folder = arm / (name.replace(":", "--") + "-01")
        episode = read_json(folder / "episode.json")
        instruction = folder / "stage-00.json"
        observed = None
        if row["independent_score"] in (0, 1):
            receipt = read_json(folder / "verifier.json")
            p = receipt["provenance"]
            frame = folder / "frame-0000.png"
            require(p["score_revision"] == cfg["score_revision"] and p["observation_delay_seconds"] == 6
                    and p["observed_delay_seconds"] >= 6 and row["cleanup_complete"]
                    and row["exported"] and instruction.exists() and frame.exists(), "Incomplete native outcome")
            observed = {
                "instruction_sha256": sha(instruction), "screenshot_size": list(dimensions(frame.read_bytes())),
                "request": p["request_sha256"], "fixture": receipt["integrity"]["source_fixture_sha256"],
                "card": receipt["integrity"]["source_card_sha256"],
                "cold": p["native_cold_sha256"], "font": p["staged_cjk_font_sha256"],
            }
        result[name] = {"score": row["independent_score"], "protection": row["protected_state"],
                        "case_id": episode["case_id"], "initial": episode["initial_sha256"],
                        "observed": observed, "cleanup": row["cleanup_complete"]}
    return cfg, result


def compare(wide_run, compact_run, candidate_run):
    roots = list(map(Path, (wide_run, compact_run, candidate_run)))
    runs = [read_json(p / "comparison.json") for p in roots]
    require([r["protocol"] for r in runs] == ["stored-gui-action-readout-persistence-v2", "paired-native-viewport-v1",
                                              "pooled-two-native-layouts-v1"], "Unrecognized paired experiments")
    parent = runs[0]["checkpoint"]
    candidate = runs[2]["training"]["checkpoint_sha256"]
    require(parent == runs[1]["checkpoint"] == runs[2]["original_checkpoint"]
            and candidate == sha(roots[2] / "action-readout.npz")
            and runs[2]["training"]["reload_equal"] and candidate != parent["sha256"],
            "Candidate and reference checkpoint lineage differ")
    (cfg_w, wide), (cfg_s, small), (cfg_c, current) = map(observations, roots)
    for cfg in (cfg_w, cfg_s):
        require(cfg["checkpoint_sha256"] == parent["sha256"]
                and cfg["release"] == cfg_c["release"] and cfg["model_revision"] == cfg_c["model_revision"],
                "Different release, base model or prior checkpoint")
    require(cfg_c["checkpoint_sha256"] == candidate and set(wide).isdisjoint(small)
            and len(wide) == len(small) == 5 and set(current) == set(wide) | set(small),
            "Matched site set or candidate differs")
    pairs = []
    for layout, earlier in (("standard", wide), ("compact", small)):
        for name, old in sorted(earlier.items()):
            new = current[name]
            require(old["case_id"] == new["case_id"] and
                    (None in (old["initial"], new["initial"]) or old["initial"] == new["initial"]),
                    "Task or restored hospital state changed")
            if old["observed"] is not None and new["observed"] is not None:
                require(old["observed"] == new["observed"], "Paired instructions, viewport or native bindings differ")
            pairs.append({"layout": layout, "case": name, "prior": old["score"], "candidate": new["score"],
                          "candidate_protection": new["protection"] if new["cleanup"] else "unknown"})
    return {"rule": "complete-pairs-protected-zero-regressions-one-gain-v1",
            "scope": "five repeated contact requests at two measured desktop layouts",
            "runs": [p.name for p in roots], "prior_checkpoint_sha256": parent["sha256"],
            "candidate_checkpoint_sha256": candidate, "overall": decide(pairs),
            "layouts": {layout: decide([p for p in pairs if p["layout"] == layout])
                        for layout in ("standard", "compact")}, "pairs": pairs}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("standard_run", "compact_run", "candidate_run"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.standard_run, args.compact_run, args.candidate_run), indent=2))
