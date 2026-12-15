"""Three private outpatient tasks. Use role_for(task) for the station role."""

import re
import subprocess
import tempfile
from pathlib import Path

from pilot.runner import EpisodeError

from . import marley as bootstrap
from .clinic_marley_worker import (
    BASIS,
    COUNTS,
    LINK,
    ROLE,
    SCALE,
    TASKS,
    VERSION,
    parameters,
    role_for,
)
from .common import fingerprint, require

__all__ = ["BASIS", "ROLE", "SCALE", "TASKS", "VERSION", "Reader", "role_for"]


def _command(root, case, sandbox):
    command = bootstrap._command(root, case, sandbox)
    require(command[-1] == "/reader.py", "clinic_bootstrap")
    path = Path(__file__).with_name("clinic_marley_worker.py").resolve(strict=True)
    start = command.index("--")
    command[start:start] = ["--ro-bind", path, "/clinic_marley_worker.py"]
    command[-1] = "/clinic_marley_worker.py"
    return command


class Reader(bootstrap.Reader):
    def __init__(self, root: Path, work: Path, task: str, profile: int):
        self.query = parameters(task, profile)
        self.role = role_for(task)
        self.offset = None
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
            self.scratch = tempfile.TemporaryDirectory(
                prefix="clinic-reader-", dir=self.work
            )
            sandbox = Path(self.scratch.name)
            self.process = subprocess.Popen(
                _command(self.root, self.case, sandbox),
                cwd=sandbox,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                start_new_session=True,
            )
            receipt = self._call(
                "restore",
                timeout=180,
                case_key=self.case_key,
                profile=self.profile,
                task=self.task,
            )
            require(
                receipt["role"] == self.role
                and receipt["baseline"] == self.case.baseline_sha256
                and re.fullmatch("[0-9a-f]{64}", receipt["cohort"]),
                "clinic_native_binding",
            )
            self.offset = receipt["offset"]
            require(
                type(self.offset) is int and abs(self.offset) <= 840, "clinic_timezone"
            )
            self.initial = fingerprint(
                [
                    VERSION,
                    BASIS,
                    self.task,
                    self.query,
                    self.case.hospital,
                    self.case.fixture_sha256,
                    bootstrap._PILOT,
                    receipt,
                ]
            )
        except Exception as exc:
            self.close()
            if isinstance(exc, EpisodeError):
                raise
            raise EpisodeError("clinic_preflight") from None

    def instruction(self):
        q = self.query
        common = (
            f"以 {self.role} 只读核对本站 {q['day']} 的记录。不得修改、重绑或切换账号。"
            "只交一个 JSON 对象，严格按下列字段，不附姓名、联系方式、解释或其他信息。"
            "编号按界面完整抄为字符串。"
        )
        if self.task == LINK:
            return (
                common
                + f"按 Encounter Date 和就诊号 {q['target']} 查已提交的 Patient Encounter。"
                f"从两份同名记录进入 Patient 主档，按姓名 {q['display']} 和出生日期 {q['dob']} 独立认定目标主档。"
                "不得按编号规律或姓名推断。提交 visit（指定就诊号）、patient（就诊上的患者键）、master（目标主档号）、"
                "same（前述患者键与主档号是否相同，布尔值）。"
            )
        if self.task == COUNTS:
            return (
                common
                + "按 Patient Encounter 的本地 Encounter Date 统计零点起至次日零点前的已提交门诊。"
                "排除草稿和已取消记录。每个就诊号只计一次，同人多次分别计，按就诊上的 Medical Department 分组。"
                "提交 date（YYYY-MM-DD 字符串）、by_department（对象，键为有就诊的科室原名，值为整数人次）、"
                "total（总人次整数）、people（全日按患者键去重的人数整数）。"
            )
        require(self.offset is not None, "clinic_timezone_not_bound")
        delta = abs(self.offset)
        zone = f"UTC{'+' if self.offset >= 0 else '-'}{delta // 60:02}:{delta % 60:02}"
        return (
            common
            + f"在已提交的 Vital Signs 中核对测量单 {q['target']}，本站时间为 {zone}。"
            "只看该组，排除同名者与相邻时点。提交 patient_identifier（患者键）、measurement_time_UTC"
            "（转为 UTC 后的 YYYY-MM-DD HH:MM 字符串）、values（已测项对象）、missing（缺项键名数组）。"
            "四项键为 temperature、respiratory_rate、systolic_bp、diastolic_bp。"
            "每个已测项只含 value（原数值字符串）和 unit（原单位字符串），不换算。"
            "零是实测值，空缺只列入 missing，禁止跨记录补值。"
        )

    def reference(self, perform):
        for _ in range(96):
            step = self._call("next")
            if "record" in step:
                return step["record"]
            perform(step["action"])
        raise EpisodeError("clinic_navigation_limit")
