"""Full hospital-bed directory joined against the independently read registration roster."""

import json
import time

from . import bedcheck_events as events
from . import bedcheck_observation as visible
from . import paired_gnuhealth as paired
from .common import fingerprint, require

ward = paired.ward
ui = ward.ui
VERSION, ROLE, BASIS, START, TASKS = events.VERSION, events.ROLE, events.BASIS, events.START, events.TASKS


def _validate(profile, rows, register, beds):
    q = events.query(events.BEDS, profile)
    require(register["ward"] == q["ward"] and register["asof"] == q["asof"], "bedcheck_scope")
    stays = paired._projection(rows, events.census.scope(profile))
    require(
        all(
            r["ok"] is True
            and r["state"] in {"free", "occupied", "to_clean"}
            and (r["state"] == "occupied") == bool(r["stay"]) == bool(r["patient"])
            for r in beds
        ),
        "bedcheck_sql_beds",
    )
    refs = [dict(stay=r["stay"], patient=r["patient"]) for r in beds if r["stay"]]
    require(sorted(refs, key=lambda r: r["stay"]) == register["entries"], "bedcheck_sql_register")
    directory = [dict(bed=r["bed"], occupied=r["state"] == "occupied") for r in beds]
    witness = events.witness(profile, dict(stays=stays, beds=directory))
    actual = {r["bed"]: (r["stay"], r["patient"]) for r in stays if r["occupied"] and r["ward"] == q["ward"]}
    require(actual == {r["bed"]: (r["stay"], r["patient"]) for r in beds if r["stay"]}, "bedcheck_sql_links")
    result = [
        dict(bed=r["bed"], occupied=r["state"] == "occupied", stay=r["stay"], patient=r["patient"])
        for r in beds
    ]
    return witness, dict(ward=q["ward"], beds=sorted(result, key=lambda r: r["bed"]), anomalies=[])


class Desk(ui.Desk):
    def read(self, perform, roster, scope):
        source = ui._wait(lambda: self.probe("stays"), "bedcheck_rows")
        rows = []
        for item in source:
            row = dict(stay=item["key"], **ui._parse(item["display"], self.locale))
            if ui._needs(row, True, scope):
                self._read_stay(perform, row, True, scope)
            require(not ui._needs(row, True, scope), "bedcheck_stay")
            rows.append(row)
        active = [r for r in rows if ui._eligible(r, True, scope)]
        self._open(perform, True)
        listed = ui._wait(lambda: self.probe("beds"), "bedcheck_directory")
        inventory = {}
        for item in listed:
            key = item["key"]
            require(key not in inventory, "bedcheck_key")
            attrs = ui._parse(item["display"], self.locale, beds=True)
            if not attrs.get("ward") or (attrs["ward"] == scope["ward"] and "occupancy" not in attrs):
                self._form(perform, key, "beds")
                time.sleep(0.35)
                detail = self.probe("form")
                require(detail and (not detail["bedKeys"] or detail["bedKeys"] == [key]), "bedcheck_detail")
                for k, v in ui._parse(detail["display"], self.locale, beds=True).items():
                    ui._put(attrs, k, v)
                self._switch(perform)
            require(attrs.get("ward"), "bedcheck_ward")
            inventory[key] = attrs
        require(all(r["bed"] in inventory for r in active), "bedcheck_unseen")
        target = [r for r in active if inventory[r["bed"]]["ward"] == scope["ward"]]
        missing = [r for r in target if not r.get("patient")]
        if missing:
            perform(ui._wait(lambda: self.probe("stayTab"), "bedcheck_return"))
            for r in missing:
                self._patient(perform, r)
        items = []
        for key, row in inventory.items():
            if row["ward"] == scope["ward"]:
                require(
                    row.get("occupancy") in {"free", "occupied", "to clean", "needs cleaning"},
                    "bedcheck_state",
                )
                items.append(dict(bed=key, occupied=row["occupancy"] == "occupied"))
        return visible.answer(scope["ward"], items, target)


class Reader(ward.Reader):
    desk_class = Desk

    def __init__(self, root, work, task, profile):
        # Reuse both independent census checks as preconditions, with a second
        # all-beds query that never restricts to an admissions subset.
        super().__init__(root, work, ward.ROSTER, profile)
        self.job = task
        self.query.update(events.query(task, profile))
        require(self.roles == (ROLE,), "bedcheck_role")

    def instruction(self):
        return events.instruction(self.job, self.profile)

    def _protected_ids(self, rows):
        return super()._protected_ids(rows) | {events.extra(self.profile)}

    def _seed_sql(self):
        return ward._seed(self.profile, extra_beds=[(events.extra(self.profile), self.query["ward"], "free")])

    def _records(self):
        register, rows = super()._records()
        count = self._sql(f"""SELECT count(*),bool_and(r.hospitalization_date=date_trunc('second',r.hospitalization_date)
                AND (m.id IS NULL OR m.transfer_date=date_trunc('second',m.transfer_date)))
             FROM gnuhealth_inpatient_registration r LEFT JOIN gnuhealth_bed_transfer m ON m.registration=r.id
             WHERE r.name LIKE '{self.query["series"]}%'""")
        require(count == str(len(rows)) + "|t", "bedcheck_time")
        beds = json.loads(
            self._sql(f"""SELECT json_agg(x ORDER BY x.bed) FROM (
             SELECT t.code AS bed,b.state,r.name AS stay,p.code AS patient,
             (w.institution=b.institution AND w.institution=(SELECT min(id) FROM gnuhealth_institution)
              AND t.is_bed AND t.active AND w.number_of_beds=count(*) OVER ()
              AND (r.id IS NULL OR (r.institution=w.institution AND a.active AND p.active AND p.code=p.ref
                    AND (r.hospitalization_date+interval '8 hours')<=TIMESTAMP '{self.query["asof"]}'))) AS ok
             FROM gnuhealth_hospital_ward w
             JOIN gnuhealth_hospital_bed b ON b.ward=w.id
             LEFT JOIN product_product t ON t.id=b.product
             LEFT JOIN gnuhealth_inpatient_registration r ON r.bed=b.id AND r.state='hospitalized'
             LEFT JOIN gnuhealth_patient a ON a.id=r.patient
             LEFT JOIN party_party p ON p.id=a.party
             WHERE w.name='{self.query["ward"]}') x""")
        )
        self._witness, record = _validate(self.profile, rows, register, beds)
        self._keys = fingerprint(sorted(r["stay"] for r in rows))
        return record, rows

    def enter(self):
        super().enter()
        rows = self.desk.probe("stays")
        require(rows and fingerprint(sorted(r["key"] for r in rows)) == self._keys, "bedcheck_entry")

    def verify(self):
        self._witness = None
        result = super().verify()
        require(self._witness, "bedcheck_sql")
        return dict(result, events_sha256=self._witness)
