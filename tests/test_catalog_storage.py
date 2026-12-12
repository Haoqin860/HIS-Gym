import errno
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from pilot import __main__ as cli
from pilot import api_marley_catalog as bank
from pilot import evidence_store as store


class CatalogStorage(unittest.TestCase):
    def test_local_copy_survives_project_enospc(self):
        for err in (True, False):
            with tempfile.TemporaryDirectory() as temp:
                root = Path(temp).resolve()
                output = root / "his-gym-experiments" / "evidence"
                output.mkdir(mode=0o700, parents=True)
                host = root / "host"
                run = "test-run-21"

                def fake(project, directory, emit):
                    self.assertEqual(directory, host / run)
                    self.assertEqual(project, root)
                    self.assertFalse(list(output.iterdir()))
                    for n in range(1, 7):
                        d = directory / f"p{n:02}-contact"
                        d.mkdir(mode=0o700)
                        (d / "summary.json").write_text("{}")
                    (directory / "summary.json").write_text("{}")
                    return 0

                copy = store._copy
                stage = store.stage
                buf = StringIO()
                with (
                    patch.object(cli, "PROJECT", root),
                    patch.object(
                        cli,
                        "resolve_study_config",
                        return_value={"mode": "api_marley_catalog"},
                    ),
                    patch.dict(os.environ, ORX_RUN_ID=run),
                    patch.object(bank, "run", fake),
                    patch.object(store, "stage", lambda k: stage(k, host)),
                    patch.object(
                        store,
                        "_copy",
                        side_effect=OSError(errno.ENOSPC, "testing") if err else copy,
                    ),
                    redirect_stdout(buf),
                ):
                    self.assertEqual(cli.main(), 0)
                self.assertTrue((host / run / "summary.json").exists())
                self.assertEqual((output / run).exists(), not err)
                summary = json.loads(
                    next(
                        s.split(" ", 1)[1]
                        for s in buf.getvalue().splitlines()
                        if s.startswith("BENCHMARK_STORAGE {")
                    )
                )
                self.assertEqual(summary["files"], 7)
                self.assertIs(summary["project_copy_verified"], not err)
                self.assertTrue(
                    store.archive(
                        host / run, output, expected_sha256=summary["tree_sha256"]
                    )["project_copy_verified"]
                )
