"""Verify only unresolved G11 bindings, with a separate cold restart per report."""

import gzip
import hashlib
import json
import re
from collections import Counter

from . import api_mrs_link as launch
from . import mrs_period_worker as worker
from . import period_review as review

MODE = "api_mrs_period"
VERSION = "mrs-g11-ozone-period-v1"
PARSER = "3823e1e6140252a6a8ea025b858ec559257cf23af8bf9418d7efc3dec17d729e"
PINS = json.loads((launch.ROOT / "data/ozone-g11-assets.json").read_bytes())
UNRESOLVED = {
    "VISIT": (2, 3, 5),
    "PATIENT": (2, 4, 5),
    "ENCOUNTER": (2, 4, 5, 6),
    "CODED": (2, 4, 5),
}
PLAN = tuple(
    (f"H30-OZONE-P0{n}", name) for name in UNRESOLVED for n in UNRESOLVED[name]
)
STAGES = (*launch.STAGES[:6], *worker.STAGES, "verification")
require = launch.require
SETUP = {
    "source": "original_two_layer_g11",
    "synthetic_setup": False,
    "service_role_provisioned": True,
    "original_account_replayed": False,
    "read_only": True,
    "gui": False,
    "least_privilege_validated": False,
    "interface": "native_report_definition_and_form_preview",
    "period": "inclusive_dates",
    "controls": "answer_copies",
    "shared_component": "OpenMRS",
    "model_scored": False,
}


def original_lookup(site, name, card, pin):
    _, slug, title, _ = review.TASKS[name]
    require(
        card["hospital_id"] == site
        and card["task_id"] == site + "--CAN-" + slug + "-PERIOD-REVIEW--C001"
    )
    require(
        card["role"] == "业务报表核对岗位"
        and card["sql_layers"] == pin["layers"]
        and card["raw_hash"] == pin["raw"]
    )
    require(
        not card["original_files_changed"]
        and set(card["change_tables"]) <= worker.TECHNICAL
    )
    events = card["events"]
    steps = card["workflow"]["steps"]
    routes = [
        worker.SESSION,
        worker.SESSION,
        worker.DEFINITIONS,
        worker.FORM,
        worker.TOKEN,
        worker.FORM,
    ]
    require([s["path"] for s in steps] == routes and len(events) == 6)
    for i, (event, step) in enumerate(zip(events, steps, strict=True)):
        require(
            event["method"] == step["method"] == ("POST" if i == 5 else "GET")
            and event["http_status"] == 200
        )
    require(
        steps[2]["query_params"] == {"v": "full"}
        and events[3]["response"]["original_report_form"] is True
        and events[4]["response"]["native_token_supplied"] is True
    )
    definitions = events[2]["response"]["results"]
    (index,) = [i for i, r in enumerate(definitions) if r["name"] == title]
    definition = worker.common.uid(definitions[index]["uuid"])
    variable = "s003_results_" + str(index) + "__uuid"
    require(steps[2]["extract"][variable]["json_path"] == f"$.results[{index}].uuid")
    params = {"uuid": "${" + variable + "}", "type": worker.FORMAT}
    require(steps[3]["query_params"] == params)
    answer = card["answer"]
    require(
        set(answer) == {"report_name", "from_date", "through_date", "rows"}
        and answer["report_name"] == title
    )
    start, end = answer["from_date"], answer["through_date"]
    review.window(start, end)
    require(
        steps[-1]["content_type"] == worker.ENCODING
        and steps[-1]["body"]
        == {
            "action": "preview",
            **params,
            "format": "",
            "successView": "",
            "startDate": start.replace("-", "/"),
            "endDate": end.replace("-", "/"),
            "OWASP-CSRFTOKEN": "${runtime_secret_1}",
        }
    )
    columns = review.COLUMNS[name]
    require(all(set(row) == set(columns) for row in answer["rows"]))
    rows = [[str(r[k]) for k in columns] for r in answer["rows"]]
    expected = {"report_title_present": True, "columns": columns, "rows": rows}
    require(
        card["report"] == {"columns": columns, "expected": expected}
        and events[-1]["response"] == expected
    )
    signature = review.digest(review.table(name, start, end, rows))
    return {
        "period_lookup": [name, start, end, definition],
        "signed_projection": signature,
    }


def checks(name):
    fields = {
        "source_tables_intact",
        "exact_definition_and_window",
        "native_report_matches_original",
        "all_groups_match_independent_records",
        "unique_record_keys",
        "unique_key_per_group_label",
        "protected_scope_unchanged",
        "ordered_groups_exact",
        "wrong_window_rejected",
        "wrong_title_rejected",
        "wrong_count_rejected",
        "boolean_count_rejected",
        "wrong_group_same_total_rejected",
        "missing_row_rejected",
        "duplicate_row_rejected",
        "extra_patient_field_rejected",
        "additional_column_rejected",
    }
    if name != "CODED":
        fields.add("reverse_order_accepted")
    return (
        fields
        | {
            "VISIT": {"wrong_end_status_rejected"},
            "PATIENT": set(),
            "ENCOUNTER": {"wrong_distinct_patient_count_rejected"},
            "CODED": {"wrong_care_setting_rejected"},
        }[name]
    )


class Binding:
    MODE, VERSION, ROLE, KIND = MODE, VERSION, "statistics", "period"
    STAGES = STAGES
    worker = worker

    def __init__(self, site, name):
        require((site, name) in PLAN)
        self.site, self.name = site, name
        self.SITES = (site,)
        self.TASK, _, _, self.RULE = review.TASKS[name]
        self.CHECKS = checks(name)
        self.pin = PINS[site][name]

    def evidence_pins(self, site):
        require(site == self.site)
        stable = {
            k: v
            for k, v in launch.PINS["sites"][site].items()
            if k in ("driver", "native-files.tar.gz", "restore-config-private.tar.gz")
        }
        return {
            "fixture_sha256": self.pin["raw"],
            "source_oracle_sha256": self.pin["oracle"],
            "input_sha256": launch.canonical([stable, self.pin]),
            "setup_sha256": launch.canonical(
                [
                    VERSION,
                    SETUP,
                    worker.ROLE,
                    worker.PRIVILEGES,
                    self.TASK,
                    self.RULE,
                    sorted(self.CHECKS),
                    PARSER,
                ]
            ),
        }

    def bind_task(self, source, assets, site, folder):
        require(site == self.site)
        pin = self.pin
        base = assets / "openmrs-bulk"
        require(
            re.fullmatch(r"[a-f0-9]{22}\.json", pin["source"])
            and len(pin["layers"]) == 2
        )
        card = json.loads(
            launch.bound(
                base / "oracles-private" / pin["source"], pin["oracle"]
            ).read_bytes()
        )
        extra = original_lookup(site, self.name, card, pin)
        chunks = []
        for digest in pin["layers"]:
            require(re.fullmatch("[a-f0-9]{64}", digest))
            with gzip.open(
                launch.bound(base / "inputs" / (digest + ".sql.gz"), digest)
            ) as stream:
                chunks.append(stream.read(64 * 1024 * 1024))
                require(not stream.read(1))
        raw = b"\n".join(chunks)
        require(hashlib.sha256(raw).hexdigest() == pin["raw"])
        cold = folder / "period.sql.gz"
        with cold.open("xb") as stream:
            stream.write(gzip.compress(raw, compresslevel=1, mtime=0))
        parser = (
            assets.parent.parent
            / launch.RELEASE
            / "h30/openmrs-bulk/native_report_view.py"
        )
        return extra, {
            "/cold/input.gz": cold,
            "/native_role_worker.py": launch.ROOT / "mrs_period_worker.py",
            "/native_report_view.py": launch.bound(parser, PARSER),
            "/mrs_link_worker.py": launch.ROOT / "mrs_link_worker.py",
            "/period_review.py": launch.ROOT / "period_review.py",
        }


def run(project, evidence, tracking):
    require(
        len(PLAN)
        == len({v["raw"] for per in PINS.values() for v in per.values()})
        == 13
    )
    require(set(PLAN) == {(s, k) for s, items in PINS.items() for k in items})
    require(len(set(STAGES)) == len(STAGES))
    plan = [{"site": s, "task": review.TASKS[k][0]} for s, k in PLAN]
    print(
        "SITE_CONFIG",
        json.dumps(dict(SETUP, version=VERSION, plans=plan, sites=len(PINS))),
        flush=True,
    )
    tracking(
        phase="preflight", step=1, of=1, unit="grid", m={"planned_cells": len(PLAN)}
    )
    results, errors = [], []
    span = len(STAGES)

    def track(step, completed=False):
        checked = len(results) + len(errors)
        metrics = (
            {
                "m": {
                    "checked": checked,
                    "api_passed": len(results),
                    "site_errors": len(errors),
                }
            }
            if completed
            else {}
        )
        tracking(phase="eval", step=step, of=span * len(PLAN), unit="stages", **metrics)

    track(0)
    for i, (site, name) in enumerate(PLAN):
        b = Binding(site, name)
        print("REPORT_BEGIN", json.dumps(plan[i]), flush=True)
        folder = evidence / b.TASK
        folder.mkdir(exist_ok=True)
        try:
            row = launch.one_site(
                project,
                folder,
                site,
                lambda n, index=i: track(index * span + n),
                bank=b,
            )
            results.append(row)
        except RuntimeError:
            errors.append(plan[i])
        track((i + 1) * span, True)
    checked = len(results) + len(errors)
    summary = {
        "mode": MODE,
        "planned_cells": len(PLAN),
        "checked": checked,
        "api_passed": len(results),
        "per_task": dict(Counter(r["task"] for r in results)),
        "failed_cells": errors,
        "skipped_cells": plan[checked:],
        "sites": len(PINS),
        "all_clean": checked == len(PLAN) and not errors,
    }
    (evidence / "summary.json").write_text(
        json.dumps(dict(summary, receipts=results), indent=2) + "\n"
    )
    print("SITE_SUMMARY", json.dumps(summary), flush=True)
    tracking(
        phase="export",
        step=1,
        of=1,
        unit="summary",
        m={
            "checked": checked,
            "api_passed": len(results),
            "site_errors": len(errors),
            "skipped_cells": len(PLAN) - checked,
        },
    )
    return int(not summary["all_clean"])
