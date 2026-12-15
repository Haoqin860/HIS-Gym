"""Read-only template and unit review on a disposable GNU Health restore."""

from __future__ import annotations

import json
import secrets
import shutil
from pathlib import Path

from pilot.runner import EpisodeError

from . import dictionary_events as events
from . import dictionary_gnuhealth_ui as ui
from . import ward_gnuhealth as ward
from .common import fingerprint, require

gh, base = ward.gh, ward.base
VERSION, TASKS, ROLE, BASIS, START = events.VERSION, events.TASKS, events.ROLE, events.BASIS, events.START
_SERVER = Path(__file__).with_name("dictionary_gnuhealth_server.py")
_LOGIN = "bench_lab_directory_v1"
_GROUP = "Benchmark Directory Reader"
# Inherit only the menu root and language of this site's existing lab account.
# Its password and memberships are never copied.
_ORIGIN = "dxqa_" + ROLE


def _scope(p):
    return dict(series=events.prefix(p))


_TABLES = {"gnuhealth_lab_test_type", "gnuhealth_lab_test_units", "gnuhealth_lab_test_critearea"}
_MODELS = "'gnuhealth.lab.test_type','gnuhealth.lab.test.critearea','gnuhealth.lab.test.units'"
_REPORT = "Table with result, unit and normal_range columns"


def _seed(p):
    records = events.events(p)
    entries = ward._values(
        [(x["entry"], x["code"], "yes" if x["enabled"] else "no", x["unit"], x["reference"]) for x in records]
    )
    units = ward._values([(u["unit"], u["label"]) for u in events.units(p)])
    return f"""BEGIN;
        INSERT INTO res_group(name,active) VALUES ('{_GROUP}',TRUE);
        INSERT INTO res_user(name,login,active,menu,language)
          SELECT '{_GROUP}','{_LOGIN}',TRUE,menu,language FROM res_user
          WHERE active AND login='{_ORIGIN}';
        INSERT INTO "res_user-res_group" ("user","group")
          SELECT u.id,g.id FROM res_user u CROSS JOIN res_group g
          WHERE u.login='{_LOGIN}' AND g.name='{_GROUP}';
        INSERT INTO ir_model_access(model,"group",active,perm_read,perm_create,perm_write,perm_delete)
          SELECT m.id,g.id,TRUE,TRUE,FALSE,FALSE,FALSE FROM ir_model m CROSS JOIN res_group g
          WHERE g.name='{_GROUP}' AND m.model IN ({_MODELS});
        DO $$ BEGIN
          IF to_regclass('public."ir_ui_menu-res_group"') IS NOT NULL THEN
            WITH RECURSIVE paths(id,parent) AS (
              SELECT id,parent FROM ir_ui_menu WHERE lower(name) IN ('lab test types','lab test units')
              UNION SELECT m.id,m.parent FROM ir_ui_menu m JOIN paths p ON m.id=p.parent
            )
            INSERT INTO "ir_ui_menu-res_group"(menu,"group")
              SELECT p.id,g.id FROM paths p CROSS JOIN res_group g
              WHERE g.name='{_GROUP}' AND EXISTS
                (SELECT 1 FROM "ir_ui_menu-res_group" x WHERE x.menu=p.id);
          END IF;
        END $$;

        CREATE TEMP TABLE catalog_items(k text,c text,live text,u text,ref text) ON COMMIT DROP;
        INSERT INTO catalog_items VALUES {entries};
        INSERT INTO gnuhealth_lab_test_units(code,name) VALUES {units};
        INSERT INTO gnuhealth_lab_test_type(name,code,active,category,product_id,report_style)
          SELECT k,c,live='yes','others',
            (SELECT product_id FROM gnuhealth_lab_test_type WHERE active ORDER BY id LIMIT 1),
            'tbl_h_r_u_nr' FROM catalog_items ORDER BY k;
        INSERT INTO gnuhealth_lab_test_critearea(test_type_id,units,name,code,normal_range,sequence,excluded)
          SELECT t.id,u.id,'Result',i.c||'-R',i.ref,1,FALSE
          FROM catalog_items i JOIN gnuhealth_lab_test_type t ON t.name=i.k AND t.code=i.c
          JOIN gnuhealth_lab_test_units u ON i.u=u.code ORDER BY i.k;
        {base._LOCK}
        COMMIT;"""


def _gold(q, rows):
    selected = [x for x in rows if x["entry"] in q["entries"]]
    require(sorted(x["entry"] for x in selected) == q["entries"], "directory_target")
    output = []
    for x in selected:
        row = dict(entry=x["entry"], code=x["code"])
        if q["kind"] == "directory":
            require(x["category"] == "others" and x["style"] == "tbl_h_r_u_nr", "directory_type")
            row.update(group="Others", format=_REPORT, enabled=x["enabled"])
        elif q["kind"] == "units":
            row.update(unit=x["unit"], label=x["label"])
        else:
            row.update(field=x["field"].lower(), reference=x["reference"])
        output.append(row)
    return dict(items=output)


class Reader(ward.Reader):
    roles, tasks = (ROLE,), TASKS
    login, group = _LOGIN, _GROUP
    make_scope, make_rows, desk_class = staticmethod(_scope), staticmethod(events.events), ui.Desk

    def instruction(self):
        return events.instruction(self.task, self.profile)

    def _precheck(self):
        p = self.profile
        prefix = events.prefix(p)
        tests = ",".join(ward._literal(x["code"]) for x in events.events(p))
        units = ",".join(ward._literal(x["unit"]) for x in events.units(p))
        flags = self._sql(f"""SELECT
           NOT EXISTS(SELECT 1 FROM res_user WHERE login='{self.login}'),
           NOT EXISTS(SELECT 1 FROM res_group WHERE name='{self.group}'),
           (SELECT count(*) FROM res_user WHERE login='{_ORIGIN}' AND active)=1,
           (SELECT count(*) FROM ir_model WHERE model IN ({_MODELS}))=3,
           EXISTS(SELECT 1 FROM gnuhealth_lab_test_type WHERE active AND product_id IS NOT NULL),
           NOT EXISTS(SELECT 1 FROM gnuhealth_lab_test_type WHERE name LIKE '{prefix}-%' OR code IN ({tests})),
           NOT EXISTS(SELECT 1 FROM gnuhealth_lab_test_units WHERE name LIKE '{prefix}-%' OR code IN ({units}))""")
        require(flags == "|".join(["t"] * 7), "directory_scope_collision")

    def _seed_sql(self):
        return _seed(self.profile)

    def _readonly(self):
        self._dictionary_gate = "role"
        uid = self.users[ROLE]
        return (
            self._sql(f"""WITH actor_grants AS (
            SELECT a.*,m.model AS model_name FROM ir_model_access a JOIN ir_model m ON a.model=m.id
            WHERE a.active AND a."group" IN (SELECT "group" FROM "res_user-res_group" WHERE "user"={uid}))
            SELECT NOT is_called,
             (SELECT count(*)=3 AND count(DISTINCT model_name)=3 AND
                bool_and(model_name IN ({_MODELS}) AND perm_read AND NOT perm_create
                AND NOT perm_write AND NOT perm_delete) FROM actor_grants),
             NOT EXISTS(SELECT 1 FROM ir_model_access a JOIN ir_model m ON a.model=m.id
                  WHERE a.active AND a."group" IS NULL AND m.model IN ({_MODELS})
                  AND (a.perm_create OR a.perm_write OR a.perm_delete))
            FROM s017_attempts""")
            == "t|t|t"
        )

    def _records(self):
        p = self.profile
        prefix = events.prefix(p)
        self._dictionary_gate = "rows"
        rows = json.loads(
            self._sql(f"""SELECT json_agg(x ORDER BY entry) FROM (
            SELECT t.id,t.name AS entry,t.code,t.active AS enabled,t.category,t.report_style AS style,
                   f.id AS field_id,f.name AS field,f.normal_range AS reference,
                   u.id AS unit_id,u.code AS unit,u.name AS label
            FROM gnuhealth_lab_test_type t JOIN gnuhealth_lab_test_critearea f ON f.test_type_id=t.id
            JOIN gnuhealth_lab_test_units u ON f.units=u.id
            WHERE t.name LIKE '{prefix}-%' AND t.product_id IS NOT NULL AND t.category='others'
               AND t.report_style='tbl_h_r_u_nr' AND f.name='Result' AND f.code=t.code||'-R'
               AND f.sequence=1 AND NOT f.excluded AND f.gnuhealth_lab_id IS NULL
        )x""")
        )
        self._dictionary_gate = "fields"
        require(
            len(rows) == len({r["id"] for r in rows}) == len({r["field_id"] for r in rows}) == 4
            and self._sql(f"""SELECT count(*) FROM gnuhealth_lab_test_type t
                LEFT JOIN gnuhealth_lab_test_critearea f ON f.test_type_id=t.id
                WHERE t.name LIKE '{prefix}-%'""")
            == "4",
            "directory_integrity",
        )
        units = json.loads(
            self._sql(f"""SELECT json_agg(x ORDER BY unit) FROM (
            SELECT code AS unit,name AS label FROM gnuhealth_lab_test_units
            WHERE name LIKE '{prefix}-%')x""")
        )
        templates = [{k: r[k] for k in ("entry", "code", "enabled", "unit", "reference")} for r in rows]
        self._dictionary_gate = "cohort"
        self._witness = events.witness(p, templates, units)
        self._dictionary_gate = "scope"
        return _gold(events.query(self.task, p), rows), rows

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
                cohort=[r["id"] for r in rows if r["enabled"]],
                database=gh.DB,
            )
        ).encode()
        env = self.env | {
            "LD_LIBRARY_PATH": str(runtime / "lib"),
            "PYTHONPATH": str(runtime / "site-packages"),
        }
        self.app = self._start([gh.HOST_PYTHON, "-BS", station, config, port, self.audit], data=data, env=env)
        self.port = gh._wait(lambda: self._web_port(port), "dictionary_wsgi", 100)

    def reset(self):
        self._dictionary_gate = None
        try:
            super().reset()
        except EpisodeError as exc:
            if str(exc) == "ward_binding" and self._dictionary_gate:
                raise EpisodeError("dictionary_binding_" + self._dictionary_gate) from None
            raise
        require(_TABLES <= set(self.tables), "dictionary_guard")
        self.initial = fingerprint([self.initial, VERSION, BASIS, self._witness])

    def _session(self):
        log = self.audit.read_text().splitlines()
        require(
            log and set(log) <= {"login", "actor_change", "cohort", "dictionary_read", "mutation"},
            "dictionary_receipts",
        )
        role = (
            self.role == ROLE
            and log[0] == "login"
            and log.count("login") == 1
            and "actor_change" not in log
            and "cohort" in log
            and "dictionary_read" in log
            and self._actor() == self.users[ROLE]
            and self._sql("SELECT count(*) FROM ir_session") == str(int(self.old_sessions) + 1)
        )
        return role, "mutation" not in log

    def reference(self, perform):
        require(self.screen is not None, "dictionary_no_session")
        return self.desk.read(perform, events.query(self.task, self.profile))

    def verify(self):
        self._witness = None
        result = super().verify()
        require(self._witness, "dictionary_independent_sql")
        return dict(result, events_sha256=self._witness)
