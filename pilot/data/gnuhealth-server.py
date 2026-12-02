"""Serve the staged Tryton WSGI app and retain minimal native action receipts."""
import base64
import hashlib
import io
import json
import sys
from pathlib import Path

from trytond.config import config

config.update_etc(sys.argv[1])

from trytond.pool import Pool
from trytond.wsgi import app
from werkzeug.serving import WSGIRequestHandler, make_server
from werkzeug.wrappers import Response


class QuietHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        pass


port_file, audit = map(Path, sys.argv[2:4])
target, patient = map(int, sys.argv[4:6])
model = "model.gnuhealth.appointment."
watched = {model + name for name in ("read", "search_read", "check_in", "miss_out")}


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


Pool.start()
server = make_server("127.0.0.1", 0, native_with_receipts, request_handler=QuietHandler)
port_file.write_text(str(server.server_port))
server.serve_forever()
