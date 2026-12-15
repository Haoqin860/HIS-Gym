"""Unsigned GNU Health drafts. Only visible doctor controls drive actions."""

from __future__ import annotations

import json
import re
import time

from pilot.runner import EpisodeError

from . import clinic_gnuhealth as clinic
from . import clinic_gnuhealth_data as data
from . import clinic_gnuhealth_ui as ui
from . import draft_events as events
from . import visit_gnuhealth as visit
from .common import fingerprint, require

VERSION, BASIS, START, ROLE, TASKS = events.VERSION, events.BASIS, events.START, events.ROLE, events.TASKS
COLUMNS = ("chief_complaint", "present_illness", "evaluation_summary", "directions")


def seed(profile):
    # The sole inserted rows come from the standard, collision-checked clinic
    # fixture. Enrich only those rows, inside its transaction before sealing it.
    sql = data.seed(profile)
    marker = "DELETE FROM ir_session;"
    require(sql.count(marker) == 1 and sql.count(data._LOCK) == 1, "draft_gnu_seed_version")
    text = []
    for r in events.events(profile):
        parts = [
            heading + ": " + r["text"][key]
            for heading, key in zip(events.HEADINGS, events.PARTS, strict=True)
        ]
        fields = [r["visit"], r["stamp"], r["edited"], *parts]
        text.append("(" + ",".join(map(data.literal, fields)) + ")")
    extra = f"""
    UPDATE gnuhealth_patient_evaluation AS v SET
        evaluation_start=CAST(n.started AS timestamp)-interval '8 hours',
        write_date=CAST(n.edited AS timestamp)-interval '8 hours',
        signed_by=CASE WHEN v.state='done' THEN v.healthprof END,
        chief_complaint=n.complaint,present_illness=n.history,evaluation_summary=n.exam,directions=n.plan_text
    FROM (VALUES {",".join(text)}) AS n(code,started,edited,complaint,history,exam,plan_text)
    WHERE v.code=n.code AND v.code IN (SELECT visit FROM encounters);
    """
    return sql.replace(marker, extra + marker)


def _witness(profile, raw, notes):
    require(type(notes) is list and len(notes) == len(raw["visits"]) == 6, "draft_gnu_cardinality")
    indexed = {r["visit"]: r for r in notes}
    patients = {m["code"]: (m["id"], m["pid"], m["puid"], m["dob"]) for m in raw["masters"]}
    require(len(patients) == len(raw["masters"]) == 2 and len(indexed) == 6, "draft_gnu_identity")
    rows = visit._project(raw)
    for r, v in zip(rows, raw["visits"], strict=True):
        require(
            v["valid"] is True
            and v["patient"] == v["puid"]
            and patients.get(v["patient"]) == (v["party"], v["pid"], v["patient"], v["dob"]),
            "draft_gnu_registration",
        )
        note = indexed[v["visit"]]
        require(note["integrity"] is True, "draft_gnu_signoff")
        r["edited"] = note["edited"]
        r["text"] = {}
        for key, heading, col in zip(events.PARTS, events.HEADINGS, COLUMNS, strict=True):
            value = note[col]
            require(type(value) is str and value.startswith(heading + ": "), "draft_gnu_section")
            r["text"][key] = value[len(heading) + 2 :]
    digest = events.witness(profile, rows)
    return digest


def _extract(record, display, locale):
    ui.observe(record, display, locale, data.VITAL)
    for _, text in display:
        for k, title in zip(events.PARTS, events.HEADINGS, strict=True):
            prefix = title + ": "
            if text.startswith(prefix):
                content = text[len(prefix) :]
                if not content or record.setdefault(k, content) != content:
                    raise EpisodeError("draft_gnu_conflicting_section")


# Ignore controls with text outside the visible area. Never recover clipped
# text by looking at attributes, screen state, client caches or SQL records.
_VIEW = ui._VIEW.replace(
    "if (!visible(el) || el.closest('.filter-box')",
    "if (!visible(el) || (el.matches('input,textarea') && el.scrollHeight>el.clientHeight+2) || el.closest('.filter-box')",
)
require(_VIEW != ui._VIEW, "draft_gnu_view_version")


class Desk(ui.Desk):
    def probe(self, mode, name=None):
        return self.gui.script(_VIEW, mode, self.prefix, name)

    def draft(self, perform, target):
        reports = ui.wait(lambda: self.probe("rows"), "draft_queue")
        codes = {r["visit"] for r in reports}
        if (
            len(reports) != 6
            or len(codes) != 6
            or target not in codes
            or not all(r.get("person") for r in reports)
        ):
            raise EpisodeError("draft_gnu_queue")
        # Navigate from the visible twin identities to the associated visits.
        # COUNT supports observing unfinished visits. No clinical value is
        # inferred from the task or from the list of known note phrases.
        linked = self._related(perform, reports, data.COUNT, None, target)
        if len(linked) != 1 or linked[0]["visit"] != target:
            raise EpisodeError("draft_gnu_link")
        record = linked[0]
        for r in reports:
            if r["visit"] == target:
                _extract(record, r["display"], self.locale)
        if not self.probe("opened"):
            related = ui.wait(lambda: self.probe("related"), "draft_related")
            same = [r for r in related if r["visit"] == target]
            if len(same) != 1:
                raise EpisodeError("draft_gnu_target")
            _extract(record, same[0]["display"], self.locale)
            if [r["visit"] for r in related if r["selected"]] != [target]:
                perform(same[0]["click"])
                ui.wait(
                    lambda: [r["visit"] for r in self.probe("related") or [] if r["selected"]] == [target],
                    "draft_selection",
                )
            self._switch(perform)
        ui.wait(lambda: self.probe("opened"), "draft_open")
        needed = ("patient", "done", "day", "time", *events.PARTS)
        for turn in range(13):
            time.sleep(0.25)
            view = self.probe("form")
            if view["visits"] and view["visits"] != [target]:
                raise EpisodeError("draft_gnu_wrong_form")
            _extract(record, view["display"], self.locale)
            missing = [k for k in needed if k not in record]
            if not missing:
                if record["done"] is not False:
                    raise EpisodeError("draft_gnu_not_open")
                return dict(
                    visit=record["visit"],
                    patient=record["patient"],
                    started=record["day"] + " " + record["time"],
                    status="draft",
                    plan_proves_execution=False,
                    **{k: record[k] for k in events.PARTS},
                )
            if turn > 1 and view.get("move"):
                perform(view["move"])
                perform({"type": "scroll", "dx": 0, "dy": 220 if turn < 7 else -220})
        raise EpisodeError("draft_gnu_missing_" + "_".join(missing))


class Reader(clinic.Reader):
    roles = (ROLE,)

    def __init__(self, root, work, task, profile):
        q = events.query(task, profile)
        super().__init__(root, work, data.LINK, profile)
        require(self.prefix == q["prefix"] and clinic.ROLE == ROLE, "draft_gnu_context")
        self.task, self.target = task, q["target"]

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def _seed(self):
        # Retain the base collision tests verbatim through the same private
        # service. The extra fields have no additional native business keys.
        rows = data.inputs(self.profile)
        codes = ",".join(data.literal(r["patient"]) for r in rows)
        teams = ",".join(data.literal(r["department"]) for r in rows)
        require(
            self._sql(f"""SELECT NOT EXISTS(SELECT 1 FROM party_party
                WHERE name='{self.name}' OR code IN ({codes}) OR ref IN ({codes})),
            NOT EXISTS(SELECT 1 FROM gnuhealth_patient_evaluation WHERE code LIKE '{self.prefix}%'),
            NOT EXISTS(SELECT 1 FROM gnuhealth_specialty WHERE name IN ({teams})
                OR code IN (SELECT 'GS'||right(x,5) FROM unnest(ARRAY[{teams}]) x)),
            EXISTS(SELECT 1 FROM gnuhealth_healthprofessional)""")
            == "t|t|t|t",
            "draft_gnu_overlap",
        )
        self._sql(seed(self.profile))

    def _records(self):
        raw = json.loads(self._sql(data.projection(self.prefix, self.day, self.name)))
        notes = json.loads(
            self._sql(f"""SELECT json_agg(t ORDER BY t.visit) FROM (
          SELECT code AS visit,chief_complaint,present_illness,evaluation_summary,directions,
            to_char(write_date+interval '8 hours','YYYY-MM-DD HH24:MI') AS edited,
            (evaluation_start=date_trunc('minute',evaluation_start)
             AND write_date=evaluation_start+interval '90 minutes'
             AND ((state='done' AND signed_by=healthprof AND evaluation_endtime IS NOT NULL)
                 OR (state='in_progress' AND signed_by IS NULL AND evaluation_endtime IS NULL))) AS integrity
          FROM gnuhealth_patient_evaluation WHERE code LIKE '{self.prefix}%') t""")
        )
        self._event = _witness(self.profile, raw, notes)
        self._queue = fingerprint(sorted(r["visit"] for r in raw["visits"]))
        raw["notes"] = notes
        # A second, target-specific join reconstructs the answer, separate
        # from the full-queue witness and from the visible-text parser.
        require(re.fullmatch("EV[A-F0-9]{8}", self.target), "draft_gnu_query")
        result = json.loads(
            self._sql(f"""SELECT json_build_object(
          'visit',e.code,'patient',a.ref,
          'started',to_char(e.evaluation_start+interval '8 hours','YYYY-MM-DD HH24:MI'),
          'complaint',substr(e.chief_complaint,10),'history',substr(e.present_illness,10),
          'exam',substr(e.evaluation_summary,7),'plan',substr(e.directions,7),
          'status','draft','plan_proves_execution',false)
          FROM gnuhealth_patient_evaluation e JOIN gnuhealth_patient p ON p.id=e.patient
          JOIN party_party a ON p.party=a.id
          WHERE e.code='{self.target}' AND e.state='in_progress'
            AND e.signed_by IS NULL AND e.evaluation_endtime IS NULL""")
        )
        return result, raw

    def enter(self):
        super().enter()
        self.desk = Desk(self.gui, self.prefix, self.date_format)
        queue = self.desk.probe("rows")
        require(queue and fingerprint(sorted(r["visit"] for r in queue)) == self._queue, "draft_gnu_handoff")

    def reference(self, perform):
        require(self.screen is not None, "draft_gnu_start")
        return self.desk.draft(perform, self.target)

    def verify(self):
        result = super().verify()
        return dict(result, events_sha256=self._event)
