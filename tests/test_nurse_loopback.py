"""Local-only nurse transport, separation of action history and simulated SQL checks."""

import base64
import json
import time
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from hisgym import api_frames, study_plan, takeover, vision
from hisgym.bundle import digest
from hisgym.rubric import fingerprint
from tools import nurse_loopback as n


class Handoff(unittest.TestCase):
    def setUp(self):
        self.size = (640, 480)
        self.role = "Nursing User"
        self.text = "核对登记和床位。"
        self.stage = dict(role=self.role, instruction=self.text)
        self.case = dict(
            family="occupancies", stage=fingerprint(self.stage), events_sha256="a" * 64, sql_digest="b" * 64
        )
        self.images = [api_frames.image(self.size, pattern, 0) for pattern in ("RGB", "YGB", "BRY")]
        self.actions = [dict(type="click", x=100 + i, y=150) for i in range(10)] + [
            dict(type="finish", answer="")
        ]

    def test_both_protocols_over_real_loopback(self):
        for fmt, manual in (("chat", False), ("responses", True)):
            guide = study_plan.guide(dict(track="native", product="marley", manual=manual))
            script = n.Script(fmt, guide, self.stage, self.size, self.actions)
            with self.subTest(fmt=fmt), patch.object(n, "INTERVAL_MS", 0), n.local(script) as cfg:
                self.assertEqual((cfg["auth"], cfg["retries"], cfg["frames"]), (False, 0, 2))
                policy = takeover.GuardedPolicy(
                    None,
                    client=vision.Vision(cfg, strict_chat=True),
                    roles=[self.role],
                    case=self.case,
                    guide=guide,
                )
                policy.deadline = time.monotonic() + 40
                policy.start_role(self.role)
                with self.assertRaises(ValueError):
                    policy.choose(self.role, self.text + "！", self.images[0], self.size)
                self.assertEqual(script.posts, 0)
                for j, a in enumerate(self.actions):
                    self.assertEqual(policy.choose(self.role, self.text, self.images[j % 3], self.size), a)
                self.assertEqual(script.posts, len(self.actions))
                self.assertEqual(policy.stats()["handoffs"], [self.case["stage"]])
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)
                ep = folder / "episode"
                ep.mkdir()
                study_plan.write(ep / "stage-00.json", self.stage)
                out = []
                for j, a in enumerate(self.actions):
                    name = f"frame-{j:04}.png"
                    (ep / name).write_bytes(self.images[j % 3])
                    item = dict(
                        step=j, stage=0, role=self.role, screenshot=name, sha256=digest(ep / name), action=a
                    )
                    if a["type"] == "finish":
                        item.update(action={"type": "finish"}, answer="")
                    out.append(json.dumps(item))
                (ep / "steps.jsonl").write_text("\n".join(out))
                n.playback(folder, script)
                (ep / "frame-0003.png").write_bytes(self.images[2])
                with self.assertRaises(ValueError):
                    n.playback(folder, script)

    def test_wrong_history_or_screenshot_does_not_advance(self):
        script = n.Script("chat", "", self.stage, self.size, self.actions)

        def post(i, frames, actions):
            cfg = dict(format="chat", model=n.traffic.MODEL, max_tokens=512)
            data = dict(
                protocol="hisgym/1",
                role=self.role,
                instruction=self.text,
                width=640,
                height=480,
                step=i,
                history=actions,
            )
            return script.reply(
                json.dumps(
                    vision.payload(cfg, data, [base64.b64encode(self.images[j]).decode() for j in frames])
                ).encode()
            )

        post(0, [0], [])
        for frames, hist in [([0, 1], []), ([1, 0], self.actions[:1]), ([1], self.actions[:1])]:
            with self.assertRaises(ValueError):
                post(1, frames, hist)
            self.assertEqual(len(script.images), 1)
        post(1, [0, 1], self.actions[:1])
        self.assertEqual(len(script.images), 2)

    def test_private_facts_not_in_report(self):
        for i in range(3):
            raw = dict(
                independent_sql=True,
                stage=self.case["stage"],
                sql_digest=self.case["sql_digest"],
                events_sha256=self.case["events_sha256"],
                private_facts=dict(n.expected(i), other="private"),
            )
            self.assertEqual(n.business(raw, self.case), n.expected(i))
            self.assertTrue(all(n.expected(i)[k] is (i != 1) for k in n.EFFECT))
            for k in ("stage", "sql_digest", "events_sha256", "independent_sql"):
                with self.assertRaises(ValueError):
                    n.business(dict(raw, **{k: None}), self.case)
            raw["private_facts"]["opened"] = 1
            with self.assertRaises(ValueError):
                n.business(raw, self.case)

    def test_roster_and_allocation(self):
        cases = n.qualification.inventory()
        names = n.roster(cases)
        self.assertEqual((len(names), len(n.jobs(names))), (10, 30))
        bad = deepcopy(cases)
        bad[names[0]]["start"] = "other"
        with self.assertRaises(ValueError):
            n.roster(bad)
        self.assertEqual(n.jobs(names[:2])[1], (names[0], 1, True, "chat"))
        self.assertEqual(n.jobs(names[:2])[-1], (names[1], 2, False, "responses"))
