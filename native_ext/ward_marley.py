"""Marley hospital statistics using the pinned cold restore and a native read-only Desk role."""
from pathlib import Path
import re
import subprocess
import tempfile

from pilot.runner import EpisodeError
from . import marley as bootstrap
from .common import fingerprint, require
from .ward_marley_worker import ADMISSIONS, BASIS, ROLE, ROSTER, TASKS, VERSION, parameters


def _command(root, case, sandbox):
    cmd = bootstrap._command(root, case, sandbox)
    require(cmd[-1] == "/reader.py", "ward_bootstrap")
    script = Path(__file__).with_name("ward_marley_worker.py").resolve(strict=True)
    pos = cmd.index("--")
    cmd[pos:pos] = ["--ro-bind", script, "/ward_marley_worker.py"]
    cmd[-1] = "/ward_marley_worker.py"
    return cmd


class Reader(bootstrap.Reader):
    question = staticmethod(parameters)

    def __init__(self, root: Path, work: Path, task: str, profile: int):
        self.query = self.question(task, profile)
        self.profile, self.task = profile, task
        self.root, self.work = root.resolve(), work.absolute()
        self.case_key = f"p{profile:02}-contact"
        self.case = bootstrap.marley._CONTACT_CASES[self.case_key]
        self.process = self.scratch = self.initial = self.screen = None
        self.entered = False
        self._cleanup_error = None

    def reset(self):
        self.close()
        try:
            bootstrap.marley._check_work_directory(self.root, self.work)
            self.scratch = tempfile.TemporaryDirectory(prefix="ward-reader-", dir=self.work)
            sandbox = Path(self.scratch.name)
            self.process = subprocess.Popen(
                _command(self.root, self.case, sandbox), cwd=sandbox, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                start_new_session=True,
            )
            native = self._call("restore", timeout=180, case_key=self.case_key,
                                profile=self.profile, task=self.task)
            require(native["role"] == ROLE and native["baseline"] == self.case.baseline_sha256
                    and re.fullmatch("[0-9a-f]{64}", native["cohort"]), "ward_native_binding")
            self.initial = fingerprint([VERSION, BASIS, self.task, self.query, self.case.hospital,
                                        self.case.fixture_sha256, bootstrap._PILOT, native])
        except Exception as exc:
            self.close()
            if isinstance(exc, EpisodeError):
                raise
            raise EpisodeError("ward_preflight") from None

    def instruction(self):
        common = ("只读核对 Marley 住院登记。床位号中连字符前的完整编码就是病区号。"
                  "每次住院的床位记录按入住先后排列。仅交一个 JSON 对象，不附姓名、电话或说明，不修改记录。"
                  "时间均为本站本地时间，按 YYYY-MM-DD HH:MM:SS 原样提交字符串。")
        if self.task == ROSTER:
            return common + (
                f"请列出病区 {self.query['ward']} 在快照时点 {self.query['asof']} 的全部实际在院登记。"
                "仅限 Admitted，以末次仍占用的床位归属为准。含时点转入，排除已转出、已出院及预约未入院者。"
                "提交 ward（病区号）、asof（快照时点）、entries（对象数组，每项只含 stay 住院登记号和 "
                "patient 患者主档编号）。所有编号均为界面原始字符串，一次住院一项，同名不能合并。")
        return common + (
            f"统计从 {self.query['start']}（含）到 {self.query['end']}（不含）的全院实际入院人次。"
            "按 Admitted Datetime 和首次入住病区统计，已出院者仍计入。同人再次入院另计，转床不另计，"
            "排除仅预约未入院者。提交 start（起点）、end（终点）、total（全院人次）和 "
            "by_ward（对象，以各有入院病区的完整病区号为键，以人次为值）。全部人次用整数，不附个人明细。")

    def reference(self, perform):
        acted = False
        for _ in range(100):
            step = self._call("next")
            if "records" in step:
                if not acted:
                    raise EpisodeError("ward_no_gui_input")
                return step["records"]
            perform(step["action"])
            acted = True
        raise EpisodeError("ward_navigation_limit")
