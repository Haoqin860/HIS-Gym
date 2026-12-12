"""Recheck Ozone P05 without overlapping requests during cold application deployment.

The G02 archive supplies a known local outpatient visit type and location.
Only the new, synthetic UT-3972D48426CE lookup is evaluated here.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
import time
from pathlib import Path

from . import mrs_link_worker as worker
from .opd_review import LINK, RULES, handoff, link_tests

MODE = "api_mrs_link"
VERSION = "mrs-link-ozone-p05-v2"
SITES = ("H30-OZONE-P05",)
RELEASE = "his-gym-preflight-r81455a73371a9c08-20261201"
ROOT = Path(__file__).parent.resolve()
PINS = json.loads((ROOT / "data/visit-assets.json").read_bytes())
RULE = RULES[LINK]
STAGES = (
    "inputs",
    "launch",
    "database",
    "application",
    "web_context",
    "session_ready",
    *worker.STAGES,
    "verification",
)
GOOD = handoff("a", "b", "c")
CHECKS = set(link_tests(GOOD, GOOD, handoff("t", "d", "e"), handoff("f", "b", "c"))) | {
    "all_three_chains_match_sql",
    "distinct_same_name_same_clock",
    "later_visit_same_patient",
    "protected_scope_unchanged",
}


def require(condition):
    if not condition:
        raise ValueError("invalid native visit proof")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def tree(directory):
    h = hashlib.sha256()
    for file in sorted(directory.rglob("*")):
        if file.is_file():
            h.update(
                str(file.relative_to(directory)).encode()
                + b"\0"
                + bytes.fromhex(digest(file))
            )
    return h.hexdigest()


def bound(path, want):
    require(path.is_file() and not path.is_symlink() and digest(path) == want)
    return path


def isolated_args(operator):
    return [
        str(operator / "his-remote-desktop-20261116/runtime/usr/bin/bwrap"),
        "--unshare-user",
        "--unshare-net",
        "--unshare-pid",
        "--unshare-ipc",
        "--new-session",
        "--die-with-parent",
        "--uid",
        "65534",
        "--gid",
        "65534",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--setenv",
        "PATH",
        "/usr/bin:/bin",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "TZ",
        "UTC",
        "--setenv",
        "PYTHONPATH",
        "/",
        "--symlink",
        "usr/bin",
        "/bin",
        "--symlink",
        "usr/sbin",
        "/sbin",
        # H30 is itself containerized. Match its replay driver and reuse
        # the existing procfs read-only, without creating a nested mount.
        "--ro-bind",
        "/proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
    ]


# Only the disposable launch harness changes. A 4 s socket timeout while
# Tomcat deploys can leave many initial session requests queued concurrently.
# Pass the existing absolute deadline to this one startup call. Once serving,
# HTTP errors are still handled by the original bounded loop, never as success.
STARTUP_SHA = "ff43b6062ee63f56548866fc897266ddd7e94d199e839dcada92ab7d4b3f65ac"


def startup_driver(source, destination):
    raw = source.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == PINS["files"]["openmrs_worker.py"])
    for old, new in (
        (
            b"timeout=4 if readiness else 40",
            b"timeout=max(0.001, readiness - time.monotonic()) if readiness else 40",
        ),
        (b"readiness=True)", b"readiness=deadline)"),
    ):
        require(raw.count(old) == 1)
        raw = raw.replace(old, new)
    require(hashlib.sha256(raw).hexdigest() == STARTUP_SHA)
    with destination.open("xb") as out:
        out.write(raw)
    return bound(destination, STARTUP_SHA)


def inputs(project, site, launch):
    require(site in SITES)
    _, label, num = site.split("-")
    family = label.lower()
    operator = project.parent / "yangwang"
    source = operator / "five-his-six-profiles-expansion-20261125"
    release = project / "benchmarks" / RELEASE / "h30"
    assets = project / "benchmarks/his-gym-preflight-20261201/h30"
    cold = assets / "cold" / site
    pins = PINS["sites"][site]
    program = PINS["products"][family]
    software = bound(
        assets / "programs" / family / "native-application-input.tar.gz",
        program["program"],
    )

    profile = source / f"runtime/{family}-w9/operator-private/{family}/profiles" / site
    driver = json.loads(
        bound(profile / "driver-config-private.json", pins["driver"]).read_bytes()
    )
    require(driver["program_cache_input_tar_sha256"] == program["program"])
    opens = [
        v for v in driver["commands"]["openmrs"]["args"] if v.startswith("--add-opens=")
    ]
    record = json.loads((profile / "application-login-private.json").read_bytes())

    docs = (
        source
        / "exports/api-training-cards-compact-20261128T122944Z/docs"
        / family
        / site
        / "G02"
    )
    (card,) = [p for p in docs.glob("*.md") if digest(p) == pins["template"]]
    text = card.read_text()
    require("OUTPATIENT-VISIT-REVIEW" in text.splitlines()[0])
    blocks = [
        json.loads(x) for x in re.findall(r"```json\s*(.*?)\s*```", text, re.DOTALL)
    ]
    template = worker.uid(blocks[2]["variables"]["fixture_uuid_1"]["value"])
    cfg = {
        "family": family,
        "schema": "h30_" + family + "_p" + num[1:],
        "hospital_id": site,
        "application": True,
        "actor": record["username"],
        "password": record["password"],
        "opens": opens,
        "steps": [],
        "portable_site_config": True,
        "role_members": [worker.ROLE],
        "role_provision_trials": ["link"],
        "visit_template": template,
    }

    runtimes = json.loads((assets / "runtime-cache.json").read_bytes())
    (cached,) = [Path(r["root"]) for r in runtimes if r["family"] == family]
    require(
        cached.is_absolute()
        and cached.parent == Path("/tmp")
        and cached.is_dir()
        and cached.resolve() == cached
        and cached.name.startswith("qh-h30-immutable-" + family + "-")
    )
    args = isolated_args(operator)
    mounts = {x: Path(x) for x in ("/usr", "/etc", "/lib", "/lib64")}
    mounts.update(
        {
            "/engine": project / "runtime/cpu-jail/usr",
            "/program/application.tgz": software,
            "/native_role_worker.py": ROOT / "mrs_link_worker.py",
            "/opd_review.py": ROOT / "opd_review.py",
        }
    )
    for src, target in [
        ("jdk", "/jvm"),
        ("tomcat", "/tomcat"),
        ("modules", "/modules"),
    ]:
        require(tree(cached / src) == program[src])
        mounts[target] = cached / src
    for name, target in [
        ("native_mysql_worker.py", "/program.py"),
        ("openmrs_worker.py", "/openmrs_worker.py"),
    ]:
        mounts[target] = bound(release / name, PINS["files"][name])
    mounts["/openmrs_worker.py"] = startup_driver(
        mounts["/openmrs_worker.py"], launch / "openmrs_worker.py"
    )
    for name, target in [
        ("g02-visit-review.sql.gz", "/cold/input.gz"),
        ("native-files.tar.gz", "/cold/files.tgz"),
        ("restore-config-private.tar.gz", "/cold/restore-configuration.tgz"),
    ]:
        mounts[target] = bound(cold / name, pins[name])
    if family == "bahmni":
        mounts.update(
            {
                "/mysql": operator / "bahmni-hospitals/h01/payload/openmrs-db/usr",
                "/shared": operator / "four-his-control-20261112/shared-runtime-libs",
            }
        )
    for target, path in mounts.items():
        require(path.exists())
        args.extend(["--ro-bind", str(path), target])
    return cfg, args


def validate(raw):
    require(
        raw.get("status") == "PASS"
        and all(
            raw.get(k) is True
            for k in (
                "native_database_restored",
                "database_identity_verified",
                "native_login",
                "business_link",
                "reset",
                "files_reset",
                "services_closed",
            )
        )
    )
    require(type(raw["tables"]) is int and raw["tables"] > len(worker.EXPECTED))
    require(re.fullmatch("[0-9a-f]{64}", raw["baseline_sha256"]))
    require(type(raw["trials"]) is list and len(raw["trials"]) == 1)
    detail = raw["trials"][0]
    require(
        set(detail["checks"]) == CHECKS
        and all(v is True for v in detail["checks"].values())
    )
    require(
        detail["native_actor_verified"] is True
        and detail["read_only_role_verified"] is True
    )
    require(detail["direct_grants"] == list(worker.PRIVILEGES))
    count = detail["protected_tables"]
    require(
        type(count) is int
        and raw["tables"] - len(worker.TECHNICAL) <= count <= raw["tables"]
    )
    require(
        type(detail["changed_technical_tables"]) is list
        and set(detail["changed_technical_tables"]) <= worker.TECHNICAL
    )
    return {
        k: detail[k]
        for k in (
            "protected_tables",
            "changed_technical_tables",
            "checks",
            "direct_grants",
            "native_actor_verified",
            "read_only_role_verified",
        )
    }


def request_failure(work):
    # Only a fixed request category and a numeric HTTP status can be exported.
    path = work / "request-failure"
    if path.is_file() and not path.is_symlink() and path.stat().st_size <= 32:
        value = path.read_bytes()
        if re.fullmatch(
            rb"(role|person|user|session|visit|patient) [1-5][0-9]{2}", value
        ):
            op, code = value.decode("ascii").split()
            return {"request": op, "http_status": int(code)}
    return {}


def phase(work):
    if (work / "phase").is_file():
        stage = (work / "phase").read_text()
        if stage in worker.STAGES:
            return stage
    try:
        if (
            json.loads((work / "readiness.json").read_bytes()).get("authenticated")
            is True
        ):
            return "session_ready"
    except (OSError, ValueError, AttributeError):
        pass
    if any(work.glob("tomcat/work/Catalina/*/openmrs")):
        return "web_context"
    if (work / "tomcat").is_dir():
        return "application"
    if (work / "data").is_dir():
        return "database"
    return "launch"


def canonical(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def one_site(project, evidence, site, progress):
    stage = "inputs"
    request_info = {}
    private_line = None
    returncode = None
    try:
        with tempfile.TemporaryDirectory(prefix="mrslink-", dir="/var/tmp") as folder:
            launch = Path(folder)
            cfg, args = inputs(project, site, launch)
            progress(1)
            work = launch / "isolated"
            work.mkdir(mode=0o700)
            (work / "private.json").write_text(json.dumps(cfg))
            (work / "private.json").chmod(0o600)
            cmd = args + [
                "--bind",
                str(work),
                "/work",
                "--chdir",
                "/work",
                "--",
                "/usr/bin/python3",
                "-B",
                "/program.py",
            ]
            stage = "launch"
            observed = 1

            with subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            ) as proc:
                deadline = time.monotonic() + 1800
                try:
                    while True:
                        try:
                            _, diagnostic = proc.communicate(timeout=3)
                            break
                        except subprocess.TimeoutExpired:
                            stage = phase(work)
                            require(time.monotonic() < deadline)
                            delta = STAGES.index(stage)
                            if delta > observed:
                                observed = delta
                                progress(delta)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.communicate()
            stage = phase(work)
            returncode = proc.returncode
            request_info = request_failure(work)
            if returncode and stage == "launch":
                for label, pattern in (
                    ("namespaces", b"namespace"),
                    ("proc_mount", b"/proc"),
                    ("mount", b"bind mount"),
                    ("permissions", b"permitted"),
                    ("unsupported", b"Unknown option"),
                ):
                    if pattern in diagnostic:
                        stage = "launch_" + label
                        break
            require(returncode == 0)
            raw = json.loads((work / "result.json").read_bytes())
            if type(raw.get("failed_line")) is int:
                private_line = raw["failed_line"]
            require(not request_info)
            if raw.get("status") == "PASS":
                stage = "verification"
            detail = validate(raw)
            stats = raw["trials"][0]["startup_audit"]
            require(
                type(stats) is dict
                and set(stats) == {"first_logged_second", "session_500"}
                and all(type(n) is int and n >= 0 for n in stats.values())
            )
            print(
                "STARTUP_AUDIT",
                json.dumps({"site": site, "driver_sha256": STARTUP_SHA, **stats}),
                flush=True,
            )
        # The entire isolated tree has been removed before reporting success.
        require(not launch.exists())
    except (
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
        KeyError,
        IndexError,
        subprocess.SubprocessError,
    ) as exc:
        print(
            "SITE_FAILURE",
            json.dumps(
                {
                    "site": site,
                    "stage": stage,
                    "error_type": type(exc).__name__,
                    "worker_line": private_line,
                    "exit": returncode,
                    **request_info,
                }
            ),
            flush=True,
        )
        raise RuntimeError("native visit audit stopped") from None
    key = "h30/" + site
    row = {
        "site": key,
        "task": LINK,
        "role": "staff",
        "native_roles": [worker.ROLE],
        "role_scope": "service",
        "business_api": True,
        "independent_sql": True,
        "status": "api_pass",
        "review_rule_sha256": RULE,
        **detail,
    }
    volume = {
        "site": key,
        "version": VERSION,
        "mode": MODE,
        "fixture_sha256": PINS["sites"][site]["g02-visit-review.sql.gz"],
        "input_sha256": canonical(PINS["sites"][site]),
        "setup_sha256": canonical(worker.fixture(site)),
        "runtime_sha256": canonical(PINS["products"][cfg["family"]]),
        "baseline_sha256": raw["baseline_sha256"],
        "tables": raw["tables"],
        "verified_cold": True,
        "files_reset": True,
        "database_reset": True,
        "cleanup": True,
        "receipts": [row],
    }
    target = evidence / site / "summary.json"
    target.parent.mkdir()
    target.write_text(json.dumps(volume, indent=2) + "\n")
    print("API_AUDIT", json.dumps(row), flush=True)
    print(
        "SITE_AUDIT",
        json.dumps(
            {
                "site": site,
                "verified_cold": True,
                "cleanup": True,
                "passed": 1,
                "summary_sha256": digest(target),
            }
        ),
        flush=True,
    )
    return row


def run(project, evidence, tracking):
    count = len(SITES)
    require(
        len(set(SITES)) == count
        and len({PINS["sites"][s]["g02-visit-review.sql.gz"] for s in SITES}) == count
    )
    config = {
        "tasks": [LINK],
        "sites": count,
        "version": VERSION,
        "read_only": True,
        "synthetic_setup": True,
        "gui": False,
        "least_privilege_validated": False,
        "review_rule_sha256": RULE,
        "shared_component": "OpenMRS",
        "plans": list(SITES),
    }
    print("SITE_CONFIG", json.dumps(config), flush=True)
    tracking(phase="preflight", step=1, of=1, unit="grid", m={"planned_cells": count})
    results = []
    errors = []
    span = len(STAGES)

    def track(step):
        tracking(
            phase="eval",
            step=step,
            of=count * span,
            unit="stages",
            m={
                "checked": len(results) + len(errors),
                "api_passed": len(results),
                "site_errors": len(errors),
            },
        )

    track(0)
    for i, site in enumerate(SITES):
        print("SITE_BEGIN", site, flush=True)
        try:
            results.append(
                one_site(
                    project, evidence, site, lambda n, index=i: track(index * span + n)
                )
            )
        except RuntimeError:
            errors.append(site)
        track((i + 1) * span)
    summary = {
        "mode": MODE,
        "checked": count,
        "api_passed": len(results),
        "per_task": {LINK: len(results)},
        "failed_sites": errors,
        "sites": count,
        "all_clean": not errors,
    }
    (evidence / "summary.json").write_text(
        json.dumps(dict(summary, receipts=results), indent=2) + "\n"
    )
    print("SITE_SUMMARY", json.dumps(summary), flush=True)
    tracking(
        phase="export",
        step=1,
        of=1,
        unit="summary",
        m={"checked": count, "api_passed": len(results), "site_errors": len(errors)},
    )
    return int(bool(errors))
