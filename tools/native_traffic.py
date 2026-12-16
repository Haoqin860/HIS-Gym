"""Check a frozen native controller trace against the actual study request builder.

Each observation is offered in memory to every history length, format and guide
condition. The response is the already recorded reference action. This never
calls an endpoint or an application and cannot measure an agent's performance.
No frame, text, response, per-step measure or policy object may leave the host.
"""

from __future__ import annotations

import base64
import hashlib
import json
import stat
import struct
import time
from collections import Counter
from itertools import product
from pathlib import Path

from hisgym import study_plan, takeover, vision
from hisgym.bundle import digest, require
from hisgym.protocol import decode
from hisgym.rubric import fingerprint

SCHEMA = "his/native-traffic/1"
MODEL = "local-trace-control"
WINDOWS = (1, 2, 3, 4)
FORMATS = ("chat", "responses")
ARMS = tuple(product(FORMATS, (False, True), WINDOWS))
HISTORY = 8
APPROVED = ("click", "type", "scroll", "move", "press", "finish")
PNG = b"\x89PNG\r\n\x1a\n"
TRIALS = ("positive", "foil", "reset")
BUDGET = study_plan.BUDGET
MAX_BODY = 96 * 1024**2
LEGACY_STEPS = "64d4dc77eac083310f67b593517875d1f084d53a4bd88b946dd514dea2871da8"


def complete(cases, root=None):
    """The original twenty control runs bind step counts in separate logs."""
    root = Path(__file__).resolve().parents[1] if root is None else Path(root)
    counts = study_plan.read(root / "research/native/legacy_steps.json")
    require(
        fingerprint(counts) == LEGACY_STEPS
        and set(counts) == {k for k, c in cases.items() if c["family"] == "legacy"},
        "Missing early reference lengths",
    )
    return {
        k: dict(c, steps=counts[k], gui_actions=[n - takeover.native_count(c) for n in counts[k]])
        if k in counts
        else dict(c)
        for k, c in cases.items()
    }


def _same(actual, wanted):
    require(fingerprint(actual) == fingerprint(wanted), "Trace binding mismatch")


def _size(png):
    require(
        32 < len(png) <= 24 * 1024**2
        and png.startswith(PNG + b"\x00\x00\x00\rIHDR")
        and png.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82"),
        "Bad captured screen",
    )
    w, h = struct.unpack(">II", png[16:24])
    require(1 <= w <= 8192 and 1 <= h <= 8192, "Out of range viewport")
    return w, h


def _regular(folder, name):
    p = folder / name
    m = p.lstat()
    require(stat.S_ISREG(m.st_mode) and m.st_nlink == 1, "Unexpected evidence link")
    return p


def _load(folder, name):
    return decode(_regular(folder, name).read_bytes())


def _check_episode(folder, case, i):
    from hisgym import recheck

    require(
        i in (0, 1, 2) and type(i) is int and folder.is_dir() and folder.resolve() == folder,
        "Bad trace location",
    )
    for p in folder.iterdir():
        _regular(folder, p.name)
    legacy = case["family"] == "legacy"
    # The operator has already verified the enclosing legacy inventory.
    if not legacy:
        require(recheck.seal(folder) == case["seals"][i], "Unsealed calibration")
    ep = _load(folder, "episode.json")
    independent = _load(folder, "verifier.json")
    n = takeover.native_count(case)
    score = (1, 0, 1)[i]
    require(
        ep["mode"] == "reference"
        and ep["status"] == "scored"
        and ep["negative_control"] is (i == 1)
        and ep["cleanup_complete"] is True
        and ep["initial_sha256"] == case["initial"]
        and type(ep["score"]) is int
        and ep["score"] == score == independent["score"]
        and type(independent["score"]) is int
        and type(ep["steps"]) is int
        and n <= ep["steps"] <= BUDGET["steps"]
        and type(ep["gui_actions"]) is int
        and ep["steps"] == ep["gui_actions"] + n,
        "Wrong trial or score",
    )
    if not legacy or "steps" in case:
        require(
            case["steps"][i] == ep["steps"] and case["gui_actions"][i] == ep["gui_actions"],
            "Unregistered counts",
        )
    stages = [_load(folder, f"stage-{j:02}.json") for j in range(n)]
    for j, stage in enumerate(stages):
        require(stage.keys() == {"role", "instruction"}, "Wrong role fields")
        takeover.check_native(case, j, **stage)
    steps = [decode(x) for x in _regular(folder, "steps.jsonl").read_bytes().splitlines()]
    labels = [f"frame-{j:04}.png" for j in range(ep["steps"])]
    require(
        len(steps) == len(labels)
        and set(labels) == {p.name for p in folder.glob("frame-*.png")}
        and {f"stage-{j:02}.json" for j in range(n)} == {p.name for p in folder.glob("stage-*.json")},
        "Incomplete steps or stages",
    )
    ends = [f"terminal-{j:02}.png" for j in range(n)]
    require(
        set(ends) == {p.name for p in folder.glob("terminal-*.png")}
        and {name: digest(_regular(folder, name)) for name in ends} == ep["terminal_sha256"],
        "Terminal mismatch",
    )
    return stages, steps


def _action(step, idx, s, role, png):
    done = step["action"]["type"] == "finish"
    keys = {"step", "stage", "role", "screenshot", "sha256", "action"}
    require(
        step.keys() == (keys | {"answer"} if done else keys)
        and type(step["step"]) is int
        and step["step"] == idx
        and type(step["stage"]) is int
        and step["stage"] == s
        and step["role"] == role
        and step["screenshot"] == f"frame-{idx:04}.png"
        and step["sha256"] == hashlib.sha256(png).hexdigest(),
        "Unexpected observation",
    )
    if done:
        require(step["action"] == {"type": "finish"}, "Unexpected completion")
        return dict(type="finish", answer=step["answer"])
    return step["action"]


class RecordedVision(vision.Vision):
    """Replace the HTTP boundary only. Check the outbound bytes before returning an action."""

    def __init__(self, fmt, window):
        cfg = vision.validate_config(
            dict(
                format=fmt,
                model=MODEL,
                revision="offline",
                base_url="http://127.0.0.1:1/v1",
                frames=window,
                max_tokens=512,
                timeout=60,
                retries=0,
                auth=False,
            ),
            native=True,
            allow_remote=False,
        )
        super().__init__(cfg, strict_chat=True)
        self.wire = []
        self.expected = None

    def request(self, body, deadline):
        require(self.expected is not None and 0 < len(body) <= MAX_BODY, "Unplanned message")
        msg, images, action = self.expected
        self.expected = None
        chat = self.cfg["format"] == "chat"
        outer = "messages" if chat else "input"
        token = "max_completion_tokens" if chat else "max_output_tokens"
        doc = decode(body)
        require(
            doc.keys() == {outer, "store", "model", token}
            and doc["store"] is False
            and doc["model"] == MODEL
            and type(doc[token]) is int
            and doc[token] == 512,
            "Wrong transport wrapper",
        )
        (user,) = doc[outer]
        require(user.keys() == {"role", "content"} and user["role"] == "user", "Wrong speaker")
        text, *parts = user["content"]
        require(
            text.keys() == {"type", "text"} and text["type"] == ("text" if chat else "input_text"),
            "Bad text block",
        )
        head = vision.PROMPT + "\n"
        require(text["text"].startswith(head), "Wrong action protocol")
        _same(decode(text["text"][len(head) :]), msg)
        require(len(parts) == len(images) > 0, "Frame count differs")
        for part, expected in zip(parts, images, strict=True):
            require(
                part.keys() == {"type", "image_url"}
                and part["type"] == ("image_url" if chat else "input_image"),
                "Wrong image envelope",
            )
            value = part["image_url"]
            if chat:
                require(value.keys() == {"url"}, "Wrong image detail")
                value = value["url"]
            require(value == "data:image/png;base64," + expected, "Different pixels or window order")
        self.wire.append(len(body))
        self.events.append(dict(status=200, retry=0))
        answer = json.dumps(action, ensure_ascii=False, separators=(",", ":"))
        if chat:
            return dict(
                choices=[dict(index=0, finish_reason="stop", message=dict(role="assistant", content=answer))]
            )
        return dict(
            status="completed",
            output=[dict(type="message", role="assistant", content=[dict(type="output_text", text=answer)])],
        )


def _track(case):
    return "portable" if case["family"] == "portable" else "native"


def _policies(case, stages):
    for fmt, manual, window in ARMS:
        card = study_plan.guide(dict(manual=manual, track=_track(case), product=case["product"]))
        client = RecordedVision(fmt, window)
        policy = takeover.GuardedPolicy(
            None, client=client, roles=[x["role"] for x in stages], case=case, guide=card
        )
        policy.deadline = time.monotonic() + BUDGET["seconds"]
        yield policy, card, window


def replay(folder, case, i):
    """Return private counters and hashes for a complete, independently sealed control."""
    stages, steps = _check_episode(folder, case, i)

    def frame(step, idx, stage, role):
        png = _regular(folder, f"frame-{idx:04}.png").read_bytes()
        return png, _action(step, idx, stage, role, png)

    return _run(case, stages, steps, frame)


def worksheet(case, layout, images, actions):
    """Run the same wire checks on an independently matched public Chromium trace."""
    require(
        len(images) == len(actions) and 1 <= len(images) <= BUDGET["steps"], "Wrong worksheet frame count"
    )
    spec = dict(product=layout, family="portable", stage=fingerprint([case.role, case.prompt]))
    return _run(
        spec,
        [dict(role=case.role, instruction=case.prompt)],
        actions,
        lambda action, i, *_: (images[i], action),
    )


def _run(case, stages, steps, frame):
    policies = list(_policies(case, stages))
    stage = 0
    previous = []
    expected = []
    opened = []
    lengths = []
    frames = []
    dimensions = []
    actions = []
    replies = []
    screen_bytes = []
    for idx, step in enumerate(steps):
        require(stage < len(stages), "Action after final role")
        role = stages[stage]["role"]
        instruction = stages[stage]["instruction"]
        png, action = frame(step, idx, stage, role)
        tag = hashlib.sha256(png).hexdigest()
        w, h = _size(png)
        if not previous:
            opened.append(tag)
            for policy, _, _ in policies:
                policy.start_role(role)
        expected = (expected + [base64.b64encode(png).decode("ascii")])[-max(WINDOWS) :]
        for policy, card, window in policies:
            msg = dict(
                protocol="hisgym/1",
                role=role,
                instruction=instruction + ("\nUI guide. " + card if card else ""),
                width=w,
                height=h,
                step=len(previous),
                history=previous[-HISTORY:],
            )
            policy.client.expected = msg, expected[-window:], action
            observed = policy.choose(role, instruction, png, (w, h))
            _same(observed, action)
            require(policy.client.expected is None, "No outbound body")
        frames.append(tag)
        dimensions.append((w, h))
        screen_bytes.append(len(png))
        replies.append(len(json.dumps(action, ensure_ascii=False, separators=(",", ":")).encode()))
        if action["type"] == "finish":
            lengths.append(len(previous) + 1)
            stage += 1
            previous = []
            expected = []
        else:
            actions.append(action)
            previous.append(action)
    require(
        not previous
        and stage == len(stages) == len(opened)
        and all(p.calls == len(steps) == len(p.client.wire) for p, _, _ in policies),
        "Unfinished replay",
    )
    return dict(
        steps=len(steps),
        roles=lengths,
        starts=opened,
        screen=fingerprint(frames),
        action_signature=fingerprint(actions),
        actions=Counter(a["type"] for a in actions),
        wire=[p.client.wire for p, _, _ in policies],
        dimensions=dimensions,
        screens=screen_bytes,
        replies=replies,
    )


def _dist(values):
    """Exact total and nearest-rank quantiles. No interpolated quantities."""
    data = sorted(values)
    require(data and all(type(n) is int and n > 0 for n in data), "Expected positive measurements")
    n = len(data)
    return dict(n=n, total=sum(data), p50=data[(n - 1) // 2], p95=data[(95 * n - 1) // 100], maximum=data[-1])


def _counts(results):
    return dict(Counter(x for r in results for x in (r["actions"].elements())))


def _volume(items, window):
    return sum(min(j + 1, window) for r in items for n in r["roles"] for j in range(n))


def aggregate(triples):
    """Only these aggregate measures may be published. Never export the private counters."""
    require(triples and all(len(t) == 3 for t in triples), "Incomplete triplets")
    items = [r for t in triples for r in t]
    rows = []
    sizes = [(w, h) for r in items for w, h in r["dimensions"]]
    first = [t[0] for t in triples]
    for i, (fmt, manual, window) in enumerate(ARMS):
        rows.append(
            dict(
                format=fmt,
                guide=manual,
                frames=window,
                images=_volume(items, window),
                image_pixels=max(
                    sum(a * b for a, b in r["dimensions"][off + max(0, j - window + 1) : off + j + 1])
                    for r in items
                    for k, n in enumerate(r["roles"])
                    for off in [sum(r["roles"][:k])]
                    for j in range(n)
                ),
                bytes=_dist([v for r in items for v in r["wire"][i]]),
                positive_bytes=_dist([v for r in first for v in r["wire"][i]]),
            )
        )
    return dict(
        conditions=len(triples),
        controls=len(items),
        role_entries=sum(len(r["roles"]) for r in items),
        stage_lengths=dict(sorted(Counter(str(n) for r in items for n in r["roles"]).items())),
        gui=_counts(items),
        positive_gui=_counts(first),
        steps={name: _dist([t[i]["steps"] for t in triples]) for i, name in enumerate(TRIALS)},
        back_eight=sum(max(0, k - HISTORY) for r in items for k in r["roles"]),
        max_width=max(w for w, h in sizes),
        max_height=max(h for w, h in sizes),
        frame_bytes=_dist([n for r in items for n in r["screens"]]),
        action_json_bytes=_dist([n for r in items for n in r["replies"]]),
        identical_first_screens=sum(a["starts"] == b["starts"] for a, _, b in triples),
        identical_observations=sum(a["screen"] == b["screen"] for a, _, b in triples),
        identical_gui=sum(a["action_signature"] == b["action_signature"] for a, _, b in triples),
        foil_same_gui=sum(a["action_signature"] == b["action_signature"] for a, b, _ in triples),
        arms=rows,
    )


def total(products, planned):
    rows = list(products.values())
    n = sum(r["conditions"] for r in rows)
    return dict(
        planned=planned,
        verified=n,
        missing=planned - n,
        controls=3 * n,
        arms=len(ARMS),
        trajectories=3 * n * len(ARMS),
        source_observations=sum(r["frame_bytes"]["n"] for r in rows),
        requests=sum(z["bytes"]["n"] for r in rows for z in r["arms"]),
        images=sum(z["images"] for r in rows for z in r["arms"]),
        role_entries=sum(r["role_entries"] for r in rows),
        external_requests=0,
        http_requests=0,
        model_requests=0,
        live_gui_actions=0,
    )


def selected(cases, mode):
    """One example per family and product for an optional source-format audit."""
    if mode == "all":
        return sorted(cases)
    require(mode == "sample", "Unknown selection")
    one = {}
    for key, v in sorted(cases.items(), key=lambda t: t[0]):
        # Legacy references are signed as two complete trees.
        marker = v["run"] if v["family"] == "legacy" else None
        one.setdefault((v["family"], v["product"], marker), key)
    return sorted(one.values())


def _range(x, low, high):
    require(type(x) is int and low <= x <= high, "Invalid measurement")


def _quartiles(d, n, limit):
    require(d.keys() == {"n", "total", "maximum", "p50", "p95"}, "Unknown distribution field")
    _range(d["n"], n, n)
    _range(d["maximum"], 1, limit)
    _range(d["p95"], 1, d["maximum"])
    _range(d["p50"], 1, d["p95"])
    # Lower/upper limits for the sum implied by these nearest ranks, with ties.
    ranks = [(0, 1), ((n + 1) // 2, d["p50"]), ((95 * n + 99) // 100, d["p95"]), (n, d["maximum"])]
    require(all(i != j or a == b for (i, a), (j, b) in zip(ranks, ranks[1:])), "Rank collision")
    lo = sum((j - i - 1) * a + b for (i, a), (j, b) in zip(ranks, ranks[1:]) if j > i)
    hi = sum((j - i) * b for (i, _), (j, b) in zip(ranks, ranks[1:]))
    _range(d["total"], lo, hi)


def _check_region(d, cases):
    """Verify what is public, including the entire released step vector for new cases."""
    n = len(cases)
    r = sum(takeover.native_count(c) for c in cases)
    require(
        n
        and d.keys()
        == {
            "conditions",
            "controls",
            "role_entries",
            "stage_lengths",
            "gui",
            "positive_gui",
            "steps",
            "back_eight",
            "max_width",
            "max_height",
            "frame_bytes",
            "action_json_bytes",
            "identical_first_screens",
            "identical_observations",
            "identical_gui",
            "foil_same_gui",
            "arms",
        },
        "Invalid product projection",
    )
    _range(d["conditions"], n, n)
    _range(d["controls"], 3 * n, 3 * n)
    _range(d["role_entries"], 3 * r, 3 * r)
    _range(d["max_width"], 1, 8192)
    _range(d["max_height"], 1, 8192)
    for key in ("identical_first_screens", "identical_observations", "identical_gui", "foil_same_gui"):
        _range(d[key], 0, n)
    require(d["identical_observations"] <= d["identical_first_screens"], "Inconsistent restart")
    counts = d["steps"]
    require(set(counts) == set(TRIALS), "Missing controls")
    for i, name in enumerate(TRIALS):
        block = counts[name]
        _quartiles(block, n, BUDGET["steps"])
        frozen = [c["steps"][i] for c in cases if "steps" in c]
        if len(frozen) == n:
            _same(block, _dist(frozen))
        else:
            rest = sum(takeover.native_count(c) for c in cases if "steps" not in c)
            _range(block["total"], sum(frozen) + rest, sum(frozen) + (n - len(frozen)) * BUDGET["steps"])
            require(max(frozen, default=0) <= block["maximum"], "Inconsistent reference range")
    steps = sum(o["total"] for o in counts.values())
    pos = counts["positive"]["total"]
    for key, expected in (("gui", steps - 3 * r), ("positive_gui", pos - r)):
        require(set(d[key]) <= set(APPROVED) - {"finish"}, "Unrecognized action")
        for v in d[key].values():
            _range(v, 1, expected)
        require(sum(d[key].values()) == expected, "Incorrect action count")
    require(not Counter(d["positive_gui"]) - Counter(d["gui"]), "Extra positive actions")
    lengths = Counter()
    for k, v in d["stage_lengths"].items():
        require(k in {str(i) for i in range(1, BUDGET["steps"] + 1)}, "Bad handoff length")
        _range(v, 1, 3 * r)
        lengths[int(k)] = v
    require(
        sum(lengths.values()) == 3 * r and sum(k * v for k, v in lengths.items()) == steps,
        "Unexpected role lengths",
    )
    known = Counter(n for c in cases if takeover.native_count(c) == 1 and "steps" in c for n in c["steps"])
    require(not known - lengths, "Single-role lengths are absent")
    saturations = sum(max(0, k - HISTORY) * v for k, v in lengths.items())
    _range(d["back_eight"], saturations, saturations)
    _quartiles(d["frame_bytes"], steps, 24 * 1024**2)
    _quartiles(d["action_json_bytes"], steps, 65536)
    require(type(d["arms"]) is list and len(d["arms"]) == len(ARMS), "Missing comparison")
    by_window = {}
    by_arm = {}
    for row, (fmt, manual, w) in zip(d["arms"], ARMS, strict=True):
        require(
            row.keys() == {"format", "guide", "frames", "images", "image_pixels", "bytes", "positive_bytes"},
            "Unexpected request values",
        )
        _same([row["format"], row["guide"], row["frames"]], [fmt, manual, w])
        _range(row["images"], steps, w * steps)
        _range(row["image_pixels"], 1, w * d["max_width"] * d["max_height"])
        _same(
            by_window.setdefault(w, [row["images"], row["image_pixels"]]),
            [row["images"], row["image_pixels"]],
        )
        _quartiles(row["bytes"], steps, MAX_BODY)
        _quartiles(row["positive_bytes"], pos, MAX_BODY)
        require(
            row["bytes"]["maximum"] >= row["positive_bytes"]["maximum"]
            and row["bytes"]["total"] >= row["positive_bytes"]["total"] + steps - pos,
            "Inconsistent action volume",
        )
        by_arm[(fmt, manual, w)] = row
        if manual:
            guide = study_plan.guide(dict(track=_track(cases[0]), manual=True, product=cases[0]["product"]))
            # The text is embedded in a second JSON string before transmission.
            addition = len(json.dumps(json.dumps("\nUI guide. " + guide, ensure_ascii=False)[1:-1])) - 2
            base = by_arm[(fmt, False, w)]
            for field in ("bytes", "positive_bytes"):
                a, b = base[field], row[field]
                require(
                    a["total"] + addition * a["n"] == b["total"]
                    and all(a[k] + addition == b[k] for k in ("maximum", "p50", "p95")),
                    "Incorrect guide length",
                )
        if w > 1:
            prev = by_arm[(fmt, manual, w - 1)]
            for field in ("bytes", "positive_bytes"):
                require(
                    all(prev[field][k] <= row[field][k] for k in ("total", "maximum", "p50", "p95")),
                    "Non-monotone request volume",
                )
    require(by_window[1][0] == steps and by_window[2][0] == 2 * steps - 3 * r, "Frame history crosses roles")
    for w in (3, 4):
        _range(by_window[w][0] - by_window[w - 1][0], 0, by_window[w - 1][0] - by_window[w - 2][0])
    for w in WINDOWS:
        exact = sum(min(j + 1, w) * v for count, v in lengths.items() for j in range(count))
        require(by_window[w][0] == exact, "Wrong frame count")


def check_products(products, cases):
    require({v["product"] for v in cases.values()} == set(products), "Missing product")
    for k, d in products.items():
        _check_region(d, [c for c in cases.values() if c["product"] == k])
    return total(products, len(cases))
