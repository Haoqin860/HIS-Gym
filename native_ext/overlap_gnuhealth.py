"""N03 on the native read-only medication list with independent interval SQL."""

import json
import time
from itertools import combinations

from pilot.runner import EpisodeError

from . import overlap_events as events
from . import plan_gnuhealth as base
from . import plan_gnuhealth_ui as ui
from .common import fingerprint, require

VERSION, ROLE, BASIS, START, TASKS = events.VERSION, events.ROLE, events.BASIS, events.START, events.TASKS
COLUMNS = ("plan", "patient", "medicine", "start", "end", "active", "discontinued")


def seed(p):
    demo = events.plan(p)
    k = demo["query"]["series"]
    values = base.ward._values(
        [
            (
                r["patient"],
                r["plan"],
                r["start"],
                r["end"],
                "true" if r["active"] else "false",
                "true" if r["discontinued"] else "false",
            )
            for r in demo["rows"]
        ]
    )
    return f"""BEGIN;
    INSERT INTO party_party(code,ref,name,is_patient,is_person,active)
      VALUES ('{k}-P1','{k}-P1','Synthetic Pair {k}',TRUE,TRUE,TRUE),
             ('{k}-P2','{k}-P2','Synthetic Pair {k}',TRUE,TRUE,TRUE);
    INSERT INTO gnuhealth_patient(party,active)
        SELECT id,TRUE FROM party_party WHERE code IN ('{k}-P1','{k}-P2') ORDER BY code;
    WITH plans(person,code,lo,hi,flag,stopped) AS (VALUES {values})
    INSERT INTO gnuhealth_patient_medication(patient,medicament,prescription,start_treatment,
      end_treatment,is_active,discontinued,course_completed,notes)
    SELECT p.id,m.id,NULL,q.lo::timestamp-interval '8 hours',q.hi::timestamp-interval '8 hours',
        q.flag::boolean,q.stopped::boolean,FALSE,q.code
    FROM plans q JOIN party_party a ON a.code=q.person JOIN gnuhealth_patient p ON p.party=a.id
    CROSS JOIN (SELECT id FROM gnuhealth_medicament WHERE active AND NOT is_vaccine ORDER BY id LIMIT 1) m
    ORDER BY q.code;
    DELETE FROM ir_session;
    UPDATE res_user SET password_hash=NULL,password_reset=NULL,password_reset_expire=NULL;
    UPDATE ir_model_access a SET perm_create=FALSE,perm_write=FALSE,perm_delete=FALSE
      FROM ir_model m WHERE m.id=a.model AND m.model !~ '^(ir|res)[.]';
    {base.ward.base._LOCK}
    COMMIT;"""


def projection(p, rows):
    tag = events.query(events.OVERLAP, p)
    require(
        type(rows) is list
        and len(rows) == 5
        and len({r["id"] for r in rows}) == 5
        and len({r["pid"] for r in rows}) == len({(r["patient"], r["pid"]) for r in rows}) == 2
        and len({r["drug_id"] for r in rows}) == len({r["medicine"] for r in rows}) == 1
        and all(
            all(type(r[f]) is int and r[f] > 0 for f in ("id", "pid", "drug_id"))
            and r["title"] == tag["title"]
            and r["puid"] == r["patient"]
            and r["canonical"] is True
            and r["unique_product"] is True
            and type(r["medicine"]) is str
            and 0 < len(r["medicine"]) <= 255
            and r["medicine"].isprintable()
            and r["medicine"].strip() == r["medicine"]
            for r in rows
        ),
        "overlap_joins",
    )
    return events.witness(
        p,
        [
            {
                k: r[k]
                for k in ("patient", "plan", "start", "end", "active", "discontinued", "completed", "linked")
            }
            for r in rows
        ],
    )


def observed(rows, patient):
    current = [x for x in rows if x["patient"] == patient and x["active"] and not x["discontinued"]]
    check = len(rows) == len({x["plan"] for x in rows}) == 5 and len({x["patient"] for x in rows}) == 2
    if not check or not current or len({x["medicine"] for x in rows}) != 1:
        raise EpisodeError("overlap_visible_records")
    hits = []
    for a, b in combinations(current, 2):
        start = max(a["start"], b["start"])
        end = min(a["end"], b["end"])
        if start < end:
            hits.append(dict(plans=sorted([a["plan"], b["plan"]]), start=start, end=end))
    answer = dict(patient=patient, medicine=current[0]["medicine"], overlaps=hits)
    return dict(answer=answer, rows=sorted(rows, key=lambda r: r["plan"]))


# Same visible controls as the existing reference, with five rows and the
# new course numbering. No hidden document fields or server model objects.
_VIEW = ui._VIEW.replace("b.rows.length===3", "b.rows.length===5").replace("-M[0-2]", "-M[0-4]")
_FOCUS = ui._FOCUS.replace("HBR[1-6]", "HNO[1-6]")


class Observer:
    def __init__(self, gui):
        self.gui = gui
        self.act = gui.act
        self.click_on = gui.click_on

    def script(self, query, *args):
        return self.gui.script(_VIEW if query == ui._VIEW else _FOCUS if query == ui._FOCUS else query, *args)


class Desk(ui.Desk):
    def __init__(self, gui, series, locale, expected):
        require(expected == 5, "overlap_count")
        super().__init__(Observer(gui), series, locale, expected)

    def read(self, perform, q):
        first = self.key("rows")
        if not first["selected"]:
            perform(first["point"])
            time.sleep(0.3)
        if not self.probe("form"):
            current = self.key("rows")
            if not current["selected"]:
                raise EpisodeError("overlap_selection")
            if action := self.probe("switch"):
                perform(action)
            else:
                perform(current["point"])
                if not self.probe("form"):
                    check = self.key("rows")
                    if check["point"] != current["point"]:
                        raise EpisodeError("overlap_selection_changed")
                    perform(check["point"])
            ui.wait(lambda: self.probe("form"), "open_course")
        records = []
        for i in range(self.expected):
            if i:
                perform(self.key("next"))
                time.sleep(0.45)
            if self.probe("general"):
                perform(self.key("general"))
            old = {r["plan"] for r in records}
            obs = ui.wait(
                lambda: x if (x := self.probe("record")) and x["plan"] not in old else None, "overlap_note"
            )
            for k in ("medicine", "start", "end", "active", "discontinued"):
                if obs.get(k) is None:
                    raise EpisodeError("overlap_visible_" + k)
            obs["start"], obs["end"] = [ui.timestamp(obs[k], self.locale) for k in ("start", "end")]
            obs["patient"] = self.patient(perform)
            if self.key("record")["plan"] != obs["plan"]:
                raise EpisodeError("overlap_return")
            records.append({k: obs[k] for k in COLUMNS})
        return observed(records, q["patient"])


class Reader(base.Reader):
    roles, tasks, desk_class = (ROLE,), TASKS, Desk
    make_rows = staticmethod(lambda p: events.plan(p)["rows"])
    make_scope = staticmethod(lambda p: events.query(events.OVERLAP, p))

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def reference(self, perform):
        require(self.screen is not None, "overlap_session")
        return self.desk.read(perform, self.query)

    def _seed_sql(self):
        return seed(self.profile)

    def fingerprint(self):
        return fingerprint([VERSION, BASIS, super().fingerprint()])

    def _records(self):
        k = self.query["series"]
        target = self.query["patient"]
        rows = json.loads(
            self._sql(f"""SELECT json_agg(r ORDER BY r.plan) FROM (
        SELECT x.id,x.notes AS plan,p.id AS pid,a.code AS patient,a.ref AS puid,a.name AS title,
            x.medicament AS drug_id,t.name AS medicine,
            (x.medicament=(SELECT min(id) FROM gnuhealth_medicament WHERE active AND NOT is_vaccine)) AS canonical,
            (SELECT count(*)=1 FROM gnuhealth_medicament s JOIN product_product z ON z.id=s.product
              JOIN product_template u ON u.id=z.template WHERE s.active AND u.name=t.name) AS unique_product,
            to_char(x.start_treatment+INTERVAL '8 hours','YYYY-MM-DD HH24:MI:SS') AS start,
            to_char(x.end_treatment+INTERVAL '8 hours','YYYY-MM-DD HH24:MI:SS') AS "end",
            x.is_active AS active,x.course_completed AS completed,x.discontinued,x.prescription IS NOT NULL AS linked
        FROM gnuhealth_patient_medication x JOIN gnuhealth_patient p ON p.id=x.patient AND p.active
        JOIN party_party a ON a.id=p.party AND a.active AND a.is_patient
        JOIN gnuhealth_medicament m ON m.id=x.medicament AND m.active AND NOT m.is_vaccine
        JOIN product_product z ON z.id=m.product JOIN product_template t ON t.id=z.template
        WHERE x.notes LIKE '{k}-%' OR a.code LIKE '{k}-%') r""")
        )
        self._witness = projection(self.profile, rows)
        # Compute independently using the registered patient and catalogue key.
        hits = json.loads(
            self._sql(f"""SELECT json_agg(hit) FROM (
            SELECT json_build_array(a.notes,b.notes) AS plans,
              to_char(greatest(a.start_treatment,b.start_treatment)+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS start,
              to_char(least(a.end_treatment,b.end_treatment)+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS "end"
            FROM gnuhealth_patient_medication a
            JOIN gnuhealth_patient_medication b ON a.patient=b.patient AND a.medicament=b.medicament AND a.notes<b.notes
            JOIN gnuhealth_patient p ON a.patient=p.id JOIN party_party q ON p.party=q.id
            WHERE a.is_active AND b.is_active AND NOT a.discontinued AND NOT b.discontinued
            AND q.ref='{target}' AND a.start_treatment<b.end_treatment AND b.start_treatment<a.end_treatment
            ORDER BY a.notes,b.notes) hit""")
        )
        ref = dict(patient=target, medicine=rows[0]["medicine"], overlaps=hits)
        return dict(answer=ref, rows=[{k: r[k] for k in COLUMNS} for r in rows]), rows
