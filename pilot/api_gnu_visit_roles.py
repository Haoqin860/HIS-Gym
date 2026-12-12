"""Read-only, paired role diagnostic. Never emits benchmark passes or patient values."""

import json
import tempfile
import xmlrpc.client
from hashlib import sha256
from pathlib import Path

from .api_audit import ROLES, Clone, RPCFailure
from .api_gnu_history import VISIT, History, fixture, visit_history
from .api_gnu_sites import EVALUATION, PINS, check_pins, write
from .gnuhealth import GNUHealthError

MODE = "api_gnu_visit_roles"
ROLES_TESTED = ("front", "doctor")
CHECKS = {
    "all_fields_match_sql",
    "same_name_distinct_chart_same_start",
    "institution_and_visit_categories",
    "completed_utc_crosses_midnight",
    "ongoing_utc_end_explicitly_empty",
    "wrong_same_name_patient_rejected",
    "wrong_status_rejected",
    "invented_end_rejected",
    "missing_institution_rejected",
}
READS = {
    EVALUATION: "evaluation",
    "gnuhealth.patient": "patient",
    "party.party": "party",
}


class VisitRoles(History):
    logins = tuple(ROLES[r] for r in ROLES_TESTED)

    def may_read(self, role):
        # Additional metadata endpoint is fixed. All data calls retain the
        # parent's search/read allowlist. No grants or group mutations.
        self.stage = "model_access"
        info = Clone.rpc(
            self, "model.ir.model.access.get_access", [[EVALUATION], {}], self.session(role)
        )
        permission = info[EVALUATION]["read"]
        if type(permission) not in (bool, int) or permission not in (0, 1):
            raise ValueError("unexpected_permission_shape")
        return bool(permission)

    def rpc(self, method, args, session=None):
        if method.startswith("model."):
            name, operation = method[6:].rsplit(".", 1)
            if name not in READS or operation not in ("search", "read"):
                raise RuntimeError("unexpected_visit_operation")
            self.stage = READS[name] + "_" + operation
        return super().rpc(method, args, session)


def observe(c, role, baseline):
    if role not in ROLES_TESTED or c.protected() != baseline:
        raise RuntimeError("wrong_role_or_initial_state")
    c.stage = "actor"
    row = {
        "role": role,
        "native_actor_verified": False,
        "read_permission": None,
        "outcome": "unresolved",
        "diagnostic_only": True,
    }
    try:
        if not c.session(role):
            raise RPCFailure("missing_actor")
        row["native_actor_verified"] = True
        row["read_permission"] = c.may_read(role)
        checks = visit_history(c, role)
        if set(checks) != CHECKS or any(type(v) is not bool for v in checks.values()):
            raise RuntimeError("wrong_guard_set")
        row["checks"] = checks
        row["outcome"] = (
            "permission_inconsistent"
            if not row["read_permission"]
            else "sql_verified"
            if all(checks.values())
            else "mismatch"
        )
    except (
        RPCFailure,
        GNUHealthError,
        ValueError,
        TypeError,
        IndexError,
        KeyError,
        xmlrpc.client.Error,
        OSError,
    ) as exc:
        category = exc.category if isinstance(exc, RPCFailure) else type(exc).__name__
        row.update(stage=c.stage, diagnostic=category)
        # Preserve the observed native fault category. Do not infer a reason
        # from the fault string or count unrelated errors as expected denials.
        if (
            row["read_permission"] is False
            and c.stage in ("evaluation_search", "evaluation_read")
            and category in ("AccessError", "native_fault")
        ):
            row["outcome"] = "read_disabled_and_fault"
    if c.protected() != baseline:
        raise RuntimeError("changed_protection")
    row["protected_scope_unchanged"] = True
    return row


def paired(project, evidence, site):
    with tempfile.TemporaryDirectory(prefix="hbg.", dir="/tmp") as scratch:
        c = VisitRoles(project, Path(scratch), site)
        try:
            c.reset()
            baseline = c.protected()
            rows = [observe(c, role, baseline) for role in ROLES_TESTED]
            if (
                all(r["native_actor_verified"] for r in rows)
                and c.sessions["front"] == c.sessions["doctor"]
            ):
                raise RuntimeError("sessions_not_distinct")
        except Exception as exc:  # noqa: BLE001 - never log a native payload
            print(
                "SITE_FAILURE",
                json.dumps({"site": site, "stage": c.stage, "error_type": type(exc).__name__}),
                flush=True,
            )
            raise RuntimeError("visit_role_check_stopped") from None
        finally:
            c.close()
    if Path(scratch).exists():
        raise RuntimeError("scratch_not_removed")
    folder = evidence / site.rsplit("/", 1)[1]
    folder.mkdir(mode=0o700)
    record = {
        "mode": MODE,
        "site": site,
        "task": VISIT,
        "fixture_sha256": c.expected_digest,
        "setup_sha256": sha256(fixture(c.n).encode()).hexdigest(),
        "cleanup": True,
        "receipts": rows,
    }
    digest = write(folder / "summary.json", record)
    print(
        "ROLE_AUDIT",
        json.dumps(
            {
                "site": site,
                "roles": rows,
                "verified_cold": True,
                "cleanup": True,
                "summary_sha256": digest,
            }
        ),
        flush=True,
    )
    return rows


def metrics(pairs):
    return {
        "checked_sites": len(pairs),
        "front_sql_verified": sum(a["outcome"] == "sql_verified" for a, b in pairs),
        "front_read_disabled": sum(a["outcome"] == "read_disabled_and_fault" for a, b in pairs),
        "doctor_sql_verified": sum(b["outcome"] == "sql_verified" for a, b in pairs),
        "matched_role_contrasts": sum(
            a["outcome"] == "read_disabled_and_fault" and b["outcome"] == "sql_verified"
            for a, b in pairs
        ),
    }


def run(project, evidence, tracking):
    check_pins()
    total = len(PINS)
    print(
        "ROLE_CONFIG",
        json.dumps(
            {
                "mode": MODE,
                "task": VISIT,
                "roles": ROLES_TESTED,
                "sites": total,
                "read_only": True,
                "diagnostic_only": True,
                "benchmark_credit": False,
                "protected_tables": len(VisitRoles.protected_tables),
            }
        ),
        flush=True,
    )
    tracking(phase="preflight", step=1, of=1, unit="grid", m={"planned_sites": total})
    tracking(phase="eval", step=0, of=total, unit="sites")
    pairs = []
    for i, site in enumerate(PINS, 1):
        pairs.append(paired(project, evidence, site))
        tracking(phase="eval", step=i, of=total, unit="sites", m=metrics(pairs))
    result = metrics(pairs)
    complete = (
        result["front_sql_verified"] + result["front_read_disabled"] == total
        and result["doctor_sql_verified"] == total
    )
    summary = {
        **result,
        "all_clean": True,
        "diagnosis_complete": complete,
        "mode": MODE,
        "task": VISIT,
        "benchmark_credit": False,
    }
    write(evidence / "summary.json", {**summary, "sites": dict(zip(PINS, pairs, strict=True))})
    print("ROLE_SUMMARY", json.dumps(summary), flush=True)
    tracking(phase="export", step=1, of=1, unit="summary", m=result)
    return 0 if complete else 1
