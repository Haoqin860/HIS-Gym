"""The bed-only retry reuses the original fixture, never supplier credit."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from test_marley_directory import ACTORS, Failure, Reader

from pilot import api_marley_bed as bed
from pilot import api_marley_directory as source


class BedAudit(unittest.TestCase):
    def reader(self, n=1):
        r = Reader(n)
        self.addCleanup(r.conn.close)
        return r

    def measure(self, r):
        (row,) = bed.measure(r, bed.RULES, ACTORS, repr, Failure)
        return row

    def test_original_six_inputs_and_all_scores(self):
        self.assertEqual(
            json.loads((Path(bed.__file__).parent / "data" / bed.SCOPE).read_text()),
            bed.RULES,
        )
        self.assertEqual(list(bed.WORK), [source.BED])
        self.assertIs(bed.seed_matrix, source.seed_matrix)
        self.assertIs(bed.verify_roles, source.verify_roles)
        for n in range(1, 7):
            r = self.reader(n)
            self.assertEqual(bed.setup_digest(r.site), source.setup_digest(r.site))
            row = self.measure(r)
            self.assertEqual(row["status"], "api_pass", row)
            self.assertTrue(row["independent_sql"])
            self.assertEqual(row["handoff_points"], source.EXPECTED[source.BED])
            self.assertEqual(len(row["handoff_points"]), 19)
            self.assertEqual({role for role, _, _ in r.calls}, {"nurse"})
            self.assertIn(("nurse", source.UNIT, 3), r.calls)
            self.assertNotIn(r.demo["prefix"], json.dumps(row))
            self.assertEqual(row, r.results()[0])

    def test_original_scope_cannot_leak_into_retry(self):
        r = self.reader()
        with self.assertRaises(Failure):
            bed.measure(r, source.RULES, ACTORS, repr, Failure)
        r.verified_grants = {}
        with self.assertRaises(Failure):
            self.measure(r)

    def test_broken_chains_leave_no_score(self):
        for sql, stage in (
            ("UPDATE @tabHealthcare Service Unit@ SET rgt=lft", "bed_ward_tree"),
            (
                "UPDATE @tabHealthcare Service Unit@ SET parent_healthcare_service_unit=NULL",
                "bed_ward_parent",
            ),
            (
                "UPDATE @tabHealthcare Service Unit@ SET company='other'",
                "bed_institution",
            ),
            (
                "UPDATE @tabHealthcare Service Unit Type@ SET is_billable=0",
                "bed_type_flags",
            ),
            ("UPDATE @tabItem@ SET item_code='other'", "bed_item_link"),
            ("UPDATE @tabItem@ SET is_stock_item=1", "bed_item_flags"),
            ("UPDATE @tabItem@ SET item_name='other'", "bed_type_code_label"),
            (
                "UPDATE @tabHealthcare Service Unit@ SET occupancy_status='Vacant'",
                "bed_recorded_status",
            ),
            ("DELETE FROM @tabInpatient Occupancy@", "bed_active_movements"),
            (
                "INSERT INTO @tabInpatient Occupancy@ SELECT * FROM @tabInpatient Occupancy@",
                "bed_active_movements",
            ),
            (
                "UPDATE @tabInpatient Occupancy@ SET check_in='2026-04-01 09:30:01'",
                "bed_check_in",
            ),
            (
                "UPDATE @tabInpatient Occupancy@ SET parentfield='other'",
                "bed_movement_parent",
            ),
            ("DELETE FROM @tabInpatient Record@", "bed_admission"),
            ("UPDATE @tabInpatient Record@ SET status='Discharged'", "bed_admission"),
            ("UPDATE @tabPatient@ SET inpatient_record=NULL", "bed_patient_backlink"),
        ):
            with self.subTest(stage=stage, sql=sql):
                r = self.reader()
                r.conn.execute(sql.replace("@", chr(96)))
                row = self.measure(r)
                self.assertEqual(
                    (row["status"], row.get("stage")), ("api_error", stage)
                )
                self.assertIs(row["independent_sql"], False)
                self.assertEqual(row["handoff_points"], {})
                self.assertNotIn(r.demo["prefix"], json.dumps(row))

    def test_missing_page_and_tampered_distractor(self):
        r = self.reader()
        r.early = source.UNIT
        self.assertEqual(self.measure(r)["stage"], "bed_api_target")
        r = self.reader()
        neighbor = next(
            v
            for k, v in r.served[source.UNIT].items()
            if not v["is_group"] and k != source.INPUT[2]
        )
        neighbor["occupancy_status"] = "other"
        row = self.measure(r)
        self.assertEqual(row["status"], "api_mismatch")
        self.assertIs(row["checks"]["api_pages_and_links_match_sql"], False)

    def test_real_target_must_require_pagination(self):
        r = self.reader()
        observed = source.observe_beds

        def target_first(c, prefix):
            rows = observed(c, prefix)
            return sorted(rows, key=lambda x: x["bed"] != source.INPUT[2])

        with patch.object(source, "observe_beds", target_first):
            row = self.measure(r)
            self.assertEqual(row["status"], "api_mismatch")
            self.assertIs(row["checks"]["installed_target_after_first_page"], False)

    def test_original_record_order_is_not_a_join_key(self):
        r = self.reader()
        c = source.common.Read(r, "nurse", repr, Failure)
        original = source.sql_rows
        expected = source.bed_truth(c, r.demo, source.INPUT[1])
        with patch.object(
            source, "sql_rows", lambda c, sql: list(reversed(original(c, sql)))
        ):
            self.assertEqual(bed.bed_truth(c, r.demo, source.INPUT[1]), expected)
        r.ok = False
        self.assertEqual(self.measure(r)["status"], "api_mismatch")
