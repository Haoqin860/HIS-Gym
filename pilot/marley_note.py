"""Native Marley Clinical Note creation from its original Patient Encounter."""

import html
import importlib.util
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path

if __package__:
    from . import marley
else:
    import pilot_marley as marley

_require = marley._require
_wait = marley._wait
_send = marley._send
_sha = marley._sha
_file_sha = marley._file_sha
ORIGIN = marley.ORIGIN
PROVENANCE_FILES = ("marley.py",)
HOSPITAL = "H30-MARLEY-P01"
SOURCE = f"{HOSPITAL}-g03-clinical-note-create-w5-r01"
CARD_SHA = "d79b2d0cdd1cca6075377f385da859311eeb316f624b0e318055f3603dc00930"
COLD_SHA = "2d5282f0b9f6c20eadf9f87a9a9f34b6aa4cabdc16166fa91f9ce2b17448845b"
BASELINE_SHA = "34431c3ad9a1811492102fe80433d67f2fcd2ea42088713957fe710ea2c7c80b"
ACTOR = f"hisgym.{HOSPITAL.lower()}.notes@example.invalid"
ACTOR_ROLE = "HISGym notes"
REFERENCE_DOCTYPE = "Patient Encounter"
NOTE_FIELDS = ("patient", "practitioner", "reference_doc", "reference_name")
WRONG_NOTE = "Synthetic negative control."
NOTE_EDITOR = '[data-fieldname="note"] .ql-editor[contenteditable="true"]'
PROTECTED_TABLES = (
    "tabPatient", "tabContact", "tabContact Phone", "tabDynamic Link", "tabUser",
    *(table for table in marley.PROTECTED_TABLES if table != "tabClinical Note"),
)


class Adapter(marley.Adapter):
    case_id = f"h30/{SOURCE}"
    roles = ("notes",)

    def __init__(self, root, work):
        self.root = root.resolve()
        self.work = work.absolute()
        self.process = self.scratch = None
        self.initial = None
        self.entered = False
        self.note = None

    def reset(self):
        self.close()
        marley._check_work_directory(self.root, self.work)
        sibling = self.root.parent / "yangwang"
        release = sibling / "five-his-six-profiles-expansion-20261125"
        cold = (release / "runtime/marley-w5/operator-private/fixtures" / HOSPITAL
                / "g03-community-opd-finalized-encounter-native-v1/native.sql.gz")
        cards = (release / "exports/api-training-cards-compact-20261128T122944Z"
                 / "30院API操作训练卡-精简版.jsonl")
        with cards.open("rb") as stream:
            line = next((raw.rstrip(b"\r\n") for n, raw in enumerate(stream, 1) if n == 889), b"")
        _require(_sha(line) == CARD_SHA and _file_sha(cold) == COLD_SHA, "Marley note source pin mismatch")
        card = json.loads(line)
        given = card["learner_input"]["public_instruction"]["given"]
        self.note = {
            "patient": given["patient_id"], "practitioner": given["practitioner"],
            "reference_doc": REFERENCE_DOCTYPE, "reference_name": given["source_encounter"],
            "note": given["note_text"],
        }
        step = card["api_workflow"]["steps"][0]
        _require(card["task_id"] == SOURCE and card["hospital_id"] == HOSPITAL
                 and step["method"] == "POST" and urllib.parse.unquote(step["path"]) == "/api/resource/Clinical Note"
                 and step["body"] == self.note and len(self.note["note"].splitlines()) == 1
                 and self.note["note"] != WRONG_NOTE, "Marley note source operation mismatch")
        site = release / "hospitals" / HOSPITAL / "bench/sites/jiangwan-p01.localhost/site_config.json"
        preflight = self.root / "benchmarks/his-gym-preflight-20261201/h30"
        legacy = preflight / "native_mysql_worker.py"
        _require(_file_sha(legacy) == marley.WORKER_SHA, "Marley native worker pin mismatch")
        template = sibling / "marley-hospitals/h01"
        apps = sibling / "five-his-marley-task-rebind-20261120/executors/marley-task-v1/bench/apps"
        runtime = preflight / "marley"
        app_runtime = marley._cached_runtime(runtime / "cache-location-private.json", marley.APP_CACHE_SHA, {
            "apps": apps,
            "deps": template / "bench/env/lib/python3.12/site-packages",
        })
        engine_runtime = marley._cached_runtime(runtime / "engine-location-private.json", marley.ENGINE_CACHE_SHA, {
            "engine": self.root / "runtime/cpu-jail/usr",
            "redis": template / "runtime/redis-server",
        })
        assets = template / "bench/sites/assets"
        browser = marley._browser_runtime(self.root)
        bwrap = sibling / "his-remote-desktop-20261116/runtime/usr/bin/bwrap"
        mounts = {
            **{Path(path): path for path in ("/usr", "/etc", "/lib", "/lib64", "/proc")},
            engine_runtime["engine"]: "/engine",
            cold: "/cold/input.gz",
            legacy: "/native_mysql_worker.py",
            Path(marley.__file__).resolve(): "/pilot_marley.py",
            Path(__file__).resolve(): "/pilot_marley_note.py",
            app_runtime["apps"]: "/apps",
            assets: "/assets",
            app_runtime["deps"]: "/deps",
            engine_runtime["redis"]: "/runtime/redis-server",
            browser / "opt/firefox": "/opt/firefox",
            browser / "usr/bin/geckodriver": "/driver/geckodriver",
        }
        for app in ("frappe", "erpnext", "healthcare"):
            public = (assets / app).resolve(strict=True)
            _require(public.is_relative_to(template.resolve()), "Marley asset path escaped its installation")
            mounts[public] = str(public)

        self.scratch = tempfile.TemporaryDirectory(prefix="marley-", dir=self.work)
        sandbox = Path(self.scratch.name)
        (sandbox / "private.json").write_text('{"family":"marley"}', encoding="utf-8")
        command = [bwrap, "--unshare-user", "--unshare-net", "--unshare-pid", "--unshare-ipc",
                   "--unshare-uts", "--new-session", "--die-with-parent", "--uid", "65534",
                   "--gid", "65534", "--cap-drop", "ALL", "--clearenv",
                   "--setenv", "LANG", "C.UTF-8", "--setenv", "PYTHONDONTWRITEBYTECODE", "1"]
        for source, dest in mounts.items():
            command.extend(("--ro-bind", source, dest))
        command.extend(("--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin",
                        "--dev", "/dev", "--tmpfs", "/dev/shm", "--tmpfs", "/tmp",
                        "--bind", sandbox, "/work", "--chdir", "/work", "--",
                        "/usr/bin/python3", "-Bu", "/pilot_marley_note.py"))
        try:
            self.process = subprocess.Popen(
                command, cwd=sandbox, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8", start_new_session=True,
            )
            self.initial = self._call(
                "restore", timeout=180, note=self.note,
                encryption_key=json.loads(site.read_bytes())["encryption_key"],
            )
            _require(self.initial == BASELINE_SHA, "Marley cold database fingerprint mismatch")
        except Exception:
            self.close()
            raise


    def instruction(self, role):
        self._check_role(role)
        return (
            f"请在当前患者就诊 {self.note['reference_name']} 的 Create（创建）菜单中选择 "
            f"Clinical Note（临床记录），再点击 Edit Full Form（完整表单）。"
            f"核对患者 {self.note['patient']} 和原就诊，"
            f"将以下文字原样填入 Note 并保存。\n\n{self.note['note']}"
        )

    def reference(self, role, perform, negative):
        self._check_role(role)
        for control in ("create", "new_note", "full_form", "editor", "save"):
            for _ in range(8):
                x, y, dy = self._call("control", control=control, negative=negative)
                if not dy:
                    break
                perform({"type": "scroll", "dx": 0, "dy": dy})
            else:
                raise RuntimeError("Marley note control did not enter the viewport")
            perform({"type": "click", "x": x, "y": y})
            if control == "editor":
                perform({"type": "type", "text": WRONG_NOTE if negative else self.note["note"]})
                perform({"type": "press", "key": "Tab"})
        self._call("confirm_reference", negative=negative)


class _NoteOracle:
    rows = marley._Oracle.rows
    quote = staticmethod(marley._Oracle.quote)

    def __init__(self, sql, database, note):
        self.sql = lambda query: sql(query, database)
        self.note = note
        self.anchor = self.rows("tabPatient Encounter", ["patient", "practitioner", "docstatus"],
                                 "name=" + self.quote(note["reference_name"]))
        _require(self.anchor == [[note["patient"], note["practitioner"], 1]]
                 and self.rows("tabPatient", ["name"], "name=" + self.quote(note["patient"])) == [[note["patient"]]],
                 "Marley note source encounter and patient mismatch")
        _require(not self.committed(), "Marley note fixture already contains a clinical note")
        self.before = self.protected()

    def protected(self):
        return self.sql("CHECKSUM TABLE " + ",".join(f"`{table}`" for table in PROTECTED_TABLES) + " EXTENDED")

    def committed(self):
        return self.rows("tabClinical Note", [*NOTE_FIELDS, "note", "owner", "modified_by", "docstatus"])

    def score(self):
        notes = self.committed()
        row = notes[0] if len(notes) == 1 else None
        links = row is not None and row[:4] == [self.note[field] for field in NOTE_FIELDS]
        actor = row is not None and row[5:7] == [ACTOR, ACTOR] and row[7] == 0
        intact = self.protected() == self.before
        text = _note_text(row[4]) if row else None
        if not intact:
            reason = "protected_state_changed"
        elif not (links and actor):
            reason = "note_identity_or_source_mismatch"
        elif text == self.note["note"]:
            reason = "source_note_committed"
        else:
            reason = "different_note_committed"
        return {
            "score": int(reason == "source_note_committed"), "reason": reason,
            "integrity": {
                "independent_native_sql": True, "role_verified": True,
                "one_note_created": len(notes) == 1, "note_saved_by_role": actor,
                "source_encounter_and_patient": links and intact,
                "protected_business_state_preserved": intact,
                "source_card_sha256": CARD_SHA, "source_fixture_sha256": COLD_SHA,
            },
        }


def _note_text(value):
    if not isinstance(value, str):
        return value
    match = re.fullmatch(r'<div class="ql-editor read-mode"><p>([^<>]*)</p></div>', value)
    return html.unescape(match[1]) if match else value


def _describe_note_input(browser, written):
    shapes = ("empty", "exact", "extra newline", "extra final paragraph", "leading newline",
              "no final newline", "same length mismatch", "length mismatch")
    try:
        result = browser.evaluate("""
            const form = window.cur_frm;
            const editor = form && form.doctype === 'Clinical Note' && form.fields_dict?.note?.quill;
            if (!editor) return null;
            const root = editor.root;
            const text = editor.getText();
            const expected = arguments[0] + "\\n";
            let shape = 'length mismatch';
            if (/^\\n*$/.test(text)) shape = 'empty';
            else if (text === expected) shape = 'exact';
            else if (text === expected + "\\n") {
                const last = root.lastElementChild;
                shape = last?.tagName === 'P' && last.textContent === '' && last.firstElementChild?.tagName === 'BR'
                    ? 'extra final paragraph' : 'extra newline';
            } else if (text === "\\n" + expected) shape = 'leading newline';
            else if (text === arguments[0]) shape = 'no final newline';
            else if (text.length === expected.length) shape = 'same length mismatch';
            return [shape, root.contains(document.activeElement), root.textContent === arguments[0]];
        """, written)
    except (RuntimeError, TimeoutError):
        return "unavailable"
    if not isinstance(result, list) or len(result) != 3 or result[0] not in shapes:
        return "unavailable"
    shape, focused, dom_matches = result
    return f"{shape}, focus={int(focused is True)}, DOM exact={int(dom_matches is True)}"


def _install_notes(site, password):
    import frappe
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.permissions import add_permission, update_permission_property
    from frappe.utils.password import update_password

    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        fields = ["name", "app_name", "is_setup_complete"]
        installed = frappe.get_all("Installed Application", fields=fields, order_by="name")
        _require(
            sorted(app["app_name"] for app in installed if app["app_name"] in marley.DESK_SETUP_APPS)
            == sorted(marley.DESK_SETUP_APPS),
            "Marley Desk setup application identity mismatch",
        )
        expected = [
            {**app, "is_setup_complete": 1} if app["app_name"] in marley.DESK_SETUP_APPS else app
            for app in installed
        ]
        for app_name in marley.DESK_SETUP_APPS:
            enable_setup_wizard_complete(app_name)
        _require(
            frappe.get_all("Installed Application", fields=fields, order_by="name") == expected
            and frappe.is_setup_complete(),
            "Marley Desk setup switch verification failed",
        )
        frappe.get_doc(doctype="Role", role_name=ACTOR_ROLE, desk_access=1).insert()
        grants = {"Clinical Note": {"read", "create", "write"}, "Patient": {"read"},
                  "Patient Encounter": {"read"}}
        for doctype, permissions in grants.items():
            add_permission(doctype, ACTOR_ROLE)
            for action in sorted(permissions - {"read"}):
                update_permission_property(doctype, ACTOR_ROLE, 0, action, 1)
            frappe.clear_cache(doctype=doctype)
        frappe.get_doc(doctype="User", email=ACTOR, first_name="Simulated notes",
                       user_type="System User", send_welcome_email=0, enabled=1,
                       roles=[{"role": ACTOR_ROLE}]).insert()
        update_password(ACTOR, password, logout_all_sessions=False)
        frappe.db.commit()
        native_roles = frappe.get_roles(ACTOR)
        _require(ACTOR_ROLE in native_roles and "System Manager" not in native_roles, "Marley note role mismatch")
        for doctype, permissions in grants.items():
            _require(all(bool(frappe.has_permission(doctype, op, user=ACTOR)) == (op in permissions)
                         for op in ("read", "create", "write", "delete", "submit")),
                     "Marley note grants differ from the assigned role")
    finally:
        frappe.destroy()


def _run_native(base, env, password, sql, initial, request, output):
    _require(len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/",
             "Marley note restore database identity mismatch")
    baseline = _sha(json.dumps(initial, sort_keys=True).encode())
    _require(baseline == BASELINE_SHA, "Marley note cold database content mismatch")
    _send(output, {"value": baseline})
    phase_file = Path("/work/native-phase")
    phase_file.write_text("site setup")
    bench = Path("/work/bench")
    sites = bench / "sites"
    site = sites / base.SITE
    for directory in (bench / "logs", site / "logs", site / "private/files", site / "public/files"):
        directory.mkdir(parents=True, exist_ok=True)
    (sites / "apps.txt").write_text("frappe\nerpnext\nhealthcare\n")
    (sites / "currentsite.txt").write_text(base.SITE + "\n")
    (sites / "assets").symlink_to("/assets")
    (bench / "apps").symlink_to("/apps")
    (sites / "common_site_config.json").write_text(json.dumps({
        "redis_cache": "redis://127.0.0.1:6379/0",
        "redis_queue": "redis://127.0.0.1:6379/1",
        "redis_socketio": "redis://127.0.0.1:6379/2",
        "pause_scheduler": 1,
        "serve_default_site": True,
        "default_site": base.SITE,
        "server_script_enabled": False,
    }))
    site_config = site / "site_config.json"
    site_config.write_text(json.dumps({
        "db_name": base.DB,
        "db_password": password,
        "db_host": "127.0.0.1",
        "db_port": 3306,
        "db_type": "mariadb",
        "host_name": ORIGIN,
        "encryption_key": request.pop("encryption_key"),
    }))
    site_config.chmod(0o600)
    (bench / "wsgi_native.py").write_text(
        "import frappe.app\n"
        f"frappe.app._site = {base.SITE!r}\n"
        "application = frappe.app.application_with_statics()\n"
    )
    redis = base.start(
        ["/runtime/redis-server", "--bind", "127.0.0.1", "--port", "6379",
         "--save", "", "--appendonly", "no", "--dir", "/work"],
        {**env, "LD_LIBRARY_PATH": "/engine/lib/x86_64-linux-gnu"},
    )

    def listening(process, port):
        _require(process.poll() is None, "Marley native service exited")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            return False

    app_paths = ["/work/bench", "/deps", "/apps/frappe", "/apps/erpnext", "/apps/healthcare"]
    appenv = {**env, "PYTHONPATH": ":".join(app_paths), "SITES_PATH": str(sites),
              "FRAPPE_SITE": base.SITE, "NO_COLOR": "1"}
    sys.path[:0] = app_paths

    def enter():
        phase_file.write_text("redis startup")
        _wait(lambda: listening(redis, 6379), "Marley Redis did not start", timeout=15)
        role_password = secrets.token_urlsafe(28)
        os.chdir(sites)
        phase_file.write_text("station role bootstrap")
        _install_notes(base.SITE, role_password)
        phase_file.write_text("desk startup")
        app = base.start(
            ["/usr/bin/python3", "-B", "-m", "gunicorn", "--chdir", str(sites),
             "--bind", "127.0.0.1:8000", "--workers", "1", "--threads", "4",
             "--timeout", "70", "--error-logfile", "-", "wsgi_native:application"],
            appenv,
        )
        _wait(lambda: listening(app, 8000), "Marley Desk did not start", timeout=20)
        phase_file.write_text("firefox session startup")
        browser = marley._Firefox(base, {**env, "TMPDIR": "/tmp"})
        phase_file.write_text("scoped GUI login")
        browser.login(ACTOR, role_password)
        phase_file.write_text("patient form load")
        note = request["note"]
        browser.open("/app/patient-encounter/" + urllib.parse.quote(note["reference_name"], safe=""))
        _wait(lambda: browser.evaluate(
            "const f=window.cur_frm; return !!(f && f.doctype==='Patient Encounter' && "
            "f.docname===arguments[0] && f.doc.patient===arguments[1] && "
            "f.doc.practitioner===arguments[2] && f.doc.docstatus===1);",
            note["reference_name"], note["patient"], note["practitioner"],
        ), "Marley source encounter did not load", timeout=45)
        phase_file.write_text("baseline SQL readback")
        return browser, _NoteOracle(sql, base.DB, note)

    before_type = after_type = "unavailable"

    def hitbox(browser, control, negative):
        if control in {"create", "new_note"}:
            create, note = browser.evaluate(
                "return ['Create', 'Clinical Note'].map(label => encodeURIComponent(__(label)));"
            )
            group = f'.inner-group-button[data-label="{create}"]'
            selector = group + " button" if control == "create" else group + f' a[data-label="{note}"]'
        elif control == "full_form":
            # Frappe marks the dialog displayed after its show animation finishes.
            return _wait(lambda: browser.evaluate("""
                const entry = frappe.quick_entry;
                const dialog = entry && entry.doctype === 'Clinical Note' && entry.dialog;
                if (!dialog || !dialog.display || window.cur_dialog !== dialog) return null;
                const button = dialog.custom_actions.find('button').get(0);
                if (!button || button.disabled || button.textContent.trim() !== __('Edit Full Form')) return null;
                const box = button.getBoundingClientRect();
                if (!box.width || !box.height) return null;
                const x = Math.round(box.left + box.width / 2);
                const y = Math.round(box.top + box.height / 2);
                return button.contains(document.elementFromPoint(x, y)) ? [x, y, 0] : null;
            """), "Marley Clinical Note full-form control did not become visible", timeout=20)
        elif control == "editor":
            values = [request["note"][field] for field in NOTE_FIELDS]
            _wait(lambda: browser.evaluate(
                "const f=window.cur_frm; return !!(f && f.doctype==='Clinical Note' && f.doc.__islocal && "
                "arguments[0].every((key,i)=>f.doc[key]===arguments[1][i]));",
                list(NOTE_FIELDS), values,
            ), "Marley native note route did not carry the original encounter", timeout=20)
            selector = NOTE_EDITOR
        else:
            _require(control == "save", "Marley note control is invalid")
            written = WRONG_NOTE if negative else request["note"]["note"]
            readiness = "editor unavailable"

            def ready_to_save():
                nonlocal readiness
                readiness = browser.evaluate("""
                    const form = window.cur_frm;
                    if (!form || form.doctype !== 'Clinical Note' || !form.doc.__islocal)
                        return 'editor unavailable';
                    const note = form.fields_dict.note;
                    if (!note || !note.quill || !note.quill.root.isContentEditable ||
                        !note.quill.root.getClientRects().length)
                        return 'editor unavailable';
                    if (note.quill.getText() !== arguments[0] + "\\n")
                        return 'editor text mismatch';
                    if (form.doc.note !== note.get_input_value())
                        return 'draft text not synchronized';
                    const save = form.page.btn_primary;
                    if (!save || !save.is(':visible') || save.prop('disabled') || save.text().trim() !== __('Save'))
                        return 'Save unavailable';
                    return 'ready';
                """, written)
                return readiness == "ready"

            # TextEditor updates the draft model on a debounced Quill text-change event.
            try:
                _wait(ready_to_save, "Marley note Save readiness timed out", timeout=20)
            except TimeoutError:
                safe_states = ("editor unavailable", "editor text mismatch", "draft text not synchronized",
                               "Save unavailable")
                reason = readiness if readiness in safe_states else "readiness unavailable"
                after_tab = _describe_note_input(browser, written)
                raise TimeoutError(
                    f"Marley note cannot save ({reason}), before type {before_type}, "
                    f"after type {after_type}, after Tab {after_tab}"
                ) from None
            selector = marley.SAVE
        try:
            return browser.hitbox(selector)
        except TimeoutError:
            raise TimeoutError(f"Marley note GUI control unavailable ({control})") from None

    browser = oracle = reference_input = None
    for line in sys.stdin:
        command = json.loads(line)
        operation = command["operation"]
        if operation == "enter":
            browser, oracle = enter()
            value = None
        else:
            _require(browser is not None, "Marley note browser is unavailable")
            if operation == "observe":
                value = browser.command("/screenshot")
            elif operation == "act":
                action = command["action"]
                track_input = reference_input is not None and action["type"] == "type"
                if track_input:
                    before_type = _describe_note_input(browser, reference_input)
                browser.act(action)
                if track_input:
                    after_type = _describe_note_input(browser, reference_input)
                value = None
            elif operation == "control":
                value = hitbox(browser, command["control"], command["negative"])
                if command["control"] == "editor":
                    reference_input = WRONG_NOTE if command["negative"] else request["note"]["note"]
            elif operation == "confirm_reference":
                negative = command["negative"]
                written = WRONG_NOTE if negative else oracle.note["note"]
                rows = []

                def persisted():
                    nonlocal rows
                    rows = oracle.committed()
                    return len(rows) == 1 and _note_text(rows[0][4]) == written

                try:
                    _wait(persisted, "Marley note SQL confirmation timed out", timeout=20)
                except TimeoutError:
                    if len(rows) != 1:
                        raise TimeoutError(f"Marley note SQL row count {len(rows)} (expected 1)") from None
                    saved = rows[0][4]
                    if saved is None or saved == "":
                        shape = "empty"
                    elif not isinstance(saved, str):
                        shape = "non-text"
                    elif _note_text(saved) != saved:
                        shape = "pinned Quill markup"
                    elif saved.lstrip().startswith("<"):
                        shape = "other markup"
                    else:
                        shape = "plain text"
                    raise TimeoutError(f"Marley note SQL text mismatch ({shape})") from None
                result = oracle.score()
                _require(result["reason"] == ("different_note_committed" if negative else "source_note_committed"),
                         "Marley note reference violated protected state or attribution")
                value = None
            elif operation == "score":
                value = oracle.score()
            else:
                raise RuntimeError("Marley note sandbox operation is invalid")
        _send(output, {"value": value})


def _worker():
    output = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    with open(os.devnull, "w") as sink:
        os.dup2(sink.fileno(), sys.stdout.fileno())
    os.umask(0o077)
    spec = importlib.util.spec_from_file_location("marley_native", "/native_mysql_worker.py")
    base = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(base)
    try:
        request = json.loads(sys.stdin.readline())
        _require(request["operation"] == "restore", "Marley note restore must initialize the sandbox")

        def serve(cfg, env, password, sql, reset, fingerprint, initial):
            _run_native(base, env, password, sql, initial, request, output)

        base.from_marley = serve
        base.main()
    except Exception as exc:
        message = str(exc) if isinstance(exc, (RuntimeError, TimeoutError)) and str(exc).startswith(
            "Marley "
        ) else f"Marley note {marley._native_phase(Path('/work'))} failed ({type(exc).__name__})"
        _send(output, {"error": message})
    finally:
        for process in reversed(base.children):
            base.stop(process)
        output.close()


if __name__ == "__main__":
    _worker()
