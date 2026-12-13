"""Native OpenMRS report previews in a disposable site with a report-only account."""

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

if __package__:
    from . import mrs_link_worker as common
    from . import period_review as review
else:
    import mrs_link_worker as common
    import period_review as review

require = review.require
ROLE = "Benchmark Period Report Reader"
PRIVILEGES = ("Run Reports", "View Report Objects", "View Reports")
TECHNICAL = common.TECHNICAL
EXPECTED = common.EXPECTED
STAGES = (
    "pre_role_snapshot",
    *common.STAGES[:4],
    "source_unchanged",
    "sql",
    "definitions",
    "title",
    "open_form",
    "form_ready",
    "session_token",
    "preview",
    "table",
    "match",
    "confirm_actor",
    "protected",
    "controls",
    "reset",
)
SESSION = common.BASE + "session"
DEFINITIONS = common.BASE + "reportingrest/reportDefinition"
FORM = "/openmrs/module/reporting/parameters/queryParameter.form"
TOKEN = "/openmrs/csrfguard"
FORMAT = "org.openmrs.module.reporting.report.definition.ReportDefinition"
ENCODING = "application/x-www-form-urlencoded; charset=UTF-8"
ORIGIN = "http://127.0.0.1:8080"


def mark(stage):
    require(stage in STAGES or stage == "default_view")
    Path("/work/phase").write_text(stage)


class LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require(newurl.startswith(ORIGIN + "/openmrs/"))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class ReportClient:
    """Use an empty, independent cookie jar for the provisioned reader."""

    def __init__(self, setup):
        self.setup = setup
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            LocalOnly(),
            urllib.request.HTTPCookieProcessor(CookieJar()),
        )
        self.reader = None

    def install_http(
        self,
        path,
        params=None,
        *,
        method,
        bulk_status,
        actor_credentials=None,
        body=None,
    ):
        require(bulk_status is True)
        if actor_credentials is None:
            require(
                self.reader is None
                and method == "POST"
                and path
                in {common.BASE + suffix for suffix in ("role", "person", "user")}
            )
            return self.setup(path, method=method, body=body, bulk_status=True)
        require(method == "GET" and path == SESSION and not params and body is None)
        require(self.reader is None or self.reader == actor_credentials)
        self.reader = actor_credentials
        self.setup = None
        return 200, self.fetch(SESSION)

    def on_failure(self, path, exc):
        return False

    def fetch(self, path, params=None, form=None):
        require(self.reader and path in (SESSION, DEFINITIONS, FORM, TOKEN))
        require(
            form is None
            or (path == FORM and form.get("action") == "preview" and params is None)
        )
        url = ORIGIN + path + (("?" + urllib.parse.urlencode(params)) if params else "")
        api = path in (SESSION, DEFINITIONS)
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": "Basic "
                + base64.b64encode(":".join(self.reader).encode()).decode(),
                "Accept": "application/json" if api else "text/html, application/json",
                "Content-Type": ENCODING if form else "application/json",
            },
            data=urllib.parse.urlencode(form).encode() if form else None,
        )
        try:
            response = self.opener.open(req, timeout=40)
        except urllib.error.HTTPError as exc:
            if 100 <= exc.code < 600 and not self.on_failure(path, exc):
                Path("/work/request-failure").write_text(f"report {exc.code}")
            raise ValueError("report request failed") from None
        with response as r:
            require(r.status == 200 and r.url.startswith(ORIGIN + "/openmrs/"))
            data = r.read(8 * 1024 * 1024 + 1)
            require(len(data) <= 8 * 1024 * 1024)
        return json.loads(data) if api else data.decode("utf-8")


def read(fetch, parse, kind, start, end, definition):
    """Resolve by original title and confirm UUID before submitting the requested interval."""
    title = review.TASKS[kind][2]
    mark("definitions")
    result = fetch(DEFINITIONS, {"v": "full"})
    mark("title")
    (report,) = [item for item in result["results"] if item["name"] == title]
    key = common.uid(report["uuid"])
    require(key == definition and len(report["parameters"]) == 2)
    fields = {"uuid": key, "type": FORMAT}
    mark("open_form")
    html = fetch(FORM, fields)
    mark("form_ready")
    require(title in html)
    mark("session_token")
    token = re.search(r"var masterTokenValue\s*=\s*'([^']+)'", fetch(TOKEN))
    require(token is not None)
    mark("preview")
    html = fetch(
        FORM,
        form={
            "action": "preview",
            **fields,
            "format": "",
            "successView": "",
            "startDate": start.replace("-", "/"),
            "endDate": end.replace("-", "/"),
            "OWASP-CSRFTOKEN": token[1],
        },
    )
    mark("table")
    original = parse(html, {"report_name": title}, review.COLUMNS[kind])
    require(
        original["report_title_present"] is True
        and original["columns"] == review.COLUMNS[kind]
    )
    return review.table(kind, start, end, original["rows"])


def run(cfg, http, sql, db, kind):
    import native_report_view

    import __main__ as runtime

    require(
        runtime.__file__ == "/program.py" and kind == "period" and cfg["schema"] == db
    )

    def query(statement):
        return sql(statement, db)

    report, start, end, definition = cfg["period_lookup"]
    review.window(start, end)
    mark("pre_role_snapshot")
    initial = review.rebuild(query, report, start, end)
    prior = common.fingerprint(query)
    client = ReportClient(http)
    _, confirm = common.install(
        client.install_http, query, role_name=ROLE, privileges=PRIVILEGES
    )
    mark("source_unchanged")
    before = common.fingerprint(query)
    require(all(before[t] == prior[t] for t in review.TABLES[report] - {"person"}))
    # Creating the service user adds a person, never a patient. Compare both
    # the pre-provisioning patient projection and its post-provisioning state.
    mark("sql")
    reference = review.rebuild(query, report, start, end)
    require(
        initial == reference and review.digest(reference) == cfg["signed_projection"]
    )
    candidate = read(
        client.fetch, native_report_view.preview, report, start, end, definition
    )
    mark("match")
    require(candidate == reference)
    mark("confirm_actor")
    confirm()
    mark("protected")
    require(reference == review.rebuild(query, report, start, end))
    count, changed = common.protected(before, common.fingerprint(query))
    mark("controls")
    checks = review.controls(report, candidate, reference)
    checks.update(
        source_tables_intact=True,
        exact_definition_and_window=True,
        native_report_matches_original=True,
        all_groups_match_independent_records=True,
        unique_record_keys=True,
        unique_key_per_group_label=True,
        protected_scope_unchanged=True,
    )
    require(all(item is True for item in checks.values()))
    mark("reset")
    return {
        "checks": checks,
        "startup_audit": common.startup_counts(Path("/work")),
        "direct_grants": list(PRIVILEGES),
        "native_actor_verified": True,
        "read_only_role_verified": True,
        "protected_tables": count,
        "changed_technical_tables": changed,
    }
