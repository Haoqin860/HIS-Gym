"""One synthetic Chat Completions check. Default to a private, keyless loopback stub."""

import argparse
import base64
import json
import secrets
import struct
import zlib
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from queue import Empty, Queue
from socketserver import ThreadingTCPServer
from threading import Thread

from .protocol import AgentError, BadAction, Policy, decode
from .vision import PROMPT, PROVIDER_DEADLINE, Vision, read_config, validate_config

SIZE = (1200, 768)
COLORS = {
    "RED": b"\xff\x00\x00",
    "GREEN": b"\x00\xc0\x00",
    "BLUE": b"\x00\x00\xff",
    "YELLOW": b"\xff\xff\x00",
}
ROLE = "visual-check"
TASK = (
    "Read the five colored rectangles from left to right, ignoring the white background. "
    "Return a finish action with answer equal to five uppercase color names separated by "
    "single spaces. Use only RED, GREEN, BLUE or YELLOW. Repetitions are possible."
)


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _challenge():
    """Generate an RGB PNG with no metadata, file input or task data."""
    colors = [secrets.choice(tuple(COLORS)) for _ in range(5)]
    w, h = SIZE
    white = b"\xff" * 3
    margin = b"\0" + white * w
    row = b"\0" + b"".join(white * 20 + COLORS[c] * (w // 5 - 40) + white * 20 for c in colors)
    pixels = margin * (h // 4) + row * (h // 2) + margin * (h // 4)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(pixels))
        + _chunk(b"IEND", b"")
    )
    return png, {"type": "finish", "answer": " ".join(colors)}


def _matches(body, png):
    """Independently check the public request fields at the mock HTTP boundary."""
    (message,) = body["messages"]
    text, image = message["content"]
    prefix = PROMPT + "\n"
    return (
        set(body) == {"model", "messages", "store", "max_completion_tokens"}
        and body["model"] == "mock-vision"
        and body["store"] is False
        and body["max_completion_tokens"] == 512
        and message["role"] == "user"
        and text["type"] == "text"
        and text["text"].startswith(prefix)
        and decode(text["text"][len(prefix):]) == {
            "protocol": "hisgym/1", "role": ROLE, "instruction": TASK, "step": 0,
            "history": [], "width": SIZE[0], "height": SIZE[1],
        }
        and image == {
            "type": "image_url",
            "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode("ascii")},
        }
    )


@contextmanager
def _mock(png, expected):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.connection.settimeout(2)
            size = int(self.headers.get("Content-Length", 0))
            if (
                self.path != "/v1/chat/completions"
                or "Authorization" in self.headers
                or self.headers.get("Content-Type") != "application/json"
                or not 0 < size <= 65536
                or not _matches(decode(self.rfile.read(size)), png)
            ):
                self.send_error(400)
                return
            message = {"role": "assistant", "content": json.dumps(expected)}
            data = json.dumps({"choices": [{"finish_reason": "stop", "message": message}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    class Server(ThreadingTCPServer):
        def handle_error(self, request, client_address):
            # Untrusted requests must never reach stderr or traceback logs.
            pass

    # HTTPServer.server_bind also resolves the host name. Use a numeric bind only.
    with Server(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        try:
            yield validate_config(
                {"base_url": f"http://127.0.0.1:{server.server_address[1]}/v1",
                 "model": "mock-vision", "timeout": 5, "retries": 0},
                native=False, allow_remote=False,
            )
        finally:
            server.shutdown()
            worker.join()


def _probe(cfg, png, expected, *, allow_remote=False):
    # A check has an independent, single-request budget even with a suite config.
    client = Vision({**cfg, "retries": 0}, allow_remote=allow_remote, strict_chat=True)
    policy = Policy(None, client=client)
    policy.start_role(ROLE)
    result = Queue()

    def exercise():
        try:
            action = policy.choose(ROLE, TASK, png, SIZE)
            if action.get("type") != "finish" or "answer" not in action:
                reason = "unexpected_action"
            else:
                reason = "ok" if action == expected else "visual_mismatch"
        except TimeoutError:
            reason = "timeout"
        except BadAction:
            reason = "invalid_reply"
        except AgentError as exc:
            status = client.events[-1]["status"] if client.events else None
            if exc.args == (PROVIDER_DEADLINE,):
                reason = "timeout"
            elif status is None:
                reason = "transport"
            else:
                reason = "invalid_reply" if status == 200 else "http_error"
        except Exception:
            # Even unexpected provider errors may contain credentials or full replies.
            reason = "internal_error"
        result.put(reason)

    # A socket timeout alone cannot bound DNS resolution or a slow-drip stream.
    Thread(target=exercise, daemon=True).start()
    try:
        return result.get(timeout=cfg["timeout"])
    except Empty:
        return "timeout"


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse otherwise reflects unrecognized arguments back to stderr.
        self.exit(2, "Invalid arguments. See python -m hisgym.api_check --help\n")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--live", action="store_true", help="Send one synthetic image to the configured service")
    parser.add_argument("--api-config", type=Path, help="Chat configuration file, only with --live")
    parser.add_argument("--allow-remote", action="store_true", help="Also allow non-loopback HTTPS with --live")
    args = parser.parse_args(argv)
    if args.live != bool(args.api_config) or (args.allow_remote and not args.live):
        parser.error("Invalid live mode")
    try:
        png, expected = _challenge()
        if args.live:
            cfg = read_config(args.api_config, native=False, allow_remote=args.allow_remote)
            if cfg["format"] != "chat":
                raise ValueError("Chat Completions required")
            reason = _probe(cfg, png, expected, allow_remote=args.allow_remote)
        else:
            with _mock(png, expected) as cfg:
                reason = _probe(cfg, png, expected)
    except (OSError, ValueError):
        reason = "configuration" if args.live else "mock_unavailable"
    print(json.dumps({"mode": "live" if args.live else "mock", "ok": reason == "ok", "reason": reason}))
    return int(reason != "ok")


if __name__ == "__main__":
    raise SystemExit(main())
