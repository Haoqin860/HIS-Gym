"""Native Desk runner and independent posting verification, isolated per episode."""

import json
import secrets
import sys
from pathlib import Path

if __package__:
    from . import posting_marley_data as data
    from . import posting_marley_ui as ui
else:
    import posting_marley_data as data
    import posting_marley_ui as ui

paired, ward, shared, check = data.paired, data.ward, data.shared, data.check
marley, events = shared.marley, data.events
ACTOR, ROLE, BASE = data.ACTOR, data.ROLE, ui.BASE
_install, Oracle, Desk = data.install, data.Oracle, ui.Desk


def _serve(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output):
    list_path = BASE + "/"
    station = sys.modules[__name__]
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(
        len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/" and baseline == case.baseline_sha256,
        "ward_restore_binding",
    )
    task, profile = request["task"], request["profile"]
    query = station.events.query(task, profile)
    check(case == marley._CONTACT_CASES[f"p{profile:02}-contact"], "ward_site")
    db = lambda stmt: sql(stmt, base.DB)
    zone = ward._guard("posting_zone", paired._site_zone, db)
    demo = {"records": events.events(profile)}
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
    ward._guard("posting_setup", station._install, base.SITE, secret, demo, zone)
    stage.write_text("baseline SQL readback")
    oracle = ward._guard("posting_sql_setup", station.Oracle, db, demo, task, profile, zone)
    binding = marley._sha(
        json.dumps(
            [events.VERSION, sorted(data.TYPES.values()), zone, oracle.original], separators=(",", ":")
        ).encode()
    )
    marley._send(
        output,
        {
            "value": {
                "baseline": baseline,
                "role": station.ROLE,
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
                "posting_browser",
                marley._Firefox,
                base,
                {**env, "TMPDIR": "/tmp", "FONTCONFIG_FILE": "/work/fonts.conf"},
            )
            stage.write_text("scoped GUI login")
            ward._guard("posting_login", browser.login, station.ACTOR, secret)
            sid = ward._guard("posting_session", shared._sid, browser)
            check(sid and sid != "Guest", "ward_login")
            desk = ward._guard("posting_screen", station.Desk, browser, query)
            ward._guard("posting_open", desk.open, len(oracle.keys))
            check(set(desk.routes) == {list_path + k for k in oracle.keys}, "ward_queue_coverage")
            flags = ward._guard(
                "posting_before_task", oracle.verify, sid, ward._guard("posting_active", shared._sid, browser)
            )
            check(flags["role"] and flags["read_only"] and flags["preserved"], "ward_post_login")
            return
        check(desk is not None, "ward_not_entered")
        if op == "verify":
            return ward._guard("posting_sql_verify", oracle.verify, sid, shared._sid(browser))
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
            oracle.opened = desk.opened() or oracle.opened
            return browser.command("/screenshot")
        if op == "act":
            return browser.act(msg["action"])
        if op == "next":
            result = ward._guard("posting_navigation", next, desk.steps)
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
