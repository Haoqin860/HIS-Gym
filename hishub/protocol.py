"""One screenshot in, one JSON action out. No shell or automatic endpoint."""

import base64
import json
import os
import shlex
import subprocess
import time
from pathlib import Path


class BadAction(ValueError):
    pass


class AgentError(RuntimeError):
    pass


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
        ok = (
            not set(action) - {"type", key} and isinstance(v, str) and "\0" not in v and len(v) <= limit
        )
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

    def __init__(self, command, timeout=90):
        self.argv = shlex.split(command) if isinstance(command, str) else command
        if not self.argv:
            raise ValueError("Empty agent command")
        self.timeout = timeout
        self.deadline = None

    def start_role(self, role):
        self.history = []

    def choose(self, role, instruction, png, size):
        w, h = size
        data = {
            "protocol": "hisgym/1",
            "role": role,
            "instruction": instruction,
            "width": w,
            "height": h,
            "png_base64": base64.b64encode(png).decode("ascii"),
            "step": len(self.history),
            "history": self.history[-8:],
        }
        # The adapter must not depend on the operator's service credentials.
        env = {
            k: v
            for k, v in os.environ.items()
            if k
            in {
                "PATH",
                "LANG",
                "LC_ALL",
                "SYSTEMROOT",
                "HISGYM_MODEL",
                "HISGYM_PORT",
                "HISHUB_MODEL",
                "HISHUB_PORT",
            }
        }
        timeout = self.timeout
        if self.deadline is not None:
            timeout = max(0.01, min(timeout, self.deadline - time.monotonic()))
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
        try:
            if len(result.stdout) > 65536:
                raise BadAction("Action too large")
            action = json.loads(result.stdout)
        except (ValueError, RecursionError):
            raise BadAction("Invalid JSON") from None
        validate(action, w, h)
        self.history.append(action)
        return action
