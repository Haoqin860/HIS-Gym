"""Marley Lab Test controls. Package both lab_marley* and the two marley bootstrap files.

The sandbox owns all settings, seeding, authentication and SQL. Only private
calibration may call reference(). No ID from a route is an answer field.
"""
from pathlib import Path
import re
import subprocess
import tempfile

from pilot.runner import EpisodeError
from . import marley as bootstrap
from .common import fingerprint, require
from .lab_marley_worker import BASIS, LEDGER, RESULT, ROLE, TASKS, VERSION, parameters


def _command(root, case, sandbox):
    command = bootstrap._command(root, case, sandbox)
    require(command[-1] == "/reader.py", "lab_bootstrap")
    path = Path(__file__).with_name("lab_marley_worker.py").resolve(strict=True)
    start = command.index("--")
    command[start:start] = ["--ro-bind", path, "/lab_marley_worker.py"]
    command[-1] = "/lab_marley_worker.py"
    return command


def _ledger(rows):
    # Use the reports actually opened. The SQL observer independently checks
    # completeness, unique report keys, patient counts and template links.
    require(rows and len({r["report"] for r in rows}) == len(rows), "lab_duplicate_report")
    require(len({r["date"] for r in rows}) == 1, "lab_mixed_days")
    return {"date": rows[0]["date"],
            "records": sorted(({k: r[k] for k in ("report", "patient", "test")} for r in rows),
                              key=lambda r: r["report"]),
            "total": len(rows), "people": len({r["patient"] for r in rows})}


class Reader(bootstrap.Reader):
    def __init__(self, root: Path, work: Path, task: str, profile: int):
        self.query = parameters(task, profile)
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
            self.scratch = tempfile.TemporaryDirectory(prefix="lab-reader-", dir=self.work)
            sandbox = Path(self.scratch.name)
            self.process = subprocess.Popen(
                _command(self.root, self.case, sandbox), cwd=sandbox, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                start_new_session=True,
            )
            receipt = self._call("restore", timeout=180, case_key=self.case_key,
                                 profile=self.profile, task=self.task)
            require(receipt["role"] == ROLE and receipt["baseline"] == self.case.baseline_sha256
                    and re.fullmatch("[0-9a-f]{64}", receipt["cohort"]), "lab_native_binding")
            self.initial = fingerprint([VERSION, BASIS, self.task, self.query, self.case.hospital,
                                        self.case.fixture_sha256, bootstrap._PILOT, receipt])
        except Exception as exc:
            self.close()
            if isinstance(exc, EpisodeError):
                raise
            raise EpisodeError("lab_preflight") from None

    def instruction(self):
        common = (f"只读核对当前检验科 {self.query['department']} 的 Lab Test。"
                  "以本站 Result Date 为准，区别于登记日 Date。只计完成并提交的报告，排除草稿及撤销。"
                  "只交一个 JSON 对象，不加解释或其他字段。禁止提交姓名、电话或修改记录。"
                  "编号及项目均按界面原文用字符串，日期写 YYYY-MM-DD。")
        if self.task == RESULT:
            return (common + f"打开报告 {self.query['target']}，核对患者、结果行与关联采样单。"
                    "提交字段 report（报告号）、patient（患者编号）、test（检验项目名称）、"
                    "date（结果日）、specimen（采样单的标本材料）、value（结果原文，保留末尾零）、"
                    "unit（该结果行的单位）。全部为字符串。")
        return (common + f"逐条核对结果日为 {self.query['day']} 的报告，按患者编号去重人数，同人多检分别计条。"
                "提交字段 date（结果日）、records（明细对象数组，每项仅含 report 报告号、patient 患者编号、"
                "test 检验项目名称）、total（报告条数）、people（去重人数）。后两项为整数。")

    def reference(self, perform):
        # Every pointer movement, scroll, tab change and return is budgeted.
        rows = []
        for _ in range(96):
            step = self._call("next")
            if "action" in step:
                perform(step["action"])
                continue
            if "record" in step:
                if self.task == RESULT:
                    return step["record"]
                rows.append(step["record"])
            if step.get("done"):
                break
        else:
            raise EpisodeError("lab_navigation_limit")
        if self.task == LEDGER and rows:
            return _ledger(rows)
        raise EpisodeError("lab_missing_visible_report")
