"""S017 v3 on the installed GNU Health 5 / Tryton Sao client.

Use the native Party Code as the visible index key. The patient link and
contact mechanism are checked independently. Only the disposable database
is seeded, and the inherited front desk role is narrowed for this station.
"""

import hashlib
import json
import os
import re
import secrets
import shutil
import time
from datetime import date, datetime
from pathlib import Path

from pilot import gnuhealth as gh
from pilot.runner import EpisodeError, checked_action, dimensions

from .common import VERSION, fingerprint, fixture, require, site, validate_pair

_PILOT = "2f5c17b62228e819a4985ea0f969364d0da26c5e9fc06149b87a00dc4ab836aa"
_RECIPE = "S017-gui-v3-gnuhealth-1"
# f83ed22 site pins keyed by hospital type, independent of the original sort.
_PINS = {
    "com": gh.DUMP,
    "sec": "ad0a68e2f816a47fd9fe598b74e7e09bda88fa530ebac11de57b1f47caeb0cf3",
    "ter": "03b443685574870dd4de77dffb80bbb3ea1778c57b7be12319137bcaaf615b11",
    "tcm": "19619627075319f6e5f028f6cd581ead95c5edb798ddae5ebb756a6bfc3f34b6",
    "mch": "d69fde4cfd0a66ad6383bc5283a8ee78ea47d6480d431ed7aae97617ea53f187",
    "reh": "698031fe7ce17b5ae127209178b5c9dab9d56042b0d1eb57a1f1aa5a92076206",
}
_LOGIN = gh.ACCOUNTS["front"]
_MODELS = "('party.party','party.contact_mechanism','gnuhealth.patient')"
_REQUIRED = {
    "party_party", "party_contact_mechanism", "gnuhealth_patient", "gnuhealth_appointment",
    "gnuhealth_patient_evaluation", "gnuhealth_patient_lab_test", "gnuhealth_lab",
    "gnuhealth_patient_medication", "gnuhealth_vaccination", "gnuhealth_medicament",
    "gnuhealth_healthprofessional", "gnuhealth_institution", "gnuhealth_specialty",
    "gnuhealth_du", "ir_model_access", "res_group", "res_user-res_group",
}
_SCOPE = """SELECT c.oid,c.relname FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
 WHERE n.nspname='public' AND c.relkind IN ('r','p')
 AND (c.relname !~ '^(ir|res)_' OR c.relname IN ('ir_model_access','res_group','res_user-res_group'))"""
# Record also rolled-back attempts. Exclude session/cache tables so Tryton can log in normally.
_LOCK = f"""
CREATE SEQUENCE s017_attempts;
CREATE FUNCTION s017_reject() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM nextval('s017_attempts');
  RAISE EXCEPTION 'read only station';
END $$;
DO $$ DECLARE t record;
BEGIN
  FOR t IN {_SCOPE} LOOP
    EXECUTE format('CREATE TRIGGER s017_guard BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE
       ON public.%I FOR EACH STATEMENT EXECUTE FUNCTION s017_reject()',t.relname);
  END LOOP;
END $$;
"""


def _seed(profile, pattern):
    rows = []
    for i, row in enumerate(fixture(profile, pattern)):
        require(re.fullmatch("Case [A-Za-z]+", row["name"])
                and date.fromisoformat(row["birthDate"]).isoformat() == row["birthDate"]
                and re.fullmatch("[0-9]{11}", row["telephone"])
                and row["active"] is (i < 2), "gnu_fixture_fields")
        key = fingerprint([_RECIPE, VERSION, profile, pattern, i])
        rows.append({**row, "code": str(10000000 + int(key[:12], 16) % 90000000)})
    require(len(rows) == len({r["code"] for r in rows}) == 3
            and len({r["name"] for r in rows}) == 1, "gnu_fixture_count")
    return sorted(rows, key=lambda r: r["code"])


def _install(rows):
    # Interpolate only fixed, shape-checked synthetic inputs. Never policy text.
    values = ",".join(
        f"('{r['code']}','{r['name']}',DATE '{r['birthDate']}','{r['telephone']}',{r['active']})"
        for r in rows)
    return f"""BEGIN;
        CREATE TEMP TABLE queue(code text,name text,dob date,tel text,live bool) ON COMMIT DROP;
        INSERT INTO queue VALUES {values};
        INSERT INTO party_party(code,name,is_person,is_patient,active,dob,gender)
          SELECT code,name,TRUE,TRUE,live,dob,'f' FROM queue ORDER BY code;
        INSERT INTO gnuhealth_patient(party,active)
          SELECT p.id,q.live FROM party_party p JOIN queue q USING(code) ORDER BY p.id;
        INSERT INTO party_contact_mechanism(party,type,value,value_compact,active,sequence)
          SELECT p.id,'phone',q.tel,q.tel,q.live,1 FROM party_party p JOIN queue q USING(code)
          ORDER BY p.id;
        DELETE FROM ir_session;
        UPDATE res_user SET password_hash=NULL,password_reset=NULL,password_reset_expire=NULL;
        UPDATE ir_model_access a SET perm_create=FALSE,perm_write=FALSE,perm_delete=FALSE
          FROM ir_model m WHERE m.id=a.model AND m.model !~ '^(ir|res)[.]';
        {_LOCK}
        COMMIT;"""


def _readback(rows, expected):
    require(isinstance(rows, list) and len(rows) == 3, "gnu_namesake_count")
    live = []
    for row, seed in zip(rows, expected, strict=True):
        require(all(row[k] is seed["active"] for k in ("person", "chart", "contact"))
                and row["name"] == seed["name"]
                and all(row[k] == seed[k] for k in ("code", "birthDate", "telephone")),
                "gnu_namesake_binding")
        if row["person"]:
            live.append({k: row[k] for k in ("code", "birthDate", "telephone")})
    for k in ("party_id", "chart_id", "contact_id"):
        require(all(type(r[k]) is int and r[k] > 0 for r in rows)
                and len({r[k] for r in rows}) == 3, "gnu_linkage")
    return validate_pair(live)


class Reader(gh.Adapter):
    roles = ("front",)

    def __init__(self, root: Path, work: Path, profile: int, pattern: int):
        super().__init__(root, work)
        self.profile, self.pattern = profile, pattern
        self.site = site("gnuhealth", profile)
        kind = self.site.rsplit("/", 1)[1]
        self.dump = self.dump.with_name(kind + ".dump")
        self.pin = _PINS[kind]
        self.rows = _seed(profile, pattern)
        self.name = self.rows[0]["name"]
        self.initial = self.screen = None
        self.work_mode = None

    def _restore(self):
        backup = self.service / "input.dump"
        shutil.copyfile(self.dump, backup)
        with backup.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == self.pin, "gnu_cold_pin")
        backup.chmod(0o400)
        self._assign(backup)
        self._command([self.pg_bin / "initdb", "-D", "pg", "-U", "bench", "-A", "trust",
                       "--encoding=UTF8", "--locale=C"])
        self.postgres = self._start([
            self.pg_bin / "postgres", "-D", "pg", "-k", self.service,
            "-c", "listen_addresses=", "-c", "max_connections=32", "-c", "shared_buffers=32MB",
        ])
        gh._wait(self._postgres_ready, "gnu_postgres", 25)
        self._sql(f"CREATE DATABASE {gh.DB}", "postgres")
        self._command([self.pg_bin / "pg_restore", "--no-owner", "--no-acl", "--exit-on-error",
                       "-d", gh.DB, backup], timeout=180)
        backup.unlink()

    def _serve(self, runtime, people):
        config = self.service / "trytond.conf"
        config.write_text(f"[database]\nuri=postgresql:///\npath={self.service}\nlist=False\n"
                          f"[web]\nroot={runtime / 'sao'}\n[bus]\nallow_subscribe=False\n")
        launcher = self.service / "station.py"
        shutil.copyfile(Path(__file__).with_name("gnuhealth_server.py"), launcher)
        for path in (config, launcher):
            path.chmod(0o400)
            self._assign(path)
        port = self.service / "port"
        self.secrets["front"] = secrets.token_urlsafe(30)
        data = json.dumps({"login": _LOGIN, "password": self.secrets["front"],
                           "pair": [p["party_id"] for p in people if p["person"]],
                           "uid": self.users["front"], "database": gh.DB})
        env = self.env | {"LD_LIBRARY_PATH": str(runtime / "lib"),
                          "PYTHONPATH": str(runtime / "site-packages")}
        self.app = self._start([gh.HOST_PYTHON, "-BS", launcher, config, port, self.audit],
                               data=data.encode(), env=env)
        self.port = gh._wait(lambda: self._web_port(port), "gnu_wsgi", 100)

    def _actor(self):
        uid = self._sql(f"""SELECT u.id FROM res_user u
            WHERE u.active AND u.login='{_LOGIN}' AND u.id>1
              AND EXISTS (SELECT 1 FROM "res_user-res_group" x JOIN res_group g ON g.id=x."group"
                WHERE x."user"=u.id AND g.active)
              AND NOT EXISTS (SELECT 1 FROM "res_user-res_group" x JOIN res_group g ON g.id=x."group"
                WHERE x."user"=u.id AND g.active AND lower(g.name) IN
                ('administrator','administrators','admin','administration'))""")
        require(uid.isdecimal() and int(uid) > 1, "gnu_front_actor")
        return int(uid)

    def _scope(self):
        scope = json.loads(self._sql(f"""SELECT json_object_agg(t.relname,
            EXISTS(SELECT 1 FROM pg_trigger x WHERE x.tgrelid=t.oid AND x.tgname='s017_guard'
                   AND x.tgenabled='O' AND x.tgtype=62 AND x.tgfoid='s017_reject()'::regprocedure))
            FROM ({_SCOPE}) t"""))
        require(isinstance(scope, dict) and _REQUIRED <= scope.keys()
                and all(v is True for v in scope.values()), "gnu_guard_coverage")
        return sorted(scope)

    def _snapshot(self):
        # Compare a multiset of complete rows per relation in a single statement.
        parts = []
        for table in self.tables:
            ident = table.replace('"', '""')
            parts.append(f"""(SELECT encode(sha256(convert_to(coalesce(
                string_agg(d,'' ORDER BY d),''),'UTF8')),'hex') FROM
                (SELECT encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') AS d
                FROM public."{ident}" t) s)""")
        # A large deployment can exceed PostgreSQL's target list limit.
        hashes = self._sql("SELECT ARRAY[" + ",".join(parts) + "]::text")
        require(re.fullmatch(r"\{[a-f0-9]{64}(,[a-f0-9]{64})*\}", hashes)
                and hashes.count(",") + 1 == len(self.tables), "gnu_snapshot")
        return fingerprint([self.tables, hashes])

    def _records(self):
        people = json.loads(self._sql(f"""SELECT json_agg(r ORDER BY r.code) FROM (
            SELECT p.id party_id,t.id chart_id,c.id contact_id,p.name,p.code,
              p.dob AS "birthDate",c.value AS telephone,p.active person,t.active chart,c.active contact
            FROM party_party p LEFT JOIN gnuhealth_patient t ON t.party=p.id
            LEFT JOIN party_contact_mechanism c ON c.party=p.id AND c.type='phone'
            WHERE p.name='{self.name}' AND p.is_person AND p.is_patient) r"""))
        return _readback(people, self.rows), people

    def _readonly(self):
        return self._sql(f"""SELECT NOT is_called,
          NOT EXISTS(SELECT 1 FROM ir_model_access a JOIN ir_model m ON m.id=a.model
            WHERE a.active AND m.model !~ '^(ir|res)[.]'
              AND (a.perm_create OR a.perm_write OR a.perm_delete)),
          (SELECT count(*)=3 FROM ir_model m WHERE m.model IN {_MODELS} AND (
            NOT EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active)
            OR EXISTS(SELECT 1 FROM ir_model_access a WHERE a.model=m.id AND a.active
              AND a.perm_read AND (a."group" IS NULL OR a."group" IN (
              SELECT "group" FROM "res_user-res_group" WHERE "user"={self.users['front']})))))
          FROM s017_attempts""") == "t|t|t"

    def reset(self):
        self.close()
        stage = "runtime"
        try:
            require(hashlib.sha256(Path(gh.__file__).read_bytes()).hexdigest() == _PILOT, "gnu_pilot")
            runtime = gh._cached_runtime(self.root)
            self.driver, self.browser = gh._browser_runtime(self.root)
            stage = "scratch"
            require(not any(self.work.iterdir())
                    and len(os.fsencode(self.service / ".s.PGSQL.5432")) < 108, "gnu_scratch")
            self.work_mode = self.work.stat().st_mode & 0o777
            self.work.chmod(0o711)
            self.service.mkdir(mode=0o700)
            self.owns_service = True
            self._assign(self.service)
            self.log = open(os.devnull, "wb")
            stage = "cold_restore"
            self._restore()
            stage = "front"
            self.users["front"] = self._actor()
            self.date_format = self._sql(f"""SELECT l.date FROM res_user u JOIN ir_lang l
                ON l.id=u.language WHERE u.id={self.users['front']}""") or "%m/%d/%Y"
            stage = "seed"
            codes = ",".join("'" + r["code"] + "'" for r in self.rows)
            require(self._sql(f"""SELECT count(*) FROM party_party WHERE name='{self.name}'
                OR code IN ({codes})""") == "0", "gnu_overlap")
            self._sql(_install(self.rows))
            stage = "bindings"
            _, people = self._records()
            self.tables = self._scope()
            require(self._readonly(), "gnu_read_scope")
            stage = "snapshot"
            self.baseline = self._snapshot()
            self.initial = fingerprint(["gnuhealth", self.site, self.profile, self.pattern,
                                        self.pin, _RECIPE, _PILOT, gh.RUNTIME_KEY, VERSION,
                                        people, self.users["front"]])
            stage = "tryton"
            self._serve(runtime, people)
        except Exception:
            self.close()
            raise EpisodeError("gnu_" + stage) from None

    def fingerprint(self):
        require(self.initial is not None, "gnu_uninitialized")
        return self.initial

    def _session(self):
        events = self.audit.read_text().splitlines()
        require(events and set(events) <= {"login", "actor_change", "mutation", "party_read", "pair"},
                "gnu_audit_missing")
        role = (self.role == "front" and events[0] == "login" and events.count("login") == 1
                and "party_read" in events and "pair" in events and "actor_change" not in events
                and self._actor() == self.users["front"]
                and self._sql("SELECT count(*) FROM ir_session") == "1")
        return role, "mutation" not in events

    def verify(self):
        require(self.initial is not None and self.role == "front", "gnu_incomplete")
        role, clean = self._session()
        require(self._scope() == self.tables, "gnu_scope_drift")
        records, _ = self._records()
        return {"records": records, "role": role, "read_only": clean and self._readonly(),
                "preserved": self._snapshot() == self.baseline, "tables": len(self.tables)}

    def close(self):
        processes = [self.postgres, self.app, getattr(self.gui, "process", None)]
        self.initial = self.screen = None
        try:
            try:
                super().close()
            finally:
                if self.work_mode is not None:
                    self.work.chmod(self.work_mode)
                    self.work_mode = None
            require(not self.service.exists() and all(p is None or p.poll() is not None
                    for p in processes), "gnu_teardown")
        except Exception:
            raise EpisodeError("gnu_teardown") from None

    def _visible(self, what):
        return self.gui.script(_VISIBLE, what, self.name)

    def _await(self, what, timeout=15):
        try:
            return gh._wait(lambda: self._visible(what), "gnu_" + what, timeout)
        except gh.GNUHealthError:
            raise EpisodeError("gnu_" + what) from None

    def enter(self):
        require(self.initial is not None and self.role is None, "gnu_session_order")
        stage = "login"
        try:
            super().enter("front")
            self.secrets.clear()
            click = self.gui.click_on
            send = self.gui.act
            stage = "party_menu"
            send(click("#global-search-entry"))
            send({"type": "type", "text": "Parties"})
            send(self._await("menu"))
            stage = "party_search"
            send(click("#tabs .filter-box input[placeholder='Search']"))
            send({"type": "press", "key": "Control+a"})
            send({"type": "type", "text": '"' + self.name + '"'})
            send({"type": "press", "key": "Enter"})
            stage = "party_queue"
            try:
                self._await("queue", 6)
            except EpisodeError:
                # Also support person display names with punctuation or family name first.
                send(click("#tabs .filter-box input[placeholder='Search']"))
                send({"type": "press", "key": "Control+a"})
                send({"type": "type", "text": self.name.split()[1]})
                send({"type": "press", "key": "Enter"})
                self._await("queue")
            stage = "front_witness"
            require(self._session() == (True, True) and self._readonly(), "gnu_auth")
            require(not self._visible("login") and self._snapshot() == self.baseline,
                    "gnu_handoff")
            self.screen = dimensions(super().observe())
        except Exception:
            raise EpisodeError("gnu_" + stage) from None

    def observe(self):
        require(self.screen is not None and not self._visible("login"), "gnu_session_lost")
        return super().observe()

    def act(self, action):
        require(self.screen is not None, "gnu_no_session")
        super().act(checked_action(action, *self.screen))

    def _form(self, perform, details):
        # Only visible controls supply values. Sao's contact table can be below
        # the fold or on a separate notebook page in the inherited Party form.
        tried = set()
        for turn in range(18):
            time.sleep(.3)
            ui = self._visible("form")
            _collect(details, ui["values"], self.date_format)
            if len(details) == 3:
                return
            if turn < 2:
                continue
            if turn % 3 == 2:
                for key in ("birthDate", "telephone", "code"):
                    if key in details:
                        continue
                    tab = next((t for t in ui[key] if t["label"] not in tried), None)
                    if tab:
                        tried.add(tab["label"])
                        perform(tab["click"])
                        break
                else:
                    if not ui["move"]:
                        break
                    perform(ui["move"])
            else:
                if not ui["move"]:
                    break
                perform(ui["move"])
                perform({"type": "scroll", "dx": 0, "dy": 325 if turn < 10 else -325})
        raise EpisodeError("gnu_form_" + "_".join(
            k for k in ("code", "birthDate", "telephone") if k not in details))

    def reference(self, perform):
        records = []
        for index in range(2):
            queue = self._await("rows")
            row = queue[index]
            details = {}
            _collect(details, row["values"], self.date_format)
            # Select the visible row before switching views. This also works
            # when the two recorded clicks are too far apart for dblclick.
            perform(row["click"])
            if len(details) != 3:
                if self._visible("queue"):
                    switch = self._visible("switch")
                    if switch:
                        perform(switch)
                    else:
                        perform(row["click"])
                self._await("opened")
                self._form(perform, details)
                if not index:
                    perform(self._await("switch"))
                    self._await("queue")
            records.append(details)
        return validate_pair(records)


def _collect(result, values, date_format):
    """Decode only rendered strings. Ambiguous readings never fill a field."""
    for value in values:
        if re.fullmatch("[0-9]{8}", value):
            key, normalized = "code", value
        elif re.fullmatch(r"[0-9()+ .-]+", value) and len(re.sub(r"\D", "", value)) == 11:
            key, normalized = "telephone", re.sub(r"\D", "", value)
        elif re.fullmatch(r"[0-9]{1,4}[-./][0-9]{1,2}[-./][0-9]{1,4}", value):
            try:
                fmt = "%Y-%m-%d" if re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", value) else date_format
                key, normalized = "birthDate", datetime.strptime(value, fmt).date().isoformat()
            except ValueError:
                continue
        else:
            continue
        require(result.setdefault(key, normalized) == normalized, "gnu_ambiguous_display")


# No hidden nodes, hrefs, handlers, model objects or application state.
# The browser observer returns coordinates; the driver performs every action.
_VISIBLE = r"""
const [mode, name] = arguments;
const items = (sel, root=document) => Array.from(root.querySelectorAll(sel));
function click(e) {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    const x = Math.floor(r.left+r.width/2), y = Math.floor(r.top+r.height/2);
    if (r.width && r.height && s.visibility === 'visible' && s.opacity !== '0' &&
        e.contains(document.elementFromPoint(x,y))) return {type:'click', x, y};
    return null;
}
if (mode === 'login')
    return items('input[type=password],.login-dialog,.ask-dialog').some(click);
if (mode === 'menu') {
    const matches = items('.global-search-text').filter(e =>
        click(e) && /(^|\/\s*)Parties$/i.test(e.innerText.trim()));
    const party = matches.find(e => e.innerText.includes('/')) || matches[0];
    return party ? click(party) : null;
}
if (mode === 'switch') {
    const button = items('#tabs button, #tabs a, #tabs [role=button]').find(e => click(e) &&
        !e.disabled && [e.title,e.getAttribute('aria-label'),e.getAttribute('data-original-title'),
                         e.innerText].some(t =>
            /^switch(\s+view)?\b/i.test((t || '').trim())));
    return button ? click(button) : null;
}
function visibleValues(root) {
    const fields = items('input:not([type=hidden]):not([type=password]),textarea,td[data-title],.widget',root);
    const values = [];
    for (const el of fields) {
        if (!click(el) || el.scrollWidth > el.clientWidth + 2 && el.clientWidth) continue;
        const text = (el.matches('input,textarea') ? el.value : el.innerText).trim();
        if (/^\+?[0-9() ./\-]{8,22}$/.test(text)) values.push(text);
    }
    return [...new Set(values)];
}
if (mode === 'opened')
    return !items('#tabs .filter-box input[placeholder=Search]').some(click) &&
        items('#tabs input:not([type=hidden]), #tabs .form label').some(click);
if (mode === 'queue' || mode === 'rows') {
    if (!items('#tabs .filter-box input[placeholder=Search]').some(click)) return null;
    for (const body of items('#tabs tbody')) {
        const rows = Array.from(body.rows);
        if (rows.length !== 2) continue;
        const cells = rows.map(row=>items('td[data-title]',row).find(e =>
            click(e) && name.toLowerCase().split(' ').every(t => e.innerText.toLowerCase().includes(t))));
        if (cells.every(Boolean)) {
            if (mode === 'queue') return true;
            return rows.map((row,i)=>({click:click(cells[i]), values:visibleValues(row)}));
        }
    }
    return null;
}
const tabs = items('#tabs a[data-toggle=tab], #tabs [role=tab], #tabs .nav-tabs a')
    .filter(e => click(e) && !e.closest('li.active'))
    .map(e => ({label:e.innerText.trim(), click:click(e)}));
const select = pattern => tabs.filter(t => pattern.test(t.label));
const root = document.querySelector('#tabs');
const r = root.getBoundingClientRect();
const x = Math.floor(r.left + r.width*.62);
const y = Math.floor(r.top + (Math.min(innerHeight,r.bottom)-r.top)*.48);
return {values:visibleValues(root), birthDate:select(/general|person|demograph|birth|main/i),
        code:select(/general|identif|main/i), telephone:select(/contact|address|general|communicat/i),
        move:root.contains(document.elementFromPoint(x,y)) ? {type:'move', x,y} : null};
"""
