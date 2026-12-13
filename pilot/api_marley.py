"""Review Marley workflow bindings via native REST inside the restored private site."""
import importlib.util
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

DATA = Path(__file__).with_name("data")
ORIGIN = "http://127.0.0.1:8000"
ACTORS = {"clinical": "his500-clinical@example.invalid", "config": "his500-config@example.invalid"}
NATIVE_ROLES = {"clinical": ("Healthcare Administrator",), "config": ("System Manager",)}


class NativeFailure(RuntimeError):
    pass


def literal(value):
    if not isinstance(value, str) or not value:
        raise NativeFailure("target_key_unavailable")
    return "CONVERT(0x" + value.encode().hex() + " USING utf8mb4) COLLATE utf8mb4_unicode_ci"


def runtime_worker():
    runtime = importlib.util.spec_from_file_location("original", "/native_mysql_worker.py")
    base = importlib.util.module_from_spec(runtime)
    runtime.loader.exec_module(base)
    output = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    with open(os.devnull, "w") as sink:
        os.dup2(sink.fileno(), sys.stdout.fileno())
    req = json.load(sys.stdin)
    scope = json.loads(Path("/scope.json").read_text())
    bank_path = Path("/workflow_bank.py")
    bank = None
    actors, native_roles = dict(ACTORS), dict(NATIVE_ROLES)
    if bank_path.is_file():
        spec = importlib.util.spec_from_file_location("workflow_bank", bank_path)
        bank = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bank)
        if hasattr(bank, "seed_matrix"):
            actors, native_roles = {}, {}
        for role, native_role in bank.EXTRA_ROLES.items():
            actors[role] = f"his500-{role}@example.invalid"
            native_roles[role] = native_role
    phase = "restore"

    def serve(cfg, env, password, sql, reset, fingerprint, initial):
        import hashlib
        import time

        nonlocal phase
        baseline = hashlib.sha256(json.dumps(initial, sort_keys=True).encode()).hexdigest()
        if baseline != req["initial"] or len(initial) != 806 or sql("SELECT @@datadir") != "/work/data/":
            raise NativeFailure("sealed_cold_projection_mismatch")
        phase = "site_configuration"
        sites = Path("/work/bench/sites")
        site = sites / base.SITE
        for directory in (sites.parent / "logs", site / "logs", site / "private/files", site / "public/files"):
            directory.mkdir(parents=True, exist_ok=True)
        (sites / "apps.txt").write_text("frappe\nerpnext\nhealthcare\n")
        (sites / "currentsite.txt").write_text(base.SITE + "\n")
        (sites / "assets").symlink_to("/assets")
        (sites.parent / "apps").symlink_to("/apps")
        (sites / "common_site_config.json").write_text(json.dumps({
            "redis_cache": "redis://127.0.0.1:6379/0", "redis_queue": "redis://127.0.0.1:6379/1",
            "redis_socketio": "redis://127.0.0.1:6379/2", "pause_scheduler": 1,
            "serve_default_site": True, "default_site": base.SITE, "server_script_enabled": False,
        }))
        (site / "site_config.json").write_text(json.dumps({
            "db_name": base.DB, "db_password": password, "db_host": "127.0.0.1", "db_port": 3306,
            "db_type": "mariadb", "host_name": ORIGIN, "encryption_key": req["encryption_key"],
        }))
        (sites.parent / "audit_wsgi.py").write_text(
            f"import frappe.app\nfrappe.app._site = {base.SITE!r}\napplication = frappe.app.application\n"
        )
        app_paths = [str(sites.parent), "/deps", "/apps/frappe", "/apps/erpnext", "/apps/healthcare"]
        appenv = {**env, "PYTHONPATH": ":".join(app_paths), "SITES_PATH": str(sites), "FRAPPE_SITE": base.SITE}
        sys.path[:0] = app_paths
        redis = base.start(["/runtime/redis-server", "--bind", "127.0.0.1", "--port", "6379",
                            "--save", "", "--appendonly", "no", "--dir", "/work"],
                           {**env, "LD_LIBRARY_PATH": "/engine/lib/x86_64-linux-gnu"})

        def wait_for(process, port):
            for _ in range(240):
                if process.poll() is not None:
                    raise NativeFailure("private_service_exited")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.3):
                        return
                except OSError:
                    time.sleep(.1)
            raise NativeFailure("private_listener_timeout")

        wait_for(redis, 6379)
        phase = "native_role_setup"
        import frappe

        os.chdir(sites)
        frappe.init(site=base.SITE, sites_path=str(sites))
        frappe.connect()
        frappe.set_user("Administrator")
        frappe.flags.in_import = True
        if hasattr(bank, "prepare_roles"):
            phase = "census_reader_setup" if hasattr(bank, "CENSUS") else "patient_reader_setup"
            bank.prepare_roles(frappe)
            phase = "native_role_setup"
        creds = {}
        for role, actor in actors.items():
            key, secret = secrets.token_hex(12), secrets.token_hex(24)
            doc = frappe.get_doc({"doctype": "User", "email": actor, "first_name": "HIS Gym Validation",
                                  "enabled": 1, "send_welcome_email": 0, "api_key": key,
                                  "api_secret": secret, "roles": [{"role": name} for name in native_roles[role]]})
            doc.insert(ignore_permissions=True)
            creds[role] = f"token {key}:{secret}"
        grants = None
        if hasattr(bank, "verify_roles"):
            phase = "census_reader_permissions" if hasattr(bank, "CENSUS") else "patient_reader_permissions"
            grants = bank.verify_roles(frappe, actors)
        if hasattr(bank, "seed_matrix"):
            phase = "seed_synthetic_readonly_inputs"
            bank.seed_matrix(frappe, req["site"])
        if hasattr(bank, "seed_finance"):
            phase = "synthetic_finance_fixture"
            bank.seed_finance(frappe)
        frappe.db.commit()
        frappe.destroy()

        phase = "app_start"
        worker = base.start(["/usr/bin/python3", "-B", "-m", "gunicorn", "--chdir", str(sites),
                             "--bind", "127.0.0.1:8000", "--workers", "1", "--threads", "3",
                             "--timeout", "40", "audit_wsgi:application"], appenv)
        wait_for(worker, 8000)
        phase = "rest_authentication"
        def readback(statement):
            return sql(statement, base.DB)

        api = API(creds, readback)
        api.verified_grants = grants
        api.verified_actors = {}
        for role, actor in actors.items():
            if api.request(role, "/api/method/frappe.auth.get_logged_user")["message"] != actor:
                raise NativeFailure("original_native_session_not_attributed")
            api.verified_actors[role] = actor
        ready = {"ready": True, "baseline": baseline}
        if hasattr(bank, "setup_digest"):
            ready["setup_sha256"] = bank.setup_digest(req["site"])
        emit(output, ready)
        phase = "independent_sql_baseline"
        protected = {name: readback(f"CHECKSUM TABLE \x60tab{name}\x60 EXTENDED") for name in (
            "Patient", "Patient Encounter", "Sales Invoice", "Stock Entry", "Sales Invoice Item",
            "Patient Appointment", "Inpatient Record", "Fee Validity", "Fee Validity Reference",
            "Payment Entry", "Payment Entry Reference", "Customer", "Healthcare Practitioner",
            "Medical Department", "GL Entry", "Payment Ledger Entry", *getattr(bank, "EXTRA_TABLES", ()))}
        if any("NULL" in value for value in protected.values()):
            raise NativeFailure("protected_table_unavailable")
        phase = "workflow_execution"
        def unchanged():
            return all(readback(f"CHECKSUM TABLE `tab{name}` EXTENDED") == digest
                       for name, digest in protected.items())

        api.unchanged = unchanged
        cases = (bank.measure(api, scope, actors, literal, NativeFailure) if bank else business_cases(api, set(scope)))
        intact = unchanged()
        for case in cases:
            case.setdefault("checks", {})["protected_scope_unchanged"] = intact
            if not intact and case["status"] == "api_pass":
                case["status"] = "api_mismatch"
            emit(output, case)
        for task, model in sorted(scope.items()):
            if task not in {c["task"] for c in cases}:
                emit(output, api.probe(task, model))

    base.from_marley = serve
    try:
        base.main()
    except Exception as exc:
        diagnostic = str(exc) if type(exc) is NativeFailure else type(exc).__name__
        if phase == "seed_synthetic_readonly_inputs":
            stage = getattr(bank, "SETUP_STAGE", None)
            if stage in ("rx_dictionary", "rx_items", "rx_encounters", "rx_prescriptions", "rx_orders", "directory_prerequisites", "directory_items", "directory_beds", "directory_occupancy", "directory_suppliers", "directory_orders", "records_dictionary", "records_charts", "records_visits", "records_orders", "resource_company", "resource_type_insert", "resource_group_insert", "resource_unit_insert"):
                phase = stage
        emit(output, {"fatal": f"{phase}: {diagnostic}"})
    finally:
        for process in reversed(base.children):
            base.stop(process)
        output.close()


def emit(file, data):
    print(json.dumps(data, ensure_ascii=False), file=file, flush=True)


class API:
    def __init__(self, creds, sql):
        self.creds, self.sql = creds, sql
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, role, path, value=None, method=None):
        request = urllib.request.Request(ORIGIN + path, method=method or ("GET" if value is None else "POST"),
                                          data=None if value is None else json.dumps(value).encode(),
                                          headers={"Accept": "application/json", "Content-Type": "application/json",
                                                   "Authorization": self.creds[role]})
        try:
            with self.opener.open(request, timeout=20) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            raise NativeFailure(f"HTTP_{exc.code}") from None

    def read(self, role, model):
        return self.request(role, "/api/resource/" + urllib.parse.quote(model, safe="") +
                            "?limit_page_length=1")["data"]

    def create(self, role, model, body):
        return self.request(role, "/api/resource/" + urllib.parse.quote(model, safe=""), body)["data"]["name"]

    def probe(self, task, model):
        entry = {"task": task, "model": model, "role": "config"}
        table = self.sql("SELECT count(*) FROM information_schema.tables WHERE table_schema=DATABASE() "
                         f"AND table_name={literal('tab' + model)}") == "1"
        registered = self.sql(f"SELECT count(*) FROM \x60tabDocType\x60 WHERE name={literal(model)}") == "1"
        try:
            result = self.read("config", model)
            return entry | {"status": "model_read_probe", "model_registered": registered,
                            "table_installed": table, "record_present": bool(result)}
        except NativeFailure as exc:
            return entry | {"status": "model_probe_error", "model_registered": registered,
                            "table_installed": table, "diagnostic": str(exc)}


def business_cases(api, selected):
    cases = []
    role = "config"
    # These reference entries are independent prerequisites in the disposable site.
    try:
        canonical = api.create(role, "Code System", {"code_system": "HIS500 Reference",
                                                      "uri": "https://example.invalid/his500/reference"})
        version = api.create(role, "Code Value", {"code_system": canonical, "code_value": "HIS500-v1"})
        status = api.create(role, "Code Value", {"code_system": canonical, "code_value": "HIS500-active"})
    except (NativeFailure, KeyError, TypeError) as exc:
        why = str(exc) if type(exc) is NativeFailure else type(exc).__name__
        return [{"task": task, "role": role, "status": "api_error", "diagnostic": why,
                 "stage": "reference_prerequisites"} for task in sorted(selected)]
    body = {"code_system": "HIS500SyntheticTerms", "uri": "https://example.invalid/his500/synthetic",
            "oid": "2.25.5000123", "version": version, "status": status, "custom": 1}
    system = None
    for task, model in (("EXP-MH-F01B874D", "Code System"), ("EXP-MH-99B58F7D", "Code Value Set")):
        entry = {"task": task, "model": model, "role": role}
        try:
            if model == "Code Value Set":
                body = {"value_set": "HIS500DemoValues", "description": "Synthetic workflow use",
                        "code_system": system, "system_uri": "https://example.invalid/his500/synthetic", "status": status}
            if model != "Code System" and system is None:
                raise NativeFailure("local_code_system_prerequisite")
            target = api.create(role, model, body)
            if model == "Code System":
                system = target
            columns = list(body)
            comparisons = [
                f"COALESCE(\x60{k}\x60={literal(body[k]) if isinstance(body[k], str) else int(body[k])},0)"
                for k in columns
            ]
            matches = api.sql(f"SELECT owner={literal(ACTORS[role])},{','.join(comparisons)} "
                              f"FROM \x60tab{model}\x60 WHERE name={literal(target)}").split("\t")
            if len(matches) != len(columns) + 1:
                raise NativeFailure("expected_unique_native_row")
            observed = {k: value == "1" for k, value in zip(["staff_attributed", *columns], matches)}
            entry |= {"status": "api_pass" if all(observed.values()) else "api_mismatch",
                      "business_api": True, "independent_sql": True,
                      "checks": observed}
        except (NativeFailure, KeyError, TypeError) as exc:
            entry |= {"status": "api_error", "diagnostic": str(exc) if type(exc) is NativeFailure else type(exc).__name__}
        cases.append(entry)
    return cases


def run(project, evidence, tracking, scope_path=DATA / "marley-api-scope.json", business_file=None, *, site_key="p01-contact"):
    from . import marley

    case = marley._CONTACT_CASES[site_key]
    sibling = project.parent / "yangwang"
    release = sibling / "five-his-six-profiles-expansion-20261125"
    cold = release / "runtime/marley-w2/operator-private/fixtures" / case.hospital / "g01-existing-blank-uid-native-v2/native.sql.gz"
    site = release / "hospitals" / case.hospital / "bench/sites" / case.site / "site_config.json"
    preflight = project / "benchmarks/his-gym-preflight-20261201/h30"
    native = preflight / "native_mysql_worker.py"
    if marley._file_sha(cold) != case.fixture_sha256 or marley._file_sha(native) != marley.WORKER_SHA:
        raise RuntimeError("Marley private runtime pins differ")
    template = sibling / "marley-hospitals/h01"
    apps = sibling / "five-his-marley-task-rebind-20261120/executors/marley-task-v1/bench/apps"
    app = marley._cached_runtime(preflight / "marley/cache-location-private.json", marley.APP_CACHE_SHA,
                                {"apps": apps, "deps": template / "bench/env/lib/python3.12/site-packages"})
    engine = marley._cached_runtime(preflight / "marley/engine-location-private.json", marley.ENGINE_CACHE_SHA,
                                   {"engine": project / "runtime/cpu-jail/usr", "redis": template / "runtime/redis-server"})
    bwrap = sibling / "his-remote-desktop-20261116/runtime/usr/bin/bwrap"
    mounts = {
        **{Path(path): path for path in ("/usr", "/etc", "/lib", "/lib64", "/proc")},
        engine["engine"]: "/engine", engine["redis"]: "/runtime/redis-server",
        native: "/native_mysql_worker.py", cold: "/cold/input.gz", Path(__file__).resolve(): "/api_worker.py",
        scope_path.resolve(): "/scope.json",
        app["apps"]: "/apps", app["deps"]: "/deps", template / "bench/sites/assets": "/assets",
    }
    if business_file:
        mounts[business_file.resolve()] = "/workflow_bank.py"
        if business_file.name in {"api_marley_period.py", "api_marley_lab.py", "api_marley_catalog.py", "api_marley_census.py", "api_marley_ward.py", "api_marley_queue.py", "api_marley_missing.py", "api_marley_resource.py", "api_marley_records.py", "api_marley_directory.py", "api_marley_bed.py", "api_marley_rx.py", "api_marley_window.py", "api_marley_identity.py"}:
            mounts[Path(__file__).with_name("api_marley_sites.py").resolve()] = "/period_common.py"
        if business_file.name == "api_marley_bed.py":
            mounts[Path(__file__).with_name("api_marley_directory.py").resolve()] = "/directory_common.py"
        if business_file.name == "api_marley_ward.py":
            mounts[Path(__file__).with_name("api_marley_census.py").resolve()] = "/census_common.py"
            mounts[Path(__file__).with_name("ward_readback.py").resolve()] = "/ward_readback.py"
        if business_file.name == "api_marley_identity.py":
            mounts[Path(__file__).with_name("s017_scorer.py").resolve()] = "/s017_scorer.py"
    scope = json.loads(scope_path.read_text())
    receipts = []
    with tempfile.TemporaryDirectory(prefix="his500m.", dir="/tmp") as scratch:
        work = Path(scratch)
        (work / "private.json").write_text('{"family":"marley"}')
        command = [bwrap, "--unshare-user", "--unshare-net", "--unshare-pid", "--unshare-ipc",
                   "--unshare-uts", "--new-session", "--die-with-parent", "--uid", "65534",
                   "--gid", "65534", "--cap-drop", "ALL", "--clearenv", "--setenv", "LANG", "C.UTF-8"]
        for source, target in mounts.items():
            command += ["--ro-bind", str(source), target]
        command += ["--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin", "--dev", "/dev",
                    "--tmpfs", "/tmp", "--bind", scratch, "/work", "--chdir", "/work", "--",
                    "/usr/bin/python3", "-Bu", "/api_worker.py"]
        tracking(phase="preflight", step=0, of=1, unit="clones")
        request = {"site": case.hospital, "initial": case.baseline_sha256, "encryption_key": json.loads(site.read_text())["encryption_key"]}
        output = subprocess.run(command, input=json.dumps(request), text=True, encoding="utf-8",
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=work, timeout=240)
        if output.returncode:
            raise RuntimeError(f"private Marley worker exited {output.returncode}")
        results = [json.loads(row) for row in output.stdout.splitlines()]
        if any("fatal" in row for row in results):
            raise RuntimeError(next(row["fatal"] for row in results if "fatal" in row))
        if results[0].get("ready") is not True or results[0]["baseline"] != case.baseline_sha256:
            raise RuntimeError("Marley private API readiness receipt missing")
        tracking(phase="preflight", step=1, of=1, unit="clones")
        receipts = results[1:]
        if {r["task"] for r in receipts} != scope.keys() or len(receipts) != len(scope):
            raise RuntimeError("Marley API manifest and receipts disagree")
        for index, record in enumerate(receipts, 1):
            record["site"] = "h30/" + case.hospital
            print("API_AUDIT " + json.dumps(record, ensure_ascii=False), flush=True)
            tracking(phase="eval", step=index, of=len(scope), m={"checked": index})
    passed = sum(rec["status"] == "api_pass" for rec in receipts)
    summary = {"mode": business_file.stem if business_file else "api_marley",
               "receipt_count": len(receipts), "api_passed": passed,
               "fixture_sha256": case.fixture_sha256, "cleanup": not Path(scratch).exists(),
               "receipts": receipts}
    if "setup_sha256" in results[0]:
        summary.update(site="h30/" + case.hospital, setup_sha256=results[0]["setup_sha256"])
    (evidence / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    tracking(phase="export", step=1, of=1, m={"checked": len(receipts), "api_passed": passed})
    if business_file and business_file.name in {"api_marley_sites.py", "api_marley_period.py", "api_marley_lab.py", "api_marley_catalog.py", "api_marley_census.py", "api_marley_ward.py", "api_marley_queue.py", "api_marley_missing.py", "api_marley_resource.py", "api_marley_records.py", "api_marley_directory.py", "api_marley_bed.py", "api_marley_rx.py", "api_marley_window.py", "api_marley_identity.py"}:
        return summary


if __name__ == "__main__":
    runtime_worker()
