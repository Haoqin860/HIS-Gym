"""N05 on an isolated restore, served to the existing read-only doctor."""

from __future__ import annotations

import json
import secrets
import shutil

from . import household_events as events
from . import household_gnuhealth_ui as ui
from . import plan_gnuhealth as base
from .common import fingerprint, require

VERSION, ROLE, TASKS = events.VERSION, events.ROLE, events.TASKS
BASIS, START = events.BASIS, events.START
ward, gh = base.ward, base.gh
_SERVER = base._SERVER
_MODELS = "('gnuhealth.patient','party.party','gnuhealth.du','gnuhealth.healthprofessional')"
_TABLES = {"gnuhealth_patient", "party_party", "gnuhealth_du", "gnuhealth_healthprofessional"}


def seed(profile):
    # Synthetic analogue of the historical three-person, two-DU fixture.
    # No GP label, household membership or patient code is encoded in the title.
    plan = events.plan(profile)
    rows = plan["rows"]
    values = ward._values([(r["patient"], r["title"], r["unit"]) for r in rows])
    home = plan["query"]["unit"]
    (neighbor,) = [r["unit"] for r in rows if r["unit"] != home]
    (doctor,) = [r["patient"] for r in rows if r["assigned"]]
    codes = ",".join(ward._literal(r["patient"]) for r in rows)
    return f"""BEGIN;
    INSERT INTO gnuhealth_du(name,address_street)
    VALUES ('{home}', 'Synthetic Unit A'), ('{neighbor}', 'Synthetic Unit A, next door');
    INSERT INTO party_party(code,ref,name,is_person,is_patient,active,du)
    SELECT t.k,t.k,t.label,TRUE,TRUE,TRUE,d.id FROM (VALUES {values}) AS t(k,label,unit)
        JOIN gnuhealth_du d ON d.name=t.unit;
    INSERT INTO gnuhealth_patient(party,active,primary_care_doctor)
    SELECT a.id,TRUE,
      CASE WHEN a.code='{doctor}' THEN (SELECT min(id) FROM gnuhealth_healthprofessional) END
    FROM party_party a WHERE a.code IN ({codes});
    DELETE FROM ir_session;
    UPDATE res_user SET password_hash=NULL,password_reset=NULL,password_reset_expire=NULL;
    UPDATE ir_model_access a SET perm_create=FALSE,perm_write=FALSE,perm_delete=FALSE
      FROM ir_model m WHERE m.id=a.model AND m.model !~ '^(ir|res)[.]';
    {ward.base._LOCK}
    COMMIT;"""


def projection(p, rows):
    require(type(rows) is list and len(rows) == 3, "household_population")
    for k in ("id", "pid"):
        require(
            all(type(r[k]) is int and r[k] > 0 for r in rows) and len({r[k] for r in rows}) == 3,
            "household_identity",
        )
    for row in rows:
        require(
            row["valid"] is True and row["code"] == row["patient"] and row["linked"] is True,
            "household_binding",
        )
        require(
            row["address"]
            == (
                "Synthetic Unit A"
                if row["unit"] == events.query(events.TASK, p)["unit"]
                else "Synthetic Unit A, next door"
            ),
            "household_address",
        )
    return events.witness(p, [{k: r[k] for k in ("patient", "title", "unit", "assigned")} for r in rows])


class Reader(base.Reader):
    roles, tasks, desk_class = (ROLE,), TASKS, ui.Desk
    make_rows = staticmethod(lambda p: events.plan(p)["rows"])
    make_scope = staticmethod(lambda p: events.query(events.TASK, p))

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def _precheck(self):
        p = events.plan(self.profile)
        require(p["site"] == self.site, "household_site")
        series = self.query["series"]
        units = ",".join(map(ward._literal, sorted({r["unit"] for r in p["rows"]})))
        require(
            self._sql(f"""SELECT NOT EXISTS(SELECT 1 FROM party_party
            WHERE name ILIKE '%{series}%' OR code ILIKE '%{series}%' OR ref ILIKE '%{series}%'),
            NOT EXISTS(SELECT 1 FROM gnuhealth_du WHERE name IN ({units})),
            EXISTS(SELECT 1 FROM gnuhealth_healthprofessional g JOIN party_party x ON g.party=x.id
             WHERE g.id=(SELECT min(id) FROM gnuhealth_healthprofessional) AND x.active AND btrim(x.name)<>'')""")
            == "t|t|t",
            "household_preconditions",
        )

    def _seed_sql(self):
        return seed(self.profile)

    def _records(self):
        s = self.query["series"]
        units = ",".join(map(ward._literal, sorted({r["unit"] for r in self.make_rows(self.profile)})))
        rows = json.loads(
            self._sql(f"""SELECT json_agg(x ORDER BY patient) FROM (
        SELECT p.id,a.id AS pid,a.ref AS patient,a.code,a.name AS title,d.name AS unit,
          d.address_street AS address,
          (p.active AND a.active AND a.is_person AND a.is_patient) AS valid,
          p.primary_care_doctor IS NOT NULL AS assigned,
          (p.primary_care_doctor IS NULL OR (g.id=(SELECT min(id) FROM gnuhealth_healthprofessional)
           AND gp.active AND btrim(gp.name)<>'')) AS linked
        FROM party_party a LEFT JOIN gnuhealth_patient p ON p.party=a.id
        LEFT JOIN gnuhealth_du d ON d.id=a.du
        LEFT JOIN gnuhealth_healthprofessional g ON g.id=p.primary_care_doctor
        LEFT JOIN party_party gp ON gp.id=g.party
        WHERE a.name ILIKE '%{s}%' OR a.code ILIKE '%{s}%' OR a.ref ILIKE '%{s}%' OR d.name IN ({units})) x""")
        )
        self._witness = projection(self.profile, rows)
        unit = self.query["unit"]
        # Independent selection by native foreign keys. Neither the synthetic
        # series nor any GUI-selected IDs restrict this answer query.
        answer = json.loads(
            self._sql(f"""SELECT json_build_object('unit',d.name,
          'members',json_agg(a.ref ORDER BY a.ref),
          'unassigned',json_agg(a.ref ORDER BY a.ref) FILTER(WHERE p.primary_care_doctor IS NULL))
          FROM gnuhealth_du d JOIN party_party a ON a.du=d.id
          JOIN gnuhealth_patient p ON p.party=a.id
          WHERE d.name='{unit}' AND a.active AND a.is_person AND a.is_patient AND p.active
          GROUP BY d.id,d.name""")
        )
        return answer, rows

    def reset(self):
        ward.Reader.reset(self)
        require(
            _TABLES <= set(self.tables) and self._sql("SELECT count(*) FROM ir_session") == "0",
            "household_scope",
        )
        self.initial = fingerprint([self.initial, VERSION, BASIS, self._witness])

    def reference(self, perform):
        require(self.screen is not None, "household_session")
        return self.desk.read(perform, self.query)

    def verify(self):
        self._witness = None
        result = ward.Reader.verify(self)
        require(self._witness, "household_sql")
        return dict(result, events_sha256=self._witness)

    def _readonly(self):
        return (
            self._sql(f"""SELECT NOT is_called,
          NOT EXISTS(SELECT 1 FROM ir_model_access a JOIN ir_model m ON m.id=a.model
            WHERE a.active AND m.model !~ '^(ir|res)[.]'
            AND (a.perm_create OR a.perm_write OR a.perm_delete)),
          (SELECT count(*)=4 FROM ir_model m WHERE m.model IN {_MODELS} AND (
            NOT EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active)
            OR EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active AND a.perm_read
              AND (a."group" IS NULL OR a."group" IN (
                SELECT "group" FROM "res_user-res_group" WHERE "user"={self.users[ROLE]})))))
          FROM s017_attempts""")
            == "t|t|t"
        )

    def _serve(self, runtime, rows):
        config = self.service / "trytond.conf"
        config.write_text(
            f"[database]\nuri=postgresql:///\npath={self.service}\nlist=False\n"
            f"[web]\nroot={runtime / 'sao'}\n[bus]\nallow_subscribe=False\n"
        )
        station = self.service / "station.py"
        shutil.copyfile(_SERVER, station)
        for path in (config, station):
            path.chmod(0o400)
            self._assign(path)
        port = self.service / "port"
        secret = self.secrets[ROLE] = secrets.token_urlsafe(30)
        data = json.dumps(
            dict(
                login=self.login,
                password=secret,
                uid=self.users[ROLE],
                model="gnuhealth.patient",
                cohort=sorted({r["id"] for r in rows}),
                database=gh.DB,
            )
        ).encode()
        env = self.env | {
            "LD_LIBRARY_PATH": str(runtime / "lib"),
            "PYTHONPATH": str(runtime / "site-packages"),
        }
        self.app = self._start([gh.HOST_PYTHON, "-BS", station, config, port, self.audit], data=data, env=env)
        self.port = gh._wait(lambda: self._web_port(port), "household_wsgi", 100)
