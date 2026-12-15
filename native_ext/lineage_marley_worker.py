"""Native Desk runner and independent laboratory verification, isolated per episode."""

import base64
import json
import secrets
import sys
from pathlib import Path

if __package__:
    from . import lineage_marley_data as base
else:
    import lineage_marley_data as base

paired, ward, shared, check, marley = base.paired, base.ward, base.shared, base.check, base.marley


def _serve(
    base,
    case,
    cfg,
    env,
    password,
    sql,
    reset,
    fingerprint,
    initial,
    request,
    output,
    *,
    data,
    ui,
    trace_frames,
):
    events = data.events
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(
        len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/" and baseline == case.baseline_sha256,
        "ward_restore_binding",
    )
    task, profile = request["task"], request["profile"]
    query = events.query(task, profile)
    check(case == marley._CONTACT_CASES[f"p{profile:02}-contact"], "ward_site")
    db = lambda stmt: sql(stmt, base.DB)
    zone = ward._guard("lineage_zone", paired._site_zone, db)
    role = events.GRANT
    stage = Path("/work/native-phase")
    stage.write_text("site setup")
    appenv = shared._configure(base, env, password)
    stage.write_text("redis startup")
    redis = base.start(
        [
            "/runtime/redis-server",
            "--bind",
            "127.0.0.1",
            "--port",
            "6379",
            "--save",
            "",
            "--appendonly",
            "no",
            "--dir",
            "/work",
        ],
        {**env, "LD_LIBRARY_PATH": "/engine/lib/x86_64-linux-gnu"},
    )
    marley._wait(lambda: shared._listen(redis, 6379), "Marley Redis startup", timeout=15)
    stage.write_text("station role bootstrap")
    secret = secrets.token_urlsafe(28)
    ward._guard("lineage_setup", data.install, base.SITE, secret, task, profile, zone)
    stage.write_text("baseline SQL readback")
    oracle = ward._guard("lineage_sql_setup", data.Oracle, db, task, profile, zone)
    binding = marley._sha(
        json.dumps([events.VERSION, role, zone, oracle.original], separators=(",", ":")).encode()
    )
    marley._send(
        output,
        {
            "value": {
                "baseline": baseline,
                "role": role,
                "cohort": binding,
                "events_sha256": oracle.initial_witness,
            }
        },
    )
    trace = []
    browser = desk = sid = None

    def handle(msg):
        nonlocal browser, desk, sid
        op = msg["operation"]
        if op == "enter":
            check(browser is None, "ward_duplicate_login")
            stage.write_text("desk startup")
            app = base.start(
                [
                    "/usr/bin/python3",
                    "-B",
                    "-m",
                    "gunicorn",
                    "--chdir",
                    appenv["SITES_PATH"],
                    "--bind",
                    "127.0.0.1:8000",
                    "--workers",
                    "1",
                    "--threads",
                    "4",
                    "--timeout",
                    "70",
                    "--error-logfile",
                    "-",
                    "wsgi_native:application",
                ],
                appenv,
            )
            marley._wait(lambda: shared._listen(app, 8000), "Marley Desk startup", timeout=20)
            stage.write_text("firefox session startup")
            browser = ward._guard(
                "lineage_browser",
                marley._Firefox,
                base,
                {**env, "TMPDIR": "/tmp", "FONTCONFIG_FILE": "/work/fonts.conf"},
            )
            stage.write_text("scoped GUI login")
            ward._guard("lineage_login", browser.login, data.actor(task), secret)
            sid = shared._sid(browser)
            check(sid and sid != "Guest", "ward_login")
            desk = ward._guard("lineage_screen", ui.Desk, browser, query)
            ward._guard("lineage_open", desk.open)
            flags = ward._guard(
                "lineage_before_task", oracle.verify, sid, ward._guard("lineage_active", shared._sid, browser)
            )
            check(
                flags["role"] and flags["read_only"] and flags["preserved"],
                "lineage_enter_readonly",
            )
            return
        check(desk is not None, "ward_not_entered")
        if op == "verify":
            result = ward._guard("lineage_sql_verify", oracle.verify, sid, shared._sid(browser))
            if not trace_frames:
                return result
            # The final observation is a post-action terminal proof only.
            # A policy never sees it, even when its last step used the budget.
            check(len(trace) > 1, "lineage_no_frames")
            return dict(result, trace=trace[:-1])
        check(
            shared._sid(browser) == sid
            and browser.evaluate(
                "return location.origin === arguments[0] && location.pathname.startsWith('/app/')"
                " && !Array.from(document.querySelectorAll('input[type=password]'))"
                ".some(el => el.getClientRects().length)",
                marley.ORIGIN,
            ),
            "ward_unscoped_session",
        )
        if op == "observe":
            if not trace_frames:
                return browser.command("/screenshot")
            before = desk.visible()
            png = browser.command("/screenshot")
            after = desk.visible()
            evidence = ui.stable_view(before, after)
            trace.append(dict(sha256=marley._sha(base64.b64decode(png, validate=True)), visible=evidence))
            return png
        if op == "act":
            return browser.act(msg["action"])
        if op == "next":
            result = ward._guard("lineage_navigation", next, desk.steps)
            return result
        raise shared._Diagnostic("ward_unknown_command")

    shared._commands(base, handle, sys.stdin, output)


def launch(data, ui, *, trace_frames):
    def _entry(*args):
        try:
            _serve(*args, data=data, ui=ui, trace_frames=trace_frames)
        except shared._Diagnostic as exc:
            raise RuntimeError("Marley " + str(exc)) from None

    marley._run_native = _entry
    marley._worker()
