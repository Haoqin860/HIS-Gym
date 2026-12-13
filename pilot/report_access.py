"""Observe only native catalogue read authorization. No report preview or benchmark credit."""

import re
from pathlib import Path

if __package__:
    from . import mrs_period_worker as worker
else:
    import mrs_period_worker as worker

require = worker.require
# Never export response text, an account name, a trace or a URL.
CATEGORIES = {
    "properties": "Get Global Properties",
    "concept": "Get Concepts",
    "user": "Get Users",
    "location": "Get Locations",
    "person": "Get People",
    "encounter": "Get Encounters",
    "patient": "Get Patients",
    "provider": "Get Providers",
    "visit": "Get Visits",
    "cohort": "Get Cohorts",
    "form": "Get Forms",
    "program": "Get Programs",
    "reports": "View Reports",
    "report_objects": "View Report Objects",
    "run": "Run Reports",
    "manage_reports": "Manage Reports",
    "manage_definitions": "Manage Report Definitions",
    "manage_datasets": "Manage Data Set Definitions",
    "manage_cohorts": "Manage Cohort Definitions",
    "manage_indicators": "Manage Indicators",
    "privileges": "Get Privileges",
    "administration": "View Administration Functions",
    "authorization_error": "APIAuthenticationException",
    "access_denied": "AccessDeniedException",
    "missing_privilege": "PrivilegeException",
    "privilege_required": "requires privilege",
    "privileges_required": "requires privileges",
    "forbidden": "Forbidden",
}
VIEWS = ("full", "default")
CHECKS = {
    "same_authenticated_reader",
    "source_unchanged",
    "both_responses_categorized",
    "protected_scope_unchanged",
}


def tokens(data):
    return sorted(
        k
        for k, phrase in CATEGORIES.items()
        if re.search(
            rb"(?<![a-zA-Z])" + re.escape(phrase.encode()) + rb"(?![a-zA-Z])",
            data,
            re.I,
        )
    )


def validate(outcomes):
    require(type(outcomes) is list and len(outcomes) == len(VIEWS))
    for view, row in zip(VIEWS, outcomes, strict=True):
        require(
            type(row) is dict
            and set(row)
            == {"view", "status", "title_match", "response_labels", "server_labels"}
        )
        require(
            row["view"] == view
            and type(row["status"]) is int
            and row["status"] in (200, 403)
        )
        if row["status"] == 200:
            require(type(row["title_match"]) is bool and not row["response_labels"])
        else:
            require(row["title_match"] is None)
        for k in ("response_labels", "server_labels"):
            labels = row[k]
            require(
                type(labels) is list
                and all(type(v) is str and v in CATEGORIES for v in labels)
                and sorted(set(labels)) == labels
            )
    return outcomes


class Client(worker.ReportClient):
    def observe(self, view, title, definition):
        require(view in VIEWS)
        log = Path("/work/diagnostic.log")
        offset = log.stat().st_size
        self.response_labels = None
        try:
            payload = self.fetch(worker.DEFINITIONS, {"v": view})
        except ValueError:
            if self.response_labels is None:
                raise
            status, found = 403, None
        else:
            status = 200
            require(type(payload) is dict and type(payload.get("results")) is list)
            found = any(
                item.get("name") == title and item.get("uuid") == definition
                for item in payload["results"]
            )
        with log.open("rb") as f:
            f.seek(offset)
            server_labels = tokens(f.read(256 * 1024))
        return dict(
            view=view,
            status=status,
            title_match=found,
            response_labels=self.response_labels or [],
            server_labels=server_labels,
        )

    def on_failure(self, path, exc):
        if path == worker.DEFINITIONS and exc.code == 403:
            with exc:
                self.response_labels = tokens(exc.read(65536))
            return True
        return False


def run(cfg, http, sql, db, kind):
    import __main__ as runtime

    require(
        runtime.__file__ == "/program.py" and kind == "period" and cfg["schema"] == db
    )
    require(
        cfg.get("report_access_only") is True and cfg["hospital_id"] == "H30-OZONE-P02"
    )
    task, start, end, definition = cfg["period_lookup"]
    require(task == "VISIT")

    def query(statement):
        return sql(statement, db)

    common = worker.common
    review = worker.review
    worker.mark("pre_role_snapshot")
    before = review.rebuild(query, task, start, end)
    require(review.digest(before) == cfg["signed_projection"])
    prior = common.fingerprint(query)
    client = Client(http)
    _, confirm = common.install(
        client.install_http, query, role_name=worker.ROLE, privileges=worker.PRIVILEGES
    )
    worker.mark("source_unchanged")
    initial = common.fingerprint(query)
    require(all(initial[t] == prior[t] for t in review.TABLES[task]))
    require(review.rebuild(query, task, start, end) == before)
    results = []
    for view in VIEWS:
        worker.mark("definitions" if view == "full" else "default_view")
        results.append(client.observe(view, review.TASKS[task][2], definition))
        confirm()
    worker.mark("protected")
    require(review.rebuild(query, task, start, end) == before)
    count, changed = common.protected(initial, common.fingerprint(query))
    worker.mark("reset")
    return dict(
        checks=dict.fromkeys(CHECKS, True),
        startup_audit=common.startup_counts(Path("/work")),
        direct_grants=list(worker.PRIVILEGES),
        native_actor_verified=True,
        read_only_role_verified=True,
        protected_tables=count,
        changed_technical_tables=changed,
        catalogue_access=validate(results),
    )
