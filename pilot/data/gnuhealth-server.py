"""Serve the staged Tryton WSGI app and retain minimal native action receipts."""
import base64
import hashlib
import io
import json
import sys
from contextlib import closing
from pathlib import Path

port_file, audit = map(Path, sys.argv[2:4])
stage_file = port_file.with_name("startup.txt")


def startup(stage):
    stage_file.write_text(stage + "\n")


startup("tryton-config")
from trytond.config import config

config.update_etc(sys.argv[1])

startup("tryton-models")
from trytond.pool import Pool
from trytond.res.user import User

startup("native-wsgi")
from trytond.wsgi import app
from psycopg2 import connect
from werkzeug.serving import WSGIRequestHandler, make_server
from werkzeug.wrappers import Response


class QuietHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        pass


target, patient = map(int, sys.argv[4:6])
model = "model.gnuhealth.appointment."
watched = {model + name for name in ("read", "search_read", "check_in", "miss_out")}


def install_station_credentials():
    credentials = json.load(sys.stdin)
    if set(credentials) != {"dxqa_front", "dxqa_doctor"}:
        raise ValueError("GNU Health station credentials are incomplete")
    # PGHOST is the disposable socket, and PGDATABASE is the restored clone.
    with closing(connect("")) as database, database, database.cursor() as cursor:
        for login, password in credentials.items():
            cursor.execute(
                "UPDATE res_user SET password_hash=%s WHERE login=%s AND active",
                (User.hash_password(password), login),
            )
            if cursor.rowcount != 1:
                raise ValueError("GNU Health original station account unavailable")


def native_with_receipts(environ, start_response):
    auth = environ.get("HTTP_AUTHORIZATION", "")
    if not (
        environ.get("REQUEST_METHOD") == "POST"
        and environ.get("PATH_INFO") == "/gh_dx_l1/"
        and auth.startswith("Session ")
        and environ.get("CONTENT_TYPE", "").startswith("application/json")
    ):
        return app(environ, start_response)
    size = int(environ.get("CONTENT_LENGTH") or 0)
    data = environ["wsgi.input"].read(size)
    environ["wsgi.input"] = io.BytesIO(data)
    try:
        request = json.loads(data)
        method = request["method"]
        if method not in watched:
            return app(environ, start_response)
        _, uid, session = base64.b64decode(auth[8:]).decode().split(":", 2)
        uid = int(uid)
    except (ValueError, KeyError, TypeError):
        return app(environ, start_response)

    response = Response.from_app(app, environ)
    if response.status_code == 200:
        value = response.get_json(silent=True)
        if isinstance(value, dict) and "result" in value and not value.get("error"):
            op = method.removeprefix(model)
            records = value["result"]
            event = None
            if op in {"check_in", "miss_out"} and request["params"][0] == [target]:
                event = {"operation": op}
            elif op in {"read", "search_read"} and isinstance(records, list):
                for record in records:
                    if (record.get("id") == target and record.get("patient") == patient
                            and record.get("state") in {"confirmed", "checked_in", "no_show"}):
                        event = {"operation": "read", "state": record["state"]}
                        break
            if event is not None:
                event["uid"] = uid
                event["session"] = hashlib.sha256(session.encode()).hexdigest()
                with audit.open("a") as receipt:
                    receipt.write(json.dumps(event) + "\n")
    return response(environ, start_response)


startup("station-passwords")
install_station_credentials()
startup("native-pool")
Pool.start()
startup("loopback-listener")
server = make_server("127.0.0.1", 0, native_with_receipts, request_handler=QuietHandler)
port_file.write_text(str(server.server_port))
server.serve_forever()
