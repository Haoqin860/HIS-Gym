"""One screenshot in, one JSON action out. No shell or automatic endpoint."""

import base64
import json
import math
import os
import shlex
import subprocess
import time
from pathlib import Path


class BadAction(ValueError):
    pass


class AgentError(RuntimeError):
    pass


def decode(data):
    def no_duplicates(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Repeated JSON keys")
        return dict(pairs)

    def finite(number):
        value = float(number)
        if not math.isfinite(value):
            raise ValueError("Non-finite JSON number")
        return value

    if isinstance(data, (bytes, bytearray)):
        data = data.decode("utf-8")
    return json.loads(data, object_pairs_hook=no_duplicates, parse_constant=finite, parse_float=finite)


def policy_for(args, cls=None):
    from .manual import manual
    from .vision import Vision, read_config

    native = args.command == "native" or getattr(args, "track", None) == "native"
    guide = manual("native" if native else "practice", args.case) if args.manual else ""
    client = (
        Vision(
            read_config(args.api_config, native=native, allow_remote=args.allow_remote),
            allow_remote=args.allow_remote and not native,
        )
        if args.api_config
        else None
    )
    expected = getattr(args, "expected_policy", None)
    if expected is not None and (not client or client.signature != expected):
        raise ValueError("API configuration no longer matches the frozen plan")
    return (cls or Policy)(args.agent, client=client, guide=guide)


def validate(action, w, h):
    if not isinstance(action, dict):
        raise BadAction("Expected one object")
    op = action.get("type")
    if op in ("click", "move"):
        ok = set(action) == {"type", "x", "y"} and all(
            type(action[k]) is int and 0 <= action[k] < n for k, n in (("x", w), ("y", h))
        )
    elif op == "scroll":
        ok = set(action) == {"type", "dx", "dy"} and all(
            type(action[k]) is int and abs(action[k]) <= 4096 for k in ("dx", "dy")
        )
    elif op in ("type", "finish", "press"):
        key, limit = {"type": ("text", 1024), "finish": ("answer", 4096), "press": ("key", 40)}[op]
        v = action.get(key, "" if op == "finish" else None)
        ok = not set(action) - {"type", key} and isinstance(v, str) and "\0" not in v and len(v) <= limit
        if ok and op == "press":
            ok = bool(v) and v.isascii() and v.isprintable()
        if ok:
            try:
                v.encode()
            except UnicodeError:
                ok = False
    else:
        ok = False
    if not ok:
        raise BadAction("Unsupported action or invalid arguments")
    return action


def private_dir(path):
    path = Path(path).absolute()
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    return path


class Policy:
    """Local trusted adapter. The executable runs once per observation."""

    def __init__(self, command, timeout=90, *, client=None, guide=""):
        self.argv = shlex.split(command) if isinstance(command, str) else command
        if bool(self.argv) == bool(client):
            raise ValueError("Empty agent command")
        self.client = client
        self.guide = guide
        self.timeout = client.cfg["timeout"] if client else timeout
        self.calls = 0
        self.model_seconds = 0.0
        self.last_usage = None
        self.deadline = None

    def start_role(self, role):
        self.history = []
        if self.client:
            self.client.frames.clear()

    def stats(self):
        import hashlib

        return {
            "policy_calls": self.calls,
            "model_seconds": round(self.model_seconds, 3),
            "guide_sha256": hashlib.sha256(self.guide.encode()).hexdigest() if self.guide else None,
            "api": self.client.stats() if self.client else None,
        }

    def choose(self, role, instruction, png, size):
        w, h = size
        data = {
            "protocol": "hisgym/1",
            "role": role,
            "instruction": instruction + ("\nUI guide. " + self.guide if self.guide else ""),
            "width": w,
            "height": h,
            "png_base64": base64.b64encode(png).decode("ascii"),
            "step": len(self.history),
            "history": self.history[-8:],
        }
        self.calls += 1
        self.last_usage = None
        started = time.monotonic()
        deadline = min(self.deadline or float("inf"), started + self.timeout)
        try:
            if started >= deadline:
                raise TimeoutError("Agent deadline")
            if self.client:
                raw = self.client.predict(data, deadline)
                self.last_usage = {
                    k: v
                    for k, v in self.client.events[-1].items()
                    if k.endswith("_tokens") and v is not None
                }
            else:
                raw = self.process(data, deadline - started)
            if time.monotonic() > deadline:
                raise TimeoutError("Agent deadline")
        except UnicodeError:
            raise BadAction("Invalid text encoding") from None
        finally:
            self.model_seconds += time.monotonic() - started
        try:
            if len(raw) > 65536:
                raise BadAction("Action too large")
            action = decode(raw)
        except (ValueError, RecursionError):
            raise BadAction("Invalid JSON") from None
        validate(action, w, h)
        if self.client and self.client.cfg.get("auth"):
            self.client.guard_action(action)
        self.history.append(action)
        return action

    def process(self, data, timeout):
        # The adapter must not depend on the operator's service credentials.
        env = {
            k: v
            for k, v in os.environ.items()
            if k in {"PATH", "LANG", "LC_ALL", "SYSTEMROOT", "HISGYM_MODEL", "HISGYM_PORT"}
        }
        try:
            result = subprocess.run(
                self.argv,
                input=json.dumps(data).encode() + b"\n",
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
                timeout=timeout,
                check=True,
            )
        except subprocess.TimeoutExpired:
            raise TimeoutError("Agent deadline") from None
        except (subprocess.CalledProcessError, OSError):
            raise AgentError("Agent unavailable") from None
        return result.stdout
