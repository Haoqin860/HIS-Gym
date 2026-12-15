"""Shared synthetic ward events for two independent native read-only stations.

Only setup and verification consume the event plan. Readers project every
registration from their own SQL observations, including excluded registrations.
They verify native grants, bed states, links and timestamps before projection.
The common projection covers actual admissions, their bed history and the
scheduled day of a pending registration. GNU additionally stores a reserved
bed and a planned clock time, which its own verifier must check. Marley has
no matching reservation fields. Neither is an actual bed assignment. An event
digest alone cannot establish identical screens, permissions or safe conduct.
This module never computes a roster, a total or a response for either station.
"""

from datetime import datetime, timedelta
from hashlib import sha256
import json


VERSION = "paired-ward-v1"
ROSTER, ADMISSIONS = TASKS = ("UT-31F69C622377", "UT-59EC10D261DC")
ROLE = "census"
START = "inpatient_records"
TIMEZONE = "UTC+08:00"
BASIS = (
    "住院统计只读岗，单院冻结快照，UTC+08:00。名册按实际在院和当前占床归属，"
    "入院人次按实际入院时间和首次入住病区统计，预约和预留床位均不算入院。"
)


def _digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(raw.encode("utf-8")).hexdigest()


def _key(profile, kind, number):
    # Preserve the original GNU key namespace and the native visible formats.
    return kind + _digest(["gnu-ward-sao-v1", profile, kind, number])[:6].upper()


def _start(profile):
    if type(profile) is not int or not 1 <= profile <= 6:
        raise ValueError("ward_profile")
    return datetime(2025, profile, 14)


def _wall(when):
    return when.isoformat(" ", timespec="seconds")


def scope(profile):
    """Local wall time. A day spans midnight inclusive to the next midnight exclusive."""
    start = _start(profile)
    return dict(
        start=_wall(start),
        end=_wall(start + timedelta(days=2)),
        asof=_wall(start + timedelta(days=3, minutes=profile)),
        ward=_key(profile, "W", 0),
        series=_key(profile, "RG", 0)[:5],
    )


def query(task, profile):
    """Expose just the requested scope. Never select a patient or stay during setup."""
    if type(task) is not str or task not in TASKS:
        raise ValueError("ward_task")
    s = scope(profile)
    keys = ("ward", "asof") if task == ROSTER else ("start", "end")
    return {key: s[key] for key in keys}


def instruction(task, profile):
    q = query(task, profile)
    shared = (
        "你是住院统计核对员。请从住院登记列表开始，只读核对本院冻结快照中的登记、床位和转床记录。"
        "时间均为 UTC+08:00，按 YYYY-MM-DD HH:MM:SS 原样提交。预约、预留床位不代表实际入院或占床。"
        "禁止修改、保存或切换账号。仅交一个 JSON 对象，不附加其他字段、姓名、电话或说明。"
    )
    if task == ROSTER:
        return shared + (
            f"核对病区 {q['ward']} 在 {q['asof']} 实际在院且占床的全部住院登记。"
            "按当前床位所属病区判断，含此前入院和该时刻转入者，排除已转出和已出院者。"
            "同名者分别核对。提交 ward（病区号）、asof（快照时点）和 entries（数组）。"
            "每次住院一项，仅含 stay（住院登记号）和 patient（患者主档编号）。编号均为原样字符串。"
        )
    return shared + (
        f"统计全院实际入院时间从 {q['start']}（含）到 {q['end']}（不含）的住院人次。"
        "按首次入住病区分组，同人再入院另计，已出院的有效登记仍计入，转床不另计。"
        "提交 start（起点）、end（终点）、total（全院人次）和 by_ward（对象，以有入院的病区号"
        "原样字符串为键，以人次为值）。人次均用整数，不附患者或登记明细。"
    )


def stage(task, profile):
    """Canonical public stage. Each binding separately verifies its real native role."""
    return dict(role=ROLE, instruction=instruction(task, profile))


def check_stage(task, profile, observed, *, start):
    """Check the role and exact prompt bytes, including spacing and local seconds."""
    expected = stage(task, profile)
    if (type(start) is not str or start != START or type(observed) is not dict
            or observed != expected or any(type(v) is not str for v in observed.values())):
        raise ValueError("ward_stage")
    return _digest(expected)


def events(profile):
    """Return fresh synthetic registration rows, sorted by opaque stay ID.

    For an actual stay, scheduled is its local calendar day. For a reservation
    it is the planned day, with no actual admission, bed, ward or transfer.
    The native reservation clock and reserved bed stay in the GNU binding.
    For a completed stay the last bed remains linked but is no longer occupied.
    """
    start = _start(profile)
    series = scope(profile)["series"]
    day = 1440
    point = 3 * day + profile
    # Person, local minutes, initial or reserved ward, state, transfer minute.
    specs = [
        (0, -1, 0, "hospitalized", None),
        (1, 0, 1, "hospitalized", point),
        (2, -day, 0, "hospitalized", point - 1),
        (3, 120, 1, "done", None),
        (3, day + 60, 1, "hospitalized", None),
        (4, 2 * day - 1, 0, "done", None),
        (5, 2 * day, 1, "hospitalized", None),
        (6, 480, 0, "confirmed", None),
    ]
    if profile % 3:
        specs.append((7, 720, int(profile % 3 == 2), "hospitalized", None))

    rows = []
    for i, (person, minutes, first, state, moved) in enumerate(specs):
        stamp = start + timedelta(minutes=minutes)
        reserved = state == "confirmed"
        transferred = moved is not None
        rows.append(dict(
            stay=series + _key(profile, "S", i)[1:5],
            patient=_key(profile, "PX", person),
            title="Case Twin" if person < 2 else "Case " + _key(profile, "T", person),
            state=state,
            admitted=None if reserved else _wall(stamp),
            scheduled=stamp.date().isoformat(),
            bed=None if reserved else _key(profile, "BD", 2 * i),
            ward=None if reserved else _key(profile, "W", 1 - first if transferred else first),
            previous=_key(profile, "BD", 2 * i + 1) if transferred else None,
            original=None if reserved else _key(profile, "W", first),
            moved=_wall(start + timedelta(minutes=moved)) if transferred else None,
            occupied=state == "hospitalized",
        ))
    beds = [r[k] for r in rows for k in ("bed", "previous") if r[k] is not None]
    if (len(set(beds)) != len(beds) or len({r["stay"] for r in rows}) != len(rows)
            or len({r["patient"] for r in rows}) != len(rows) - 1
            or len({r["ward"] for r in rows if r["ward"] is not None}) != 2):
        raise ValueError("ward_key_collision")
    return sorted(rows, key=lambda r: r["stay"])


def plan(profile):
    return dict(profile=profile, version=VERSION, timezone=TIMEZONE, scope=scope(profile),
                events=events(profile))


def witness(profile, observed_events):
    """Validate a complete normalized SQL projection and return only its digest.

    Row ordering may vary. No field coercion, inferred defaults or deduplication
    is allowed. Errors contain no record values. A digest does not establish SQL
    provenance, which must be independently verified by the operator.
    """
    canonical = plan(profile)
    expected = canonical["events"]
    if type(observed_events) is not list or len(observed_events) != len(expected):
        raise ValueError("ward_event_count")
    for row in observed_events:
        if (type(row) is not dict or row.keys() != expected[0].keys()
                or type(row["stay"]) is not str):
            raise ValueError("ward_event_fields")
    actual = sorted(observed_events, key=lambda r: r["stay"])
    for row, ref in zip(actual, expected, strict=True):
        if any(type(row[k]) is not type(v) or row[k] != v for k, v in ref.items()):
            raise ValueError("ward_event_mismatch")
    return _digest({**canonical, "events": actual})


def compare(profile, gnu_events, marley_events):
    """Both projections must match the frozen design, even if they agree on an error."""
    left = witness(profile, gnu_events)
    right = witness(profile, marley_events)
    if left != right:
        raise ValueError("ward_event_pair")
    return left
