"""S017 preflight. All service boundaries here are simulated."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from pilot import api_oh_identity as x


def wire(row):
    key, name, dob, phone, *_ = row
    first, last = name.split()
    return {
        "code": int(key),
        "name": name,
        "firstName": first,
        "secondName": last,
        "birthDate": dob,
        "telephone": phone,
    }


class IdentityChecks(unittest.TestCase):
    def make(self, site):
        reader = x.Reader(Path("."), Path("."), site)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("""CREATE TABLE oh_patient(
            PAT_ID INTEGER PRIMARY KEY, PAT_FNAME TEXT, PAT_SNAME TEXT, PAT_NAME TEXT,
            PAT_BDATE TEXT, PAT_TELE TEXT, PAT_SEX TEXT, PAT_CITY TEXT, PAT_AGE INTEGER,
            PAT_MOTH CHAR(1), PAT_FATH CHAR(1), PAT_ESTA CHAR(1), PAT_PTOGE CHAR(1),
            PAT_ACTIVE INTEGER, PAT_DELETED CHAR(1)
        )""")
        reader._sql = db.execute
        reader.observe = lambda q: [[str(a) for a in r] for r in db.execute(q)]
        reader.restore = Mock()
        reader.provision = Mock()
        reader.launch = Mock()
        reader._snapshot = Mock(return_value={str(n): [] for n in range(64)})
        reader.verify_grants = Mock()
        fake = {}
        for a, b, _ in reader.groups:
            fake[x.query_for(a[1])] = [wire(b), wire(a)]
            for r in (a, b):
                fake["/patients/" + r[0]] = wire(r)

        def http(path):
            self.assertTrue(reader.business_path(path))
            return fake[path]

        reader.http = Mock(side_effect=http)
        return reader, fake

    def test_profile_separation_and_all_five_contrasts(self):
        for site in x.SITES:
            reader, _ = self.make(site)
            shared = list(x.paired.synthetic(x.partner(site)))
            for i, row in enumerate(r for g in reader.groups for r in g):
                self.assertEqual(row[1:], shared[i][1:])
                self.assertNotEqual(row[0], shared[i][0])
            result = reader.audit()
            self.assertEqual(result["status"], "api_pass")
            self.assertTrue(all(v is True for v in result["checks"].values()))
            self.assertEqual(reader.http.call_count, 15)
            self.assertEqual(reader.verify_grants.call_count, 5)
            self.assertEqual(reader._snapshot.call_count, 7)
            self.assertEqual(
                sum(n for k, n in x.EXPECTED.items() if k.endswith("_rejected")), 34
            )
            self.assertEqual(reader.restore_prefix, x.binding(site).restore_prefix)
            self.assertFalse(reader.details)
            with self.assertRaises(RuntimeError):
                reader.seed()

    def test_search_cannot_substitute_inactive_or_duplicate(self):
        for mode in (
            "extra",
            "missing",
            "duplicate",
            "replaced",
            "wrong_phone",
            "wrong_code",
            "wrong_dob",
            "wrong_name",
        ):
            reader, fake = self.make(x.SITES[0])
            a, _b, other = reader.groups[0]
            path = x.query_for(a[1])
            if mode == "extra":
                fake[path].append(wire(other))
            elif mode == "missing":
                fake[path].pop()
            elif mode == "duplicate":
                fake[path][0] = wire(a)
            elif mode == "replaced":
                fake[path][0] = wire(other)
                fake["/patients/" + other[0]] = wire(other)
            else:
                bad = {
                    "wrong_phone": {"telephone": "9" * 11},
                    "wrong_code": {"code": True},
                    "wrong_dob": {"birthDate": "1999-01-10"},
                    "wrong_name": {"name": "Different"},
                }
                fake["/patients/" + a[0]].update(bad[mode])
                fake[path][1].update(bad[mode])
            with self.subTest(mode=mode), self.assertRaises(RuntimeError):
                reader.audit()
            self.assertFalse(reader.details)

    def test_protection_and_permission_failures(self):
        reader, _ = self.make(x.SITES[0])
        tables = reader._snapshot.return_value
        reader._snapshot.side_effect = [tables, tables, {**tables, "4": ["changed"]}]
        with self.assertRaises(RuntimeError):
            reader.audit()
        grant = "GRANT USAGE ON *.* TO user\n" + "".join(
            f"GRANT {k} ON {v} TO user\n" for k, v in x.base.GRANTS
        )
        r = x.Reader(Path("."), Path("."), x.SITES[0])
        r.observe = Mock(return_value=[["patients.access"], ["patients.read"]])
        r._sql = Mock(return_value=grant.encode())
        r.verify_grants()
        r.observe.return_value.append(["patients.update"])
        with self.assertRaises(RuntimeError):
            r.verify_grants()
        r.observe.return_value.pop()
        r._sql.return_value = (grant + "GRANT UPDATE ON oh.oh_patient TO user").encode()
        with self.assertRaises(RuntimeError):
            r.verify_grants()
        for path in (
            "/patients/merge",
            "/patients/search",
            "/admissions?paged=false",
            "/patients/" + r.groups[0][0][0],
            "https://other/",
        ):
            self.assertFalse(r.business_path(path))

    def test_invalid_bindings(self):
        for bad in ("", x.SITES[0] + "x", "H30-MARLEY-P01"):
            with self.assertRaises(RuntimeError):
                x.binding(bad)
        with (
            patch.dict(x.PINS, {x.SITES[1]: x.PINS[x.SITES[0]]}),
            self.assertRaises(RuntimeError),
        ):
            x.run(None, None, Mock())
        with self.assertRaises(RuntimeError):
            x.query_for("Index ????")

    def test_grid_and_no_sensitive_outputs(self):
        with (
            tempfile.TemporaryDirectory() as root,
            contextlib.redirect_stdout(io.StringIO()) as buf,
        ):
            reader_cls = x.Reader
            readers = {site: self.make(site)[0] for site in x.SITES}
            tracker = Mock()
            with patch.object(x, "Reader", side_effect=lambda r, w, s: readers[s]):
                self.assertEqual(x.run(Path(root), Path(root), tracker), 0)
            self.assertIs(reader_cls, x.Reader)
            self.assertEqual(len(list(Path(root).rglob("summary.json"))), 7)
            summary = json.loads((Path(root) / "summary.json").read_text())
            self.assertEqual(
                (summary["checked"], summary["api_passed"], summary["all_six"]),
                (6, 6, 1),
            )
            self.assertEqual(
                [s["site"] for s in summary["receipts"]], ["h30/" + s for s in x.SITES]
            )
            self.assertEqual(
                [
                    call.kwargs["step"]
                    for call in tracker.call_args_list
                    if call.kwargs["phase"] == "eval"
                ],
                list(range(7)),
            )
            blob = buf.getvalue() + "".join(
                q.read_text() for q in Path(root).rglob("summary.json")
            )
            for r in readers.values():
                for g in r.groups:
                    for row in g:
                        for datum in row[1:4]:
                            self.assertNotIn(datum, blob)

    def test_native_failure_redacted_cleanup(self):
        with (
            tempfile.TemporaryDirectory() as root,
            contextlib.redirect_stdout(io.StringIO()) as buf,
            patch.object(
                x.Reader,
                "audit",
                side_effect=HTTPError("private", "500", "private", None, None),
            ),
            patch.object(x.Reader, "close") as close,
        ):
            with self.assertRaisesRegex(RuntimeError, "site verification stopped"):
                x.one_site(Path(root), Path(root), x.SITES[0])
            close.assert_called_once()
            self.assertNotIn("private", buf.getvalue())
            self.assertFalse(list(Path(root).iterdir()))
