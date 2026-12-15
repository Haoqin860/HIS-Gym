"""Sao inpatient readback. Only displayed labels and controls drive the reference."""

import json
import re
import time

from pilot.runner import EpisodeError

from . import admissioncheck_events as events
from . import ward_gnuhealth as ward
from . import ward_gnuhealth_ui as ui
from .common import fingerprint, require

VERSION, BASIS, ROLE, TASKS = events.VERSION, events.BASIS, events.ROLE, events.TASKS
START = events.START


def visible(display, locale):
    row = ui._parse(display, locale)
    for label, value in display:
        if re.fullmatch("admission( type| route)?|type of admission|type", label.lower().strip(" :")):
            source = value.strip().lower()
            if source in (*events.ROUTES, "routine", "maternity"):
                ui._put(row, "source", source)
    return row


class Desk(ui.Desk):
    def registration(self, perform, stay):
        shown = ui._wait(lambda: self.probe("stays"), "readmit_visible_list")
        targets = [r for r in shown if r["key"] == stay]
        require(len(targets) == 1, "readmit_ambiguous_stay")
        row = dict(stay=stay, **visible(targets[0]["display"], self.locale))
        # Verify the selected number in the visible list even if a form
        # does not repeat it. No ward or patient is inferred from that key.
        if not all(k in row for k in ("source", "state", "bed")):
            self._form(perform, stay, "stays")
            tabs = set()
            for turn in range(10):
                time.sleep(0.35)
                frame = self.probe("form")
                if frame["keys"] and frame["keys"] != [stay]:
                    raise EpisodeError("readmit_wrong_stay")
                for k, v in visible(frame["display"], self.locale).items():
                    ui._put(row, k, v)
                if all(k in row for k in ("source", "state", "bed")):
                    break
                tab = next((t for t in frame["tabs"] if t["slot"] not in tabs), None)
                if turn == 0:
                    continue
                if tab:
                    tabs.add(tab["slot"])
                    perform(tab["click"])
                elif frame["move"] and turn <= 6:
                    perform(frame["move"])
                    perform(dict(type="scroll", dx=0, dy=300))
                else:
                    break
            self._switch(perform)
        for k in ("state", "bed", "source"):
            if not row.get(k):
                raise EpisodeError("readmit_missing_" + k)
        if not row.get("patient"):
            self._patient(perform, row)
        require(row.get("patient") and row["state"] == "active", "readmit_not_current")
        self._open(perform, True)

        def directory():
            results = [r for r in self.probe("beds") or [] if r["key"] == row["bed"]]
            return results[0] if len(results) == 1 else None

        bed = ui._parse(ui._wait(directory, "readmit_missing_bed")["display"], self.locale, beds=True)
        if "ward" not in bed or "occupancy" not in bed:
            self._form(perform, row["bed"], "beds")
            time.sleep(0.4)
            frame = self.probe("form")
            require(not frame["bedKeys"] or frame["bedKeys"] == [row["bed"]], "readmit_bed_form")
            for k, v in ui._parse(frame["display"], self.locale, beds=True).items():
                ui._put(bed, k, v)
        require(bed.get("ward") and bed.get("occupancy") == "occupied", "readmit_bed_directory")
        return dict(
            stay=stay,
            patient=row["patient"],
            source=row["source"],
            state="hospitalized",
            bed=row["bed"],
            ward=bed["ward"],
        )


def seed(p, login, group):
    rows = events.events(p)
    raw = ward._seed(p, rows=rows, login=login, group=group)
    needle = "(SELECT min(id) FROM gnuhealth_institution),'routine',"
    require(raw.count(needle) == 1, "readmit_recipe")
    routes = " ".join(f"WHEN {ward._literal(r['stay'])} THEN {ward._literal(r['source'])}" for r in rows)
    return raw.replace(needle, "(SELECT min(id) FROM gnuhealth_institution),CASE s.stay " + routes + " END,")


class Reader(ward.Reader):
    roles = (ROLE,)
    tasks = TASKS
    login, group = "bench_read_ward_v1", "Benchmark Inpatient Nursing Reader"
    make_scope = staticmethod(lambda p: events.query(events.REG, p))
    make_rows = staticmethod(events.events)
    desk_class = Desk

    def _seed_sql(self):
        return seed(self.profile, self.login, self.group)

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def fingerprint(self):
        return fingerprint([VERSION, ROLE, BASIS, START, super().fingerprint()])

    def enter(self):
        super().enter()
        shown = self.desk.probe("stays")
        require(
            shown and fingerprint(sorted(r["key"] for r in shown)) == self._scope_sha256,
            "readmit_visible_scope",
        )

    def reference(self, perform):
        require(self.screen is not None, "readmit_session")
        return self.desk.registration(perform, self.query["stay"])

    def verify(self):
        self._events_sha256 = None
        record = super().verify()
        require(self._events_sha256 is not None, "readmit_projection")
        return dict(record, events_sha256=self._events_sha256)

    def _records(self):
        series = self.query["series"]
        stay = self.query["stay"]
        # Keep every registration and every transfer from the selected series.
        # Unlinked rows fail the witness. No appointment or planned discharge
        # is ever used to derive the current ward.
        data = json.loads(
            self._sql(f"""
          SELECT json_agg(q ORDER BY q.stay) FROM (
          SELECT r.id,r.patient AS pid,r.name AS stay,p.code AS patient,p.name AS title,
            r.admission_type AS source,r.state,t.code AS bed,w.name AS ward,b.state AS status,
            to_char(r.hospitalization_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS admitted,
            to_char(r.discharge_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS estimate,
            src.code AS previous,CASE WHEN m.id IS NULL THEN w.name ELSE old.name END AS original,
            to_char(m.transfer_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS moved,
            (r.institution=(SELECT min(id) FROM gnuhealth_institution)
            AND p.ref=p.code AND p.is_patient AND p.active AND a.active AND t.active AND t.is_bed
            AND date_trunc('second',r.hospitalization_date)=r.hospitalization_date
            AND date_trunc('second',r.discharge_date)=r.discharge_date
            AND (m.id IS NULL OR (ob.state='free' AND src.active AND src.is_bed AND m.bed_to=b.id
            AND m.bed_from<>b.id AND m.transfer_date>r.hospitalization_date
            AND date_trunc('second',m.transfer_date)=m.transfer_date))) AS ok
          FROM gnuhealth_inpatient_registration r
          LEFT JOIN gnuhealth_patient a ON a.id=r.patient
          LEFT JOIN party_party p ON p.id=a.party
          LEFT JOIN gnuhealth_bed_transfer m ON m.registration=r.id
          LEFT JOIN gnuhealth_hospital_bed b ON b.id=r.bed AND b.institution=r.institution
          LEFT JOIN gnuhealth_hospital_ward w ON w.id=b.ward AND w.institution=r.institution
          LEFT JOIN product_product t ON t.id=b.product
          LEFT JOIN gnuhealth_hospital_bed ob ON ob.id=m.bed_from AND ob.institution=r.institution
          LEFT JOIN gnuhealth_hospital_ward old ON old.id=ob.ward AND old.institution=r.institution
          LEFT JOIN product_product src ON src.id=ob.product
          WHERE r.name LIKE '{series}%') q
        """)
        )
        self._events_sha256 = projection(self.profile, data)
        self._scope_sha256 = fingerprint(sorted(r["stay"] for r in data))
        matches = json.loads(
            self._sql(f"""
          SELECT json_agg(v) FROM (
          SELECT r.name AS stay,p.ref AS patient,r.admission_type AS source,r.state,w.name AS ward,t.code AS bed
          FROM gnuhealth_inpatient_registration r
          JOIN gnuhealth_patient a ON a.id=r.patient
          JOIN party_party p ON p.id=a.party
          JOIN gnuhealth_hospital_bed b ON b.id=r.bed AND b.state='occupied'
          JOIN gnuhealth_hospital_ward w ON w.id=b.ward
          JOIN product_product t ON t.id=b.product
          WHERE r.name='{stay}' AND r.state='hospitalized'
            AND NOT EXISTS (SELECT 1 FROM gnuhealth_inpatient_registration other
             WHERE other.id<>r.id AND other.state='hospitalized' AND
                (other.bed=r.bed OR other.patient=r.patient))) v
        """)
        )
        require(matches and len(matches) == 1, "readmit_ambiguous_current")
        return matches[0], data


def projection(profile, rows):
    require(
        type(rows) is list
        and rows
        and all(
            r.get("ok") is True
            and type(r.get("id")) is int
            and r["id"] > 0
            and type(r.get("pid")) is int
            and r["pid"] > 0
            for r in rows
        ),
        "readmit_history",
    )
    require(
        len({r["id"] for r in rows}) == len(rows)
        and len({r["pid"] for r in rows}) == len({(r["pid"], r["patient"]) for r in rows}) == 4,
        "readmit_links",
    )
    return events.witness(
        profile, [{k: v for k, v in r.items() if k not in ("id", "pid", "ok")} for r in rows]
    )
