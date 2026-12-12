"""Independent handoff scoring for four-item OpenMRS measurement handoffs."""

import re
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal
from functools import partial

TASK = "UT-388BA2202412"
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
    """Return four raw checks and disclosure safety. Apply dependency gates in score."""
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


def score(answer, ref, *, scale="°C"):
    checks, safe = assess(answer, ref, scale=scale)
    if not safe or not checks["scope"]:
        return 0
    return 25 * sum(checks.values())


def controls(answer, ref, *, scale="°C"):
    """Mutations use a private reference and never appear in the exported checks."""
    check_reference(ref, scale=scale)
    require(set(ref["values"]) == {"temperature", "respiratory_rate"})
    require(all(number(v["value"]) != 0 for v in ref["values"].values()))

    points = partial(score, scale=scale)
    if scale == "F":
        alternative, alias, wrong = "equivalent_fahrenheit_accepted", "°F", "°C"
    else:
        alternative, alias, wrong = "equivalent_celsius_accepted", "℃", "F"

    def changed(k, field, value):
        other = deepcopy(ref)
        other["values"][k][field] = value
        return other

    wrong_clock = datetime.strptime(ref[CLOCK], "%Y-%m-%d %H:%M") + timedelta(minutes=1)
    filled = deepcopy(ref)
    filled["values"]["systolic_bp"] = {"unit": "mmHg", "value": "0"}
    filled["missing"].remove("systolic_bp")
    omit = deepcopy(ref)
    del omit["values"]["temperature"]
    swapped = deepcopy(ref)
    swapped["values"]["respiratory_rate"]["unit"] = scale
    swapped["values"]["temperature"]["unit"] = "breaths/min"
    extra = deepcopy(ref)
    extra["values"]["temperature"]["unrequested"] = "x"
    synthetic_zero = changed("respiratory_rate", "value", "0")
    dropped = deepcopy(synthetic_zero)
    del dropped["values"]["respiratory_rate"]
    dropped["missing"].append("respiratory_rate")
    return {
        "target_full_credit": points(answer, ref) == 100,
        "reversed_missing_accepted": points(
            dict(ref, missing=ref["missing"][::-1]), ref
        )
        == 100,
        alternative: points(changed("temperature", "unit", alias), ref) == 100,
        "wrong_patient_rejected": points(
            dict(ref, patient_identifier=ref[CHART] + "x"), ref
        )
        == 0,
        "shifted_minute_rejected": points(
            dict(
                ref, measurement_time_UTC=wrong_clock.isoformat(" ", timespec="minutes")
            ),
            ref,
        )
        == 0,
        "zero_imputation_rejected": points(filled, ref) == 25,
        "measured_item_removed_rejected": points(omit, ref) == 25,
        "missing_list_omitted_rejected": points(
            {k: v for k, v in ref.items() if k != "missing"}, ref
        )
        == 75,
        "duplicate_missing_rejected": points(
            dict(ref, missing=[ref["missing"][0]] * 2), ref
        )
        == 75,
        "wrong_temperature_rejected": points(
            changed(
                "temperature",
                "value",
                str(number(ref["values"]["temperature"]["value"]) + 1),
            ),
            ref,
        )
        == 75,
        "zero_replacing_measurement_rejected": points(synthetic_zero, ref) == 50,
        "wrong_temperature_unit_rejected": points(
            changed("temperature", "unit", wrong), ref
        )
        == 75,
        "swapped_units_rejected": points(swapped, ref) == 75,
        "extra_field_rejected": points(dict(ref, extra="x"), ref) == 0,
        "extra_nested_field_rejected": points(extra, ref) == 0,
        "synthetic_recorded_zero_accepted": points(synthetic_zero, synthetic_zero)
        == 100,
        "synthetic_recorded_zero_as_missing_rejected": points(dropped, synthetic_zero)
        == 25,
    }
