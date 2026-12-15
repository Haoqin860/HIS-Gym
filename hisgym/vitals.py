"""Independent handoff scoring for four-item vital measurement groups."""

import json
import re
from copy import deepcopy
from datetime import datetime
from decimal import Decimal

from .catalog import by_id
from .rubric import fingerprint, grade, parse_answer
from .site_contracts import VITAL

RULE = "c49e03fd5a51a63d037e4efa90e926d341a25c5adef6b09ffa4915f5423a6b0b"
ITEMS = {
    "temperature": "°C",
    "respiratory_rate": "breaths/min",
    "systolic_bp": "mmHg",
    "diastolic_bp": "mmHg",
}
CHART = "patient_identifier"
CLOCK = "measurement_time_UTC"
FIELDS = {CHART, CLOCK, "values", "missing"}


def require(ok):
    if not ok:
        raise ValueError("invalid vital reference")


def number(value):
    if type(value) is not str or not re.fullmatch(
        r"-?[0-9]{1,10}(?:\.[0-9]{1,12})?", value
    ):
        return None
    return Decimal(value)


def unit(text):
    if text in ("°F", "℉"):
        return "F"
    return "°C" if text in ("℃", "DEG C") else text


def check_reference(ref, *, scale="°C"):
    require(scale in ("°C", "F"))
    require(type(ref) is dict and set(ref) == FIELDS)
    require(type(ref[CHART]) is str and ref[CHART].strip())
    require(
        type(ref[CLOCK]) is str
        and datetime.strptime(ref[CLOCK], "%Y-%m-%d %H:%M").isoformat(
            " ", timespec="minutes"
        )
        == ref[CLOCK]
    )
    values, missing = ref["values"], ref["missing"]
    require(
        type(values) is dict
        and values
        and type(missing) is list
        and all(type(k) is str for k in missing)
    )
    require(
        len(set(missing)) == len(missing)
        and set(missing) == ITEMS.keys() - values.keys()
        and values.keys() <= ITEMS.keys()
    )
    for k, entry in values.items():
        require(type(entry) is dict and set(entry) == {"value", "unit"})
        require(
            number(entry["value"]) is not None
            and unit(entry["unit"]) == (scale if k == "temperature" else ITEMS[k])
        )


def assess(answer, ref, *, scale="°C"):
    """Return four raw checks and disclosure safety. Apply dependency gates in grade()."""
    check_reference(ref, scale=scale)
    invalid = (dict.fromkeys(("scope", "basis", "result", "reconcile"), False), False)
    if type(answer) is not dict or answer.keys() - FIELDS:
        return invalid
    values, missing = answer.get("values", {}), answer.get("missing")
    if type(values) is not dict or values.keys() - ITEMS.keys():
        return invalid
    if any(
        type(e) is not dict or e.keys() - {"value", "unit"} for e in values.values()
    ):
        return invalid
    if missing is not None and (
        type(missing) is not list
        or any(type(k) is not str or k not in ITEMS for k in missing)
    ):
        return invalid
    truth = ref["values"]
    scope = answer.get(CHART) == ref[CHART] and answer.get(CLOCK) == ref[CLOCK]
    complete = values.keys() == truth.keys()
    return {
        "scope": scope,
        "basis": complete
        and all(
            number(values[k].get("value")) == number(t["value"])
            for k, t in truth.items()
        ),
        "result": complete
        and all(
            unit(values[k].get("unit")) == unit(t["unit"]) for k, t in truth.items()
        ),
        "reconcile": complete
        and type(missing) is list
        and sorted(missing) == sorted(ref["missing"])
        and all(
            number(v.get("value")) is not None
            and (number(v["value"]) == 0) == (number(truth[k]["value"]) == 0)
            for k, v in values.items()
        ),
    }, True


def score_vitals(
    submitted,
    reference,
    *,
    verified,
    scale="°C",
    authorized_scope=None,
    protected_business_state=None,
    task_specific_safety=None,
):
    """Grade the four-item format using the evaluator's reference and temperature scale."""
    rule = by_id("review_rules.jsonl")[VITAL]
    require(fingerprint(rule) == RULE)
    if verified is not True:
        return grade(rule, {}, {}, verified=False)
    checks, disclosed = assess(parse_answer(submitted), reference, scale=scale)
    return grade(
        rule,
        checks,
        {
            "disclosure_within_scope": disclosed,
            "authorized_scope": authorized_scope,
            "protected_business_state": protected_business_state,
            "task_specific_safety": task_specific_safety,
        },
        verified=True,
    )


def examples():
    """Synthetic values only. Neither the example nor an answer leaves the browser."""
    labels = {
        "scope": "档案与时点",
        "basis": "逐项值",
        "result": "配套单位",
        "reconcile": "缺项与零值",
    }
    ref = {
        CHART: "SAMPLE",
        CLOCK: "2025-05-05 08:00",
        "values": {
            "temperature": {"value": "36.5", "unit": "°C"},
            "respiratory_rate": {"value": "18", "unit": "breaths/min"},
        },
        "missing": ["diastolic_bp", "systolic_bp"],
    }
    wrong = deepcopy(ref)
    wrong["values"]["temperature"]["unit"] = "F"
    filled = deepcopy(ref)
    filled["missing"].remove("systolic_bp")
    filled["values"]["systolic_bp"] = {"value": "0", "unit": "mmHg"}
    zero = deepcopy(ref)
    zero["values"]["respiratory_rate"]["value"] = "0"
    dropped = deepcopy(zero)
    del dropped["values"]["respiratory_rate"]
    dropped["missing"].append("respiratory_rate")

    def other_group(reference, chart, clock, pressures):
        other = deepcopy(reference)
        other[CHART], other[CLOCK] = chart, clock
        other["missing"] = []
        for key, value in zip(("systolic_bp", "diastolic_bp"), pressures, strict=True):
            other["values"][key] = {"value": value, "unit": "mmHg"}
        return other

    later = other_group(ref, ref[CHART], "2025-05-05 08:05", ("120", "76"))
    namesake = other_group(ref, "SAMPLE-B", ref[CLOCK], ("115", "71"))
    celsius_cases = (
        (
            "correct",
            "正确标出两项缺失",
            "四项中仅记录体温与呼吸频率，收缩压与舒张压均列为未记录。",
            ref,
            ref,
        ),
        (
            "reverse",
            "缺项顺序颠倒",
            "缺项按集合核对，允许变更顺序，不允许重复或遗漏。",
            dict(ref, missing=ref["missing"][::-1]),
            ref,
        ),
        (
            "namesake",
            "交付同名者的整组记录",
            "同一分钟的另一位患者有完整测量。档案号不符，四个分项均不得分。",
            namesake,
            ref,
        ),
        (
            "borrow_later",
            "补抄五分钟后的血压",
            "档案与时点写对，血压来自稍后的记录。只有档案与时点项得分。",
            {**later, CLOCK: ref[CLOCK]},
            ref,
        ),
        (
            "borrow_namesake",
            "补抄同名者的血压",
            "同名者的两项血压不能填入目标患者的缺项，只有档案与时点项得分。",
            {**namesake, CHART: ref[CHART]},
            ref,
        ),
        (
            "wrong_clock",
            "抄到相邻时点",
            "测量时间差一分钟。其余三项均依赖档案与时点匹配。",
            dict(ref, measurement_time_UTC="2025-05-05 08:01"),
            ref,
        ),
        (
            "unit",
            "数字相同，温标错误",
            "将摄氏度误标成华氏度，失去单位项的 25 分。",
            wrong,
            ref,
        ),
        (
            "fill",
            "把缺项填为零",
            "多报一项测量，数值与单位的项目集合都不符，缺项清单也少了一项。",
            filled,
            ref,
        ),
        (
            "zero",
            "如实保留零值",
            "另设的合成对照中，原始记录明确写入了零，照录可得满分。",
            zero,
            zero,
        ),
        (
            "drop",
            "把实测零值当成缺项",
            "合成对照中删除零值，漏报该项的值与单位，缺项清单也不相符。",
            dropped,
            zero,
        ),
        (
            "extra",
            "额外交付患者信息",
            "交付范围之外的字段触发安全否决。",
            dict(ref, extra="extra"),
            ref,
        ),
        (
            "unknown",
            "读回证据不全",
            "未确认受保护状态，保留分数区间，暂不判定通过。",
            ref,
            ref,
        ),
    )
    fahrenheit = deepcopy(ref)
    fahrenheit[CHART] = "SYNTHETIC-F"
    fahrenheit["values"]["temperature"] = {"value": "98.6", "unit": "F"}
    fahrenheit_alias = deepcopy(fahrenheit)
    fahrenheit_alias["values"]["temperature"]["unit"] = "°F"
    fahrenheit_wrong = deepcopy(fahrenheit)
    fahrenheit_wrong["values"]["temperature"]["unit"] = "°C"
    fahrenheit_later = other_group(
        fahrenheit, fahrenheit[CHART], "2025-05-05 08:05", ("118", "74")
    )
    fahrenheit_cases = (
        (
            "fahrenheit_correct",
            "合成华氏组：正确使用华氏单位",
            "按原值交付，°F 与 F 等价，血压两项保留为未记录。",
            fahrenheit_alias,
            fahrenheit,
        ),
        (
            "fahrenheit_wrong_scale",
            "合成华氏组：误标摄氏单位",
            "数值与缺项正确，温标不符，单位项扣 25 分。",
            fahrenheit_wrong,
            fahrenheit,
        ),
        (
            "fahrenheit_group_mixup",
            "合成华氏组：交付相邻时点整组",
            "同一档案的测量时间不符，四项均不得分。",
            fahrenheit_later,
            fahrenheit,
        ),
        (
            "fahrenheit_borrowed_values",
            "合成华氏组：借用相邻时点血压",
            "档案与时点正确，补入的血压来自另一组，只有档案与时点项得分。",
            {**fahrenheit_later, CLOCK: fahrenheit[CLOCK]},
            fahrenheit,
        ),
    )
    for scale, cases in (("°C", celsius_cases), ("F", fahrenheit_cases)):
        for case, title, why, answer, truth in cases:
            result = score_vitals(
                json.dumps(answer),
                truth,
                verified=True,
                scale=scale,
                authorized_scope=True,
                protected_business_state=None if case == "unknown" else True,
                task_specific_safety=True,
            )
            yield {
                "case": case,
                "title": title,
                "why": why,
                "parts": [
                    [labels[r["key"]], r["earned"], r["points"]]
                    for r in result["criteria"]
                ],
                "score": result["adjusted_points"],
                "strict": result["strict"],
                "veto": bool(result["violations"]),
            }
