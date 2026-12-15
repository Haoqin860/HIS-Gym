"""Completion-day variants on the original GNU Health laboratory station.

Keep the original actor, read-only sandbox, keyboard path, and lab queue.
Only the disposable report data and the specific date question differ.
"""

import hashlib
import json
import os
import re
import time
from pathlib import Path

from pilot.runner import EpisodeError

from . import completion_events as events
from . import lab_gnuhealth as lab
from .common import fingerprint, require

ui, base, gh = lab.ui, lab.base, lab.gh
VERSION, TASKS, ROLE, BASIS, START = events.VERSION, events.TASKS, events.ROLE, events.BASIS, events.START
RESULT, LEDGER = TASKS


def _specimens(profile):
    return [
        dict(
            report=x["report"],
            patient=x["patient"],
            test=x["test"],
            specimen=x["specimen"],
            request=x["requested"] + " 09:00:00",
            analysis=x["analysis"] + " 12:00:00",
            finished=x["completion"] + (" 00:00:00" if x["completion"] != x["analysis"] else " 12:15:00")
            if x["completion"]
            else None,
            result=x["value"] + " " + x["unit"] if x["value"] else None,
            state=x["state"],
        )
        for x in events.events(profile)
    ]


def _seed(profile):
    # Match f83ed22's native lab text storage and lab directory product binding.
    # No task answers or policy values are accepted at this setup boundary.
    rows = _specimens(profile)
    values = ",".join("(" + ",".join(map(lab._literal, r.values())) + ")" for r in rows)
    return f"""BEGIN;
    CREATE TEMP TABLE specimens(report text,patient text,test text,specimen text,
       request timestamp,analysis timestamp,finished timestamp,result text,state text) ON COMMIT DROP;
    INSERT INTO specimens VALUES {values};
    INSERT INTO party_party(code,ref,name,is_patient,is_person,active,gender,dob)
       SELECT patient,patient,'Case Twin',TRUE,TRUE,TRUE,'f',DATE '1985-04-11'
       FROM (SELECT DISTINCT patient FROM specimens) p ORDER BY patient;
    INSERT INTO gnuhealth_patient(party,active)
       SELECT id,TRUE FROM party_party WHERE code IN (SELECT patient FROM specimens) ORDER BY code;
    WITH service AS (SELECT product_id FROM gnuhealth_lab_test_type
        WHERE active AND product_id IS NOT NULL ORDER BY id LIMIT 1)
    INSERT INTO gnuhealth_lab_test_type(name,code,active,category,product_id,report_style)
       SELECT t.test,'QA' || right(t.test,4),TRUE,'others',s.product_id,'tbl_h_r_u_nr'
       FROM (SELECT DISTINCT test FROM specimens) t CROSS JOIN service s ORDER BY t.test;
    INSERT INTO gnuhealth_lab(name,test,patient,source_type,date_requested,date_analysis,
                             state,done_by,done_date,specimen_type,results)
       SELECT q.report,d.id,p.id,'patient',q.request-interval '8 hours',q.analysis-interval '8 hours',
          q.state,CASE WHEN q.state='done' THEN (SELECT min(id) FROM gnuhealth_healthprofessional) END,
          q.finished-interval '8 hours',
          q.specimen,q.result
       FROM specimens q JOIN gnuhealth_lab_test_type d ON d.name=q.test AND d.active
       JOIN party_party a ON a.code=q.patient JOIN gnuhealth_patient p ON p.party=a.id
       ORDER BY q.report;
    DELETE FROM ir_session;
    UPDATE res_user SET password_hash=NULL,password_reset=NULL,password_reset_expire=NULL;
    UPDATE ir_model_access a SET perm_create=FALSE,perm_write=FALSE,perm_delete=FALSE
       FROM ir_model m WHERE m.id=a.model AND m.model !~ '^(ir|res)[.]';
    {base._LOCK}
    COMMIT;"""


def _audit(rows, profile):
    specs = {x["report"]: x for x in _specimens(profile)}
    require(
        type(rows) is list and len(rows) == 6 and {r["report"] for r in rows} == specs.keys(),
        "completion_report_set",
    )
    observed = []
    for r in rows:
        s = specs[r["report"]]
        require(
            {k: r[k] for k in s} == s
            and r["puid"] == r["patient"]
            and r["valid"] is True
            and r["person"] == "Case Twin"
            and r["source"] == "patient",
            "completion_binding",
        )
        if r["state"] == "done":
            values = re.fullmatch(r"(\d+\.\d\d) (AU/mL|AU/L)", r["result"])
            require(values and r["request"] < r["analysis"] < r["finished"], "completion_order")
            value, unit = values.groups()
        else:
            require(r["state"] == "draft" and r["result"] is r["finished"] is None, "completion_draft")
            value = unit = None
        observed.append(
            dict(
                report=r["report"],
                patient=r["patient"],
                test=r["test"],
                specimen=r["specimen"],
                state=r["state"],
                value=value,
                unit=unit,
                requested=r["request"][:10],
                analysis=r["analysis"][:10],
                completion=r["finished"][:10] if r["finished"] else None,
            )
        )
    for key, attr, count in (("id", "report", 6), ("pid", "patient", 2), ("tid", "test", 2)):
        require(
            all(type(r[key]) is int and r[key] > 0 for r in rows)
            and len({r[key] for r in rows}) == len({(r[key], r[attr]) for r in rows}) == count,
            "completion_links",
        )
    return events.witness(profile, observed)


def _observe(row, display, locale):
    # Pass only non-date fields through the shared laboratory parser.
    values = []
    for label, raw in display:
        value = ui._day(" ".join(raw.split()), locale)
        if not value:
            values.append((label, raw))
        elif re.fullmatch(r"\s*Finished on\s*:?\s*", label, re.I):
            require(row.setdefault("date", value) == value, "completion_date_ambiguous")
    ui._observe(row, values, locale)


class Desk(ui.Desk):
    def probe(self, mode):
        value = super().probe(mode)
        if value and mode == "rows":
            # A date in the tree is an analysis date. Require the details
            # screen on every completed report, even an out-of-window one.
            for record in value:
                record["display"] = [
                    (k, v) for k, v in record["display"] if not re.search(r"analysis|analy[sz]ed", k, re.I)
                ]
        return value

    def _details(self, perform, row, target, day):
        self._switch(perform)
        ui._wait(lambda: self.probe("opened"), "completion_open")
        tried = set()
        for turn in range(22):
            time.sleep(0.45)
            view = self._view("form")
            require(view and (not view["reports"] or view["reports"] == [row["report"]]), "completion_form")
            _observe(row, view["display"], self.locale)
            missing = ui._need(row, target, day)
            if not missing:
                return
            if turn < 2:
                continue
            if "patient" in missing and (view.get("link") or view.get("focus")):
                self._linked_key(perform, row, view)
                continue
            if not self._advance(perform, view, tried, 6):
                break
        raise EpisodeError("completion_missing_" + "_".join(ui._need(row, target, day)))


class Reader(lab.Reader):
    def __init__(self, root, work, task, profile):
        super().__init__(root, work, task, profile)
        q = events.query(task, profile)
        self.prefix, self.day, self.target = q["prefix"], events.day(profile).isoformat(), q.get("target")

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def _records(self):
        predicate = (
            f"l.name='{self.target}'"
            if self.task == RESULT
            else f"(l.done_date+interval '8 hours')::date=DATE '{self.day}'"
        )
        rows = json.loads(
            self._sql(f"""SELECT json_agg(q ORDER BY q.report) FROM (
            SELECT l.id,p.id AS pid,d.id AS tid,a.name AS person,l.name AS report,
              a.code AS patient,a.ref AS puid,d.name AS test,l.specimen_type AS specimen,l.results AS result,
              l.state,l.source_type AS source,(d.active AND a.is_person AND a.is_patient AND
              a.active AND p.active AND ((l.state='done' AND hp.id IS NOT NULL AND l.done_date IS NOT NULL)
                OR (l.state='draft' AND l.done_by IS NULL AND l.done_date IS NULL))) AS valid,
              to_char(l.date_analysis+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS analysis,
              to_char(l.date_requested+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS request,
              to_char(l.done_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS finished,
              (l.state='done' AND l.source_type='patient' AND {predicate}) AS included
            FROM gnuhealth_lab l JOIN gnuhealth_patient p ON p.id=l.patient
            JOIN party_party a ON a.id=p.party JOIN gnuhealth_lab_test_type d ON d.id=l.test
            LEFT JOIN gnuhealth_healthprofessional hp ON l.done_by=hp.id
            WHERE l.name LIKE '{self.prefix}%') q""")
        )
        self._witness = _audit(rows, self.profile)
        require(
            self._sql(f"SELECT count(*) FROM gnuhealth_lab WHERE name LIKE '{self.prefix}%'") == "6",
            "completion_scope",
        )
        selected = [r for r in rows if r["included"] is True]
        if self.task == RESULT:
            require(len(selected) == 1 and selected[0]["report"] == self.target, "completion_target")
            r = selected[0]
            value, unit = r["result"].split()
            answer = dict(
                report=r["report"],
                patient=r["patient"],
                test=r["test"],
                date=r["finished"][:10],
                specimen=r["specimen"],
                value=value,
                unit=unit,
            )
        else:
            answer = lab._gold(LEDGER, self.day, selected)
        return answer, rows

    def reset(self):
        self.close()
        stage = "runtime"
        try:
            require(hashlib.sha256(Path(gh.__file__).read_bytes()).hexdigest() == base._PILOT, "lab_pilot")
            runtime = gh._cached_runtime(self.root)
            self.driver, self.browser = gh._browser_runtime(self.root)
            stage = "scratch"
            require(
                not any(self.work.iterdir()) and len(os.fsencode(self.service / ".s.PGSQL.5432")) < 108,
                "lab_scratch",
            )
            self.work_mode = self.work.stat().st_mode & 0o777
            self.work.chmod(0o711)
            self.service.mkdir(mode=0o700)
            self.owns_service = True
            self._assign(self.service)
            self.log = open(os.devnull, "wb")
            stage = "cold_restore"
            self._restore()
            stage = "actor"
            self.users["lab"] = self._actor()
            self.date_format = (
                self._sql(f"""SELECT l.date FROM res_user u JOIN ir_lang l
                ON l.id=u.language WHERE u.id={self.users["lab"]}""")
                or "%m/%d/%Y"
            )
            stage = "seed"
            rows = _specimens(self.profile)
            codes = ",".join(lab._literal(r["patient"]) for r in rows)
            tests = ",".join(lab._literal(r["test"]) for r in rows)
            require(
                self._sql(f"""SELECT NOT EXISTS(SELECT 1 FROM party_party WHERE code IN ({codes}) OR ref IN ({codes})),
               NOT EXISTS(SELECT 1 FROM gnuhealth_lab WHERE name LIKE '{self.prefix}%'),
               NOT EXISTS(SELECT 1 FROM gnuhealth_lab_test_type WHERE name IN ({tests})),
               EXISTS(SELECT 1 FROM gnuhealth_healthprofessional)""")
                == "t|t|t|t",
                "lab_overlap",
            )
            self._sql(_seed(self.profile))
            stage = "binding"
            _, rows = self._records()
            self.tables = self._scope()
            require(lab._TABLES <= set(self.tables) and self._readonly(), "lab_read_scope")
            stage = "snapshot"
            self.baseline = self._snapshot()
            files = (
                Path(__file__),
                Path(lab.__file__),
                Path(events.__file__),
                lab._SERVER,
                Path(ui.__file__),
                Path(base.__file__),
            )
            self.initial = fingerprint(
                [
                    VERSION,
                    self.site,
                    self.pin,
                    self.task,
                    self.profile,
                    self.instruction(),
                    BASIS,
                    rows,
                    self.users["lab"],
                    self.date_format,
                    gh.RUNTIME_KEY,
                    base._PILOT,
                    [hashlib.sha256(f.read_bytes()).hexdigest() for f in files],
                ]
            )
            stage = "tryton"
            self._serve(runtime, rows)
        except Exception:
            self.close()
            raise EpisodeError("completion_" + stage) from None

    def reference(self, perform):
        require(self.screen is not None, "completion_start")
        return Desk(self.gui, self.prefix, self.date_format).read(perform, self.target, self.day)

    def verify(self):
        self._witness = None
        result = super().verify()
        require(self._witness, "completion_sql")
        return dict(result, events_sha256=self._witness)
