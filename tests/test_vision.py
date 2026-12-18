"""Exercise the published model bridge against a local stub, without sending real screenshots."""

import base64
import json
import sys
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import patch

from hishub.protocol import Policy


class VisionClient(unittest.TestCase):
    def test_image_message(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                requests.append(
                    (self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                )
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    json.dumps(
                        {"choices": [{"message": {"content": '{"type":"finish","answer":"ok"}'}}]}
                    ).encode()
                )

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with patch.dict(
                    "os.environ",
                    {
                        "HISHUB_MODEL": "loopback-test",
                        "HISHUB_PORT": str(server.server_port),
                        "HISGYM_MODEL": "unused-legacy",
                        "HISGYM_PORT": "1",
                    },
                ):
                    agent = Policy([sys.executable, "examples/vision_agent.py"], timeout=10)
                    agent.start_role("records")
                    png = base64.b64decode(
                        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
                    )
                    action = agent.choose("records", "Review", png, (1, 1))
            finally:
                server.shutdown()
                worker.join()
        self.assertEqual(action, {"type": "finish", "answer": "ok"})
        path, body = requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(body["model"], "loopback-test")
        text, image = body["messages"][1]["content"]
        self.assertEqual(json.loads(text["text"])["role"], "records")
        self.assertEqual(base64.b64decode(image["image_url"]["url"].split(",")[1]), png)
