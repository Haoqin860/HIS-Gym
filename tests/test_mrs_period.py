"""Exercise the signed report contract without importing a hospital backup."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pilot import api_mrs_period as bank
from pilot import mrs_period_worker as worker
from pilot import period_review as review

DATE = "2025-02-28"
NEXT = "2025-03-01"
DEFINITION = "12345678-1234-1234-1234-123456789012"


class Reports(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.create_function("IF", 3, lambda cond, x, y: x if cond else y)
        db.executescript("""
          CREATE TABLE patient(patient_id,date_created,voided);
          INSERT INTO patient VALUES (1,'2025-02-28 00:00:00',0),(2,'2025-02-28 23:59:59',0),
            (3,'2025-01-01',0),(4,'2025-02-28',1),(5,'2025-03-01',0),(6,'2025-02-28',0);
          CREATE TABLE person(person_id,gender,voided);
          INSERT INTO person VALUES (1,'F',0),(2,'M',0),(3,'M',0),(4,'M',0),(5,'F',0),(6,'F',1);
          CREATE TABLE visit(visit_id,patient_id,date_started,date_stopped,visit_type_id,voided);
          INSERT INTO visit VALUES (1,3,'2025-02-28 00:00:00',NULL,2,0),(2,3,'2025-02-28 22:00:00','2025-02-28 23:00',2,0),
            (3,4,'2025-02-28',NULL,2,0),(4,3,'2025-02-28',NULL,2,1),(5,1,'2025-03-01',NULL,2,0);
          CREATE TABLE visit_type(visit_type_id,name);
          INSERT INTO visit_type VALUES (2,'A');
          CREATE TABLE encounter(encounter_id,patient_id,encounter_datetime,encounter_type,voided);
          INSERT INTO encounter VALUES (1,1,'2025-02-28',1,0),(2,1,'2025-02-28',1,0),(3,2,'2025-02-28',2,0),
              (4,1,'2025-02-28',2,1),(5,4,'2025-02-28',2,0),(6,1,'2025-03-01',1,0);
          CREATE TABLE encounter_type(encounter_type_id,name);
          INSERT INTO encounter_type VALUES (1,'A'),(2,'B');
          CREATE TABLE orders(order_id,patient_id,date_activated,care_setting,voided);
          INSERT INTO orders VALUES (1,3,'2025-02-28',2,0),(2,3,'2025-02-28',2,1),
               (3,3,'2025-02-28',2,0),(4,3,'2025-03-01',2,0);
          CREATE TABLE drug_order(order_id,drug_inventory_id);
          INSERT INTO drug_order VALUES (1,1),(2,1),(3,NULL),(4,1);
          CREATE TABLE drug(drug_id,name);
          INSERT INTO drug VALUES (1,'A'),(2,'A');
          CREATE TABLE care_setting(care_setting_id,name);
          INSERT INTO care_setting VALUES (2,'B');
        """)
        self.db = db
        self.rows = {
            "VISIT": [[DATE, "A", "0", "1"], [DATE, "A", "1", "1"]],
            "CODED": [[DATE, "A", "B", "1"]],
            "PATIENT": [[DATE, "F", "1"], [DATE, "M", "1"]],
            "ENCOUNTER": [[DATE, "A", "2", "1"], [DATE, "B", "1", "1"]],
        }

    def query(self, sql):
        return "\n".join("\t".join(map(str, row)) for row in self.db.execute(sql))

    def test_all_groupings_and_foils(self):
        for k, rows in self.rows.items():
            ref = review.rebuild(self.query, k, DATE, DATE)
            self.assertEqual(ref["rows"], rows)
            answer = review.table(k, DATE, DATE, rows[::-1])
            result = review.controls(k, answer, ref)
            self.assertEqual(
                set(result),
                {
                    x
                    for x in bank.checks(k)
                    if x.endswith(("_accepted", "_rejected"))
                    or x == "ordered_groups_exact"
                },
            )
            self.assertTrue(all(result.values()))
            self.assertFalse(
                review.accepted(dict(answer, rows=rows + [rows[0]]), ref, k)
            )
        self.assertEqual(review.window(DATE, DATE), (DATE, NEXT))

    def test_name_collision_and_duplicate_join_rejected(self):
        self.db.execute("INSERT INTO drug_order VALUES (3,2)")
        with self.assertRaises(ValueError):
            review.rebuild(self.query, "CODED", DATE, DATE)
        self.db.execute("INSERT INTO visit_type VALUES(2,'A')")
        with self.assertRaises(ValueError):
            review.rebuild(self.query, "VISIT", DATE, DATE)
        with self.assertRaises(ValueError):
            review.rebuild(self.query, "VISIT", "2025-02-29", NEXT)

    @patch.object(worker, "mark")
    def test_native_preview_request_and_definition_binding(self, _):
        title = review.TASKS["VISIT"][2]
        definition = {"uuid": DEFINITION, "parameters": [{}, {}], "name": title}

        def fetch(path, params=None, form=None):
            if path == worker.DEFINITIONS:
                return {"results": [{"name": "other"}, definition]}
            if path == worker.TOKEN:
                return "var masterTokenValue = 'test'"
            self.assertEqual(path, worker.FORM)
            if form is not None:
                self.assertEqual(form["startDate"], "2025/02/28")
                self.assertEqual(form["endDate"], "2025/02/28")
                self.assertEqual(form["action"], "preview")
                self.assertEqual(form["uuid"], DEFINITION)
            return title

        def parse(html, names, cols):
            self.assertEqual(names, {"report_name": title})
            return {
                "report_title_present": title in html,
                "columns": cols,
                "rows": self.rows["VISIT"],
            }

        self.assertEqual(
            worker.read(fetch, parse, "VISIT", DATE, DATE, DEFINITION),
            review.rebuild(self.query, "VISIT", DATE, DATE),
        )
        with self.assertRaises(ValueError):
            worker.read(fetch, parse, "VISIT", DATE, DATE, DEFINITION[::-1])

    def test_report_session_has_no_setup_fallback(self):
        client = worker.ReportClient(lambda *a, **kw: self.fail("unnecessary setup"))
        with self.assertRaises(ValueError):
            client.fetch(worker.SESSION)
        client.reader = ("test", "unused")
        with self.assertRaises(ValueError):
            client.fetch(worker.FORM, form={"action": "save"})
        with self.assertRaises(ValueError):
            client.fetch("/other")

    def test_exact_plan_and_failure_denominator(self):
        self.assertEqual(len(bank.PLAN), 13)
        self.assertEqual(
            len(
                {
                    bank.Binding(s, k).evidence_pins(s)["fixture_sha256"]
                    for s, k in bank.PLAN
                }
            ),
            13,
        )
        self.assertEqual(len(bank.STAGES), len(set(bank.STAGES)))
        with self.assertRaises(ValueError):
            bank.Binding("H30-OZONE-P01", "VISIT")
        for fail in (True, False):

            def run(project, folder, site, track, bank, fail=fail):
                if fail:
                    raise RuntimeError("not scored")
                return {"task": bank.TASK}

            events = []
            with (
                tempfile.TemporaryDirectory() as tmp,
                patch.object(bank.launch, "one_site", run),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(
                    bank.run(
                        None, Path(tmp), lambda events=events, **kw: events.append(kw)
                    ),
                    int(fail),
                )
                summary = json.loads((Path(tmp) / "summary.json").read_bytes())
            self.assertEqual(summary["api_passed"], 0 if fail else 13)
            self.assertEqual(summary["checked"] + len(summary["skipped_cells"]), 13)
            self.assertEqual(summary["all_clean"], not fail)
            self.assertEqual(events[-1]["m"]["checked"], 13)

    def test_original_card_role_dates_outputs_and_source_pins(self):
        site, kind = bank.PLAN[0]
        binding = bank.Binding(site, kind)
        pin = binding.pin
        params = {"type": worker.FORMAT, "uuid": "${s003_results_0__uuid}"}
        paths = [
            worker.SESSION,
            worker.SESSION,
            worker.DEFINITIONS,
            worker.FORM,
            worker.TOKEN,
            worker.FORM,
        ]
        steps = [
            {"path": v, "method": "POST" if i == 5 else "GET"}
            for i, v in enumerate(paths)
        ]
        steps[2].update(
            query_params={"v": "full"},
            extract={"s003_results_0__uuid": {"json_path": "$.results[0].uuid"}},
        )
        steps[3].update(query_params=params)
        steps[5].update(
            content_type=worker.ENCODING,
            body={
                **params,
                "action": "preview",
                "format": "",
                "successView": "",
                "startDate": DATE.replace("-", "/"),
                "endDate": DATE.replace("-", "/"),
                "OWASP-CSRFTOKEN": "${runtime_secret_1}",
            },
        )
        cols = review.COLUMNS[kind]
        title = review.TASKS[kind][2]
        output = {
            "report_title_present": True,
            "columns": cols,
            "rows": self.rows[kind],
        }
        responses = [
            {},
            {},
            {"results": [{"uuid": DEFINITION, "name": title}]},
            {"original_report_form": True},
            {"native_token_supplied": True},
            output,
        ]
        events = [
            {"method": s["method"], "http_status": 200, "response": r}
            for s, r in zip(steps, responses, strict=True)
        ]
        card = {
            "hospital_id": site,
            "task_id": site + "--CAN-VISIT-REGISTRATION-PERIOD-REVIEW--C001",
            "role": "业务报表核对岗位",
            "sql_layers": pin["layers"],
            "raw_hash": pin["raw"],
            "original_files_changed": False,
            "change_tables": ["user_property"],
            "events": events,
            "workflow": {"steps": steps},
            "answer": {
                "from_date": DATE,
                "through_date": DATE,
                "report_name": title,
                "rows": [dict(zip(cols, r, strict=True)) for r in self.rows[kind]],
            },
            "report": {"columns": cols, "expected": output},
        }
        lookup = bank.original_lookup(site, kind, card, pin)
        self.assertEqual(set(lookup), {"period_lookup", "signed_projection"})
        expected = review.rebuild(self.query, kind, DATE, DATE)
        self.assertEqual(lookup["signed_projection"], review.digest(expected))
        for edit in (
            {"raw_hash": "0" * 64},
            {"sql_layers": pin["layers"][::-1]},
            {"role": "admin"},
            {"change_tables": ["visit"]},
            {"answer": dict(card["answer"], through_date=NEXT)},
            {"hospital_id": "other"},
            {"original_files_changed": True},
        ):
            with self.assertRaises(ValueError):
                bank.original_lookup(site, kind, {**card, **edit}, pin)
        steps[5]["body"]["action"] = "save"
        with self.assertRaises(ValueError):
            bank.original_lookup(site, kind, card, pin)

    def test_unknown_readback_or_changed_business_table_rejected(self):
        before = dict.fromkeys(worker.EXPECTED, "a")
        with self.assertRaises(ValueError):
            worker.common.protected(before, {**before, "patient": "other"})
        with self.assertRaises(ValueError):
            worker.common.protected(before, {})
        self.assertTrue(
            set(worker.PRIVILEGES)
            == {"View Reports", "View Report Objects", "Run Reports"}
        )
