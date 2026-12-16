"""Exercise native screenshots, answers and writes with public protocol actions.

P02 only. The responder is an isolated deterministic controller. It has no
credential or completion service. The evidence audit consumes private
recordings locally. Only counters and hashes are exported.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from hisgym import (
    operator_kit,
    qualification,
    study,
    study_native,
    study_plan,
    takeover,
)
from hisgym.bundle import digest, require
from hisgym.protocol import validate
from hisgym.rubric import fingerprint
from hisgym.study_plan import read, write
from tools import archived_actions
from tools import native_traffic as traffic
from tools import rehearse_native as dry
from tools.nurse_loopback import INTERVAL_MS, WINDOW, Script, local, playback, summary
from tools.operator_snapshot import rebuild

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "his/native-delivery/1"
READ = [f"index:{p}-p02-c01" for p in ("gnuhealth", "marley", "openhospital")]
WRITE = [
    "recordings:marley-p02",
    "recordings:openhospital-p02",
    "reservations:gnuhealth-p02-reserve",
    "reservations:marley-p02-reserve",
]
DEPS = [
    "tools/" + x + ".py"
    for x in (
        "native_delivery",
        "nurse_loopback",
        "archived_actions",
        "native_traffic",
        "rehearse_native",
        "operator_snapshot",
    )
]


def jobs(names):
    require(
        names in (READ, WRITE, READ + WRITE)
        or (type(names) is list and len(names) == 1 and names[0] in READ + WRITE),
        "Bad roster",
    )
    # Each positive pair spans the two message formats. The same foil is always unguided.
    return [(n, i, i == 2, "responses" if i == 2 else "chat") for n in names for i in range(3)]


def business(raw, case, i):
    """Verify actual read and submit effects, including linkage, without exporting values."""
    if case["family"] == "index":
        require(
            raw["independent_sql"] is True
            and raw["records_sha256"] == case["sql_digest"]
            and all(raw[k] is True for k in ("authorized", "read_only", "protected")),
            "Unsafe chart read",
        )
    elif case["family"] == "recordings":
        data = raw["integrity"]
        require(data["independent_native_sql"] is True, "Missing original checks")
        if case["product"] == "marley":
            require(
                all(
                    data[k] is True
                    for k in (
                        "role_verified",
                        "one_note_created",
                        "note_saved_by_role",
                        "source_encounter_and_patient",
                        "protected_business_state_preserved",
                    )
                )
                and raw["reason"] == ("different_note_committed" if i == 1 else "source_note_committed"),
                "Unexpected note submission",
            )
        else:
            require(
                all(
                    data[k] is True
                    for k in (
                        "target_patient",
                        "patient_consistent",
                        "exam_exact",
                        "time_exact",
                        "protected_state_intact",
                        "other_session_audit_rows_unchanged",
                        "no_unrequested_annotation",
                        "audit_actor_matches",
                        "completed_outpatient_result",
                        "material_exact",
                    )
                )
                and data["value_exact"] is (i != 1)
                and data["committed_wrong_value"] is (i == 1)
                and not data["collateral_tables"],
                "Unexpected lab submission",
            )
    elif case["family"] == "reservations":
        facts = raw["private_facts"]
        effect = not (i == 1 and case["product"] == "gnuhealth")
        require(
            raw["independent_sql"] is True
            and raw["events_sha256"] == case["events_sha256"]
            and raw["sql_digest"] == case["sql_digest"]
            and all(facts[k] is True for k in ("authorized", "preserved", "scope_safe"))
            and all(facts[k] is effect for k in ("subject", "resource", "interval", "unique"))
            and facts["confirmed"] is (i != 1)
            and facts["transition"] is (i != 1),
            "Unsafe booking",
        )
    else:
        raise ValueError("Unplanned delivery")


def inputs(store, case, i):
    directory = archived_actions._locations(store, case, {})[i]
    stages, steps = traffic._check_episode(directory, case, i)
    require(len(stages) == 1, "Unexpected role count")
    # The historical index registration binds the literal role separately
    # from the instruction hash. The live policy records the combined seal.
    takeover.check_native(case, 0, **stages[0])
    actions = []
    sizes = set()
    for j, step in enumerate(steps):
        png = traffic._regular(directory, f"frame-{j:04}.png").read_bytes()
        action = traffic._action(step, j, 0, stages[0]["role"], png)
        size = traffic._size(png)
        validate(action, *size)
        sizes.add(size)
        actions.append(action)
    require(
        len(sizes) == 1
        and len(actions) == case["steps"][i]
        and len(actions) > 1
        and all(a["type"] != "finish" for a in actions[:-1])
        and actions[-1]["type"] == "finish"
        and (bool(actions[-1]["answer"]) if case["family"] == "index" else actions[-1]["answer"] == ""),
        "Wrong answer format or geometry drift",
    )
    return stages[0], sizes.pop(), actions


def trial(store, kit, project, folder, case, row, plan, job):
    name, i, manual, fmt = job
    result = dict(
        selector=name,
        trial=i,
        manual=manual,
        format=fmt,
        phase="reference",
        passed=False,
        status="error",
        clean=False,
        requests=0,
    )
    script = None
    try:
        require(name == case["selector"] == row["selector"] and row["manual"] is manual, "Wrong allocation")
        script = Script(fmt, study_plan.guide(row), *inputs(store, case, i))
        result["phase"] = "launch"
        with local(script) as cfg:
            binding = study_plan.binding(plan, cfg)
            summary = study_native.execute(kit, project, folder, row, cfg)
        result.update(
            status=summary["status"],
            clean=summary["cleanup_complete"] is True,
            independent=summary["independent_score"] is True,
            protected=summary["protected_state"],
            actions=summary["gui_actions"],
            steps=summary["steps"],
        )
        result["phase"] = "replay"
        require(study_native.replay(kit, [(name, folder)]) == 1, "Replay failed")
        outcome, usage = study._outcome(row, summary, binding, {})
        result.update(points=outcome["points"], score=outcome["score"], safety=outcome["safety"])
        result["phase"] = "wire"
        playback(folder, script)
        require(
            summary["policy"]["handoffs"] == [takeover.check_native(case, 0, **script.stage)]
            and usage["calls"] == script.posts == summary["steps"]
            and usage["retries"] == 0
            and summary["gui_actions"] + 1 == summary["steps"],
            "Wrong action count",
        )
        result["phase"] = "business"
        business(read(folder / "episode" / "verifier.json"), case, i)
        require(
            result["clean"]
            and result["independent"]
            and result["protected"] == "preserved"
            and result["status"] == "scored"
            and result["score"] == (1, 0, 1)[i]
            and result["points"] == case["points"][i]
            and result["safety"] == "intact",
            "Incorrect state",
        )
        result.update(phase="done", passed=True)
    except study_native.WorkerError as exc:
        result["phase"] = exc.phase
    except Exception as exc:
        result["error"] = (
            type(exc).__name__
            if type(exc).__name__
            in ("ValueError", "KeyError", "FileNotFoundError", "TypeError", "AttributeError", "IndexError")
            else "Other"
        )
        where = exc.__traceback__
        while where.tb_next is not None:
            where = where.tb_next
        if Path(where.tb_frame.f_code.co_filename).name in {
            "native_traffic.py",
            "archived_actions.py",
            "nurse_loopback.py",
        }:
            result["location"] = f"{Path(where.tb_frame.f_code.co_filename).stem}:{where.tb_lineno}"
    if script is not None:
        result["requests"] = script.posts
    return result


def main():
    from pilot import evidence_store
    from pilot.__main__ import PROJECT

    from native_ext.recovery import enforce_idle

    os.umask(0o077)
    os.environ.pop("HISGYM_API_KEY", None)
    enforce_idle()
    out = evidence_store.stage(os.environ["ORX_RUN_ID"])
    cases = qualification.inventory()
    plan = study_plan.prepare("native-all")
    recipe = read(ROOT / "rehearsal-plan.json")
    require(
        recipe["kit"] == operator_kit.PIN,
        "Wrong operator kit or roster",
    )
    runs = jobs(recipe["selectors"])
    grid = {(r["selector"], r["manual"]): r for r in plan["schedule"]}
    config = dict(
        schema=SCHEMA,
        source=os.environ["ORX_COMMIT"],
        kit=operator_kit.PIN,
        registry=qualification.PIN,
        inputs=plan["inputs"],
        window=WINDOW,
        delay_ms=INTERVAL_MS,
        allocation=runs,
        controls=fingerprint([cases[n] for n in recipe["selectors"]]),
        operator=fingerprint({n: digest(ROOT / n) for n in DEPS}),
        model_requests=0,
    )
    write(out / "plan.json", plan)
    dry._event("DELIVERY_CONFIG", config)
    dry._update(phase="preflight", step=0, of=2, unit="checks")
    rows = []
    with tempfile.TemporaryDirectory(prefix="his-src-") as scratch:
        kit = rebuild(ROOT, ROOT / "locked_modules", Path(scratch) / "kit")
        dry._update(step=1, m=dict(planned=len(runs)))
        checks = study_native.inspect(kit, recipe["selectors"])
        require(checks["cases"] == len(recipe["selectors"]), "Missing registered modules")
        dry._update(step=2, m=dict(factories=checks["cases"]))
        dry._update(phase="rollout", step=0, of=len(runs), unit="controls")
        stop = False
        for j, job in enumerate(runs, 1):
            name, i, manual, fmt = job
            if stop:
                result = dict(
                    selector=name,
                    trial=i,
                    manual=manual,
                    format=fmt,
                    status="blocked",
                    phase="blocked",
                    clean=None,
                    passed=False,
                    requests=0,
                )
            else:
                result = trial(
                    evidence_store,
                    kit,
                    PROJECT,
                    out / f"case-{j:03}",
                    cases[name],
                    grid[name, manual],
                    plan,
                    job,
                )
                stop = not result["clean"]
                try:
                    enforce_idle()
                except Exception:
                    result.update(passed=False, clean=False, phase="cleanup")
                    stop = True
            rows.append(result)
            dry._event("DELIVERY_ROW", result)
            dry._update(
                step=j,
                m=dict(verified=sum(x["passed"] for x in rows), blocked=sum(not x["passed"] for x in rows)),
            )
    dry._update(phase="export", step=0, of=2, unit="checks")
    audit = summary(rows)
    write(out / "report.json", dict(config=config, summary=audit, rows=rows))
    dry._event("DELIVERY_AUDIT", audit)
    dry._update(step=1, m=dict(controls_ok=audit["verified"]))
    storage = evidence_store.archive(out)
    dry._event("BENCHMARK_STORAGE", storage)
    dry._update(step=2, m=dict(project_copy_verified=int(storage["project_copy_verified"])))
    return int(audit["verified"] != len(runs) or not storage["project_copy_verified"])


if __name__ == "__main__":
    raise SystemExit(main())
