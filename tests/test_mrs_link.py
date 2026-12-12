"""Independent local fixtures for the OpenMRS visit reader, grader and receipt gates."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pilot import api_mrs_link as bank
from pilot import mrs_link_worker as w
from pilot.opd_review import handoff, link_tests


def receipt():
    return dict.fromkeys(
        (
            "native_database_restored",
            "database_identity_verified",
            "native_login",
            "business_link",
            "reset",
            "files_reset",
            "services_closed",
        ),
        True,
    ) | {
        "tables": 401,
        "status": "PASS",
        "baseline_sha256": "0" * 64,
        "trials": [
            {
                "checks": dict.fromkeys(bank.CHECKS, True),
                "read_only_role_verified": True,
                "native_actor_verified": True,
                "direct_grants": list(w.PRIVILEGES),
                "protected_tables": 396,
                "changed_technical_tables": ["user_property"],
            }
        ],
    }


class VisitLinks(unittest.TestCase):
    def test_schema_and_identity_perturbations(self):
        data = w.fixture(bank.SITES[0])
        other = w.fixture("H30-BAHMNI-P01")
        self.assertFalse(set(data["visits"]) & set(other["visits"]))
        self.assertEqual(
            len({bank.canonical(w.fixture(k)) for k in bank.PINS["sites"]}), 12
        )
        with self.assertRaises(ValueError):
            w.fixture("H30-OZONE-P07")
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.executescript("""
        CREATE TABLE visit(patient_id INTEGER,visit_type_id INTEGER,location_id INTEGER,date_started TEXT,
            uuid TEXT,voided INTEGER);
        CREATE TABLE patient(patient_id INTEGER, voided INTEGER);
        CREATE TABLE person(person_id INTEGER,uuid TEXT,voided INTEGER);
        CREATE TABLE person_name(person_id INTEGER,given_name TEXT,family_name TEXT,voided INTEGER,preferred INTEGER);
        CREATE TABLE patient_identifier(patient_id INTEGER,identifier TEXT,voided INTEGER,preferred INTEGER);
        """)
        for n in range(2):
            conn.execute("INSERT INTO patient VALUES (?,0)", (n,))
            conn.execute("INSERT INTO person VALUES (?,?,0)", (n, data["patients"][n]))
            conn.execute("INSERT INTO person_name VALUES (?,'A','B',0,1)", (n,))
            conn.execute(
                "INSERT INTO patient_identifier VALUES (?,?,0,1)",
                (n, data["charts"][n]),
            )
        for n, visit in enumerate(data["visits"]):
            conn.execute(
                "INSERT INTO visit VALUES (?,1,2,?,?,0)",
                (int(n == 1), "09:30" if n == 2 else "07:30", visit),
            )

        def query(sql):
            return "\n".join("\t".join(map(str, r)) for r in conn.execute(sql))

        target, twin, later = w.oracle(query, data)
        self.assertEqual(
            target, handoff(data["visits"][0], data["patients"][0], data["charts"][0])
        )
        tests = link_tests(target, target, twin, later)
        self.assertTrue(all(tests.values()))
        self.assertEqual(sum(k.endswith("_rejected") for k in tests), 9)
        for change in (
            "UPDATE visit SET patient_id=0",
            "UPDATE patient SET voided=1",
            "UPDATE person_name SET given_name='Q' WHERE person_id=0",
            "UPDATE visit SET date_started='07:30'",
            "INSERT INTO patient_identifier SELECT * FROM patient_identifier",
        ):
            conn.execute("SAVEPOINT mutate")
            conn.execute(change)
            with self.assertRaises(ValueError):
                w.oracle(query, data)
            conn.execute("ROLLBACK TO mutate")
            conn.execute("RELEASE mutate")

    @patch.object(w, "mark")
    def test_api_requires_unique_live_identifier(self, _mark):
        item = w.fixture(bank.SITES[0])
        v, p, code = [item[k][0] for k in ("visits", "patients", "charts")]
        good = {"identifier": code, "preferred": True, "voided": False}
        records = {
            "visit/" + v: {"uuid": v, "voided": False, "patient": {"uuid": p}},
            "patient/" + p: {
                "uuid": p,
                "voided": False,
                "identifiers": [good, dict(good, voided=True)],
            },
        }
        calls = []

        def get(path, view):
            calls.append(path)
            return records[path]

        self.assertEqual(w.native(get, v), handoff(v, p, code))
        self.assertEqual(calls, ["visit/" + v, "patient/" + p])
        for values in (
            [good, good],
            [dict(good, preferred=False)],
            [dict(good, voided=True)],
            [],
        ):
            records["patient/" + p]["identifiers"] = values
            with self.assertRaises(ValueError):
                w.native(get, v)
        records["visit/" + v]["voided"] = True
        with self.assertRaises(ValueError):
            w.native(get, v)

    def test_state_and_receipt_gates(self):
        state = dict.fromkeys(w.EXPECTED, "1") | {"user_session": "1"}
        self.assertEqual(
            w.protected(state, dict(state, user_session="2")),
            (len(w.EXPECTED), ["user_session"]),
        )
        for changed in (
            dict(state, patient="2"),
            dict(state, user_role="3"),
            dict(state, extra="4"),
        ):
            with self.assertRaises(ValueError):
                w.protected(state, changed)
        self.assertTrue(bank.validate(receipt())["native_actor_verified"])
        for edit in (
            lambda r: r.update(reset=1),
            lambda r: r.update(files_reset=False),
            lambda r: r.update(services_closed=False),
            lambda r: r.update(database_identity_verified=False),
            lambda r: r["trials"][0].update(native_actor_verified=1),
            lambda r: r["trials"][0]["checks"].update(wrong_master_rejected=False),
            lambda r: r["trials"][0]["checks"].pop("all_three_chains_match_sql"),
            lambda r: r["trials"][0].update(changed_technical_tables=["patient"]),
            lambda r: r["trials"][0]["direct_grants"].append("Edit Visits"),
            lambda r: r["trials"][0].update(protected_tables=10),
        ):
            r = receipt()
            edit(r)
            with self.assertRaises(ValueError):
                bank.validate(r)

    def test_single_extra_read_and_safe_diagnostics(self):
        self.assertEqual(bank.SITES, tuple(f"H30-BAHMNI-P{i:02}" for i in range(2, 7)))
        all_sites = ("H30-BAHMNI-P01", *bank.SITES)
        for key in ("g02-visit-review.sql.gz", "native-files.tar.gz", "template", "driver"):
            self.assertEqual(len({bank.PINS["sites"][site][key] for site in all_sites}), 6)
        self.assertEqual(len(w.PRIVILEGES), 11)
        self.assertIn("Get Providers", w.PRIVILEGES)
        self.assertTrue(all(x.startswith("Get ") for x in w.PRIVILEGES))
        for x, label in (
            ("Missing privilege: Get Providers", "provider"),
            ("permission Get Users and secret value", "user"),
            ("unexpected user id", "unknown"),
            ("Get Roles", "unknown"),
            ("privilege Get Users; privilege Get Providers", "unknown"),
            ("privilege Get ProvidersExtra", "unknown"),
            ("permission Get Users" + "x" * 1050, "unknown"),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                output = root / "request-failure"
                with (
                    patch.object(w, "Path", return_value=output),
                    self.assertRaises(ValueError),
                ):
                    w.response("session", 403, {"error": {"message": x}}, (200,))
                self.assertEqual(output.read_text(), "session 403 " + label)
                self.assertEqual(
                    bank.request_failure(root),
                    {"request": "session", "http_status": 403, "denial_class": label},
                )
                output.write_text("session 403 other")
                self.assertEqual(bank.request_failure(root), {})

    @patch.object(bank, "SITES", ("H30-BAHMNI-P01", "H30-OZONE-P01"))
    def test_partial_batch_does_not_credit_other_product(self):
        signals = []
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(
                bank, "one_site", side_effect=[RuntimeError(), {"site": bank.SITES[1]}]
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(
                bank.run(None, Path(folder), lambda **k: signals.append(k)), 1
            )
            result = json.loads((Path(folder) / "summary.json").read_bytes())
            self.assertEqual(result["failed_sites"], [bank.SITES[0]])
            self.assertEqual(result["api_passed"], 1)
            self.assertFalse(result["all_clean"])
            self.assertEqual(signals[-1]["m"]["site_errors"], 1)

    def test_progress_counts_only_finished_sites(self):
        def evaluate(project, evidence, site, progress):
            progress(1)
            progress(len(bank.STAGES) - 1)
            return {"site": site}

        signals = []
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(bank, "one_site", side_effect=evaluate),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(bank.run(None, Path(folder), lambda **k: signals.append(k)), 0)
        stages = [r for r in signals if r["phase"] == "eval"]
        self.assertEqual(len(bank.STAGES), 19)
        self.assertEqual([r["step"] for r in stages],
                         [0] + [i * 19 + n for i in range(5) for n in (1, 18, 19)])
        self.assertTrue(all(r["of"] == 95 for r in stages))
        self.assertEqual(
            [r["m"] for r in stages if "m" in r],
            [{"checked": n, "api_passed": n, "site_errors": 0} for n in range(1, 6)],
        )
        self.assertEqual(stages[-1]["m"], signals[-1]["m"])

    def test_cold_start_progress_uses_observations(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            self.assertEqual(bank.phase(work), "launch")
            for folder, stage in (
                ("data", "database"), ("tomcat", "application"),
                ("tomcat/logs", "modules"),
                ("tomcat/work/Catalina/localhost/openmrs", "web_context"),
            ):
                (work / folder).mkdir(parents=True)
                self.assertEqual(bank.phase(work), stage)
            for raw in ("{", "{}", "null", '{"authenticated":1}', '{"authenticated":false}'):
                (work / "readiness.json").write_text(raw)
                self.assertEqual(bank.phase(work), "web_context")
            (work / "readiness.json").write_text('{"authenticated":true}')
            self.assertEqual(bank.phase(work), "session_ready")
            (work / "phase").write_text("actor_check")
            self.assertEqual(bank.phase(work), "actor_check")

    def test_container_uses_read_only_proc_and_drops_privileges(self):
        args = bank.isolated_args(Path("/operator"))
        for flag in (
            "--unshare-user",
            "--unshare-net",
            "--unshare-pid",
            "--unshare-ipc",
            "--new-session",
            "--die-with-parent",
            "--clearenv",
        ):
            self.assertEqual(args.count(flag), 1)
        for flag, value in (
            ("--uid", "65534"),
            ("--gid", "65534"),
            ("--cap-drop", "ALL"),
        ):
            self.assertEqual(args[args.index(flag) + 1], value)
        self.assertNotIn("--proc", args)
        self.assertNotIn("--bind", args)
        i = args.index("/proc")
        self.assertEqual(args[i - 1 : i + 2], ["--ro-bind", "/proc", "/proc"])
        self.assertEqual(args.count("/proc"), 2)

    def test_diagnostics_never_include_response_body_or_identifier(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / "request-failure"
            with (
                patch.object(w, "Path", return_value=output),
                self.assertRaisesRegex(ValueError, "^native request failed$"),
            ):
                w.response("visit", 403, {"error": "sensitive"}, (200,))
            self.assertEqual(output.read_bytes(), b"visit 403")
            self.assertEqual(
                bank.request_failure(root), {"request": "visit", "http_status": 403}
            )
            for bad in (
                b"visit 403\n",
                b"visit 403 sensitive",
                b"visit/abc 403",
                b"patient 901",
                b"foo 200",
                b"\xff" * 5,
            ):
                output.write_bytes(bad)
                self.assertEqual(bank.request_failure(root), {})

    def test_only_query_actor_can_read_and_must_match_session(self):
        key = w.fixture(bank.SITES[0])["patients"][0]
        reads = []

        def sql(query):
            if "FROM privilege" in query:
                return "\n".join(p + "\t" + key for p in w.PRIVILEGES)
            if "FROM users" in query:
                return key
            if "FROM user_role" in query:
                return w.ROLE
            if "FROM role_privilege" in query:
                return "\n".join(w.PRIVILEGES)
            if "FROM role_role" in query:
                return ""
            self.fail("unknown SQL")

        def http(path, params=None, **kw):
            self.assertIs(kw["bulk_status"], True)
            if kw["method"] == "POST":
                self.assertNotIn("actor_credentials", kw)
                return 201, {"uuid": key}
            self.assertEqual(kw["method"], "GET")
            actor = kw["actor_credentials"]
            self.assertTrue(all(actor))
            reads.append((path, actor))
            if path.endswith("/session"):
                return 200, {
                    "authenticated": True,
                    "user": {"uuid": key if len(reads) < 3 else "different"},
                }
            return 200, {"uuid": key}

        with patch.object(w, "mark"):
            get, confirm = w.install(http, sql)
            get("visit/" + key)
            with self.assertRaises(ValueError):
                confirm()
        self.assertEqual(len(reads), 3)
        self.assertEqual(len({actor for _, actor in reads}), 1)
