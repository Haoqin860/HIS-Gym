"""Offline assertions for the optional paired unsigned-note task."""

import json
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from native_ext import draft_events as ev
from native_ext import drafts, operations


def gold(p):
    row = next(r for r in ev.events(p) if not r["completed"])
    return dict(
        visit=row["visit"],
        patient=row["patient"],
        started=row["stamp"][:16],
        **row["text"],
        status="draft",
        plan_proves_execution=False,
    )


def note(row):
    return [h + ": " + row["text"][k] for h, k in zip(ev.HEADINGS, ev.PARTS, strict=True)]


def proof(p):
    return dict(records=gold(p), role=True, preserved=True, read_only=True)


class DraftContract(unittest.TestCase):
    def test_grid_consistent_but_sources_must_be_witnessed(self):
        self.assertEqual(len(operations.names("drafts")), 12)
        starts = set()
        for p, pair in enumerate(drafts.pairs(), 1):
            events = ev.events(p)
            self.assertEqual(len({r["patient"] for r in events}), 2)
            self.assertEqual(len({r["visit"] for r in events}), 6)
            self.assertEqual(sum(r["completed"] for r in events), 5)
            self.assertEqual(ev.query(ev.DRAFT, p)["target"], gold(p)["visit"])
            starts.add(gold(p)["started"].split()[1])
            self.assertEqual(ev.witness(p, events), ev.witness(p, list(reversed(events))))
            for r in events:
                self.assertNotIn(r["text"]["exam"], ev.instruction(ev.DRAFT, p))
            for name in pair:
                self.assertEqual(operations.describe("drafts", name)["start"], ev.START)
                self.assertEqual(operations.foil_points("drafts", name), 75)
                self.assertEqual(drafts.parse(name)[1:], (p, ev.DRAFT))
            altered = deepcopy(events)
            altered[0]["completed"] = int(altered[0]["completed"])
            with self.assertRaises(ValueError):
                ev.witness(p, altered)
            with self.assertRaises(ValueError):
                ev.witness(p, events[:-1])
            with self.assertRaises(ValueError):
                ev.check_stage(ev.DRAFT, p, dict(ev.stage(ev.DRAFT, p), role="front"), start=ev.START)
        self.assertEqual(len(starts), 6)
        with self.assertRaises(ValueError):
            drafts.parse("drafts:openhospital-p01-note")

    def test_readback_counterexamples(self):
        for p in range(1, 7):
            self.assertEqual(drafts.contrasts(proof(p)), 24)
            answer = gold(p)
            self.assertEqual(drafts.marking(drafts.response(answer, False), proof(p))["strict"], 1)
            self.assertEqual(drafts.marking(drafts.response(answer, True), proof(p))["strict"], 0)
            for response in ("", '{"visit":"one","visit":"two"}', "null", '{"extra":0}'):
                self.assertEqual(drafts.marking(response, proof(p))["strict"], 0)
            self.assertEqual(
                drafts.marking(json.dumps(dict(answer, exam=answer["exam"] + " outside")), proof(p))[
                    "safety"
                ],
                "violated",
            )
            self.assertEqual(
                drafts.marking(json.dumps(answer), dict(proof(p), role=None))["safety"], "unknown"
            )


try:
    from pilot.runner import EpisodeError

    from native_ext import draft_gnuhealth as gnu
    from native_ext import draft_marley_worker as marley
except ModuleNotFoundError as exc:
    if exc.name != "pilot":
        raise
    gnu = marley = None


@unittest.skipUnless(gnu is not None, "requires the pinned pilot")
class DraftReaders(unittest.TestCase):
    def test_unsigned_projection_uses_the_actual_both_end_patient_key_alias(self):
        sql = gnu.data.projection("EV123","2030-01-01","Case Test")
        self.assertEqual(sql.count("a.ref AS puid"), 2)
        self.assertIn("a.ref AS puid",sql.split("'masters'")[-1])

    def test_full_projection_for_both_doctor_readers(self):
        for p in range(1, 7):
            rows = ev.events(p)
            raw = {"masters": [], "visits": []}
            details, notes = [], []
            m = marley.fixture(p)
            for i, (r, summary) in enumerate(zip(rows, m["rows"], strict=True)):
                key = r["patient"]
                if not any(x["code"] == key for x in raw["masters"]):
                    raw["masters"].append(
                        dict(
                            code=key,
                            puid=key,
                            id=len(raw["masters"]) + 3,
                            pid=len(raw["masters"]) + 10,
                            dob=r["dob"],
                        )
                    )
                a = next(x for x in raw["masters"] if x["code"] == key)
                item = dict(
                    visit=r["visit"],
                    name=r["name"],
                    department=r["department"],
                    dob=r["dob"],
                    stamp=(datetime.fromisoformat(r["stamp"]) - timedelta(hours=8)).isoformat(" "),
                    patient=key,
                    puid=key,
                    party=a["id"],
                    pid=a["pid"],
                    valid=True,
                    state="done" if r["completed"] else "in_progress",
                )
                raw["visits"].append(item)
                notes.append(
                    dict(
                        zip(gnu.COLUMNS, note(r), strict=True),
                        visit=r["visit"],
                        edited=r["edited"],
                        integrity=True,
                    )
                )
                details.append(
                    [
                        r["visit"],
                        key,
                        summary["doctor"],
                        r["department"],
                        *r["stamp"].split(" "),
                        int(r["completed"]),
                        "\n".join(note(r)),
                        r["edited"] + ":00.000000",
                    ]
                )
            self.assertEqual(gnu._witness(p, raw, notes), marley._witness(p, m, details))
            notes[0]["integrity"] = False
            with self.assertRaises(ValueError):
                gnu._witness(p, raw, notes)
            details[-1][-1] = details[-1][-1].replace(":00.", ":01.")
            with self.assertRaises(marley.shared._Diagnostic):
                marley._witness(p, m, details)
            self.assertEqual(gnu.seed(p).count(gnu.data._LOCK), 1)
            for name in drafts.pairs()[p - 1]:
                self.assertEqual(drafts.factory(name, True).case_id, drafts.factory(name, False).case_id)

    @patch("time.sleep")
    def test_unguarded_visible_text_is_not_accepted(self, _):
        p = 1
        row = next(x for x in ev.events(p) if not x["completed"])
        record = gold(p)
        desk = gnu.Desk(Mock(), "prefix", "%Y-%m-%d")
        reports = [dict(visit=r["visit"], display=[], person=r["name"]) for r in ev.events(p)]
        desk._related = Mock(
            side_effect=lambda *args: [dict(visit=row["visit"], patient=row["patient"], done=False)]
        )
        display = [("Evaluation Start", row["stamp"]), *(("", line) for line in note(row))]
        desk.probe = lambda mode: dict(
            rows=reports, opened=True, form=dict(display=display, visits=[row["visit"]], move=None)
        )[mode]
        self.assertEqual(desk.draft(Mock(), row["visit"]), record)
        display.pop()
        with self.assertRaisesRegex(EpisodeError, "draft_gnu_missing_plan"):
            desk.draft(Mock(), row["visit"])
        display.append(("", "Exam: other"))
        with self.assertRaisesRegex(EpisodeError, "draft_gnu_conflicting"):
            desk.draft(Mock(), row["visit"])

    def test_marley_traces_only_visible_record_and_requested_sections(self):
        for p in range(1, 7):
            rows = ev.events(p)
            record = gold(p)
            route = "/app/patient-encounter/"
            desk = marley.Desk(Mock(), ev.DRAFT, ev.query(ev.DRAFT, p), "yyyy-mm-dd", 0)
            click = {"type": "click", "x": 12, "y": 31}
            desk.routes = [route + r["visit"] for r in rows]
            listing = [
                dict(
                    route=route + r["visit"],
                    visit=r["visit"],
                    state="Submitted" if r["completed"] else "Draft",
                    action=click,
                )
                for r in rows
            ]
            item = next(r for r in rows if not r["completed"])

            def stable(k, script, *args, **kw):
                if k == "draft_list":
                    return listing
                if k == "opened":
                    return True
                self.assertEqual(args[0], route + item["visit"])
                return {
                    "value": dict(
                        patient=record["patient"],
                        day=record["started"][:10],
                        draft_encounter_time=record["started"][11:] + ":00",
                        draft_encounter_comment="\n".join(note(item)),
                    )[k]
                }

            desk.stable = stable
            self.assertEqual(list(desk.reference()), [dict(action=click), dict(record=record)])
            listing[:] = [dict(r, visit=None, state="") for r in listing]
            with self.assertRaisesRegex(marley.shared._Diagnostic, "visible_pick"):
                list(desk.reference())

    def test_time_and_multiline_contract(self):
        self.assertEqual(marley._visible_clock("1:02 PM"), "13:02")
        for item in ["01:02:01", "24:00", "00:15 PM", "01:00 appended"]:
            with self.assertRaises(marley.shared._Diagnostic):
                marley._visible_clock(item)
        with self.assertRaises(marley.shared._Diagnostic):
            marley._note("\n".join(note(ev.events(1)[0]) + ["Other: out of scope"]))
