"""Marley ward handoff on the pinned database clone, using a single ordinary Nursing User."""

import json
import secrets
import sys
from pathlib import Path

if __package__:
    from . import occupancy_events as events
    from . import occupancy_marley_data as data
    from . import occupancy_marley_ui as ui
else:
    import occupancy_events as events
    import occupancy_marley_data as data
    import occupancy_marley_ui as ui

shared, marley, check, _guard = data.shared, data.marley, data.check, data.ward._guard


def _serve(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output):
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(
        len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/" and baseline == case.baseline_sha256,
        "occupancy_restore_binding",
    )
    task, profile = request["task"], request["profile"]
    query = events.query(task, profile)
    check(case == marley._CONTACT_CASES[f"p{profile:02}-contact"], "occupancy_site")
    demo = events.events(profile)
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
    zone = _guard("occupancy_setup", data.install, base.SITE, secret, demo)
    stage.write_text("baseline SQL readback")
    oracle = _guard("occupancy_sql_setup", data.Oracle, lambda stmt: sql(stmt, base.DB), task, profile, zone)
    binding = marley._sha(json.dumps([zone, oracle.original], separators=(",", ":")).encode())
    marley._send(
        output,
        {
            "value": {
                "baseline": baseline,
                "role": data.ROLE,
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
            check(browser is None, "occupancy_duplicate_login")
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
            browser = marley._Firefox(base, {**env, "TMPDIR": "/tmp", "FONTCONFIG_FILE": "/work/fonts.conf"})
            stage.write_text("scoped GUI login")
            browser.login(data.ACTOR, secret)
            sid = shared._sid(browser)
            check(sid and sid != "Guest", "occupancy_login")
            desk = ui.Desk(browser, query)
            desk.open(len(oracle.keys))
            check(
                set(desk.routes) == {"/app/inpatient-record/" + k for k in oracle.keys},
                "occupancy_queue_coverage",
            )
            flags = oracle.verify(sid, shared._sid(browser))
            check(flags["role"] and flags["read_only"] and flags["preserved"], "occupancy_post_login")
            return
        check(desk is not None, "occupancy_not_entered")
        if op == "verify":
            desk.inspect()
            oracle.opened = desk.reviewed
            return _guard("occupancy_sql_verify", oracle.verify, sid, shared._sid(browser))
        check(
            shared._sid(browser) == sid
            and browser.evaluate(
                "return location.origin === arguments[0] && location.pathname.startsWith('/app/')"
                " && !Array.from(document.querySelectorAll('input[type=password]'))"
                ".some(el => el.getClientRects().length)",
                marley.ORIGIN,
            ),
            "occupancy_unscoped_session",
        )
        if op == "observe":
            desk.inspect()
            return browser.command("/screenshot")
        if op == "act":
            desk.inspect()
            return browser.act(msg["action"])
        if op == "next":
            return _guard("occupancy_navigation", next, desk.steps)
        raise shared._Diagnostic("occupancy_unknown_command")

    shared._commands(base, handle, sys.stdin, output)


def _entry(*args):
    try:
        _serve(*args)
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    marley._run_native = _entry
    marley._worker()
