"""N03 workstation schedule. No dosing or treatment judgments are involved."""

from datetime import datetime, timedelta

from .common import fingerprint

VERSION = "sao-course-overlap-v1"
BASIS = "GNU Health · 只核对现有记录的时间交集，时间显示按东八区，右端点不计。"
ROLE = "doctor"
START = "patient_medications"
OVERLAP = "N03"
TASKS = (OVERLAP,)
PROFILES = (1, 2, 3, 4, 5, 6)
SITES = ("com", "sec", "ter", "tcm", "mch", "reh")


def query(task, p):
    if task != OVERLAP or type(p) is not int or p not in PROFILES:
        raise ValueError("overlap_query")
    tag = f"HNO{p}"
    return dict(series=tag, title="Synthetic Pair " + tag, patient=f"{tag}-P{1 + p % 2}")


def plan(p):
    q = query(OVERLAP, p)
    anchor = datetime(2030, 2, 1, 8) + timedelta(days=3 * p, minutes=p * 11)

    def stamp(delta):
        return (anchor + timedelta(days=delta)).isoformat(" ")

    # Keep the historical two active intervals, discontinued interval and
    # other patient. The fifth starts exactly when the second one ends.
    codes = sorted(range(5), key=lambda i: fingerprint([VERSION, p, i]))
    rows = []
    for idx in range(5):
        lo = idx * 2 if idx < 4 else 17
        hi = lo + 15 if idx < 4 else 24
        rows.append(
            dict(
                patient=q["patient"] if idx != 3 else q["series"] + f"-P{2 - p % 2}",
                plan=q["series"] + f"-M{codes[idx]}",
                start=stamp(lo),
                end=stamp(hi),
                active=idx != 2,
                discontinued=idx == 2,
                completed=False,
                linked=False,
            )
        )
    return dict(
        version=VERSION,
        site="dx24/gnuhealth/" + SITES[p - 1],
        query=q,
        rows=sorted(rows, key=lambda r: r["plan"]),
    )


def witness(p, rows):
    expected = plan(p)
    if type(rows) is not list or fingerprint(sorted(rows, key=lambda r: r["plan"])) != fingerprint(
        expected["rows"]
    ):
        raise ValueError("overlap_scope")
    return fingerprint(expected)


def instruction(t, p):
    q = query(t, p)
    return BASIS + (
        f"以医生只读岗，从同名 {q['title']} 的用药登记中，核对 PUID 为 {q['patient']} 的同一药品的有效疗程。"
        "按界面 Active 且未 Discontinued 判断。不要按今天的日期推断。仅在开始时间严格早于另一段结束时间且有共同区间时列入。"
        "返回一个 JSON 对象，patient 填 PUID，medicine 填本批唯一的 Medicament 完整名称，overlaps 填数组。"
        "每一项只含 plans（两条记录 Notes 中的完整编号组成的数组）、start、end（交集起止，格式 YYYY-MM-DD HH:MM:SS）。"
        "每对只列一次，顺序不限。不得返回其他资料，不保存、开立、修改或删除任何记录。"
    )


def stage(task, p):
    return dict(role=ROLE, instruction=instruction(task, p))


def check_stage(task, p, observed, *, start):
    expected = stage(task, p)
    if observed != expected or start != START:
        raise ValueError("overlap_stage")
    return fingerprint(expected)
