"""One synthetic vision check. Default to a private, keyless Chat Completions stub."""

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


def _matches(body, png, fmt="chat"):
    """Independently check the public request fields at the mock HTTP boundary."""
    url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    if fmt == "chat":
        messages, limit, kind = "messages", "max_completion_tokens", "text"
        image = {"type": "image_url", "image_url": {"url": url}}
    else:
        messages, limit, kind = "input", "max_output_tokens", "input_text"
        image = {"type": "input_image", "image_url": url}
    prefix = PROMPT + "\n"
    try:
        text = body[messages][0]["content"][0]["text"]
        if not isinstance(text, str) or not text.startswith(prefix):
            return False
        task = decode(text[len(prefix):])
        return (
            body == {
                "model": "mock-vision", "store": False, limit: 512,
                messages: [{"role": "user", "content": [{"type": kind, "text": text}, image]}],
            }
            and body["store"] is False
            and type(body[limit]) is int
            and task == {
                "protocol": "hisgym/1", "role": ROLE, "instruction": TASK, "step": 0,
                "history": [], "width": SIZE[0], "height": SIZE[1],
            }
            and all(type(task[key]) is int for key in ("step", "width", "height"))
        )
    except (KeyError, IndexError, TypeError, ValueError, RecursionError):
        return False


@contextmanager
def _mock(png, expected, fmt="chat", *, matcher=None, max_body=65536):
    path = "/v1/chat/completions" if fmt == "chat" else "/v1/responses"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.connection.settimeout(2)
            size = int(self.headers.get("Content-Length", 0))
            if (
                self.path != path
                or "Authorization" in self.headers
                or self.headers.get("Content-Type") != "application/json"
                or not 0 < size <= max_body
                or not (matcher or _matches)(decode(self.rfile.read(size)), png, fmt)
            ):
                self.send_error(400)
                return
            text = json.dumps(expected)
            if fmt == "chat":
                message = {"role": "assistant", "content": text}
                reply = {"choices": [{"finish_reason": "stop", "message": message}]}
            else:
                message = {
                    "type": "message", "role": "assistant", "status": "completed",
                    "content": [{"type": "output_text", "text": text}],
                }
                reply = {"status": "completed", "output": [message]}
            data = json.dumps(reply).encode()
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
                 "model": "mock-vision", "format": fmt, "timeout": 5, "retries": 0},
                native=False, allow_remote=False,
            )
        finally:
            server.shutdown()
            worker.join()


class _ProbeVision(Vision):
    def request(self, body, deadline):
        reply = super().request(body, deadline)
        if self.cfg["format"] == "responses":
            # The practice client permits omitted status and role. Require both
            # here before the shared client checks the single text part and action.
            if (
                reply.get("status") != "completed"
                or reply.get("incomplete_details") is not None
                or not isinstance(reply.get("output"), list)
            ):
                raise BadAction("Incomplete response")
            for item in reply["output"]:
                if (
                    not isinstance(item, dict)
                    or item.get("status", "completed") != "completed"
                    or item.get("type") not in ("reasoning", "message")
                    or (item["type"] == "message" and item.get("role") != "assistant")
                    or item.get("refusal") is not None
                    or item.get("tool_calls") not in (None, [])
                    or item.get("function_call") is not None
                ):
                    raise BadAction("Unsupported output")
        return reply


def _probe(cfg, png, expected, *, allow_remote=False):
    # A check has an independent, single-request budget even with a suite config.
    client = _ProbeVision({**cfg, "retries": 0}, allow_remote=allow_remote, strict_chat=True)
    policy = Policy(None, client=client)
    policy.start_role(ROLE)
    return _response_reason(policy, TASK, png, SIZE, expected)


def _response_reason(policy, task, png, size, expected):
    client = policy.client
    result = Queue()

    def exercise():
        try:
            action = policy.choose(ROLE, task, png, size)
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
        return result.get(timeout=client.cfg["timeout"])
    except Empty:
        return "timeout"


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse otherwise reflects unrecognized arguments back to stderr.
        self.exit(2, "Invalid arguments. See python -m hisgym.api_check --help\n")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--format", choices=("chat", "responses"), help="Mock only (default: chat)")
    parser.add_argument("--live", action="store_true", help="Send one synthetic image to the configured service")
    configs = parser.add_mutually_exclusive_group()
    configs.add_argument("--config", type=Path, help="With --live, use the file's format (default: chat)")
    configs.add_argument("--api-config", type=Path, help="Legacy Chat configuration file, only with --live")
    parser.add_argument("--allow-remote", action="store_true", help="Also allow non-loopback HTTPS with --live")
    args = parser.parse_args(argv)
    config = args.config or args.api_config
    if args.live != bool(config) or (args.allow_remote and not args.live) or (args.live and args.format):
        parser.error("Invalid live mode")
    try:
        png, expected = _challenge()
        if args.live:
            cfg = read_config(config, native=False, allow_remote=args.allow_remote)
            if args.api_config and cfg["format"] != "chat":
                raise ValueError("Chat Completions required")
            reason = _probe(cfg, png, expected, allow_remote=args.allow_remote)
        else:
            with _mock(png, expected, args.format or "chat") as cfg:
                reason = _probe(cfg, png, expected)
    except (OSError, ValueError):
        reason = "configuration" if args.live else "mock_unavailable"
    print(json.dumps({"mode": "live" if args.live else "mock", "ok": reason == "ok", "reason": reason}))
    return int(reason != "ok")


if __name__ == "__main__":
    raise SystemExit(main())
