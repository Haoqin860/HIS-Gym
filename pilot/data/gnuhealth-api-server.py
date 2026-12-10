"""Bind the installed Tryton WSGI interface to a private Unix socket."""
import json
import sys
from contextlib import closing
from pathlib import Path

from trytond.config import config

config.update_etc(sys.argv[1])

from psycopg2 import connect
from trytond.pool import Pool
from trytond.res.user import User
from trytond.wsgi import app
from werkzeug.serving import WSGIRequestHandler, make_server


class PrivateHandler(WSGIRequestHandler):
    def make_environ(self):
        environ = super().make_environ()
        environ["REMOTE_ADDR"] = "127.0.0.1"
        return environ

    def log_request(self, code="-", size="-"):
        pass


with closing(connect("")) as database, database, database.cursor() as cursor:
    cursor.execute("DELETE FROM ir_session")
    for login, password in json.load(sys.stdin).items():
        cursor.execute(
            "UPDATE res_user SET password_hash=%s WHERE login=%s AND active",
            (User.hash_password(password), login),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("original station unavailable in private clone")

Pool.start()
server = make_server("unix://" + sys.argv[2], 0, app, request_handler=PrivateHandler)
Path(sys.argv[3]).write_text("ready\n")
server.serve_forever()
