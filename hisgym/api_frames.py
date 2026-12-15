"""One synthetic frame-window request with ordered colour proof, no study input or retries."""

from __future__ import annotations

import argparse
import base64
import json
import re
import secrets
import struct
import zlib
from pathlib import Path

from .api_check import COLORS, ROLE, _chunk, _mock, _ProbeVision, _response_reason
from .bundle import require
from .protocol import Policy, decode
from .vision import PROMPT, read_config

SCHEMA = "his/vision-frame-check/1"
LIMIT = 4 * 1024 * 1024
LETTERS = {name[0]: rgb for name, rgb in COLORS.items()}
INSTRUCTION = (
    "Read every image in the supplied order, oldest to newest. In each image, "
    "read only the three large central rectangles from left to right. Ignore "
    "any narrow strip of noise at the top. Encode RED as R, GREEN as G, "
    "BLUE as B and YELLOW as Y. Return a finish action. Its answer must contain "
    "one group of three uppercase letters per image, with a single space between "
    "groups. Repetitions of a colour within an image are possible."
)


def dimensions(label):
    require(
        type(label) is str and re.fullmatch(r"[1-9][0-9]{2,3}x[1-9][0-9]{2,3}", label), "Invalid dimensions"
    )
    w, h = map(int, label.split("x"))
    require(640 <= w <= 3200 and 480 <= h <= 2160 and w * h <= 5500000, "Unsupported size")
    return w, h


def image(size, symbols, noise_kib):
    """Three central coloured regions. Random scanlines vary the payload, with no file input."""
    w, h = size
    stripe = 3 * w
    require(
        type(noise_kib) is int and 0 <= noise_kib <= 512 and noise_kib * 1024 <= (h // 4) * stripe,
        "Bad noise volume",
    )
    white = b"\xff" * stripe
    blank = b"\x00" + white
    middle = bytearray(white)
    for i, symbol in enumerate(symbols):
        left = i * w // 3 + w // 32
        right = (i + 1) * w // 3 - w // 32
        middle[3 * left : 3 * right] = LETTERS[symbol] * (right - left)
    compressor = zlib.compressobj()
    data = bytearray()
    remaining = noise_kib * 1024
    lines = (remaining + stripe - 1) // stripe
    for _ in range(lines):
        take = min(stripe, remaining)
        data.extend(compressor.compress(b"\x00" + secrets.token_bytes(take) + white[take:]))
        remaining -= take
    data.extend(compressor.compress(blank * (h // 4 - lines)))
    data.extend(compressor.compress((b"\x00" + middle) * (h // 2)))
    data.extend(compressor.compress(blank * (h - h // 2 - h // 4)))
    data.extend(compressor.flush())
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", bytes(data))
        + _chunk(b"IEND", b"")
    )


def challenge(n, size, noise_kib):
    require(type(n) is int and 1 <= n <= 4, "Bad frame count")
    require(
        type(size) is tuple
        and len(size) == 2
        and all(type(x) is int for x in size)
        and dimensions(f"{size[0]}x{size[1]}") == size,
        "Invalid size",
    )
    # Without replacement so a reversal or duplicated image changes the answer.
    palette = [x + y + z for x in LETTERS for y in LETTERS for z in LETTERS]
    words = secrets.SystemRandom().sample(palette, n)
    return [image(size, s, noise_kib) for s in words], dict(type="finish", answer=" ".join(words))


def _moves(n):
    return [dict(type="move", x=i + 7, y=i + 2) for i in range(n - 1)]


def _wire(body, pictures, fmt):
    """Independent loopback reader. Check all bytes, their order and the synthetic prefix."""
    try:
        n = len(pictures)
        w, h = struct.unpack(">II", pictures[0][16:24])
        if fmt == "chat":
            key, limit, txt = "messages", "max_completion_tokens", "text"
        elif fmt == "responses":
            key, limit, txt = "input", "max_output_tokens", "input_text"
        else:
            return False
        if (
            set(body) != {key, limit, "store", "model"}
            or body["model"] != "mock-vision"
            or body["store"] is not False
        ):
            return False
        if type(body[limit]) is not int or body[limit] != 512:
            return False
        (request,) = body[key]
        content = request["content"]
        if set(request) != {"role", "content"} or request["role"] != "user" or len(content) != n + 1:
            return False
        first = content[0]
        if (
            set(first) != {"type", "text"}
            or first["type"] != txt
            or not first["text"].startswith(PROMPT + "\n")
        ):
            return False
        packet = decode(first["text"][len(PROMPT) + 1 :])
        expected = dict(
            protocol="hisgym/1",
            role=ROLE,
            instruction=INSTRUCTION,
            width=w,
            height=h,
            step=n - 1,
            history=_moves(n),
        )
        if json.dumps(packet, sort_keys=True) != json.dumps(expected, sort_keys=True):
            return False
        for part, pic in zip(content[1:], pictures, strict=True):
            url = "data:image/png;base64," + base64.b64encode(pic).decode("ascii")
            expected_image = (
                {"type": "image_url", "image_url": {"url": url}}
                if fmt == "chat"
                else {"type": "input_image", "image_url": url}
            )
            if part != expected_image:
                return False
        return True
    except (IndexError, KeyError, TypeError, ValueError, AttributeError, RecursionError, struct.error):
        return False


class Probe(_ProbeVision):
    request_bytes = None

    def request(self, body, deadline):
        require(self.request_bytes is None and len(body) <= LIMIT, "Single request exceeded")
        self.request_bytes = len(body)
        return super().request(body, deadline)


def status(client, reason):
    event = client.events[0] if len(client.events) == 1 else {}
    usage = {k: event.get(k) for k in ("input_tokens", "generated_tokens")}
    return dict(
        ok=reason == "ok",
        reason=reason,
        request_bytes=client.request_bytes,
        requests=len(client.events),
        http=event.get("status"),
        request_ms=event.get("ms"),
        usage_complete=all(type(n) is int for n in usage.values()),
        **usage,
    )


def probe(cfg, pictures, expected, size, *, allow_remote=False):
    client = Probe({**cfg, "retries": 0}, allow_remote=allow_remote, strict_chat=True)
    require(1 <= len(pictures) == cfg["frames"] <= 4, "Wrong context size")
    policy = Policy(None, client=client)
    policy.start_role(ROLE)
    # Supply synthetic earlier frames and a harmless matching history. These
    # simulate the prefix of one observation without any extra network call.
    client.frames[:] = [base64.b64encode(v).decode("ascii") for v in pictures[:-1]]
    policy.history[:] = _moves(len(pictures))
    return status(client, _response_reason(policy, INSTRUCTION, pictures[-1], size, expected))


def inspect(
    *, pixels="1440x900", noise_kib=0, fmt=None, frames=None, config=None, live=False, allow_remote=False
):
    require(
        bool(config) == live and (live or not allow_remote) and (not live or fmt is None and frames is None),
        "Incompatible modes",
    )
    size = dimensions(pixels)
    if live:
        path = Path(config)
        require(path.is_file() and path.stat().st_size <= 16384, "Missing config")
        cfg = read_config(path, native=False, allow_remote=allow_remote)
        fmt, frames = cfg["format"], cfg["frames"]
    else:
        if frames is None:
            frames = 4
        if fmt is None:
            fmt = "chat"
        require(fmt in ("chat", "responses"), "Invalid format")
    pictures, expected = challenge(frames, size, noise_kib)
    if live:
        answer = probe(cfg, pictures, expected, size, allow_remote=allow_remote)
    else:
        with _mock(pictures, expected, fmt, matcher=_wire, max_body=LIMIT) as mock:
            answer = probe(dict(mock, frames=frames), pictures, expected, size)
    return dict(
        schema=SCHEMA,
        mode="live" if live else "mock",
        format=fmt,
        frames=frames,
        width=size[0],
        height=size[1],
        noise_kib=noise_kib,
        png_bytes=[len(p) for p in pictures],
        **answer,
    )


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid arguments. See python -m hisgym.api_frames --help\n")


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--pixels", default="1440x900", help="WIDTHxHEIGHT of each generated PNG")
    parser.add_argument(
        "--noise-kib", default=0, type=int, help="KiB of random colour noise per frame (0 to 512)"
    )
    parser.add_argument("--format", choices=("chat", "responses"), help="Only in mock mode")
    parser.add_argument("--frames", type=int, choices=range(1, 5), help="Mock only, default 4")
    parser.add_argument(
        "--live", action="store_true", help="Send one billable synthetic request with the given config"
    )
    parser.add_argument("--config", type=Path, help="Requires --live. Use the configured format and frames")
    parser.add_argument("--allow-remote", action="store_true", help="Allow non-loopback HTTPS in live mode")
    args = parser.parse_args(argv)
    if (
        bool(args.config) != args.live
        or (args.allow_remote and not args.live)
        or (args.live and (args.format is not None or args.frames is not None))
    ):
        parser.error("Incompatible flags")
    try:
        result = inspect(
            pixels=args.pixels,
            noise_kib=args.noise_kib,
            fmt=args.format,
            frames=args.frames,
            config=args.config,
            live=args.live,
            allow_remote=args.allow_remote,
        )
    except (OSError, ValueError, RecursionError, OverflowError, TypeError):
        result = dict(schema=SCHEMA, mode="live" if args.live else "mock", ok=False, reason="configuration")
    print(json.dumps(result, separators=(",", ":")))
    return int(not result["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
