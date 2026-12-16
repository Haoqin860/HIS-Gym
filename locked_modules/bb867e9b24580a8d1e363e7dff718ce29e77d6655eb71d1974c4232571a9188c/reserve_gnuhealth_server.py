"""Private new appointment WSGI listener. Persist only fixed session, cohort and write event codes."""

import base64
import io
import json
import sys
from contextlib import closing
from pathlib import Path


def _cohort(result, expected):
    if (
        not isinstance(result, list)
        or not expected
        or len(result) != len(expected)
        or len(set(expected)) != len(expected)
    ):
        return False
    ids = [r.get("id") if isinstance(r, dict) else r for r in result]
    return all(type(k) is int and k > 0 for k in ids) and sorted(ids) == sorted(expected)


def serve():
    from trytond.config import config

    config.update_etc(sys.argv[1])
    from psycopg2 import connect
    from trytond.pool import Pool
    from trytond.res.user import User
    from trytond.wsgi import app
    from werkzeug.serving import WSGIRequestHandler, make_server
    from werkzeug.wrappers import Response

    class Quiet(WSGIRequestHandler):
        def log_request(self, code="-", size="-"):
            pass

    credentials = json.load(sys.stdin)
    login = credentials["login"]
    uid = credentials["uid"]
    with closing(connect("")) as db, db, db.cursor() as cursor:
        cursor.execute(
            "UPDATE res_user SET password_hash=%s WHERE active AND login=%s AND id=%s AND id>1",
            (User.hash_password(credentials.pop("password")), login, uid),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("booking_station")
    Pool.start()
    port, receipt = map(Path, sys.argv[2:4])
    session = None

    def note(event):
        with receipt.open("a") as out:
            out.write(event + "\n")

    def witnessed(environ, start_response):
        nonlocal session
        if (
            environ.get("REQUEST_METHOD") != "POST"
            or environ.get("PATH_INFO") != "/" + credentials["database"] + "/"
            or not environ.get("CONTENT_TYPE", "").startswith("application/json")
        ):
            return app(environ, start_response)
        payload = environ["wsgi.input"].read(int(environ["CONTENT_LENGTH"]))
        environ["wsgi.input"] = io.BytesIO(payload)
        request = json.loads(payload)
        method = request["method"]
        auth = environ.get("HTTP_AUTHORIZATION", "")
        if (auth.startswith("Session ") and auth != session) or (
            method == "common.db.login" and request["params"][0] != login
        ):
            note("actor_change")
            return Response(status=403)(environ, start_response)
        if (
            method.startswith(("model.party.", "model.gnuhealth."))
            and method.rsplit(".", 1)[1]
            in {
                "create",
                "write",
                "delete",
                "copy",
                "merge",
                "replace",
                "cancel",
                "draft",
                "done",
                "validate",
                "set_done",
                "confirm",
                "check_in",
                "no_show",
                "user_cancel",
                "center_cancel",
                "free",
                "schedule",
            }
            or method.startswith(("wizard.party.replace.", "wizard.gnuhealth.patient.merge."))
        ):
            if method == "model.gnuhealth.appointment.create" and auth and auth == session:
                inputs = request.get("params")
                rows = inputs[0] if type(inputs) is list and inputs else None
                if (
                    type(rows) is list
                    and len(rows) == 1
                    and type(rows[0]) is dict
                    and not rows[0].get("name")
                ):
                    note("create")
                else:
                    note("mutation")
            else:
                note("mutation")
        if method not in {
            "common.db.login",
            "common.db.logout",
            "model.gnuhealth.appointment.search",
            "model.gnuhealth.appointment.read",
            "model.gnuhealth.appointment.search_read",
        }:
            return app(environ, start_response)

        response = Response.from_app(app, environ)
        value = response.get_json(silent=True)
        if response.status_code == 200 and isinstance(value, dict) and not value.get("error"):
            result = value.get("result")
            if method == "common.db.login":
                if session or not (
                    isinstance(result, list) and len(result) == 2 and result[0] == uid and result[1]
                ):
                    note("actor_change")
                else:
                    raw = f"{login}:{uid}:{result[1]}".encode()
                    session = "Session " + base64.b64encode(raw).decode()
                    note("login")
            elif method == "common.db.logout":
                note("actor_change")
            elif session and auth == session and isinstance(result, list) and result:
                if _cohort(result, credentials["cohort"]):
                    note("cohort")
                if method != "model.gnuhealth.appointment.search":
                    note("booking_read")
        return response(environ, start_response)

    server = make_server("127.0.0.1", 0, witnessed, request_handler=Quiet)
    port.write_text(str(server.server_port))
    server.serve_forever()


if __name__ == "__main__":
    serve()
