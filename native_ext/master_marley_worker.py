"""Native Desk runner and independent directory verification, isolated per episode."""

import json
import secrets
import sys
from pathlib import Path

if __package__:
    from . import master_marley_data as data
    from . import master_marley_ui as ui
else:
    import master_marley_data as data
    import master_marley_ui as ui

paired, ward, shared, check = data.paired, data.ward, data.shared, data.check
marley, events = shared.marley, data.events


def _serve(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output):
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(
        len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/" and baseline == case.baseline_sha256,
        "ward_restore_binding",
    )
    task, profile = request["task"], request["profile"]
    query = events.query(task, profile)
    check(case == marley._CONTACT_CASES[f"p{profile:02}-contact"], "ward_site")
    db = lambda stmt: sql(stmt, base.DB)
    zone = ward._guard("master_zone", paired._site_zone, db)
    role = events.GRANT[task]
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
    ward._guard("master_setup", data.install, base.SITE, secret, task, profile, zone)
    stage.write_text("baseline SQL readback")
    oracle = ward._guard("master_sql_setup", data.Oracle, db, task, profile, zone)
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
                "master_browser",
                marley._Firefox,
                base,
                {**env, "TMPDIR": "/tmp", "FONTCONFIG_FILE": "/work/fonts.conf"},
            )
            stage.write_text("scoped GUI login")
            ward._guard("master_login", browser.login, data.actor(task), secret)
            sid = shared._sid(browser)
            check(sid and sid != "Guest", "ward_login")
            desk = ward._guard("master_screen", ui.Desk, browser, query)
            ward._guard("master_open", desk.open)
            flags = ward._guard(
                "master_before_task", oracle.verify, sid, ward._guard("master_active", shared._sid, browser)
            )
            check(
                flags["role"] and flags["read_only"] and flags["preserved"],
                "master_enter_readonly",
            )
            return
        check(desk is not None, "ward_not_entered")
        if op == "verify":
            return ward._guard("master_sql_verify", oracle.verify, sid, shared._sid(browser))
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
            return browser.command("/screenshot")
        if op == "act":
            return browser.act(msg["action"])
        if op == "next":
            result = ward._guard("master_navigation", next, desk.steps)
            return result
        raise shared._Diagnostic("ward_unknown_command")

    shared._commands(base, handle, sys.stdin, output)


def _entry(*args):
    try:
        _serve(*args)
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    marley._run_native = _entry
    marley._worker()
