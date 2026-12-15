"""Read the paired device record with the existing GNU Health doctor."""

import json
from datetime import datetime, timedelta
from decimal import Decimal

from . import clinic_gnuhealth as clinic
from . import clinic_gnuhealth_data as data
from . import observation_events as events
from .common import fingerprint, require

VERSION, TASKS, START, ROLE, BASIS = events.VERSION, events.TASKS, events.START, events.ROLE, events.BASIS
SCALE = clinic.SCALE


def _inputs(profile):
    rows = []
    for i, r in enumerate(events.events(profile)):
        utc = datetime.fromisoformat(r["stamp"]) - timedelta(hours=8)
        rows.append(
            dict(
                visit=r["visit"],
                patient=r["patient"],
                name=r["name"],
                dob=r["dob"],
                department="Unit " + events._key(profile, "unit", i % 3),
                stamp=utc.isoformat(" "),
                state="done" if r["completed"] else "in_progress",
                **{k: r[k] for k in data.UNITS},
            )
        )
    require(len({r["department"] for r in rows}) == 3, "observation_teams")
    return rows


def seed(profile):
    sql = data.seed(profile)

    def insertion(rows):
        return (
            "INSERT INTO encounters VALUES "
            + ",".join("(" + ",".join(map(data.literal, r.values())) + ")" for r in rows)
            + ";"
        )

    original = insertion(data.inputs(profile))
    require(
        sql.count(original) == 1
        and sql.count(data._LOCK) == 1
        and data.UNITS == events.UNITS
        and tuple(data.inputs(profile)[0]) == tuple(_inputs(profile)[0]),
        "observation_schema",
    )
    return sql.replace(original, insertion(_inputs(profile)))


def _check(profile, raw):
    q = events.query(events.VITAL, profile)
    rows, masters = raw["visits"], raw["masters"]
    require(len(rows) == 6 and len(masters) == 2, "observation_scope")
    people = {m["code"]: (m["id"], m["pid"], m["puid"], m["dob"]) for m in masters}
    by_key = {r["visit"]: r for r in _inputs(profile)}
    observed = []
    for r in rows:
        stamp = datetime.fromisoformat(r["stamp"]) + timedelta(hours=8)
        done = r["state"] == "done"
        require(
            r["valid"] is True
            and r["state"] in ("done", "in_progress")
            and r["patient"] == r["puid"]
            and people.get(r["patient"]) == (r["party"], r["pid"], r["patient"], r["dob"])
            and r["visit"] in by_key
            and r["department"] == by_key[r["visit"]]["department"]
            and r["included"] is (done and stamp.date().isoformat() == q["day"]),
            "observation_binding",
        )
        o = {k: r[k] for k in ("visit", "patient", "name", "dob", *data.UNITS)}
        if o["temperature"] is not None:
            o["temperature"] = format(Decimal(o["temperature"]).normalize(), "f")
        observed.append(dict(o, stamp=stamp.isoformat(" "), completed=done))
    for key, label, n in (
        ("id", "visit", 6),
        ("pid", "patient", 2),
        ("party", "patient", 2),
        ("sid", "department", 3),
    ):
        require(
            all(type(r[key]) is int and r[key] > 0 for r in rows)
            and len({r[key] for r in rows}) == len({(r[key], r[label]) for r in rows}) == n,
            "observation_distinct",
        )
    witness = events.witness(profile, observed)
    [hit] = [r for r in rows if r["included"] and r["visit"] == q["target"]]
    values = {}
    for k, u in data.UNITS.items():
        if hit[k] is not None:
            value = format(Decimal(hit[k]).normalize(), "f") if k == "temperature" else hit[k]
            values[k] = dict(value=value, unit=u)
    return witness, dict(
        patient_identifier=hit["patient"],
        measurement_time_UTC=hit["stamp"][:16],
        values=values,
        missing=[k for k in data.UNITS if k not in values],
    )


class Reader(clinic.Reader):
    def __init__(self, root, work, task, profile):
        super().__init__(root, work, task, profile)
        q = events.query(task, profile)
        self.prefix, self.target, self.day = q["prefix"], q["target"], q["day"]
        self.name = events.events(profile)[0]["name"]
        require(clinic.role_for(task) == ROLE and task == data.VITAL, "observation_doctor")

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def _seed(self):
        rows = _inputs(self.profile)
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
            "observation_overlap",
        )
        self._sql(seed(self.profile))

    def _records(self):
        raw = json.loads(self._sql(data.projection(self.prefix, self.day, self.name)))
        count = self._sql(f"""SELECT count(*),bool_and(evaluation_start=date_trunc('second',evaluation_start))
                             FROM gnuhealth_patient_evaluation WHERE code LIKE '{self.prefix}%'""")
        require(count == "6|t", "observation_precision")
        self._witness, records = _check(self.profile, raw)
        self._queue = fingerprint(sorted(r["visit"] for r in raw["visits"]))
        return records, raw

    def enter(self):
        super().enter()
        current = self.desk.probe("rows")
        require(
            current and fingerprint(sorted(r["visit"] for r in current)) == self._queue, "observation_handoff"
        )

    def verify(self):
        return dict(super().verify(), events_sha256=self._witness)
