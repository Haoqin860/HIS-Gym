"""Offline synthetic checks only. No browser, native services, model or network."""
import copy
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

try:
    from native_ext import marley as adapter, marley_worker as worker
    from pilot.runner import InvalidAction
except ModuleNotFoundError as exc:
    if exc.name != "pilot":
        raise
    raise unittest.SkipTest("Needs the pinned native worker archive") from None


def reader(profile=1, pattern=1):
    return adapter.Reader(Path(), Path(), profile, pattern)


def cases(r):
    return worker._cohort(r.case.hospital, r.inputs)


def records(rows):
    return [{"code": c, "birthDate": b, "telephone": t}
            for c, _, b, t, status, _ in sorted(rows) if status == "Active"]


def sums():
    return "\n".join(f"clone.{t}\t0" for t in worker.TABLES)


class Snapshot(worker.Oracle):
    """Exercise the independent SQL snapshot logic with in-memory rows."""
    def __init__(self, expected):
        self.data = sorted(copy.deepcopy(expected))
        self.write = 0
        self.display = [[worker.DATE_STYLE]]
        self.access = True
        self.count = "1"
        self.readers = {row[0]: None for row in expected}
        self.checksums = sums()
        super().__init__(self.query, expected)

    def query(self, stmt):
        if stmt.startswith("SHOW COLUMNS"):
            return "\n".join((*worker.FIELDS, "_seen", "modified", "modified_by"))
        if stmt.startswith("CHECKSUM TABLE"):
            return self.checksums
        if stmt.startswith("SELECT COUNT(*) FROM "):
            return self.count
        raise AssertionError("Unexpected SQL operation")

    def rows(self, table, columns, where="1"):
        if table == "tabUser":
            return [[1, "System User"]]
        if table == "tabDefaultValue":
            return self.display
        if table == "tabHas Role":
            return [[worker.ROLE]] if self.access else []
        if table == "tabCustom DocPerm":
            return [["Patient", 0, 1, self.write, 0, 0, 0, 0, 0, 0]]
        if table == "tabPatient":
            if columns == ["name", "_seen"]:
                return list(self.readers.items())
            return copy.deepcopy(self.data)
        raise AssertionError("Unexpected SQL table")


class MarleyReader(unittest.TestCase):
    def test_pins(self):
        self.assertEqual(adapter.marley._file_sha(Path(adapter.marley.__file__)), adapter._PILOT)
        self.assertEqual(adapter.marley._file_sha(Path(adapter.marley_note.__file__)), adapter._NOTE)
        self.assertEqual(len({reader(i).case.fixture_sha256 for i in range(1, 7)}), 6)
        self.assertEqual(len({reader(i).case.baseline_sha256 for i in range(1, 7)}), 6)

    def test_all_profiles_and_patterns(self):
        bindings = set()
        for profile in range(1, 7):
            for pattern in range(1, 6):
                r = reader(profile, pattern)
                rows = cases(r)
                self.assertEqual(rows, cases(reader(profile, pattern)))
                self.assertEqual({x[4] for x in rows}, {"Active", "Disabled"})
                bindings.add(adapter.fingerprint(rows))
                audit = Snapshot(rows)
                receipt = audit.verify("x", "x")
                self.assertTrue(all(receipt[k] for k in ("preserved", "role", "read_only")))
                self.assertEqual(receipt["tables"], len(worker.TABLES) + 2)
                self.assertNotIn("_seen", audit.columns)
                self.assertIn("modified", audit.columns)
                self.assertTrue(adapter.validate_pair(receipt["records"], profile, pattern) == records(rows))
        self.assertEqual(len(bindings), 30)

    def test_snapshot_and_session_fail_closed(self):
        rows = cases(reader())
        for mutation in ("count", "access", "write", "sid", "foil", "checksum"):
            audit = Snapshot(rows)
            if mutation == "count":
                audit.count = "0"
            elif mutation == "access":
                audit.access = False
            elif mutation == "write":
                audit.write = 1
            elif mutation == "foil":
                next(r for r in audit.data if r[4] == "Disabled")[3] = ""
            elif mutation == "checksum":
                audit.checksums = sums().replace("\t0", "\t1", 1)
            result = audit.verify("x", "y" if mutation == "sid" else "x")
            self.assertFalse(result["read_only"])
            self.assertEqual(result["preserved"], mutation not in {"foil", "checksum"})

    def test_unknown_evidence(self):
        for invalid in ("", sums().replace("\t0", "\tNULL"), sums() + "\n" + sums()):
            with self.assertRaises(RuntimeError):
                worker._checksums(invalid)
        audit = Snapshot(cases(reader()))
        audit.count = ""
        with self.assertRaises(RuntimeError):
            audit.verify("x", "x")

    def test_only_actor_receipt_for_active_pair_is_allowed(self):
        rows = cases(reader())
        audit = Snapshot(rows)
        audit.readers[rows[0][0]] = json.dumps([worker.ACTOR])
        self.assertTrue(audit.verify("x", "x")["preserved"])
        audit.readers[rows[2][0]] = json.dumps([worker.ACTOR])
        self.assertFalse(audit.verify("x", "x")["preserved"])

    def test_unverified_account_preferences_block_attribution(self):
        audit = Snapshot(cases(reader()))
        for display in ([], [["dd-mm-yyyy"]], [["yyyy-mm-dd"]]*2):
            audit.display = display
            self.assertFalse(audit.verify("x", "x")["role"])

    def test_cold_binding_and_teardown(self):
        with (patch.object(adapter.marley, "_check_work_directory"),
              patch.object(adapter.tempfile, "TemporaryDirectory") as scratch,
              patch.object(adapter, "_command"),
              patch.object(adapter.subprocess, "Popen") as process):
            scratch.return_value.name = "unused-marley-test-directory"
            process.return_value.returncode = 0
            hashes = []
            for pattern in (1, 1, 2):
                r = reader(pattern=pattern)
                r._call = Mock(side_effect=[{"baseline": r.case.baseline_sha256,
                                             "cohort": adapter.fingerprint(cases(r)),
                                             "role": worker.ROLE, "date_style": worker.DATE_STYLE}, True])
                r.reset()
                hashes.append(r.fingerprint())
                r.close()
                self.assertIsNone(r.initial)
            self.assertEqual(hashes[0], hashes[1])
            self.assertNotEqual(hashes[0], hashes[2])
            r._call = Mock(return_value={"baseline": ""})
            with self.assertRaises(adapter.EpisodeError):
                r.reset()
            self.assertIsNone(r.scratch)

    def test_rendered_values_and_incomplete_fields(self):
        for row in cases(reader()):
            dob, mobile = row[2:4]
            self.assertEqual(worker._parse("dob", "-".join(reversed(dob.split("-"))), "dd-mm-yyyy"), dob)
            self.assertEqual(worker._parse("mobile", mobile[:3] + " " + mobile[3:], None), mobile)
            for key, value in (("mobile", mobile[-4:]), ("mobile", "••••" + mobile[-4:]),
                               ("dob", dob), ("code", "")):
                with self.assertRaises(RuntimeError):
                    worker._parse(key, value, None)

    def test_navigation_only_and_rendered_values(self):
        # Deliberately feed a different complete number than the seeded one.
        r = reader(pattern=4)
        rows = cases(r)
        browser = Mock()
        listing = [{"code": x[0], "route": "/app/patient/" + x[0],
                    "action": {"type": "click", "x": 20, "y": i + 20}} for i, x in enumerate(rows[:2])]
        scroll = {"type": "scroll", "dx": 0, "dy": 100}
        def stable(value):
            return [{"value": value}] * 2

        browser.evaluate.side_effect = [
            listing, listing, *stable(rows[0][2]), {"action": scroll}, {"action": scroll},
            *stable(rows[2][3]), listing[::-1], *stable(rows[1][2]),
            {"value": rows[2][3]}, *stable(rows[1][3]),
        ]
        desk = worker.Desk(browser, "yyyy-mm-dd")
        desk.open(rows[0][1], {x[0] for x in rows[:2]})
        self.assertIn("%20", browser.open.call_args.args[0])
        self.assertEqual(browser.evaluate.call_count, 1)
        back = {"type": "press", "key": "Alt+ArrowLeft"}

        def call(op, **kw):
            if op == "row":
                return desk.row(kw["index"])
            if op == "visible":
                return desk.visible()
            if op == "back":
                return back
            raise AssertionError("Unexpected reference channel")

        r._call = call
        actions = []
        visible = r.reference(actions.append)
        self.assertEqual(actions, [listing[0]["action"], scroll, back, listing[1]["action"]])
        rows[0][3] = rows[2][3]
        self.assertTrue(visible == records(rows))
        self.assertEqual(set(visible[0]), {"code", "birthDate", "telephone"})

    def test_no_hidden_route_fallback(self):
        browser = Mock()
        desk = worker.Desk(browser, "yyyy-mm-dd")
        row = cases(reader())[0]
        desk.record = {}
        desk.route = "/app/patient/" + row[0]
        browser.evaluate.return_value = {"value": ""}
        with self.assertRaisesRegex(RuntimeError, "identifier"):
            desk.visible()

    def test_controls_and_shutdown(self):
        r = reader()
        r.screen = (100, 80)
        r._call = Mock()
        with self.assertRaises(InvalidAction):
            r.act({"type": "click", "x": 100, "y": 0})
        r._call.assert_not_called()
        r.process = Mock(returncode=1)
        r.initial = "x"
        r._call.return_value = True
        with self.assertRaisesRegex(adapter.EpisodeError, "cleanup_unverified"):
            r.close()

    def test_visible_dates_with_age_or_localized_formatting(self):
        from datetime import date
        row = cases(reader(pattern=4))[0]
        birth = date.fromisoformat(row[2])
        for fmt, rendered in (("dd-mm-yyyy", "%d/%m/%Y\n(age shown)"),
                              ("mm/dd/yyyy", "%m.%d.%Y"), ("dd-mm-yyyy", "%Y-%m-%d"),
                              ("yyyy-mm-dd", "%B %d, %Y"), ("dd-mm-yyyy", "%d %b, %Y"),
                              ("yyyy-mm-dd", "%Y %b %d"), ("dd-mm-yyyy", "%d‑%m‑%Y")):
            self.assertTrue(worker._parse("dob", birth.strftime(rendered), fmt) == row[2])

    def test_ambiguous_or_incomplete_date_fails_without_echo(self):
        rows = cases(reader())
        for bad in ("age only", "XX-XX-XXXX", "31-02-2000", " ".join(x[2] for x in rows)):
            with self.assertRaisesRegex(RuntimeError, "^Marley dob [a-zA-Z ]+$") as caught:
                worker._parse("dob", bad, "dd-mm-yyyy")
            self.assertNotIn(bad, str(caught.exception))

    def test_failed_read_allows_only_diagnostic_frame_and_checked_shutdown(self):
        from io import StringIO
        base = Mock()
        child = Mock()
        child.poll.return_value = 0
        base.children = [child]
        out = StringIO()
        def handle(msg):
            if msg["operation"] == "visible":
                worker._parse("dob", "redacted", "dd-mm-yyyy")
            self.assertEqual(msg["operation"], "observe")
            return "frame"
        sequence = ("visible", "observe", "verify", "act", "close")
        worker._commands(base, handle, (json.dumps({"operation": k}) for k in sequence), out)
        responses = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(responses[0], {"error": "Marley dob missing full date text site dmy"})
        self.assertEqual(responses[1], {"value": "frame"})
        self.assertTrue(all("error" in item for item in responses[2:4]))
        self.assertEqual(responses[-1], {"value": True})
        base.stop.assert_called_once_with(child)
        self.assertFalse(base.children)

    def test_worker_keeps_unknown_text_private_and_refuses_live_children(self):
        from io import StringIO
        child = Mock()
        child.poll.return_value = None
        base = Mock(children=[child])
        out = StringIO()
        request = [json.dumps({"operation": k}) for k in ("visible", "close")]
        handler = Mock(side_effect=RuntimeError("Marley dob arbitrary private native text"))
        with self.assertRaisesRegex(RuntimeError, "still active"):
            worker._commands(base, handler, request, out)
        self.assertEqual(json.loads(out.getvalue()), {"error": "Marley visible failed"})

    def test_ack_failure_is_not_cleared_by_a_second_close(self):
        r = reader()
        r.process = Mock(returncode=0)
        r.initial = "x"
        r._call = Mock(side_effect=BrokenPipeError())
        for _ in range(2):
            with self.assertRaises(adapter.MarleyShutdownAckError):
                r.close()

    def test_unremoved_scratch_overrides_ack(self):
        r = reader()
        r.process = Mock(returncode=0)
        r.initial = "x"
        r._call = Mock(return_value=True)
        r.scratch = Mock()
        r.scratch.name = "mock"
        with patch.object(Path, "lstat"), self.assertRaises(adapter.MarleyScratchError):
            r.close()

    def test_isolated_display_override(self):
        defaults = Mock()
        defaults.get_defaults.return_value = {"date_format": "yyyy-mm-dd"}
        self.assertEqual(worker._reader_display(defaults), "yyyy-mm-dd")
        defaults.set_user_default.assert_called_once_with("date_format", "yyyy-mm-dd", user=worker.ACTOR)
        defaults.get_defaults.assert_called_once_with(user=worker.ACTOR)
        defaults.get_defaults.return_value = {"date_format": "dd-mm-yyyy"}
        with self.assertRaisesRegex(RuntimeError, "Marley reader format"):
            worker._reader_display(defaults)

    def test_wrong_renderer_stops_even_when_day_unique(self):
        browser = Mock()
        browser.evaluate.return_value = {"value":"27-12-1996"}
        desk = worker.Desk(browser, "yyyy-mm-dd")
        desk.route = "/app/patient/23456789"
        desk.record = {"code":"23456789"}
        with self.assertRaisesRegex(RuntimeError,"date display mismatch"):
            desk.visible()

    def test_year_last_rendering_on_iso_site(self):
        from datetime import date
        # The existing deployment cell has a unique interpretation on both
        # charts. Neither the parser nor its caller sees expected date parts.
        for row in cases(reader(profile=1, pattern=4))[:2]:
            dob = date.fromisoformat(row[2])
            for fmt in ("%d-%m-%Y", "%m/%d/%Y"):
                rendered = dob.strftime(fmt)
                self.assertTrue(worker._parse("dob", rendered, "yyyy-mm-dd") == row[2])
        for invalid in ("28-28-2000", "29-02-2001"):
            with self.assertRaisesRegex(RuntimeError, "invalid year last"):
                worker._parse("dob", invalid, "yyyy-mm-dd")

    def test_year_last_ambiguity_needs_explicit_evidence(self):
        fmt = "yyyy-mm-dd"
        ambiguous = "02-04-2000"
        with self.assertRaisesRegex(RuntimeError, "ambiguous year last"):
            worker._parse("dob", ambiguous, fmt)
        self.assertEqual(worker._parse("dob", "03-03-2000", fmt), "2000-03-03")
        self.assertEqual(worker._parse("dob", ambiguous, fmt, ["DD-MM-YYYY"]), "2000-04-02")
        self.assertEqual(worker._parse("dob", ambiguous, fmt, ["MM-DD-YYYY"]), "2000-02-04")
        for hints in (["DD-MM-YYYY", "MM-DD-YYYY"], ["YYYY-MM-DD"], ["unsupported"]):
            with self.assertRaisesRegex(RuntimeError, "visible format"):
                worker._parse("dob", ambiguous, fmt, hints)

    def test_year_last_renderings_across_all_profiles(self):
        from datetime import date
        for profile in range(1, 7):
            for pattern in range(1, 6):
                for row in cases(reader(profile, pattern))[:2]:
                    dob = date.fromisoformat(row[2])
                    rendered = dob.strftime("%d-%m-%Y")
                    if dob.day <= 12 and dob.day != dob.month:
                        with self.assertRaisesRegex(RuntimeError, "ambiguous"):
                            worker._parse("dob", rendered, "yyyy-mm-dd")
                    else:
                        self.assertTrue(worker._parse("dob", rendered, "yyyy-mm-dd") == row[2])
                    self.assertTrue(worker._parse("dob", rendered, "yyyy-mm-dd", ["dd-mm-yyyy"]) == row[2])
