import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from pilot import api_mrs_report_access as plan
from pilot import report_access as role


class DirectoryAudit(unittest.TestCase):
    def test_response_discarded_and_session_failure_propagates(self):
        client = role.Client(None)
        client.reader = ("test", "test")
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "diagnostic.log"
            log.write_text("Earlier Get Users")
            with (
                patch.object(role, "Path", return_value=log),
                patch.object(
                    client.opener,
                    "open",
                    side_effect=HTTPError(
                        "unneeded",
                        403,
                        "denied",
                        {},
                        io.BytesIO(
                            b"APIAuthenticationException Get Concepts fake user abc9283"
                        ),
                    ),
                ),
            ):
                result = client.observe("full", "title", "key")
            self.assertEqual(
                result,
                {
                    "view": "full",
                    "status": 403,
                    "response_labels": ["authorization_error", "concept"],
                    "server_labels": [],
                    "title_match": None,
                },
            )
            self.assertFalse(
                client.on_failure(
                    role.worker.SESSION, HTTPError("unneeded", 403, "denied", {}, None)
                )
            )
            with (
                patch.object(role, "Path", return_value=log),
                patch.object(
                    client,
                    "fetch",
                    return_value={"results": [{"uuid": "key", "name": "title"}]},
                ),
            ):
                ok = client.observe("default", "title", "key")
            self.assertTrue(ok["title_match"])
            role.validate([result, ok])
            for edit in [
                dict(response_labels=["abc9283"]),
                dict(status=401),
                dict(view="default"),
                dict(status=True),
                dict(title_match=True),
                dict(raw="more"),
            ]:
                with self.assertRaises(ValueError):
                    role.validate([dict(result, **edit), ok])

    def test_no_task_receipt_or_benchmark_credit(self):
        def observed(project, evidence, site, progress, bank):
            self.assertEqual(site, plan.SITE)
            self.assertEqual(
                bank.worker.PRIVILEGES,
                ("Run Reports", "View Report Objects", "View Reports"),
            )
            self.assertIn("default_view", bank.STAGES)
            self.assertNotIn("preview", bank.STAGES)
            p = evidence / site
            p.mkdir()
            (p / "summary.json").write_text("{}")
            return dict(
                catalogue_access=[
                    dict(
                        status=403,
                        view=v,
                        title_match=None,
                        response_labels=[],
                        server_labels=[],
                    )
                    for v in role.VIEWS
                ]
            )

        events = []
        with (
            patch.object(plan.launch, "one_site", observed),
            tempfile.TemporaryDirectory() as d,
            redirect_stdout(io.StringIO()) as buf,
        ):
            self.assertEqual(plan.run(None, Path(d), lambda **kw: events.append(kw)), 0)
            self.assertNotIn("API_AUDIT", buf.getvalue())
            s = json.loads((Path(d) / "summary.json").read_bytes())
            self.assertFalse(s["benchmark_credit"])
            self.assertEqual(s["denied"], 2)
            self.assertEqual(s["listed"], 0)
            self.assertNotIn("api_passed", s)
            self.assertEqual(events[-1]["m"]["responses"], 2)
