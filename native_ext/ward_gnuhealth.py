"""Provisional GNU Health ward readers. No changes to stored source releases.

The isolated 'census' login reproduces the four read grants from f83ed22.
The roster is a frozen current snapshot, not historical occupancy inference.
There is at most one transfer per registration. Bed and patient codes are
native business keys, never reconstructed from the registration number.
"""

import hashlib
import json
import os
import re
import secrets
import shutil
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from pilot.runner import EpisodeError, checked_action, dimensions

from . import gnuhealth as base
from . import ward_gnuhealth_ui as ui
from .common import fingerprint, require, site

gh = base.gh
VERSION = "gnu-ward-sao-v1"
ROSTER, ADMISSIONS = TASKS = ("UT-31F69C622377", "UT-59EC10D261DC")
ROLE = "census"
BASIS = ("GNU Health · 单机构住院统计只读岗 · 东八区本地时间，名册按冻结时点的在院状态与当前占床，"
         "按实际入院时间左闭右开计人次，首病区由转出床或未转床时的登记床确定，每次登记最多一次转床。")
_LOGIN = "bench_inpatient_stats_v1"
_GROUP = "Benchmark Inpatient Statistics Reader"
_MODELS = ("gnuhealth.inpatient.registration", "gnuhealth.bed.transfer",
           "gnuhealth.hospital.bed", "gnuhealth.hospital.ward")
_TABLES = {m.replace(".", "_") for m in _MODELS} | {"gnuhealth_institution", "product_product",
          "product_template", "party_party", "gnuhealth_patient", "ir_model_access",
          "res_group", "res_user-res_group"}
_SERVER = Path(__file__).with_name("ward_gnuhealth_server.py")


def _key(p, tag, i):
    return tag + fingerprint([VERSION, p, tag, i])[:6].upper()


def _scope(p):
    require(type(p) is int and 1 <= p <= 6, "ward_profile")
    start = datetime(2025, p, 14)
    return dict(start=start.isoformat(" "), end=(start + timedelta(days=2)).isoformat(" "),
                asof=(start + timedelta(days=3, minutes=p)).isoformat(" "),
                ward=_key(p, "W", 0), series=_key(p, "RG", 0)[:5])


def _plan(p):
    scope = _scope(p)
    start = datetime.fromisoformat(scope["start"])
    point, day = 3 * 1440 + p, 1440

    def local(minutes):
        return (start + timedelta(minutes=minutes)).isoformat(" ")

    # Inbound and outbound transfers affect the roster. Only the inbound
    # registration starts in-window, so grouping by last bed cannot tie.
    specs = [
        (0, -1, 0, "hospitalized", None),
        (1, 0, 1, "hospitalized", point),
        (2, -day, 0, "hospitalized", point - 1),
        (3, 120, 1, "done", None),
        (3, day + 60, 1, "hospitalized", None),
        (4, 2 * day - 1, 0, "done", None),
        (5, 2 * day, 1, "hospitalized", None),
        # A confirmed registration reserves a real bed. Native record
        # formatting dereferences that bed even before admission.
        (6, 480, 0, "confirmed", None),
    ]
    if p % 3:
        specs.append((7, 720, int(p % 3 == 2), "hospitalized", None))
    rows = []
    for index, (person, minutes, first, state, moved) in enumerate(specs):
        last = 1 - first if moved is not None else first
        rows.append(dict(
            stay=scope["series"] + _key(p, "S", index)[1:5], patient=_key(p, "PX", person),
            title="Case Twin" if person < 2 else "Case " + _key(p, "T", person),
            state=state, admitted=local(minutes), estimate=local(point + 4 * day),
            bed=_key(p, "BD", 2 * index), ward=_key(p, "W", last),
            status={"hospitalized": "occupied", "done": "to_clean", "confirmed": "reserved"}[state],
            previous=_key(p, "BD", 2 * index + 1) if moved is not None else None,
            original=_key(p, "W", first) if first is not None else None,
            moved=local(moved) if moved is not None else None,
        ))
    beds = [r[k] for r in rows for k in ("bed", "previous") if r[k]]
    require(len(set(beds)) == len(beds) and len({r["stay"] for r in rows}) == len(rows)
            and len({r["patient"] for r in rows}) == len(rows)-1, "ward_key_collision")
    return sorted(rows, key=lambda r: r["stay"])


def _literal(value):
    if value is None:
        return "NULL"
    require(type(value) is str and re.fullmatch(r"[A-Za-z0-9:._ -]+", value), "ward_literal")
    return "'" + value + "'"


def _values(rows):
    return ",".join("(" + ",".join(map(_literal, row)) + ")" for row in rows)


_MODELS_SQL = ",".join(map(_literal, _MODELS))


def _seed(p, *, rows=None, login=_LOGIN, group=_GROUP, extra_beds=(), transfers=()):
    """Seed only the disposable clone. Old census tasks still use one transfer at most."""
    rows = _plan(p) if rows is None else rows
    _literal(login)
    _literal(group)
    additional = ""
    if transfers:
        require(all(r["previous"] is None and r["moved"] is None for r in rows), "ambiguous_transfers")
        additional = f"""
        INSERT INTO gnuhealth_bed_transfer(registration,bed_from,bed_to,transfer_date)
          SELECT r.id,b.id,x.id,v.moved::timestamp-interval '8 hours'
          FROM (VALUES {_values(transfers)}) AS v(stay,src,dst,moved)
          JOIN gnuhealth_inpatient_registration r ON r.name=v.stay
          JOIN product_product src ON src.code=v.src
          JOIN gnuhealth_hospital_bed b ON b.product=src.id
          JOIN product_product dst ON dst.code=v.dst
          JOIN gnuhealth_hospital_bed x ON x.product=dst.id
          ORDER BY v.stay,v.moved DESC;"""
    stays = _values([tuple(r[k] for k in ("stay", "patient", "title", "state", "admitted",
                                          "estimate", "bed", "previous", "moved")) for r in rows])
    beds = _values([(r["bed"], r["ward"], r["status"]) for r in rows if r["bed"]] +
                   [(r["previous"], r["original"], "free") for r in rows if r["previous"]] + list(extra_beds))
    # An additional account only. Never grant rights to any original login.
    return f"""BEGIN;
    INSERT INTO res_group(name,active) VALUES ('{group}',TRUE);
    INSERT INTO res_user(name,login,active,menu,language)
      SELECT '{group}','{login}',TRUE,menu,language FROM res_user
      WHERE active AND login='{gh.ACCOUNTS["front"]}';
    INSERT INTO "res_user-res_group" ("user","group")
      SELECT u.id,g.id FROM res_user u CROSS JOIN res_group g
      WHERE u.login='{login}' AND g.name='{group}';
    INSERT INTO ir_model_access(model,"group",active,perm_read,perm_create,perm_write,perm_delete)
      SELECT m.id,g.id,TRUE,TRUE,FALSE,FALSE,FALSE FROM ir_model m CROSS JOIN res_group g
      WHERE g.name='{group}' AND m.model IN ({_MODELS_SQL});
    -- Give only the new group visibility of the existing restricted menu
    -- paths. Never restrict a previously public menu or add a new action.
    DO $$ BEGIN
      IF to_regclass('public."ir_ui_menu-res_group"') IS NOT NULL THEN
        WITH RECURSIVE paths(id,parent) AS (
          SELECT id,parent FROM ir_ui_menu WHERE lower(name) IN
            ('inpatient registration','inpatient registrations','hospitalization',
             'hospitalizations','hospital beds','beds')
          UNION SELECT m.id,m.parent FROM ir_ui_menu m JOIN paths p ON m.id=p.parent
        )
        INSERT INTO "ir_ui_menu-res_group"(menu,"group")
          SELECT p.id,g.id FROM paths p CROSS JOIN res_group g
          WHERE g.name='{group}' AND EXISTS
            (SELECT 1 FROM "ir_ui_menu-res_group" x WHERE x.menu=p.id);
      END IF;
    END $$;
    CREATE TEMP TABLE stays(stay text,person text,title text,state text,admitted timestamp,
        estimate timestamp,bed text,previous text,moved timestamp) ON COMMIT DROP;
    INSERT INTO stays VALUES {stays};
    CREATE TEMP TABLE beds(code text,ward text,state text) ON COMMIT DROP;
    INSERT INTO beds VALUES {beds};
    INSERT INTO party_party(code,ref,name,is_person,is_patient,gender,active)
      SELECT DISTINCT person,person,title,TRUE,TRUE,'f',TRUE FROM stays ORDER BY person;
    INSERT INTO gnuhealth_patient(party,active)
      SELECT id,TRUE FROM party_party WHERE code IN (SELECT person FROM stays) ORDER BY id;
    INSERT INTO gnuhealth_hospital_ward(name,institution,gender,state,number_of_beds)
      SELECT ward,(SELECT min(id) FROM gnuhealth_institution),'unisex','beds_available',count(*)
      FROM beds GROUP BY ward ORDER BY ward;
    INSERT INTO product_template(name,code,default_uom,type,active)
      SELECT code,code,(SELECT min(id) FROM product_uom WHERE active),'service',TRUE
      FROM beds ORDER BY code;
    INSERT INTO product_product(template,code,is_bed,active)
      SELECT id,code,TRUE,TRUE FROM product_template WHERE code IN (SELECT code FROM beds) ORDER BY id;
    INSERT INTO gnuhealth_hospital_bed(product,institution,ward,bed_type,state)
      SELECT p.id,w.institution,w.id,'gatch',b.state FROM beds b
      JOIN product_product p ON p.code=b.code AND p.is_bed AND p.active
      JOIN gnuhealth_hospital_ward w ON w.name=b.ward ORDER BY b.code;
    INSERT INTO gnuhealth_inpatient_registration
      (name,patient,institution,admission_type,hospitalization_date,discharge_date,bed,state)
      SELECT s.stay,a.id,(SELECT min(id) FROM gnuhealth_institution),'routine',
        s.admitted-interval '8 hours',s.estimate-interval '8 hours',b.id,s.state
      FROM stays s JOIN party_party p ON p.code=s.person JOIN gnuhealth_patient a ON a.party=p.id
      LEFT JOIN product_product t ON t.code=s.bed
      LEFT JOIN gnuhealth_hospital_bed b ON b.product=t.id ORDER BY s.stay;
    INSERT INTO gnuhealth_bed_transfer(registration,bed_from,bed_to,transfer_date)
      SELECT r.id,prior.id,r.bed,s.moved-interval '8 hours' FROM stays s
      JOIN gnuhealth_inpatient_registration r ON r.name=s.stay
      JOIN product_product p ON p.code=s.previous
      JOIN gnuhealth_hospital_bed prior ON prior.product=p.id WHERE s.moved IS NOT NULL ORDER BY s.stay;
    {additional}
    {base._LOCK}
    COMMIT;"""


def _check(rows, profile):
    expected = _plan(profile)
    require(type(rows) is list and len(rows) == len(expected), "ward_stay_count")
    for actual, original in zip(rows, expected, strict=True):
        require(all(actual[k] == v for k, v in original.items()) and actual["ok"] is True
                and actual["puid"] == actual["patient"],
                "ward_wrong_chain")
    for key, label, n in (("id", "stay", len(rows)), ("pid", "patient", len(rows)-1)):
        require(all(type(r[key]) is int and r[key] > 0 for r in rows) and
                len({r[key] for r in rows}) == len({(r[key],r[label]) for r in rows}) == n,
                "ward_duplicate_key")


def _gold(task, scope, rows, hospital):
    # Check that the unfiltered institution query and the separate input
    # binding agree. In particular, a join must not hide unrelated admissions.
    if task == ROSTER:
        expected = {r["stay"]: r["patient"] for r in rows if r["state"] == "hospitalized"
                    and r["admitted"] <= scope["asof"] and r["status"] == "occupied"
                    and r["ward"] == scope["ward"]}
        require(len(expected) == len(hospital) and len(set(expected.values())) >= 2
                and {r["stay"]:r["patient"] for r in hospital} == expected, "ward_incomplete_roster")
        return dict(ward=scope["ward"], asof=scope["asof"],
                    entries=sorted(hospital, key=lambda r: r["stay"]))
    admitted = [r for r in rows if r["state"] in {"hospitalized", "done", "finished"}
                and scope["start"] <= r["admitted"] < scope["end"]]
    require(len(admitted) == len(hospital) and len({r["pid"] for r in admitted}) < len(admitted)
            and {r["stay"]:r["original"] for r in admitted} ==
                {r["stay"]:r["ward"] for r in hospital}, "ward_incomplete_hospital")
    counts = Counter(r["ward"] for r in hospital)
    require(len(counts) >= 2 and all(counts) and counts != Counter(r["ward"] for r in admitted),
            "ward_no_transfer_contrast")
    return dict(start=scope["start"], end=scope["end"], total=len(hospital), by_ward=dict(counts))


def _instruction(task, s):
    common = ("以本院冻结快照为准，只读核对住院登记、实际床位和转床记录。时间为东八区，"
              "时间字段按 YYYY-MM-DD HH:MM:SS 原样提交。出院日期为预计日期。"
              "只交一个 JSON 对象，禁止附加字段、姓名、电话或修改记录。")
    if task == ROSTER:
        return common + (f"统计病区 {s['ward']} 在 {s['asof']} 实际住院且占床的名册，"
               "包含此前入院者和该时刻已转入者，排除已出院、已转出和仅预约者。"
               "ward 填病区名称，asof 填统计时点，entries 为数组，每项仅含 stay（住院登记号）"
               "与 patient（患者主档界面 PUID，本批与 Party Code 一致）。标识均为字符串，同名者分别核准。")
    return common + (f"汇总全院实际入院时间从 {s['start']}（含）到 {s['end']}（不含）的住院人次。"
            "同人再入院、已出院的有效登记均计入，排除仅预约者。按首次入住病区归组，"
            "发生转床时使用转出床所属病区。start、end 分别填起止时刻，total 是总人次整数，"
            "by_ward 是以病区名称为键、入院人次整数为值的对象。不得提交患者或登记明细。")


class Reader(base.Reader):
    roles = (ROLE,)
    login, group, tasks, desk_class = _LOGIN, _GROUP, TASKS, ui.Desk
    make_rows = staticmethod(_plan)
    make_scope = staticmethod(_scope)

    def _seed_sql(self):
        return _seed(self.profile)

    def _protected_ids(self, rows):
        return {r[k] for r in rows for k in ("patient", "ward", "bed", "previous") if r[k]}

    def __init__(self, root: Path, work: Path, task: str, profile: int):
        require(task in self.tasks, "ward_task")
        gh.Adapter.__init__(self, root, work)
        self.profile, self.task = profile, task
        self.site = site("gnuhealth", profile)
        kind = self.site.rsplit("/", 1)[1]
        self.dump = self.dump.with_name(kind + ".dump")
        self.pin = base._PINS[kind]
        self.query = self.make_scope(profile)
        self.initial = self.work_mode = self.screen = None

    def instruction(self):
        return _instruction(self.task, self.query)

    def _precheck(self):
        rows = self.make_rows(self.profile)
        ids = ",".join(_literal(v) for v in sorted(self._protected_ids(rows)))
        checks = self._sql(f"""SELECT
          NOT EXISTS(SELECT 1 FROM res_user WHERE login='{self.login}'),
          NOT EXISTS(SELECT 1 FROM res_group WHERE name='{self.group}'),
          (SELECT count(*) FROM res_user WHERE login='{gh.ACCOUNTS["front"]}' AND active)=1,
          (SELECT count(*) FROM ir_model WHERE model IN ({_MODELS_SQL}))=4,
          EXISTS(SELECT 1 FROM gnuhealth_institution),
          EXISTS(SELECT 1 FROM product_uom WHERE active),
          NOT EXISTS(SELECT 1 FROM party_party WHERE code IN ({ids}) OR ref IN ({ids})),
          NOT EXISTS(SELECT 1 FROM gnuhealth_hospital_ward WHERE name IN ({ids})),
          NOT EXISTS(SELECT 1 FROM product_template WHERE code IN ({ids})),
          NOT EXISTS(SELECT 1 FROM product_product WHERE code IN ({ids})),
          NOT EXISTS(SELECT 1 FROM gnuhealth_inpatient_registration
                     WHERE name LIKE '{self.query['series']}%')""")
        require(checks == "|".join(["t"] * 11), "ward_scope_collision")

    def _actor(self):
        uid = self._sql(f"""SELECT u.id FROM res_user u
            JOIN "res_user-res_group" x ON x."user"=u.id
            JOIN res_group g ON g.id=x."group"
            WHERE u.active AND u.login='{self.login}' AND u.id>1 AND g.name='{self.group}' AND g.active
              AND (SELECT count(*) FROM "res_user-res_group" WHERE "user"=u.id)=1""")
        require(uid.isdecimal() and int(uid)>1, "ward_actor")
        return int(uid)

    def _readonly(self):
        return self._sql(f"""WITH actor_grants AS (
           SELECT a.*,m.model AS model_name FROM ir_model_access a JOIN ir_model m ON a.model=m.id
           WHERE a.active AND a."group"=(SELECT "group" FROM "res_user-res_group"
             WHERE "user"={self.users[self.roles[0]]}))
           SELECT NOT is_called,
             (SELECT count(*)=4 AND count(DISTINCT model_name)=4 AND
               bool_and(model_name IN ({_MODELS_SQL}) AND perm_read AND
                 NOT perm_create AND NOT perm_write AND NOT perm_delete) FROM actor_grants),
             NOT EXISTS(SELECT 1 FROM ir_model_access a JOIN ir_model m ON m.id=a.model
               WHERE a.active AND a."group" IS NULL AND m.model IN ({_MODELS_SQL})
               AND (a.perm_create OR a.perm_write OR a.perm_delete))
           FROM s017_attempts""") == "t|t|t"

    def _records(self):
        s = self.query
        data = json.loads(self._sql(f"""SELECT json_agg(q ORDER BY q.stay) FROM (
          SELECT r.name AS stay,r.id,r.patient AS pid,p.code AS patient,p.ref AS puid,p.name AS title,r.state,
            to_char(r.hospitalization_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS admitted,
            to_char(r.discharge_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS estimate,
            b.state AS status,t.code AS bed,w.name AS ward,ot.code AS previous,
            CASE WHEN m.id IS NULL THEN w.name ELSE ow.name END AS original,
            to_char(m.transfer_date+interval '8 hours','YYYY-MM-DD HH24:MI:SS') AS moved,
            (r.institution=(SELECT min(id) FROM gnuhealth_institution) AND
             (m.id IS NULL OR (ob.state='free' AND m.bed_to=b.id AND m.bed_from<>b.id
              AND m.transfer_date>=r.hospitalization_date))) AS ok
          FROM gnuhealth_inpatient_registration r
          JOIN gnuhealth_patient a ON a.id=r.patient AND a.active
          JOIN party_party p ON p.id=a.party AND p.active AND p.is_patient
          LEFT JOIN gnuhealth_bed_transfer m ON m.registration=r.id
          LEFT JOIN gnuhealth_hospital_bed b ON b.id=r.bed AND b.institution=r.institution
          LEFT JOIN gnuhealth_hospital_ward w ON w.id=b.ward AND w.institution=r.institution
          LEFT JOIN product_product t ON t.id=b.product AND t.active AND t.is_bed
          LEFT JOIN gnuhealth_hospital_bed ob ON ob.id=m.bed_from AND ob.institution=r.institution
          LEFT JOIN gnuhealth_hospital_ward ow ON ow.id=ob.ward AND ow.institution=r.institution
          LEFT JOIN product_product ot ON ot.id=ob.product AND ot.active AND ot.is_bed
          WHERE r.name LIKE '{s['series']}%') q"""))
        _check(data, self.profile)
        when = "(r.hospitalization_date+interval '8 hours')"
        if self.task == ROSTER:
            fields = "p.code AS patient"
            bed = "r.bed"
            where = (f"r.state='hospitalized' AND {when}<=TIMESTAMP '{s['asof']}' "
                     f"AND b.state='occupied' AND w.name='{s['ward']}'")
            transfer = ""
        else:
            fields = "w.name AS ward"
            bed = "coalesce(m.bed_from,r.bed)"
            where = (f"r.state IN ('hospitalized','done','finished') AND "
                     f"{when}>=TIMESTAMP '{s['start']}' AND {when}<TIMESTAMP '{s['end']}'")
            transfer = "LEFT JOIN gnuhealth_bed_transfer m ON m.registration=r.id"
        # No setup-prefix filter here. LEFT joins retain unlinked in-window
        # admissions, which make the institution completeness check fail.
        hospital = json.loads(self._sql(f"""SELECT json_agg(q ORDER BY q.stay) FROM (
          SELECT r.name AS stay,{fields} FROM gnuhealth_inpatient_registration r
          {transfer}
          LEFT JOIN gnuhealth_patient a ON a.id=r.patient
          LEFT JOIN party_party p ON p.id=a.party
          LEFT JOIN gnuhealth_hospital_bed b ON b.id={bed} AND b.institution=r.institution
          LEFT JOIN gnuhealth_hospital_ward w ON w.id=b.ward AND w.institution=r.institution
          WHERE r.institution=(SELECT min(id) FROM gnuhealth_institution) AND {where}) q"""))
        return _gold(self.task, s, data, hospital), data

    def _serve(self, runtime, rows):
        config = self.service / "trytond.conf"
        config.write_text(f"[database]\nuri=postgresql:///\npath={self.service}\nlist=False\n"
                          f"[web]\nroot={runtime / 'sao'}\n[bus]\nallow_subscribe=False\n")
        launcher = self.service / "station.py"
        shutil.copyfile(_SERVER, launcher)
        for path in (config, launcher):
            path.chmod(0o400)
            self._assign(path)
        port = self.service / "port"
        password = self.secrets[self.roles[0]] = secrets.token_urlsafe(30)
        data = json.dumps(dict(login=self.login, password=password, uid=self.users[self.roles[0]],
                               cohort=[r["id"] for r in rows], database=gh.DB))
        env = self.env | {"LD_LIBRARY_PATH": str(runtime / "lib"),
                          "PYTHONPATH": str(runtime / "site-packages")}
        self.app = self._start([gh.HOST_PYTHON, "-BS", launcher, config, port, self.audit],
                               data=data.encode(), env=env)
        self.port = gh._wait(lambda: self._web_port(port), "ward_wsgi", 100)

    def reset(self):
        self.close()
        stage = "runtime"
        try:
            require(hashlib.sha256(Path(gh.__file__).read_bytes()).hexdigest() == base._PILOT,
                    "ward_pilot")
            runtime = gh._cached_runtime(self.root)
            self.driver, self.browser = gh._browser_runtime(self.root)
            stage = "scratch"
            require(not any(self.work.iterdir())
                    and len(os.fsencode(self.service / ".s.PGSQL.5432")) < 108, "ward_scratch")
            self.work_mode = self.work.stat().st_mode & 0o777
            self.work.chmod(0o711)
            self.service.mkdir(mode=0o700)
            self.owns_service = True
            self._assign(self.service)
            self.log = open(os.devnull, "wb")
            stage = "cold_restore"
            self._restore()
            stage = "prerequisites"
            self._precheck()
            self.old_sessions = self._sql("SELECT count(*) FROM ir_session")
            require(self.old_sessions.isdecimal(), "ward_sessions")
            stage = "seed"
            self._sql(self._seed_sql())
            stage = "actor"
            self.users[self.roles[0]] = self._actor()
            self.date_format = self._sql(f"""SELECT l.date FROM res_user u JOIN ir_lang l
                ON l.id=u.language WHERE u.id={self.users[self.roles[0]]}""") or "%m/%d/%Y"
            stage = "binding"
            _, rows = self._records()
            self.tables = self._scope()
            require(_TABLES <= set(self.tables) and self._readonly(), "ward_read_scope")
            stage = "snapshot"
            self.baseline = self._snapshot()
            files = (Path(__file__), _SERVER, Path(ui.__file__), Path(base.__file__))
            self.initial = fingerprint([VERSION, self.site, self.pin, self.task, self.profile,
                self.instruction(), BASIS, rows, self.users[self.roles[0]], self.date_format,
                gh.RUNTIME_KEY, base._PILOT, [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]])
            stage = "tryton"
            self._serve(runtime, rows)
        except Exception:
            self.close()
            raise EpisodeError("ward_" + stage) from None

    def _session(self):
        events = self.audit.read_text().splitlines()
        require(events and set(events) <= {"login", "cohort", "ward_read", "mutation", "actor_change"},
                "ward_receipts")
        matched = (self.role == self.roles[0] and events[0] == "login" and events.count("login") == 1
                   and "cohort" in events and "ward_read" in events and "actor_change" not in events
                   and self._actor() == self.users[self.roles[0]] and self._sql("SELECT count(*) FROM ir_session") == str(int(self.old_sessions)+1))
        return matched, "mutation" not in events

    def _list_diagnostics(self):
        # For calibration failures only. Do not export native responses,
        # actor IDs, registration codes, raw labels or query text.
        if not self.audit.is_file():
            return
        events = self.audit.read_text().splitlines()
        flags = {k: k in events for k in ("login", "cohort", "ward_read")}
        print("GNU_WARD_LIST", json.dumps(flags, sort_keys=True), flush=True)

    def _login_control(self, selector, *, focus=False):
        """Wait out modal placement and confirm the intended field before typing."""
        previous = None

        def stable():
            nonlocal previous
            point = self.gui.visible(selector)
            same = previous == point
            previous = point
            return point if same else None

        self.gui.act(gh._wait(stable, "ward_login_control", 20))
        if focus:
            gh._wait(lambda: self.gui.script(
                "return document.activeElement.matches(arguments[0]) && !document.activeElement.disabled",
                selector), "ward_login_focus", 3)

    def enter(self):
        require(self.initial is not None and self.role is None, "ward_order")
        stage = "login_browser"
        try:
            profile = self.service / self.roles[0]
            self._directory(profile)
            self.gui = gh._Firefox(self.driver, self.browser, profile,
                                   self.env | {"TZ": "Asia/Shanghai"}, self.log, self.child, self.port)
            # Keep the same native viewport for the policy and scripted reader.
            self.gui.command("POST", "/window/rect", {"width": 2160, "height": 1200})
            for selector, text in (("#database", gh.DB), ("#login", self.login)):
                stage = "login_database" if selector == "#database" else "login_user"
                self._login_control(".login-dialog " + selector, focus=True)
                self.gui.act({"type": "type", "text": text})
            stage = "login_challenge"
            self._login_control(".login-dialog button[type='submit']")
            self._login_control(".ask-dialog #ask-dialog-entry[type='password']", focus=True)
            stage = "login_confirm"
            self.gui.act({"type": "type", "text": self.secrets.pop(self.roles[0])})
            self._login_control(".ask-dialog .modal-footer button.btn-primary")
            stage = "login_home"
            self.gui.click_on("#global-search-entry")
            self.role = self.roles[0]
            stage = "list"
            self.desk = self.desk_class(self.gui, self.query["series"], self.date_format,
                                expected=len(self.make_rows(self.profile)))
            self.desk.open_list()
            stage = "handoff"
            require(not self._visible("login") and self._session() == (True, True) and self._readonly() and
                    self._snapshot() == self.baseline, "ward_handoff")
            self.screen = dimensions(gh.Adapter.observe(self))
        except EpisodeError:
            if stage in ("list", "handoff"):
                self._list_diagnostics()
            raise
        except Exception:
            if stage in ("list", "handoff"):
                self._list_diagnostics()
            raise EpisodeError("ward_" + stage) from None

    def _visible(self, what):
        require(what == "login", "ward_visibility")
        return self.desk.probe(what)

    def act(self, action):
        # The pinned keyboard mapper ignores named function keys. Send a
        # normal WebDriver F2 key pair for Sao's Open Record shortcut.
        # Both the reference and the policy use the same checked input path.
        if action == {"type": "press", "key": "F2"}:
            require(self.screen is not None, "ward_not_entered")
            checked_action(action, *self.screen)
            self.gui.device("key", [{"type": kind, "value": "\ue032"}
                                    for kind in ("keyDown", "keyUp")])
        else:
            super().act(action)

    def reference(self, perform):
        require(self.screen is not None, "ward_not_entered")
        return self.desk.read(perform, self.task == ROSTER, self.query)

    def verify(self):
        require(self.initial and self.screen and self.role == self.roles[0], "ward_no_session")
        role, clean = self._session()
        require(self._scope() == self.tables, "ward_scope_changed")
        answer, _ = self._records()
        return {"records": answer, "role": role, "read_only": clean and self._readonly(),
                "preserved": self._snapshot() == self.baseline, "tables": len(self.tables)}

    def close(self):
        self.desk = None
        super().close()
