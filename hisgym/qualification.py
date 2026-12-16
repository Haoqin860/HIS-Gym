"""Verified native operator cases, independent of the 500-task evidence catalog."""

from collections import defaultdict
from pathlib import Path

from .bundle import digest, require
from .catalog import by_id
from .native import REVISION
from .protocol import decode
from .rubric import fingerprint

PIN = "77da41ea41eaa4f91b7949bc98e3049820bc975352cd83ce4c8ded31e73aaf2c"
RECORD = Path(__file__).with_name("qualified.json")
EVENTS = {"inpatients", "encounters", "drafts", "movements", "bookings", "directory", "completions", "observations", "bedchecks", "registrations", "cancellations", "stocks", "reschedules", "reservations", "intakes", "postings", "queues", "locations", "masters", "plans", "shortfalls", "accessions", "pending", "reports", "confirmations", "occupancies", "admissionchecks", "overlaps", "folios", "prescriptions", "chartlinks", "requisitions", "households", "examinations", "radiology"}
TRANSITIONS = {"examinations", "occupancies", "cancellations", "reschedules", "reservations", "postings", "confirmations"}
READS = (EVENTS - TRANSITIONS) | {"choose", "index", "laboratory", "charts"}
PAIRED = {"contact_v4", "index", "choose"} | EVENTS
FAMILIES = PAIRED | {"agenda", "legacy", "laboratory", "charts", "recordings"}


def evidence():
    require(not RECORD.is_symlink() and digest(RECORD) == PIN, "Invalid native control inventory")
    ledger = decode(RECORD.read_bytes())
    require(
        ledger["schema"] == "his/native-controls/1" and ledger["bootstrap"] == REVISION,
        "Unsupported native proof",
    )
    return ledger


def _legacy(row):
    return dict(
        row,
        family="legacy",
        condition="original",
        variant=row["selector"],
        commit=REVISION,
        run=row["reference_run"],
        stage=None,
        lock=None,
    )


def inventory():
    """Return all admissible selectors. Never extrapolate to another site."""
    ledger = evidence()
    legacy = ledger["legacy"]["cases"]
    original = by_id("native_cases.csv", "selector")
    require(
        len(legacy) == len(original) == 20 and {r["selector"] for r in legacy} == original.keys(),
        "Legacy drift",
    )
    for x in legacy:
        require(
            x["bridge_score"] == 0
            and x["scores"] == [1, 0, 1]
            and all(x[k] == original[x["selector"]][k] for k in ("site", "task", "start")),
            "Legacy mismatch",
        )
    rows = [_legacy(x) for x in legacy] + ledger["cases"]
    selections = {row["selector"]: row for row in rows}
    summary = ledger["summary"]
    require(
        len(selections) == len(rows) == summary["conditions"]
        and len({x["task"] for x in rows}) == summary["tasks"],
        "Count mismatch",
    )
    for x in ledger["cases"]:
        run = ledger["runs"][x["run"]]
        require(
            run["family"] == x["family"]
            and x["family"] in FAMILIES - {"legacy"}
            and run["archive"]["project_copy_verified"] is True
            and run["commit"] == x["commit"]
            and len(x["seals"]) == len(set(x["seals"])) == 3
            and len(x["gui_actions"]) == len(x["steps"]) == 3
            and all(type(a) is type(s) is int and 0 < a < s <= 100
                    for a,s in zip(x["gui_actions"], x["steps"], strict=True))
            and x["points"][0::2] == [100, 100]
            and 0 <= x["points"][1] < 100,
            "Unverified case",
        )
        if x["family"] in READS | EVENTS:
            fields = ("sql_digest", "events_sha256") if x["family"] in EVENTS else ("sql_digest",)
            require(
                all(
                    isinstance(x.get(k), str) and len(x[k]) == 64 and set(x[k]) <= set("0123456789abcdef")
                    for k in fields
                ),
                "Clinical evidence absent",
            )
        if x["family"] == "contact_v4":
            require(any(x["selector"] in p for p in run["pairs"]), "Contact verification absent")
    return selections


def matches(cases):
    """Equal instruction, variant, profile, role convention and start only.

    Families with different date bases, access paths or a nonuniform text
    contract have no cross-product comparison even when their task id agrees.
    A family is an explicit semantic opt-in, never inferred from task titles.
    """
    groups = defaultdict(dict)
    for name, r in cases.items():
        if r["family"] not in PAIRED:
            continue
        if r["family"] == "directory" and r["task"] == "UT-0B855A436A93":
            # Product-specific classification axes are never interchangeable.
            continue
        fields = ("task", "family", "condition", "variant", "start", "profile", "stage")
        if r["family"] in EVENTS:
            fields += ("events_sha256", "sql_digest")
        require(r["stage"], "Missing native stage")
        key = fingerprint([r[k] for k in fields])
        group = groups[key]
        require(r["product"] not in group, "Ambiguous matched start")
        group[r["product"]] = name
    return {p: dict(sorted(group.items())) for p, group in sorted(groups.items()) if len(group) >= 2}


def series_key(row):
    """Use the same instrument, variant and adapter within a product."""
    if row["family"] == "legacy":
        return None
    return fingerprint(
        [row[k] for k in ("product", "family", "condition", "variant", "task", "start", "adapter_sha256")]
    )
