#!/usr/bin/env python3
"""Audit a frozen HIS Gym preflight release from its metadata indexes.

Pass the release directory to emit aggregate JSON, or add --csv for one
actionable row per task ID. Both formats go to stdout. The audit checks seals
and joins for the delivery indexes and original grading material metadata.
Native control totals describe complete triples in the sealed indexes.

Optional --gui-index accepts a CSV with source_instance,gui_case,run_id,state.
Verified rows require a matching same-release pilot reference summary.json.
Unverified rows may leave run_id empty. Frozen coverage comes from the sealed
release indexes.
"""

import argparse
import csv
import hashlib
import io
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from operator import itemgetter
from pathlib import Path, PurePosixPath


SHA256 = re.compile(r"[0-9a-f]{64}")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:+-]*")
RUN_ID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
GUI_COLUMNS = ["source_instance", "gui_case", "run_id", "state"]
SCOPE_STATES = {
    "applicable_bound",
    "applicable_pending_adapter",
    "evidence_required",
    "not_applicable",
    "required_native_member_missing",
}


class AuditError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise AuditError(message)


class Release:
    def __init__(self, root):
        self.root = root.resolve(strict=True)
        manifest_path = self.root / "SHA256SUMS"
        require(not manifest_path.is_symlink(), "SHA256SUMS must be in the release directory")
        manifest = manifest_path.read_bytes()
        self.digest = hashlib.sha256(manifest).hexdigest()
        pin = re.search(r"-r([0-9a-f]{16,64})-", self.root.name)
        require(not pin or self.digest.startswith(pin[1]), "release name differs from SHA256SUMS")
        self.hashes = {}
        for line in manifest.decode("utf-8").splitlines():
            entry = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)
            require(entry is not None, "invalid SHA256SUMS entry")
            relative = PurePosixPath(entry[2])
            name = relative.as_posix()
            require(not relative.is_absolute() and ".." not in relative.parts and name != ".",
                    "unsafe SHA256SUMS entry")
            require(name not in self.hashes, "duplicate SHA256SUMS entry")
            self.hashes[name] = entry[1]

    def rows(self, name):
        require(name in self.hashes, "audit input is missing from SHA256SUMS")
        path = self.root / name
        require(path.resolve().is_relative_to(self.root), "audit input escapes the release")
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == self.hashes[name],
                f"checksum differs for {name}")
        text = raw.decode("utf-8-sig")
        if name.endswith(".csv"):
            reader = csv.DictReader(io.StringIO(text, newline=""))
            require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames),
                    f"missing or duplicate header in {name}")
            for row in reader:
                require(None not in row and None not in row.values(), f"malformed row in {name}")
                yield row
        else:
            for line_number, line in enumerate(text.splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    raise AuditError(f"invalid JSON at {name}:{line_number}") from None
                require(isinstance(row, dict), f"expected an object at {name}:{line_number}")
                yield row


def index(rows, key, name):
    result = {}
    for row in rows:
        value = key(row)
        require(value not in result, f"duplicate key in {name}")
        result[value] = row
    return result


def cell_key(row):
    return row["hospital_key"], row["task_id"]


def flag(value):
    require(value in ("True", "False"), "invalid CSV boolean flag")
    return value == "True"


def three_way(value):
    return value == [1, 0, 1] and all(type(score) is int for score in value)


def public_title(value):
    if not isinstance(value, str):
        return ""
    title = " ".join(value.split())
    normalized = unicodedata.normalize("NFKC", title).lstrip()
    if title.isprintable() and normalized and normalized[0] not in "=+-@":
        return title
    return ""


def variant_counts(rows):
    return {
        "task_ids": len({r["task_id"] for r in rows}),
        "scenarios": len({r["scenario_id"] for r in rows}),
        "implementations": len({r["adapter_id"] for r in rows}),
        "instances": len(rows),
        "goal_hospital_pairs": len({cell_key(r) for r in rows}),
    }


def verified_instances(release, instances):
    versions = index(release.rows("delivery/input-version-index.jsonl"),
                     itemgetter("frozen"), "native input versions")
    for path, row in versions.items():
        require(path.startswith("delivery/verified-inputs/") and path in release.hashes
                and SHA256.fullmatch(row["sha256"]) and release.hashes[path] == row["sha256"]
                and type(row["rows"]) is int and row["rows"] >= 0,
                "invalid sealed input version reference")

    pointers = defaultdict(set)
    provenance = Counter()
    seen = set()
    for row in release.rows("delivery/evidence-index.jsonl"):
        key = row["instance_key"]
        require(key in instances, "receipt has no matching instance")
        original = instances[key]
        require(cell_key(row) == cell_key(original) and row["source_card"] == original["source_card"],
                "receipt and instance disagree on goal, hospital or source card")
        path, line, version = row["evidence_file"], row["evidence_line"], row["release"]
        require(type(line) is int and line > 0 and three_way(row["scores"]),
                "invalid indexed native three-way receipt")
        if version == "current":
            require(path in versions and line <= versions[path]["rows"],
                    "current receipt points outside a frozen input version")
        else:
            require(version == "earlier" and PurePosixPath(path).parts.count("..") == 1
                    and path.startswith("../"), "invalid inherited receipt pointer")
        require((path, line) not in seen, "duplicate indexed native receipt")
        seen.add((path, line))
        pointers[key].add(f"{path}#L{line}")
        provenance[version] += 1

    for key, instance in instances.items():
        declared = instance["native_evidence"]
        linked = pointers.get(key, set())
        require(isinstance(declared, list) and len(declared) == len(linked)
                and set(declared) == linked and instance["native_three_way_pass"] is bool(linked),
                "instance flags or receipt links disagree with the evidence index")
    return set(pointers), dict(provenance)


def dispatch(release, name, matrix, instances, verified, role_tested=False):
    plan = index(release.rows(f"delivery/{name}.csv"), cell_key, name)
    require(plan.keys() == matrix.keys(), "dispatch and scope matrices differ")
    times, eligible, expired, gui_model = set(), set(), set(), set()
    for key, row in plan.items():
        require(row["scope"] == matrix[key]["scope_decision"], "dispatch scope disagrees with matrix")
        require(row["selection_time"], "dispatch plan lacks its snapshot time")
        times.add(row["selection_time"])
        candidate = row["candidate_instance"]
        role_replay = flag(row["role_specific_task_replay"])
        if candidate:
            require(candidate in verified and cell_key(instances[candidate]) == key,
                    "dispatch candidate lacks matching native verification")
            require(row["ordered_units"] and row["ordered_roles"] and row["role_account_status"],
                    "dispatch candidate lacks an ordered role or account binding")
            require(not role_tested or role_replay, "strict dispatch lacks its role replay flag")
            eligible.add(key)
        elif row["dispatch_condition"] == "当期实例窗口已过":
            expired.add(key)
        if role_replay:
            require(candidate and row["role_specific_business_receipt"] in release.hashes,
                    "role replay lacks a candidate or sealed business receipt reference")
        if flag(row["gui_model_run"]):
            gui_model.add(key)
    require(len(times) == 1, "dispatch plans must each have one snapshot time")
    return times.pop(), eligible, expired, gui_model


def historical_gui(release, hospitals, goals):
    stats = Counter({"historical_rows": 0, "historical_pass_rows": 0,
                     "joined_goal_rows": 0, "verified_again_this_release_rows": 0})
    by_goal = Counter()
    for hospital, site in hospitals.items():
        path = site["gui_supplement"]
        count = int(site["extra_historical_gui_cards"])
        if not path:
            require(count == 0, "hospital GUI supplement is missing")
            continue
        require(path.startswith("delivery/gui-history/") and path.endswith(".csv"),
                "invalid historical GUI index path")
        rows = index(release.rows(path), itemgetter("source_case"), "historical GUI rows")
        require(len(rows) == count, "historical GUI row count differs from hospital index")
        for row in rows.values():
            require(row["hospital_key"] == hospital, "historical GUI row joins the wrong hospital")
            stats["historical_rows"] += 1
            stats["historical_pass_rows"] += row["historical_native_gui"] == "PASS"
            stats["verified_again_this_release_rows"] += flag(row["this_round_gui_verified"])
            goal = row["canonical_goal"]
            if goal in goals:
                stats["joined_goal_rows"] += 1
                by_goal[goal] += 1
    return stats, by_goal


def reference_cases(path, release):
    require(path.is_file(), "verified GUI run is missing its summary.json")
    data = json.loads(path.read_bytes())
    require(isinstance(data, dict) and data.get("release") == release
            and data.get("mode") == "reference" and isinstance(data.get("cases"), dict),
            "verified GUI run requires a same-release reference summary")
    return index(data["cases"].values(), itemgetter("case_id"), "GUI reference summary")


def supplemental_gui(path, evidence_root, release, instances):
    if path is None:
        require(evidence_root is None, "--gui-evidence-root requires --gui-index")
        return None, Counter()
    if evidence_root is None:
        evidence_root = release.root.parent.parent / "his-gym-experiments/evidence"
    evidence_root = evidence_root.resolve()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        require(reader.fieldnames == GUI_COLUMNS, "invalid --gui-index header")
        rows = index(reader, itemgetter("gui_case", "run_id"), "supplemental GUI index")

    by_run, parents = {}, {}
    ready_cases = set()
    verified_rows = 0
    for (case_id, run_id), row in rows.items():
        parent, state = row["source_instance"], row["state"]
        require(None not in row and None not in row.values() and IDENTIFIER.fullmatch(case_id)
                and state in ("verified", "unverified") and (not run_id or RUN_ID.fullmatch(run_id)),
                "invalid supplemental GUI index row")
        require(parent in instances and (case_id not in instances or parent == case_id)
                and parents.setdefault(case_id, parent) == parent,
                "GUI case has an unknown or inconsistent source instance")
        if state == "unverified":
            continue
        require(run_id, "verified GUI row requires a run UUID")
        if run_id not in by_run:
            summary_path = evidence_root / run_id / "summary.json"
            require(summary_path.resolve().is_relative_to(evidence_root), "GUI summary escapes its evidence root")
            by_run[run_id] = reference_cases(summary_path, release.root.name)
        case = by_run[run_id].get(case_id)
        require(case and case["ready"] is True and three_way(case["scores"])
                and SHA256.fullmatch(case["initial_sha256"]) and SHA256.fullmatch(case["adapter_sha256"]),
                "verified GUI row lacks matching controls or fingerprints in the run summary")
        ready_cases.add(case_id)
        verified_rows += 1

    by_goal = Counter(instances[parents[case_id]]["task_id"] for case_id in ready_cases)
    return {
        "index_rows": len(rows),
        "verified_run_case_rows": verified_rows,
        "distinct_cases_reported": len(parents),
        "distinct_ready_reference_cases": len(ready_cases),
        "distinct_cases_without_verified_reference": len(parents) - len(ready_cases),
        "goals_with_linked_reference_cases": len(by_goal),
    }, by_goal


def audit(release, gui_index=None, gui_evidence_root=None):
    goals = index(release.rows("delivery/task-definitions.jsonl"), itemgetter("task_id"), "goals")
    hospitals = index(release.rows("delivery/hospital-index.csv"), itemgetter("hospital_key"), "hospitals")
    matrix = index(release.rows("delivery/task-by-hospital.csv"), cell_key, "scope matrix")
    instances = index(release.rows("delivery/all-instance-mapping.jsonl"),
                      itemgetter("instance_key"), "instance lineage")
    require(goals and hospitals and matrix.keys() == {(s, g) for s in hospitals for g in goals},
            "scope matrix is not the complete goal/hospital join")

    verified, receipt_provenance = verified_instances(release, instances)
    original = {k for k, r in instances.items() if r["source_card"] == k}
    successor_parents = set()
    original_by_cell, verified_by_cell = defaultdict(set), defaultdict(set)
    by_goal, by_source = defaultdict(list), defaultdict(list)
    by_scenario, by_adapter, source_by_hospital = {}, {}, {}
    bound_cells = set()
    for key, row in instances.items():
        cell = cell_key(row)
        require(cell in matrix and matrix[cell]["scope_decision"] == "applicable_bound",
                "instance lacks an applicable goal/hospital binding")
        bound_cells.add(cell)
        scenario, adapter = row["scenario_id"], row["adapter_id"]
        source = row["source_system"]
        require(all(IDENTIFIER.fullmatch(value) for value in (scenario, adapter, source)),
                "invalid variant identifier")
        require(by_scenario.setdefault(scenario, cell[1]) == cell[1]
                and by_adapter.setdefault(adapter, (scenario, source)) == (scenario, source)
                and source_by_hospital.setdefault(cell[0], source) == source,
                "scenario, implementation or source system has conflicting lineage")
        parent = row["source_card"]
        if parent is not None:
            require(parent in original and all(instances[parent][f] == row[f]
                                               for f in ("task_id", "hospital_key", "scenario_id", "adapter_id")),
                    "successor does not retain its original hospital, goal, scenario and implementation")
        if key in original:
            original_by_cell[cell].add(key)
        if key in verified:
            verified_by_cell[cell].add(key)
            if parent is not None and key != parent:
                successor_parents.add(parent)
        by_goal[cell[1]].append(row)
        by_source[source].append(row)

    material = index(release.rows("recovery/card-material-links.jsonl"),
                     itemgetter("instance_key"), "original grading material metadata")
    require(material.keys() == original, "grading material metadata does not match original instances")
    grader_refs = set()
    for key, row in material.items():
        require(row["hospital_key"] == instances[key]["hospital_key"]
                and SHA256.fullmatch(row["grader_contract_sha256"])
                and SHA256.fullmatch(row["reset_contract_sha256"])
                and isinstance(row["grader_pointers"], list), "invalid material metadata join")
        if row["grader_pointers"]:
            grader_refs.add(key)

    successor_only = successor_parents - verified
    open_original = original - verified - successor_parents
    open_items = index(release.rows("delivery/original-open-items.jsonl"),
                       itemgetter("instance_key"), "open originals")
    require(open_items.keys() == original - verified, "open originals disagree with native evidence")
    for key, row in open_items.items():
        successors = row["verified_successors"]
        require(cell_key(row) == cell_key(instances[key]) and bool(successors) == (key in successor_only)
                and all(s in verified and s != key and instances[s]["source_card"] == key for s in successors),
                "open original or verified successor links disagree with instance lineage")

    per_goal = defaultdict(Counter)
    scope = Counter()
    for key, row in matrix.items():
        state = row["scope_decision"]
        require(state in SCOPE_STATES and (state == "applicable_bound") == (key in bound_cells),
                "scope state disagrees with hospital bindings")
        source_cards, native = original_by_cell[key], verified_by_cell[key]
        require(set(filter(None, row["source_card_keys"].split("|"))) == source_cards
                and set(filter(None, row["verified_keys"].split("|"))) == native
                and int(row["original_cards"]) == len(source_cards)
                and int(row["verified_original_cards"]) == len(source_cards & native)
                and int(row["verified_instances"]) == len(native),
                "scope matrix counts or keys disagree with instance lineage")
        scope[state] += 1
        per_goal[key[1]][state] += 1

    as_of, eligible, expired, model = dispatch(release, "first-pass-plan", matrix, instances, verified)
    strict_at, role_eligible, _, _ = dispatch(release, "role-tested-first-pass", matrix, instances,
                                             verified, role_tested=True)
    require(as_of == strict_at and role_eligible <= eligible, "strict and general dispatch plans disagree")
    for label, cells in (("dispatch_candidates", eligible), ("expired_dispatch_pairs", expired),
                         ("role_tested_candidates", role_eligible), ("frozen_gui_model_pairs", model)):
        for _, goal in cells:
            per_goal[goal][label] += 1

    gui_history, history_by_goal = historical_gui(release, hospitals, goals)
    gui_reference, reference_by_goal = supplemental_gui(gui_index, gui_evidence_root, release, instances)
    source_counts = Counter()
    report_rows = []
    titles = {goal: public_title(definition.get("title")) for goal, definition in goals.items()}
    include_title = any(titles.values())
    for goal, definition in sorted(goals.items()):
        require(IDENTIFIER.fullmatch(goal) and definition["origin"] in ("source_card", "candidate"),
                "invalid task identifier or definition origin")
        source_counts[definition["origin"]] += 1
        bound_rows = by_goal[goal]
        original_rows = [r for r in bound_rows if r["instance_key"] in original]
        native_rows = [r for r in bound_rows if r["instance_key"] in verified]
        bound, native = variant_counts(bound_rows), variant_counts(native_rows)
        originals = {r["instance_key"] for r in original_rows}
        require(definition["source_card_count"] == len(original_rows)
                and definition["source_scenario_count"] == variant_counts(original_rows)["scenarios"],
                "goal's source counts disagree with original instance lineage")
        site = per_goal[goal]
        acceptance = bool(definition["acceptance"].strip())
        actions = []
        conditions = (
            (not acceptance, "write_acceptance_rule"),
            (bound["instances"] > native["instances"], "check_executable_grader_binding"),
            (site["applicable_pending_adapter"], "bind_applicable_hospitals"),
            (site["evidence_required"], "resolve_hospital_applicability"),
            (bound["instances"] > native["instances"], "verify_native_correct_negative_and_reset"),
            (bound["scenarios"] > native["scenarios"], "verify_uncovered_scenarios"),
            (bound["implementations"] > native["implementations"], "verify_uncovered_implementations"),
            (site["expired_dispatch_pairs"], "refresh_expired_instances"),
            (site["role_tested_candidates"] < site["dispatch_candidates"], "qualify_independent_role_accounts"),
            (site["dispatch_candidates"] and not reference_by_goal[goal], "check_gui_reference_receipts"),
        )
        actions.extend(action for pending, action in conditions if pending)
        report_rows.append({
            "task_id": goal,
            "definition_origin": definition["origin"],
            "acceptance_rule_declared": int(acceptance),
            "original_instances": len(originals),
            "original_grader_references_recorded": len(originals & grader_refs),
            "original_native_verified": len(originals & verified),
            "original_successor_only": len(originals & successor_only),
            "originals_pending_native_controls": len(originals & open_original),
            "bound_scenarios": bound["scenarios"],
            "native_verified_scenarios": native["scenarios"],
            "bound_implementations": bound["implementations"],
            "native_verified_implementations": native["implementations"],
            "bound_instances": bound["instances"],
            "native_three_way_instances": native["instances"],
            "bound_goal_hospital_pairs": bound["goal_hospital_pairs"],
            "native_verified_goal_hospital_pairs": native["goal_hospital_pairs"],
            "applicable_hospitals_pending_binding": site["applicable_pending_adapter"],
            "hospitals_with_unresolved_applicability": site["evidence_required"],
            "dispatch_candidates": site["dispatch_candidates"],
            "role_tested_candidates": site["role_tested_candidates"],
            "expired_dispatch_pairs": site["expired_dispatch_pairs"],
            "gui_history_rows_linked": history_by_goal[goal],
            "frozen_gui_model_pairs": site["frozen_gui_model_pairs"],
            "linked_supplemental_gui_reference_cases": reference_by_goal[goal] if gui_index else None,
            "next_actions": "|".join(actions),
        })
        if include_title:
            report_rows[-1]["title"] = titles[goal]

    bound = variant_counts(list(instances.values()))
    native = variant_counts([instances[k] for k in verified])
    summary = {
        "schema_version": 1,
        "release": release.root.name,
        "manifest_sha256": release.digest,
        "definitions": {
            "total": len(goals),
            "by_origin": dict(source_counts),
            "without_bound_instance": len(goals) - bound["task_ids"],
            "without_native_three_way_receipt": len(goals) - native["task_ids"],
            "multiple_bound_scenarios": sum(r["bound_scenarios"] > 1 for r in report_rows),
            "multiple_bound_scenarios_all_native_verified": sum(
                r["bound_scenarios"] > 1 and r["bound_scenarios"] == r["native_verified_scenarios"]
                for r in report_rows
            ),
        },
        "variants": {
            "original": variant_counts([instances[k] for k in original]),
            "hospital_bound": bound,
            "native_three_way_verified": native,
        },
        "scoring": {
            "goal_acceptance_rules_declared": sum(r["acceptance_rule_declared"] for r in report_rows),
            "original_grading_contract_digests": len(material),
            "originals_with_grader_references": len(grader_refs),
            "originals_without_indexed_grader_references": len(original) - len(grader_refs),
            "per_goal_executable_grader_coverage": None,
        },
        "native_controls": {
            "indexed_receipts_by_release": receipt_provenance,
            "correct_pass_instances": len(verified),
            "negative_rejected_instances": len(verified),
            "reset_replay_pass_instances": len(verified),
            "bound_instances_without_indexed_triple": len(instances) - len(verified),
            "originals_verified_directly": len(original & verified),
            "originals_covered_only_by_successor": len(successor_only),
            "originals_pending_native_controls": len(open_original),
            "open_originals_with_recorded_unsuccessful_replay": sum(
                bool(row["known_unsuccessful_replay"]) for row in open_items.values()
            ),
        },
        "scope": {
            "hospitals": len(hospitals),
            "his_products": len({r["system"] for r in hospitals.values()}),
            "source_system_combinations": len(by_source),
            "goal_hospital_pairs": len(matrix),
            "by_status": dict(scope),
        },
        "dispatch": {
            "snapshot_at": as_of,
            "candidate_pairs": len(eligible),
            "role_tested_candidate_pairs": len(role_eligible),
            "expired_pairs": len(expired),
        },
        "gui": {
            **gui_history,
            "frozen_gui_model_pairs": len(model),
            "supplemental_reference": gui_reference,
        },
        "by_source_system": {
            source: {
                "hospital_bound": variant_counts(rows),
                "native_three_way_verified": variant_counts([r for r in rows if r["instance_key"] in verified]),
            }
            for source, rows in by_source.items()
        },
    }
    return summary, report_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("release", type=Path, help="frozen preflight release directory")
    parser.add_argument("--csv", action="store_true", help="write per-goal CSV to stdout instead of JSON")
    parser.add_argument("--gui-index", type=Path, metavar="PATH",
                        help="link release instances to GUI reference runs using a four-column CSV")
    parser.add_argument("--gui-evidence-root", type=Path, metavar="PATH",
                        help="directory containing <run_id>/summary.json, defaults to the project evidence directory")
    args = parser.parse_args()
    try:
        summary, rows = audit(Release(args.release), args.gui_index, args.gui_evidence_root)
    except AuditError as error:
        parser.exit(2, f"audit failed: {error}\n")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, csv.Error) as error:
        parser.exit(2, f"audit failed: cannot read or validate input metadata ({type(error).__name__})\n")
    if args.csv:
        writer = csv.DictWriter(sys.stdout, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    else:
        print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
