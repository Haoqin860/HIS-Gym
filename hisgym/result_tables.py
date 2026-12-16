"""Small tabular views of an already verified analysis. No free text or attempt identifiers."""

from __future__ import annotations

import csv
import math
import tempfile
from pathlib import Path

from . import event_groups, identity_sets, joint_success, read_evidence, study_plan, write_evidence
from .bundle import digest, require
from .rubric import fingerprint

SCHEMA = "his/analysis-tables/1"
ONE = "hisgym-comparisons-v1"
TWO = "hisgym-model-comparisons-v1"
CONDITIONS = (
    "track",
    "product",
    "left_product",
    "right_product",
    "profile",
    "left_profile",
    "right_profile",
    "reference",
    "site",
    "family",
    "variant",
)
RQS = ("rq2", "rq3", "rq3_supplementary", "rq4")


def _condition(view, question, level, r):
    manual = r.get("manual")
    require(manual is None or type(manual) is bool, "Invalid guide indicator")
    meta = dict(
        view=view,
        question=question,
        level=level,
        guide=("guide" if manual else "plain") if manual is not None else None,
    )
    return dict(meta, **{k: r.get(k) for k in CONDITIONS})


def _counts(s):
    return {
        **{
            key: s[key]
            for key in (
                "planned",
                "successes",
                "valid",
                "independent_scores",
                "independent_zeros",
                "model_failures",
                "unavailable",
                "unresolved",
                "success_with_unknown_safety",
            )
        },
        **{key: s["safety"][key] for key in ("intact", "violated", "unknown")},
    }


def _rate(s):
    v = _counts(s)
    require(
        v["planned"] == v["valid"] + v["unavailable"] == v["intact"] + v["violated"] + v["unknown"]
        and v["valid"] == v["model_failures"] + v["independent_scores"]
        and v["independent_scores"] == v["independent_zeros"] + v["successes"],
        "Rate totals disagree",
    )
    return dict(
        v,
        success_per_planned=s["success_per_planned"],
        valid_rate=s["valid_rate"],
        independent_rate=s["independent_rate"],
        lower=s["bounds"][0],
        upper=s["bounds"][1],
        violation_lower=v["violated"] / v["planned"],
        violation_upper=(v["violated"] + v["unknown"]) / v["planned"],
    )


def _performance(tables, view, analysis):
    for r in analysis["rq1"]:
        for product, summary in [(None, r["summary"]), *sorted(r["products"].items())]:
            meta = dict(
                view=view,
                track=r["track"],
                guide="guide" if r["manual"] else "plain",
                level="track" if product is None else "product",
                product=product,
            )
            require(
                summary["planned"] == sum(t["planned"] for t in summary["tasks"].values()),
                "Task denominators differ",
            )
            tables["performance"].append(
                dict(
                    meta,
                    tasks=len(summary["tasks"]),
                    task_macro=summary["task_macro"],
                    task_lower=summary["task_macro_bounds"][0],
                    task_upper=summary["task_macro_bounds"][1],
                    **_rate(summary),
                )
            )
            tables["performance_tasks"].extend(
                dict(meta, task=task, **_rate(s)) for task, s in sorted(summary["tasks"].items())
            )
    for q in RQS:
        cover = analysis["coverage"][q]
        tables["coverage"].append(
            dict(
                view=view,
                question=q,
                **{k: cover[k] for k in ("planned", "matched_attempts", "unmatched_attempts", "pairs")},
            )
        )


def _paired_fields(d, left, right):
    match = d["paired"]
    cells = match["planned"]
    require(
        d["arms"][left]["planned"]
        == d["arms"][right]["planned"]
        == cells["pairs"]
        == sum(cells[x] for x in ("both", "left_only", "right_only", "neither")),
        "Pair counts differ",
    )
    data = dict(
        pairs=cells["pairs"],
        both=cells["both"],
        left_only=cells["left_only"],
        right_only=cells["right_only"],
        neither=cells["neither"],
        both_valid=match["valid"]["pairs"],
        both_independent=match["independent"]["pairs"],
    )
    for arm, key in (("left", left), ("right", right)):
        for name, value in _counts(d["arms"][key]).items():
            if name != "planned":
                data[f"{arm}_{name}"] = value
    return data


def _contrast(tables, meta, a):
    require(a["direction"] == "right_minus_left", "Unexpected comparison direction")
    main = a["primary"]
    left, right = a["left"], a["right"]
    paired = _paired_fields(a, left, right)
    tasks = a["tasks"]
    require(
        paired["pairs"] == a["planned"] == sum(v["paired"]["planned"]["pairs"] for v in tasks.values())
        and main["tasks"] == len(tasks),
        "Different task support",
    )
    boot = main["bootstrap"]
    lo, hi = boot["ci95"] or (None, None)
    common = dict(meta, left=left, right=right)
    tables["contrasts"].append(
        dict(
            common,
            status=a["status"],
            tasks=main["tasks"],
            left_task_macro=main["left_rate"],
            right_task_macro=main["right_rate"],
            delta=main["delta"],
            lower=main["bounds"][0],
            upper=main["bounds"][1],
            ci95_low=lo,
            ci95_high=hi,
            draws=boot["draws"],
            seed=boot["seed"],
            limitations="|".join(boot["limitations"]),
            **paired,
        )
    )
    for task, t in sorted(tasks.items()):
        rates = t["paired"]["planned"]
        values = dict(
            common,
            task=task,
            left_rate=rates["left_rate"],
            right_rate=rates["right_rate"],
            delta=rates["delta"],
            lower=t["bounds"][0],
            upper=t["bounds"][1],
            **_paired_fields(t, left, right),
        )
        # No pooled points. Time and step differences use joint strict successes.
        for label, metric in [
            ("points", t["points"]),
            ("steps", t["both_success"]["steps"]),
            ("seconds", t["both_success"]["seconds"]),
        ]:
            for key in ("pairs", "left_mean", "right_mean", "mean_delta"):
                values[f"{label}_{key}"] = metric[key]
        tables["contrast_tasks"].append(values)


def build(data):
    """Retain separate primary and sensitivity views. Never sum over reporting levels."""
    tables = {
        key: [] for key in ("performance", "performance_tasks", "coverage", "contrasts", "contrast_tasks")
    }
    sources = [("full", data["analysis"])]
    schema = data["analysis"]["schema"]
    require(schema in (ONE, TWO), "Unsupported study analysis")
    if data.get("joint") is not None:
        tables.update(joint_success.tables(data["joint"], data["analysis"]["planned"], paired=schema == TWO))
    if data.get("identity") is not None:
        tables.update(identity_sets.tables(data["identity"], data["analysis"]["planned"], paired=schema == TWO))
    if data.get("writes") is not None:
        tables.update(write_evidence.tables(data["writes"], data["analysis"]["planned"], paired=schema == TWO))
    supplement = data.get("practice_sensitivity")
    if supplement is not None:
        require(
            supplement["analysis"]["planned"] + supplement["excluded_attempts"]
            == supplement["original_planned"]
            == data["analysis"]["planned"],
            "Inconsistent sensitivity denominator",
        )
        sources.append(("practice_sensitivity", supplement["analysis"]))
    evidence = data.get("read_sensitivity")
    if evidence is not None:
        bands = read_evidence.BANDS
        arms = ("model",) if schema == ONE else ("left", "right")
        n = evidence["read_planned"]
        require(
            not data.get("event_sensitivity")
            and evidence["schema"] == read_evidence.SCHEMA
            and evidence["probe_sha256"] == read_evidence.PROBE_SHA256
            and 0 < n <= evidence["planned"] == data["analysis"]["planned"]
            and set(evidence["views"]) == set(read_evidence.VIEWS),
            "Inconsistent read sensitivity plan",
        )
        counts = {}
        for r in evidence["tasks"]:
            key = (r["arm"], r["task"])
            require(
                key not in counts
                and key[0] in arms
                and key[1] in read_evidence.read_tasks()
                and set(r) == {"arm", "task", "planned", "valid", "strict", *bands}
                and all(type(r[c]) is int and r[c] >= 0 for c in ("valid", "strict", "planned", *bands))
                and sum(r[c] for c in bands) == r["strict"] <= r["valid"] <= r["planned"]
                and r["planned"] > 0,
                "Invalid read evidence counts",
            )
            counts[key] = r["planned"]
        for arm in arms:
            require(
                sum(c for (a, _), c in counts.items() if a == arm) == n
                and all(counts.get((arm, t)) == c for (_, t), c in counts.items()),
                "Missing read task or arm",
            )
        tables["read_evidence"] = evidence["tasks"]
        for view in read_evidence.VIEWS:
            analysis = evidence["views"][view]
            require(analysis["planned"] == evidence["planned"], "A read view dropped attempts")
            sources.append((view, analysis))
    for view, analysis in sources:
        require(analysis["schema"] == schema, "Inconsistent analysis")
        if schema == ONE:
            _performance(tables, view, analysis)
        for q in RQS if schema == ONE else ("models",):
            full = analysis[q] if schema == ONE else analysis["comparisons"]
            total = analysis["pooled"][q] if schema == ONE else analysis["pooled"]
            planned = analysis["coverage"][q]["pairs"] if schema == ONE else analysis["planned"]
            for level, rows in (("pooled", total), ("detail", full)):
                require(sum(r["analysis"]["planned"] for r in rows) == planned, "Missing contrast")
                for row in rows:
                    _contrast(tables, _condition(view, q, level, row), row["analysis"])
    groups = data.get("event_sensitivity")
    if groups is not None:
        require(groups["schema"] == event_groups.SCHEMA and supplement is None, "Unexpected native view")
        rows = []
        for r in groups["records"]:
            meta = _condition("event_sensitivity", r["question"], r["level"], r["scope"])
            require(
                meta["track"] == "native" and 1 <= r["groups"] <= r["tasks"] <= r["planned"],
                "Invalid event support",
            )
            lo, hi = r["ci95"] or (None, None)
            drop_lo, drop_hi = r["leave_one_group_out_range"] or (None, None)
            rows.append(
                dict(
                    meta,
                    **{
                        k: r[k]
                        for k in (
                            "measure",
                            "planned",
                            "tasks",
                            "groups",
                            "multi_task_groups",
                            "largest_group",
                            "estimate",
                            "draws",
                            "seed",
                        )
                    },
                    status="incomplete" if r["incomplete"] else "completed",
                    ci95_low=lo,
                    ci95_high=hi,
                    leave_one_group_low=drop_lo,
                    leave_one_group_high=drop_hi,
                    limitations="|".join(r["limitations"]),
                )
            )
        require(rows, "Missing native grouping")
        tables["event_sensitivity"] = rows
    return {name: rows for name, rows in tables.items() if rows}


def _cell(value):
    if value is None or type(value) is int or (type(value) is float and math.isfinite(value)):
        return value
    require(
        type(value) is str and value.isprintable() and not value.lstrip().startswith(("=", "+", "-", "@")),
        "Unsafe or unexpected table cell",
    )
    return value


def save(folder, analysis_file, data):
    """Produce only fresh, local aggregate CSVs from the post-verification CLI path."""
    folder = Path(folder)
    require(not folder.is_symlink() and not folder.exists(), "Tables destination exists")
    require(analysis_file.is_file() and not analysis_file.is_symlink(), "Missing analysis")
    sha = digest(analysis_file)
    require(
        fingerprint(study_plan.read(analysis_file)) == fingerprint(data) and digest(analysis_file) == sha,
        "Analysis changed",
    )
    tables = build(data)
    manifest = dict(
        schema=SCHEMA,
        analysis_sha256=sha,
        mode=data["analysis"]["schema"],
        planned_per_model=data["analysis"]["planned"],
        status=data["analysis"]["status"],
        direction="right_minus_left",
        files={},
    )
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        stage = Path(tmp) / "tables"
        stage.mkdir(mode=0o700)
        for name, rows in tables.items():
            path = stage / (name + ".csv")
            with path.open("x", encoding="utf-8-sig", newline="") as stream:
                keys = tuple(rows[0])
                writer = csv.writer(stream, lineterminator="\n")
                writer.writerow(keys)
                for row in rows:
                    require(tuple(row) == keys, "Different table columns")
                    writer.writerow(_cell(row[k]) for k in keys)
            manifest["files"][path.name] = dict(rows=len(rows), sha256=digest(path))
        study_plan.write(stage / "manifest.json", manifest)
        require(
            digest(analysis_file) == sha and not folder.exists() and not folder.is_symlink(),
            "Analysis or output changed",
        )
        stage.rename(folder)
    return digest(folder / "manifest.json")
