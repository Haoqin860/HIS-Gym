"""Actual bed transfers on the GNU Health nurse's inpatient registration list."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta

from pilot.runner import EpisodeError

from . import movement_events as events
from . import ward_gnuhealth as ward
from . import ward_gnuhealth_ui as ui
from .common import fingerprint, require

VERSION, TASKS, ROLE, BASIS, START = events.VERSION, events.TASKS, events.ROLE, events.BASIS, events.START


def _scope(profile):
    return dict(events.query(events.HISTORY, profile), series=events.series(profile))


def _estimate(profile):
    return (datetime.fromisoformat(_scope(profile)["asof"]) + timedelta(days=3)).isoformat(" ")


def _seed(profile, login, group):
    rows, beds, moves = [], [], []
    for item in events.events(profile):
        spans = item["intervals"]
        for left, right in zip(spans, spans[1:]):
            beds.append((left["bed"], left["ward"], "free"))
            moves.append((item["stay"], left["bed"], right["bed"], right["start"]))
        active = item["state"] == "hospitalized"
        # The expected discharge is never used to end an actual interval.
        estimate = (
            _estimate(profile)
            if active
            else (datetime.fromisoformat(spans[-1]["start"]) + timedelta(minutes=30)).isoformat(" ")
        )
        rows.append(
            dict(
                stay=item["stay"],
                patient=item["patient"],
                title=item["title"],
                state=item["state"],
                admitted=spans[0]["start"],
                estimate=estimate,
                bed=spans[-1]["bed"],
                ward=spans[-1]["ward"],
                status="occupied" if active else "to_clean",
                previous=None,
                moved=None,
            )
        )
    return ward._seed(profile, rows=rows, login=login, group=group, extra_beds=beds, transfers=moves)


def _visible(row, table, locale):
    """Attend to effective time and actual links even if the table is reverse-sorted."""
    if row.get("state") != "active" or not all(row.get(k) for k in ("day", "time", "bed", "stay")):
        raise EpisodeError("history_visible_header")
    stamps = []
    for day, clock, before, after in table:
        parsed = ui._parse([("Hospitalization date", day + " " + clock)], locale)
        if not parsed.get("day") or not parsed.get("time"):
            raise EpisodeError("history_visible_clock")
        stamps.append((parsed["day"] + " " + parsed["time"], before, after))
    start = row["day"] + " " + row["time"]
    spans, changes = [], []
    for at, left, right in sorted(stamps):
        if at <= start or left == right or (changes and changes[-1]["to_bed"] != left):
            raise EpisodeError("history_visible_sequence")
        spans.append(dict(bed=left, start=start, end=at))
        changes.append(dict(event=row["stay"] + "@" + at, at=at, from_bed=left, to_bed=right))
        start = at
    if not changes or changes[-1]["to_bed"] != row["bed"]:
        raise EpisodeError("history_visible_last")
    spans.append(dict(bed=row["bed"], start=start, end=None))
    return dict(stay=row["stay"], intervals=spans, current_bed=row["bed"], events=changes)


class Desk(ui.Desk):
    def timeline(self, perform, stay):
        selected = [
            r for r in ui._wait(lambda: self.probe("stays"), "history_visible_list") if r["key"] == stay
        ]
        if len(selected) != 1:
            raise EpisodeError("history_visible_stay")
        row = dict(stay=stay, **ui._parse(selected[0]["display"], self.locale))
        self._form(perform, stay, "stays")
        seen, scroll, table = set(), 0, None
        for turn in range(14):
            time.sleep(0.35)
            view = self.probe("timeline")
            if view["keys"] and view["keys"] != [stay]:
                raise EpisodeError("history_wrong_form")
            for k, v in ui._parse(view["display"], self.locale).items():
                ui._put(row, k, v)
            if view["history"]:
                time.sleep(0.35)
                if self.probe("timeline")["history"] != view["history"]:
                    continue
                if table and table != view["history"]:
                    raise EpisodeError("history_table_changed")
                table = view["history"]
            missing = [k for k in ("day", "time", "bed", "state") if not row.get(k)]
            if not missing and table:
                return _visible(row, table, self.locale)
            if turn == 0:
                continue
            target = next((t for t in view["tabs"] if t["slot"] not in seen), None)
            if target:
                seen.add(target["slot"])
                perform(target["click"])
            elif view["move"] and scroll < 5:
                perform(view["move"])
                perform(dict(type="scroll", dx=0, dy=320 if scroll < 3 else -320))
                scroll += 1
            else:
                break
        print(
            "GNU_HISTORY_VIEW",
            json.dumps(ui._safe_counts(self.probe("diagnostics")), sort_keys=True),
            flush=True,
        )
        missing += [] if table else ["rows"]
        raise EpisodeError("history_missing_" + "_".join(missing))


def _project(rows, profile):
    """Check the whole registration and transfer graph from native SQL."""
    cohort = []
    ids, tickets = set(), set()
    for r in rows:
        require(r["ok"] is True and r["id"] not in ids and r["patient"] == r["puid"], "history_registration")
        ids.add(r["id"])
        active = r["state"] == "hospitalized"
        require(r["status"] == ("occupied" if active else "to_clean"), "history_status")
        spans = []
        start = r["admitted"]
        previous = None
        for move in r["moves"]:
            require(
                move["ok"] is True
                and move["id"] not in tickets
                and (previous is None or previous == move["src"])
                and start < move["at"],
                "history_transfer",
            )
            tickets.add(move["id"])
            spans.append(dict(bed=move["src"], ward=move["ward"], start=start, end=move["at"]))
            previous, start = move["dst"], move["at"]
        require(previous in {None, r["bed"]}, "history_destination")
        final = dict(bed=r["bed"], ward=r["ward"], start=start)
        if active:
            final["end"] = None
        expected = (
            _estimate(profile)
            if active
            else (datetime.fromisoformat(start) + timedelta(minutes=30)).isoformat(" ")
        )
        require(expected == r["estimate"], "history_estimate")
        cohort.append(
            dict(
                stay=r["stay"],
                patient=r["patient"],
                title=r["title"],
                state=r["state"],
                intervals=spans + [final],
            )
        )
    return events.witness(profile, cohort)


class Reader(ward.Reader):
    roles = (ROLE,)
    tasks = TASKS
    login, group = "bench_read_ward_v1", "Benchmark Inpatient Nursing Reader"
    make_scope, make_rows, desk_class = staticmethod(_scope), staticmethod(events.events), Desk

    def _protected_ids(self, rows):
        return {r["patient"] for r in rows} | {
            span[k] for r in rows for span in r["intervals"] for k in ("bed", "ward")
        }

    def _seed_sql(self):
        return _seed(self.profile, self.login, self.group)

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def fingerprint(self):
        return fingerprint([VERSION, ROLE, BASIS, START, super().fingerprint()])

    def _records(self):
        rows = json.loads(
            self._sql(f"""
          SELECT json_agg(q ORDER BY q.stay) FROM (
            SELECT r.name AS stay,r.id,p.code AS patient,p.ref AS puid,p.name AS title,r.state,
              to_char(r.hospitalization_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS admitted,
              to_char(r.discharge_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS estimate,
              b.state AS status,t.code AS bed,w.name AS ward,
              (r.institution=(SELECT min(id) FROM gnuhealth_institution)
                AND r.admission_type='routine'
                AND date_trunc('second',r.hospitalization_date)=r.hospitalization_date
                AND date_trunc('second',r.discharge_date)=r.discharge_date) AS ok,
              coalesce((SELECT json_agg(a ORDER BY a.at) FROM (
                SELECT m.id,l.code AS src,x.code AS dst,ow.name AS ward,
                  to_char(m.transfer_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS at,
                  (ob.state='free' AND ob.id<>nb.id AND m.transfer_date=date_trunc('second',m.transfer_date)
                    AND l.active AND l.is_bed AND x.active AND x.is_bed) AS ok
                FROM gnuhealth_bed_transfer m
                LEFT JOIN gnuhealth_hospital_bed ob ON ob.id=m.bed_from AND ob.institution=r.institution
                LEFT JOIN gnuhealth_hospital_bed nb ON nb.id=m.bed_to AND nb.institution=r.institution
                LEFT JOIN gnuhealth_hospital_ward ow ON ow.id=ob.ward AND ow.institution=r.institution
                LEFT JOIN product_product l ON l.id=ob.product
                LEFT JOIN product_product x ON x.id=nb.product
                WHERE m.registration=r.id) a),'[]'::json) AS moves
            FROM gnuhealth_inpatient_registration r
            JOIN gnuhealth_patient a ON a.id=r.patient AND a.active
            JOIN party_party p ON p.id=a.party AND p.active AND p.is_patient
            JOIN gnuhealth_hospital_bed b ON b.id=r.bed AND b.institution=r.institution
            JOIN gnuhealth_hospital_ward w ON w.id=b.ward AND w.institution=r.institution
            JOIN product_product t ON t.id=b.product AND t.active AND t.is_bed
            WHERE r.name LIKE '{self.query["series"]}%') q
        """)
        )
        require(
            self._sql(f"""SELECT count(*) FROM gnuhealth_inpatient_registration
                    WHERE name LIKE '{self.query["series"]}%'""")
            == str(len(rows)),
            "history_stay_count",
        )
        self._events_sha256 = _project(rows, self.profile)
        self._scope_sha256 = fingerprint(sorted(r["stay"] for r in rows))
        # A second calculation by windowed effective timestamps. No synthetic
        # answer is fed to it and no assumption about transfer IDs is needed.
        answer = json.loads(
            self._sql(f"""
          WITH stay AS (
            SELECT r.id,r.name,t.code,r.hospitalization_date
            FROM gnuhealth_inpatient_registration r
            JOIN gnuhealth_hospital_bed b ON b.id=r.bed AND b.state='occupied'
            JOIN product_product t ON t.id=b.product
            WHERE r.name='{self.query["stay"]}' AND r.state='hospitalized'
          ), changes AS (
            SELECT l.code AS src,x.code AS dst,
              to_char(m.transfer_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS stamp
            FROM stay s JOIN gnuhealth_bed_transfer m ON m.registration=s.id
            JOIN gnuhealth_hospital_bed ob ON ob.id=m.bed_from JOIN product_product l ON l.id=ob.product
            JOIN gnuhealth_hospital_bed nb ON nb.id=m.bed_to JOIN product_product x ON x.id=nb.product
          ), spans AS (
            SELECT src AS bed,lag(stamp,1,(SELECT to_char(hospitalization_date+interval '8 hours',
              'YYYY-MM-DD HH24:MI:SS') FROM stay)) OVER (ORDER BY stamp) AS opened,stamp AS closed FROM changes
            UNION ALL SELECT code,(SELECT max(stamp) FROM changes),NULL FROM stay
          )
          SELECT json_build_object('stay',name,'current_bed',code,
            'intervals',(SELECT json_agg(json_build_object('bed',bed,'start',opened,'end',closed)
                            ORDER BY opened) FROM spans),
            'events',(SELECT json_agg(json_build_object('event',s.name||'@'||stamp,'at',stamp,
                         'from_bed',src,'to_bed',dst) ORDER BY stamp) FROM changes))
          FROM stay s
        """)
        )
        return answer, rows

    def enter(self):
        super().enter()
        shown = self.desk.probe("stays")
        require(
            shown and fingerprint(sorted(r["key"] for r in shown)) == self._scope_sha256,
            "history_visible_scope",
        )

    def reference(self, perform):
        require(self.screen is not None, "history_login")
        return self.desk.timeline(perform, self.query["stay"])

    def verify(self):
        self._events_sha256 = None
        record = super().verify()
        require(self._events_sha256 is not None, "history_independent_sql")
        return dict(record, events_sha256=self._events_sha256)

    def close(self):
        self._events_sha256 = self._scope_sha256 = None
        super().close()
