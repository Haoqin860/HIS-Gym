"""One original Ozone report. Characterize the role independently of task performance."""

import json

from . import api_mrs_link as launch
from . import api_mrs_period as period
from . import report_access as diagnostic

MODE = "api_mrs_report_access"
SITE = "H30-OZONE-P02"
VERSION = "mrs-period-directory-only-v1"


class Access(period.Binding):
    MODE, VERSION = MODE, VERSION
    STAGES = (
        *launch.STAGES[:6],
        "pre_role_snapshot",
        *launch.worker.STAGES[:4],
        "source_unchanged",
        "definitions",
        "default_view",
        "protected",
        "reset",
        "verification",
    )

    @staticmethod
    def audit_access(detail):
        return diagnostic.validate(detail["catalogue_access"])

    def __init__(self):
        super().__init__(SITE, "VISIT")
        self.CHECKS = diagnostic.CHECKS

    def bind_task(self, source, assets, site, folder):
        cfg, mounts = super().bind_task(source, assets, site, folder)
        mounts["/mrs_period_worker.py"] = mounts["/native_role_worker.py"]
        mounts["/native_role_worker.py"] = launch.ROOT / "report_access.py"
        return dict(cfg, report_access_only=True), mounts

    def evidence_pins(self, site):
        pins = super().evidence_pins(site)
        pins["setup_sha256"] = launch.canonical(
            [self.VERSION, diagnostic.VIEWS, pins["setup_sha256"]]
        )
        return pins


def record(report):
    result = diagnostic.validate(report["catalogue_access"])
    return {
        **{r["view"] + "_status": r["status"] for r in result},
        "responses": len(result),
        "denied": sum(r["status"] == 403 for r in result),
        "listed": sum(r["title_match"] is True for r in result),
    }


def run(project, evidence, tracking):
    b = Access()
    size = len(b.STAGES)
    plan = dict(
        mode=MODE,
        version=VERSION,
        site=SITE,
        task=b.TASK,
        views=diagnostic.VIEWS,
        role=b.worker.ROLE,
        grants=b.worker.PRIVILEGES,
        preview=False,
        benchmark_credit=False,
        gui=False,
    )
    print("ACCESS_CONFIG", json.dumps(plan), flush=True)
    tracking(phase="preflight", step=1, of=1, unit="grid", m={"expected_responses": 2})

    def progress(n):
        tracking(phase="eval", step=n, of=size, unit="stages")

    progress(0)
    r = launch.one_site(project, evidence, SITE, progress, bank=b)
    results = record(r)
    summary = dict(
        plan,
        **results,
        catalogue_access=r["catalogue_access"],
        verified_cold=True,
        cleanup=True,
        protected_scope_unchanged=True,
        receipt_sha256=launch.digest(evidence / SITE / "summary.json"),
    )
    (evidence / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print("ACCESS_SUMMARY", json.dumps(summary), flush=True)
    tracking(phase="eval", step=size, of=size, unit="stages", m=results)
    tracking(phase="export", step=1, of=1, unit="summary", m=results)
    return 0
