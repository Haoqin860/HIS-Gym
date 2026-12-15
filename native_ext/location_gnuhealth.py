"""Restore a pinned five-site nursing directory into an ephemeral SQL and Sao session."""

from __future__ import annotations

import json
import secrets
import shutil
from pathlib import Path

from pilot.runner import EpisodeError

from . import location_events as e
from . import location_gnuhealth_ui as ui
from . import ward_gnuhealth as ward
from .common import fingerprint, require

gh, base = ward.gh, ward.base
VERSION, TASKS, ROLE, BASIS, START = e.VERSION, e.TASKS, e.ROLE, e.BASIS, e.START
_SERVER = Path(__file__).with_name("location_gnuhealth_server.py")
_LOGIN = "bench_nurse_directory_v1"
_GROUP = "Benchmark Nursing Directory Reader"
_MODELS = (
    "'gnuhealth.hospital.ward','gnuhealth.hospital.unit','gnuhealth.hospital.bed','gnuhealth.institution'"
)
_ROOT = {e.WARD: "gnuhealth.hospital.ward", e.UNIT: "gnuhealth.hospital.unit"}
_TABLES = {
    "gnuhealth_institution",
    "gnuhealth_hospital_ward",
    "gnuhealth_hospital_unit",
    "gnuhealth_hospital_bed",
    "product_template",
    "product_product",
}
# Unexpanded private study SQL. The original application grants are unchanged.
_ORIGINAL = """-- Seed an isolated copy before any role session. Never change existing users' grants.
BEGIN;
INSERT INTO res_group(name,active) VALUES ('@GROUP@',TRUE);
INSERT INTO res_user(name,login,active,menu,language)
 SELECT '@GROUP@','@LOGIN@',TRUE,menu,language FROM res_user WHERE login='dxqa_front' AND active;
INSERT INTO "res_user-res_group" ("user","group")
 SELECT u.id,g.id FROM res_user u CROSS JOIN res_group g
 WHERE u.login='@LOGIN@' AND g.name='@GROUP@';
INSERT INTO ir_model_access(model,"group",active,perm_read,perm_create,perm_write,perm_delete)
 SELECT m.id,g.id,TRUE,TRUE,FALSE,FALSE,FALSE FROM ir_model m CROSS JOIN res_group g
 WHERE g.name='@GROUP@' AND m.model IN ('gnuhealth.institution','gnuhealth.hospital.ward','gnuhealth.hospital.unit','gnuhealth.hospital.bed');

-- Two organizations share ward and unit display names. Only local membership
-- disambiguates them. The second ward in each is a reverse-index distractor.
INSERT INTO party_party(code,name,is_person,is_institution,active)
 VALUES ('@P@PA','North @P@',FALSE,TRUE,TRUE),('@P@PB','South @P@',FALSE,TRUE,TRUE);
INSERT INTO gnuhealth_institution(code,party,institution_type,public_level)
 SELECT '@P@' || right(code,1),id,'hospital','public'
 FROM party_party WHERE code IN ('@P@PA','@P@PB') ORDER BY code;
INSERT INTO gnuhealth_hospital_unit(name,code,institution)
 SELECT '@P@Care ' || q.n,'@P@' || CASE WHEN i.code='@P@A' THEN '@LEFT@' ELSE '@RIGHT@' END || q.n,i.id
 FROM gnuhealth_institution i CROSS JOIN (VALUES ('1'),('2')) q(n)
 WHERE i.code IN ('@P@A','@P@B') ORDER BY i.code,q.n;
INSERT INTO gnuhealth_hospital_ward(name,institution,unit,gender,state,number_of_beds)
 SELECT '@P@Ward ' || right(u.code,1),u.institution,u.id,'unisex','beds_available',2
 FROM gnuhealth_hospital_unit u WHERE u.code LIKE '@P@%' ORDER BY u.id;
CREATE TEMP TABLE places ON COMMIT DROP AS
 SELECT w.id AS ward,w.institution,u.code || '-' || q.n AS service,
        '@P@' || right(u.code,1) || '0' || q.n AS label,
        CASE WHEN q.n='1' THEN 'free' WHEN right(u.code,1)='1'
             THEN 'to_clean' ELSE 'na' END AS state
 FROM gnuhealth_hospital_ward w JOIN gnuhealth_hospital_unit u ON w.unit=u.id
 CROSS JOIN (VALUES ('1'),('2')) q(n) WHERE u.code LIKE '@P@%';
INSERT INTO product_template(name,code,default_uom,type,active)
 SELECT label,service,(SELECT min(id) FROM product_uom WHERE active),'service',TRUE
 FROM places ORDER BY service;
INSERT INTO product_product(template,code,is_bed,active)
 SELECT id,code,TRUE,TRUE FROM product_template WHERE code LIKE '@P@%' ORDER BY code;
INSERT INTO gnuhealth_hospital_bed(product,institution,ward,bed_type,state)
 SELECT p.id,q.institution,q.ward,'gatch',q.state FROM places q
 JOIN product_product p ON p.code=q.service AND p.active AND p.is_bed ORDER BY q.service;
COMMIT;
"""


def _seed(p):
    k = e.prefix(p)
    left, right = ("DQ", "RL") if e.SITES[p][1] in (1, 4, 5) else ("RL", "DQ")
    template = _ORIGINAL
    for key, value in {"P": k, "LOGIN": _LOGIN, "GROUP": _GROUP, "LEFT": left, "RIGHT": right}.items():
        template = template.replace("@" + key + "@", value)
    require("@" not in template and template.endswith("COMMIT;\n"), "location_sql")
    return template.removesuffix("COMMIT;\n") + base._LOCK + "\nCOMMIT;\n"


def _evidence(p, task, rows, reverse):
    # Derive all keys from the restore. No native sequence value is assumed.
    keys = ("institution", "ward_id", "unit_id", "bed_id", "product_id")
    fields = {"campus", "party", "ward", "unit", "unit_code", "bed", "service", "state"}
    require(
        type(rows) is list
        and len(rows) == 8
        and all(
            type(r) is dict
            and set(r) == fields | set(keys)
            and all(type(r[k]) is int and r[k] > 0 for k in keys)
            for r in rows
        ),
        "location_scope",
    )
    for key, desc, n in zip(
        keys, ("campus", "ward", "unit_code", "service", "service"), (2, 4, 4, 8, 8), strict=True
    ):
        require(
            len({r[key] for r in rows}) == n and len({(r[key], r[desc], r["campus"]) for r in rows}) == n,
            "location_relationship",
        )
    normalized = [{k: r[k] for k in fields} for r in rows]
    stamp = e.witness(p, normalized)
    q = e.query(task, p)
    field = "ward" if task == e.WARD else "unit"
    found = [r for r in rows if r["party"] == q["org"] and r[field] == q["label"]]
    require(
        len(found) == 2 and found[0]["state"] == "free" and found[1]["state"] != "free", "location_adjacent"
    )
    anchor = found[1]
    org = anchor["institution"]
    siblings = {r["ward_id"]: r["ward"] for r in rows if r["institution"] == org}
    require(
        type(reverse) is list
        and len(reverse) == len(siblings) == 2
        and all(
            type(r) is dict
            and r.keys() == {"ward_id", "ward"}
            and type(r["ward_id"]) is int
            and r["ward_id"] > 0
            for r in reverse
        )
        and {r["ward_id"]: r["ward"] for r in reverse} == siblings,
        "location_reverse_membership",
    )
    answer = dict(institution=org, campus=anchor["campus"])
    if task == e.WARD:
        [match] = [r for r in reverse if r["ward"] == anchor["ward"]]
        answer.update(ward_id=anchor["ward_id"], reverse_ward_id=match["ward_id"])
    else:
        answer.update(unit_code=anchor["unit_code"], unit_id=anchor["unit_id"])
    return answer, stamp


class Reader(ward.Reader):
    roles, tasks = (ROLE,), TASKS
    login, group = _LOGIN, _GROUP

    def __init__(self, root, work, task, profile):
        self.make_scope = lambda p: e.query(task, p)
        self.make_rows = lambda p: range(4)
        super().__init__(root, work, task, profile)
        require(self.site == e.plan(profile)["site"], "location_site")

    def desk_class(self, gui, series, locale, expected):
        return ui.Desk(gui, series, locale, expected, kind=self.query["kind"])

    def instruction(self):
        return e.instruction(self.task, self.profile)

    def _precheck(self):
        k = e.prefix(self.profile)
        check = self._sql(f"""SELECT
          NOT EXISTS(SELECT 1 FROM party_party WHERE code LIKE '{k}%'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_institution WHERE code LIKE '{k}%'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_hospital_unit WHERE code LIKE '{k}%' OR name LIKE '{k}%'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_hospital_ward WHERE name LIKE '{k}%'),
          NOT EXISTS(SELECT 1 FROM product_product WHERE code LIKE '{k}%'),
          NOT EXISTS(SELECT 1 FROM product_template WHERE code LIKE '{k}%' OR name LIKE '{k}%'),
          NOT EXISTS(SELECT 1 FROM res_user WHERE login='{_LOGIN}'),
          NOT EXISTS(SELECT 1 FROM res_group WHERE name='{_GROUP}'),
          (SELECT count(*) FROM res_user WHERE active AND login='dxqa_front')=1,
          (SELECT count(*) FROM ir_model WHERE model IN ({_MODELS}))=4,
          EXISTS(SELECT 1 FROM product_uom WHERE active)""")
        require(check == "|".join(["t"] * 11), "location_collision")

    def _seed_sql(self):
        return _seed(self.profile)

    def _readonly(self):
        self._location_gate = "rights"
        uid = self.users[ROLE]
        return (
            self._sql(f"""WITH rights AS (
           SELECT a.*,m.model AS subject FROM ir_model_access a JOIN ir_model m ON a.model=m.id
           WHERE a.active AND a."group"=(SELECT "group" FROM "res_user-res_group"
             WHERE "user"={uid}))
           SELECT NOT is_called,
             (SELECT count(*)=4 AND count(DISTINCT subject)=4 AND
               bool_and(subject IN ({_MODELS}) AND perm_read AND
                 NOT perm_create AND NOT perm_write AND NOT perm_delete) FROM rights),
             NOT EXISTS(SELECT 1 FROM ir_model_access a JOIN ir_model m ON m.id=a.model
               WHERE a.active AND a."group" IS NULL AND m.model IN ({_MODELS})
               AND (a.perm_create OR a.perm_write OR a.perm_delete))
           FROM s017_attempts""")
            == "t|t|t"
        )

    def _records(self):
        k = e.prefix(self.profile)
        self._location_gate = "read"
        rows = json.loads(
            self._sql(f"""SELECT json_agg(z ORDER BY z.campus,z.unit_code,z.service)
          FROM (SELECT i.id institution,i.code campus,a.name party,u.id unit_id,u.name unit,u.code unit_code,
                  w.id ward_id,w.name ward,b.id bed_id,t.name bed,x.id product_id,x.code service,b.state
               FROM gnuhealth_institution i JOIN party_party a ON a.id=i.party AND a.active AND a.is_institution
               JOIN gnuhealth_hospital_unit u ON u.institution=i.id
               JOIN gnuhealth_hospital_ward w ON w.unit=u.id AND w.institution=i.id
               JOIN gnuhealth_hospital_bed b ON b.ward=w.id AND b.institution=i.id
               JOIN product_product x ON x.id=b.product AND x.active AND x.is_bed
               JOIN product_template t ON t.id=x.template AND t.active AND t.type='service' AND t.code=x.code
               WHERE i.code LIKE '{k}%') z""")
        )
        self._location_gate = "count"
        counts = self._sql(f"""SELECT
            (SELECT count(*) FROM gnuhealth_institution WHERE code LIKE '{k}%'),
            (SELECT count(*) FROM gnuhealth_hospital_ward WHERE name LIKE '{k}%'),
            (SELECT count(*) FROM gnuhealth_hospital_unit WHERE name LIKE '{k}%' OR code LIKE '{k}%'),
            (SELECT count(*) FROM product_product WHERE code LIKE '{k}%'),
            (SELECT count(*) FROM product_template WHERE code LIKE '{k}%' OR name LIKE '{k}%')""")
        require(counts == "2|4|4|8|8", "location_counts")
        self._location_gate = "reverse"
        reverse = json.loads(
            self._sql(f"""SELECT json_agg(z ORDER BY z.ward_id)
          FROM (SELECT w.id ward_id,w.name ward FROM gnuhealth_hospital_ward w
          WHERE w.institution IN (SELECT i.id FROM gnuhealth_institution i
            JOIN party_party a ON a.id=i.party WHERE a.name={ward._literal(self.query["org"])})) z""")
        )
        self._location_gate = "projection"
        answer, self._witness = _evidence(self.profile, self.task, rows, reverse)
        return answer, rows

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
                model=_ROOT[self.task],
                cohort=sorted({r["ward_id" if self.task == e.WARD else "unit_id"] for r in rows}),
                database=gh.DB,
            )
        ).encode()
        env = self.env | {
            "LD_LIBRARY_PATH": str(runtime / "lib"),
            "PYTHONPATH": str(runtime / "site-packages"),
        }
        self.app = self._start([gh.HOST_PYTHON, "-BS", station, config, port, self.audit], data=data, env=env)
        self.port = gh._wait(lambda: self._web_port(port), "location_wsgi", 100)

    def reset(self):
        self._location_gate = None
        try:
            super().reset()
        except EpisodeError as exc:
            if str(exc) == "ward_binding" and self._location_gate:
                raise EpisodeError("location_binding_" + self._location_gate) from None
            raise
        require(_TABLES <= set(self.tables), "location_guard")
        self.initial = fingerprint([self.initial, VERSION, BASIS, self._witness])

    def _list_diagnostics(self):
        # After a failed GUI setup only. These counts do not drive navigation.
        try:
            uid = int(self.users[ROLE])
            bits = self._sql(f"""WITH RECURSIVE path AS (
              SELECT id, parent, lower(name) AS label FROM ir_ui_menu
                WHERE lower(name) IN ('wards','units','institutions')
              UNION
              SELECT m.id, m.parent, p.label FROM ir_ui_menu m JOIN path p ON p.parent=m.id
            ), blocked AS (
              SELECT label,
                 EXISTS (SELECT 1 FROM "ir_ui_menu-res_group" g WHERE g.menu=p.id)
                 AND NOT EXISTS (SELECT 1 FROM "ir_ui_menu-res_group" g
                    JOIN "res_user-res_group" u ON u."group"=g."group"
                    WHERE g.menu=p.id AND u."user"={uid}) AS restricted
              FROM path p
            )
            SELECT EXISTS (SELECT 1 FROM blocked WHERE label='wards'),
                   EXISTS (SELECT 1 FROM blocked WHERE label='units'),
                   EXISTS (SELECT 1 FROM blocked WHERE label='institutions'),
                   EXISTS (SELECT 1 FROM blocked WHERE restricted AND label='wards'),
                   EXISTS (SELECT 1 FROM blocked WHERE restricted AND label='units'),
                   EXISTS (SELECT 1 FROM blocked WHERE restricted AND label='institutions')""").split("|")
            flags = (
                "ward",
                "unit",
                "institution",
                "ward_restricted",
                "unit_restricted",
                "institution_restricted",
            )
            summary = (
                dict(zip(flags, (i == "t" for i in bits), strict=True)) if set(bits) <= {"f", "t"} else {}
            )
        except Exception:
            summary = {}
        print("GNU_DIRECTORY_MENU", json.dumps(summary, sort_keys=True), flush=True)

    def _session(self):
        log = self.audit.read_text().splitlines()
        require(
            log and set(log) <= {"login", "actor_change", "cohort", "location_read", "mutation"},
            "location_receipts",
        )
        role = (
            self.role == ROLE
            and log[0] == "login"
            and log.count("login") == 1
            and "actor_change" not in log
            and "cohort" in log
            and "location_read" in log
            and self._actor() == self.users[ROLE]
            and self._sql("SELECT count(*) FROM ir_session") == str(int(self.old_sessions) + 1)
        )
        return role, "mutation" not in log

    def reference(self, perform):
        require(self.screen is not None, "location_no_session")
        return self.desk.read(perform, e.query(self.task, self.profile))

    def verify(self):
        self._witness = None
        result = super().verify()
        require(self._witness, "location_independent_sql")
        return dict(result, events_sha256=self._witness)
