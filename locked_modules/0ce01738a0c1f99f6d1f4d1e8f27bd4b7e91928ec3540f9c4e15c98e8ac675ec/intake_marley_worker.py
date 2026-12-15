"""Isolated Marley Patient UID validation. No route or record supplies a visible code."""

from __future__ import annotations

import json
import re
import secrets
import sys
from pathlib import Path

if __package__:
    from . import intake_events as events
    from . import marley_worker as shared
else:
    import intake_events as events
    import reader as shared

marley = shared.marley
ROLE, ACTOR = shared.ROLE, shared.ACTOR
check = shared.check


def _prepare(base, uid_rows, sql):
    # Only the just-created synthetic patients have any UID assigned here.
    # Refuse collisions and any preexisting value, and verify each row later.
    documents = [x["credential"] for x in uid_rows]
    check(len(documents) == len(set(documents)) == 3, "intake_documents")
    docs = ",".join(map(shared.Oracle.quote, documents))
    check(
        sql("SELECT COUNT(*) FROM " + TABLE + " WHERE uid IN (" + docs + ")", base.DB) == "0",
        "intake_collision",
    )
    statements = []
    for r in uid_rows:
        statements.append(
            "UPDATE "
            + TABLE
            + " SET uid="
            + shared.Oracle.quote(r["credential"])
            + " WHERE name="
            + shared.Oracle.quote(r["code"])
            + " AND (uid IS NULL OR uid='')"
        )
    sql("START TRANSACTION; " + "; ".join(statements) + "; COMMIT", base.DB)


TABLE = chr(96) + "tabPatient" + chr(96)


class Oracle(shared.Oracle):
    def __init__(self, sql, rows, profile):
        super().__init__(sql, rows)
        self.profile = profile
        self.request = events.query(events.TASK, profile)
        self.records, self.proof = self.identities()

    def identities(self):
        cohort = self.rows("tabPatient", (*shared.FIELDS, "uid"), "patient_name=" + self.quote(self.title))
        observed = [
            dict(code=c, name=n, birthDate=b, telephone=t, active=status == "Active", credential=u)
            for c, n, b, t, status, doc, u in cohort
            if doc == 0 and status in ("Active", "Disabled")
        ]
        check(observed and len(observed) == len(cohort), "intake_status")
        stamp = events.witness(self.profile, observed)
        eligible = "status='Active' AND docstatus=0"
        uid = self.request["credential"]
        chosen = self.rows("tabPatient", ("name",), eligible + " AND uid=" + self.quote(uid))
        other = self.rows(
            "tabPatient",
            ("name",),
            eligible + " AND patient_name=" + self.quote(self.title) + " AND uid<>" + self.quote(uid),
        )
        check(len(chosen) == len(other) == 1 and chosen != other, "intake_unique")
        return dict(
            kind="tax",
            suffix=uid[-4:],
            decision="reuse",
            code=chosen[0][0],
            excluded=other[0][0],
            matches=len(chosen),
        ), stamp

    def verify(self, sid, current):
        result = super().verify(sid, current)
        if result["preserved"]:
            check(self.identities() == (self.records, self.proof), "intake_repeat")
        return dict(result, records=self.records, events_sha256=self.proof)


def _width(js):
    # Five-digit site numbers, independent of an 11 digit mobile number, the
    # nonnumeric tax prefix, and the four digit date components.
    return js.replace("[0-9]{8}", "[0-9]{5}").replace("m.index + 8", "m.index + 5")


_LIST = _width(shared._LIST)
_FORM = _width(shared._FORM)


class Desk(shared.Desk):
    def listing(self):
        return marley._wait(
            lambda: self.browser.evaluate(_LIST), "Marley two visible Patient links unavailable", timeout=25
        )

    def row(self, index):
        rows = self.listing()
        check({r["route"] for r in rows} == set(self.queue), "intake_queue")
        self.route = self.queue[index]
        found = next(r for r in rows if r["route"] == self.route)
        self.record = {}
        if found["code"]:
            self.record["code"] = found["code"]
        return found["action"]

    def visible(self):
        for field, key, pattern in (("code", "code", r"[1-9][0-9]{4}"), ("uid", "credential", r"TX[0-9]{7}")):
            if key in self.record:
                continue
            previous = None

            def probe():
                nonlocal previous
                value = self.browser.evaluate(_FORM, self.route, field)
                same = previous == value
                previous = value
                return value if same else None

            try:
                result = marley._wait(probe, "intake_visible", timeout=12)
            except TimeoutError:
                raise shared._Diagnostic("intake_visible_" + field) from None
            if "action" in result:
                return result
            check(re.fullmatch(pattern, result["value"]), "intake_format_" + field)
            self.record[key] = result["value"]
        check(self.route == "/app/patient/" + self.record["code"], "intake_displayed_id")
        return {"record": self.record}


def _serve(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output):
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(
        len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/" and baseline == case.baseline_sha256,
        "Marley restore binding",
    )
    stage = Path("/work/native-phase")
    stage.write_text("site setup")
    profile = request["profile"]
    source = events.events(profile)
    rows = [
        [r["code"], r["name"], r["birthDate"], r["telephone"], "Active" if r["active"] else "Disabled", 0]
        for r in source
    ]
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
    date_format = shared._install(base.SITE, secret, rows)
    stage.write_text("baseline SQL readback")
    _prepare(base, source, sql)
    oracle = Oracle(lambda query: sql(query, base.DB), rows, profile)
    marley._send(
        output,
        {
            "value": {
                "baseline": baseline,
                "cohort": marley._sha(json.dumps(oracle.expected, separators=(",", ":")).encode()),
                "role": ROLE,
                "proof": oracle.proof,
                "date_style": date_format,
            }
        },
    )
    desk = browser = sid = None

    def handle(msg):
        nonlocal desk, browser, sid
        op = msg["operation"]
        value = None
        if op == "enter":
            check(desk is None, "Marley duplicate login")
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
            browser.login(ACTOR, secret)
            sid = shared._sid(browser)
            check(sid and sid != "Guest", "Marley missing scoped session")
            stage.write_text("patient form load")
            desk = Desk(browser, date_format)
            desk.open(rows[0][1], {r[0] for r in rows if r[4] == "Active"})
            receipt = oracle.verify(sid, shared._sid(browser))
            check(
                receipt["role"] and receipt["read_only"] and receipt["preserved"], "Marley post-login scope"
            )
        else:
            check(desk is not None, "Marley missing Desk session")
            if op == "verify":
                value = oracle.verify(sid, shared._sid(browser))
            elif op == "observe":
                check(
                    shared._sid(browser) == sid
                    and browser.evaluate(
                        "return location.origin === arguments[0] && location.pathname.startsWith('/app')"
                        " && !Array.from(document.querySelectorAll('input[type=password]'))"
                        ".some(el => el.getClientRects().length)",
                        marley.ORIGIN,
                    ),
                    "Marley unscoped observation",
                )
                value = browser.command("/screenshot")
            elif op == "act":
                browser.act(msg["action"])
            elif op == "row":
                value = desk.row(msg["index"])
            elif op == "visible":
                value = desk.visible()
            elif op == "back":
                value = browser.evaluate(shared._BACK)
            else:
                raise RuntimeError("Marley unsupported operation")
        return value

    shared._commands(base, handle, sys.stdin, output)


def _entry(*args):
    try:
        _serve(*args)
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    marley._run_native = _entry
    marley._worker()
