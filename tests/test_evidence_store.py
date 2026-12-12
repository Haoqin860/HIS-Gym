import errno
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pilot import evidence_store as store


class EvidenceStoreTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.host = root / "host"
        self.output = root / "project"
        self.output.mkdir(mode=0o700)
        self.source = store.stage("run-01", self.host)
        self.assertEqual(list(self.source.iterdir()), [])
        (self.source / "trial").mkdir()
        (self.source / "trial" / "step.png").write_bytes(b"synthetic")
        (self.source / "summary.json").write_text("{}")

    def test_publish_and_idempotent_retry(self):
        result = store.archive(self.source, self.output)
        self.assertTrue(result["project_copy_verified"])
        self.assertEqual(result["files"], 2)
        self.assertEqual(result["bytes"], 11)
        self.assertEqual(
            result,
            store.archive(
                self.source, self.output, expected_sha256=result["tree_sha256"]
            ),
        )
        (self.output / "run-01" / "summary.json").write_text("[]")
        with self.assertRaises(ValueError):
            store.archive(self.source, self.output)
        self.assertEqual((self.output / "run-01" / "summary.json").read_text(), "[]")

    def test_project_full_at_directory_creation_or_inside_copy(self):
        for location, code in (
            ("tempfile.TemporaryDirectory", errno.ENOSPC),
            ("shutil.copyfileobj", errno.EDQUOT),
            ("os.fsync", errno.ENOSPC),
        ):
            with (
                self.subTest(location=location),
                patch(location, side_effect=OSError(code, "capacity")),
            ):
                entry = store.archive(self.source, self.output)
                self.assertFalse(entry["project_copy_verified"])
                self.assertEqual(entry["reason"], "archive_capacity")
                self.assertEqual(list(self.output.iterdir()), [])
                self.assertEqual(
                    (self.source / "trial" / "step.png").read_bytes(), b"synthetic"
                )
        retry = store.archive(
            self.source, self.output, expected_sha256=entry["tree_sha256"]
        )
        self.assertTrue(retry["project_copy_verified"])

    def test_wrong_hash_or_unrelated_io_error_is_rejected(self):
        with self.assertRaises(ValueError):
            store.archive(self.source, self.output, expected_sha256="0" * 64)
        with (
            patch("shutil.copyfileobj", side_effect=OSError(errno.EIO, "disk")),
            self.assertRaises(OSError),
        ):
            store.archive(self.source, self.output)
        with (
            patch("shutil.copyfileobj", return_value=None),
            self.assertRaisesRegex(ValueError, "verification failed"),
        ):
            store.archive(self.source, self.output)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_symlink_permissions_duplicate_and_bad_run_id(self):
        with self.assertRaises(FileExistsError):
            store.stage("run-01", self.host)
        with self.assertRaises(ValueError):
            store.stage("../project", self.host)
        (self.source / "escape").symlink_to(self.output)
        with self.assertRaises(ValueError):
            store.archive(self.source, self.output)
        self.host.chmod(0o750)
        with self.assertRaises(ValueError):
            store.stage("other", self.host)
        self.host.chmod(0o700)

    def test_local_probe_failure_is_not_suppressed(self):
        with (
            patch("os.fsync", side_effect=OSError(errno.ENOSPC, "full")),
            self.assertRaises(OSError),
        ):
            store.stage("failed", self.host)
        self.assertEqual(list((self.host / "failed").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
