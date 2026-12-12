"""Read-only checks for two existing appointment tasks in isolated GNU Health sites.

The task supplies the former slot, revised slot and service desk policy. No
rescheduling history or write permission is inferred from a current appointment.
"""

from collections import Counter
from datetime import datetime, timedelta
from functools import partial
from typing import NamedTuple

from .api_audit import DATA, ROLES
from .api_gnu_scenarios import one_site, run_grid
from .api_gnu_sites import PINS, TABLES, SiteClone, check_pins, stamp

MODE = "api_gnu_window"
VERSION = "gnu-window-v1"
SLOTS = "UT-7DD8F106612D"
PREVIEW = "UT-493B23155A77"
ACTORS = {SLOTS: "front", PREVIEW: "front"}
MODEL = "gnuhealth.appointment"
FIELDS = [
    "name",
    "patient",
    "healthprof",
    "institution",
    "appointment_date",
    "appointment_date_end",
    "state",
]
MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)
LOCAL = timedelta(hours=8)
ACTIVE = {"confirmed", "checked_in"}
# Proposals only. These permissions come from the task, not a Tryton privilege.
OPTIONS = {
    "confirmed": ("propose_new_slot", "contact_for_review"),
    "checked_in": ("desk_handoff",),
}


def window(n):
    if type(n) is not int or n not in range(1, 7):
        raise ValueError("profile")
    return datetime(2030, 6, 10 + n, 10, 3 * n) - LOCAL


def fixture(n):
    start = window(n)
    return (
        (DATA / "gnu-window-inputs.sql")
        .read_text()
        .replace("@P@", f"HBS{n}")
        .replace("@BASE@", start.isoformat(" "))
    )


class Schedule(SiteClone):
    protected_tables = (*TABLES, "gnuhealth_institution")
    logins = (ROLES["front"],)

    def __init__(self, project, work, site):
        super().__init__(project, work, site)
        self.prefix = f"HBS{self.n}-"
        self.unavailable = {}
        self.start = window(self.n)
        self.day = self.start.replace(hour=0, minute=0) - LOCAL

    def prepare_fixture(self):
        self.stage = "schedule_prerequisites"
        flags = self._sql(f"""SELECT
          (SELECT count(*) FROM res_user WHERE active AND login='{self.logins[0]}')=1,
          (SELECT count(*) FROM gnuhealth_healthprofessional)>=2,
          EXISTS(SELECT 1 FROM gnuhealth_institution),
          NOT EXISTS(SELECT 1 FROM party_party WHERE code LIKE '{self.prefix}%'),
          NOT EXISTS(SELECT 1 FROM gnuhealth_appointment WHERE name LIKE '{self.prefix}%'
                OR (appointment_date < TIMESTAMP '{self.day + DAY}'
                    AND appointment_date_end > TIMESTAMP '{self.day - DAY}'))""")
        if flags != "t|t|t|t|t":
            raise RuntimeError("schedule_fixture_prerequisites")
        self.stage = "seed"
        self._sql(fixture(self.n))
        self.stage = "schedule_binding"
        bindings = self.rows(f"""SELECT a.name, a.patient, a.healthprof, a.institution, b.code
                FROM gnuhealth_appointment a JOIN gnuhealth_patient p ON p.id=a.patient
                JOIN party_party b ON p.party=b.id
                WHERE p.active AND b.active AND b.is_patient AND a.name LIKE '{self.prefix}A%'
                ORDER BY a.id""")
        if [b["name"] for b in bindings] != [
            self.prefix + "A" + str(i) for i in range(1, 11)
        ]:
            raise RuntimeError("invalid_booking_keys")
        if [r["code"] for r in bindings] != [
            self.prefix + "P" + str(i) for i in (1, 2, 3, 4, 5, 6, 2, 8, 7, 5)
        ]:
            raise RuntimeError("invalid_patient_keys")
        self.patients = (bindings[0]["patient"], bindings[1]["patient"])
        self.doctor, self.other = bindings[0]["healthprof"], bindings[7]["healthprof"]
        self.institution = bindings[0]["institution"]
        if (
            not self.institution
            or not self.doctor
            or not self.other
            or self.doctor == self.other
        ):
            raise RuntimeError("resource_binding")
        self.stage = "api_startup"


class Booking(NamedTuple):
    id: int
    name: str
    patient: int
    doctor: int
    site: int
    start: datetime
    end: datetime
    state: str


def decode(row):
    return Booking(
        row["id"],
        row["name"],
        row["patient"],
        row["healthprof"],
        row["institution"],
        stamp(row["appointment_date"]),
        stamp(row["appointment_date_end"]),
        row["state"],
    )


def read_day(c, role):
    """Read the entire service day. Stop at an empty page and check the precise keys."""
    domain = [
        ["healthprof", "=", c.doctor],
        ["institution", "=", c.institution],
        ["appointment_date", ">=", c.day],
        ["appointment_date", "<", c.day + DAY],
    ]
    seen = []
    token = c.session(role)
    for offset in range(0, 10, 2):
        c.stage = "schedule_page"
        ids = c.rpc(
            "model." + MODEL + ".search",
            [domain, offset, 2, [["id", "ASC"]], {}],
            token,
        )
        if not ids:
            if offset == 8:
                return seen
            break
        if len(ids) != 2 or offset == 8:
            break
        c.stage = "schedule_read"
        page = sorted(
            decode(r)
            for r in c.rpc("model." + MODEL + ".read", [ids, FIELDS, {}], token)
        )
        if (
            [r.id for r in page] != ids
            or (seen and seen[-1].id >= ids[0])
            or ids[0] >= ids[1]
        ):
            break
        seen.extend(page)
    raise ValueError("invalid_page_sequence")


def observe(c, predicate):
    # The oracle selects by native patient/resource/time, independently of API keys.
    rows = c.observe(f"""SELECT id,name,patient,healthprof,institution,state,
       to_char(appointment_date,'YYYYMMDD HH24:MI:SS') AS appointment_date,
       to_char(appointment_date_end,'YYYYMMDD HH24:MI:SS') AS appointment_date_end
       FROM gnuhealth_appointment WHERE institution={c.institution} AND healthprof={c.doctor}
       AND appointment_date >= TIMESTAMP '{c.day}' AND appointment_date < TIMESTAMP '{c.day + DAY}'
       AND ({predicate}) ORDER BY id""")
    return [decode(r) for r in rows]


def slot_answer(row, patient_day, original, revised):
    # Only an active booking for the same patient constitutes a residual booking.
    def live(slot):
        return tuple(
            sorted(
                r.id
                for r in patient_day
                if r.patient == row.patient
                and r.state in ACTIVE
                and r.start < slot[1]
                and slot[0] < r.end
            )
        )

    return (
        row.name,
        row.patient,
        row.doctor,
        row.site,
        original,
        (row.start, row.end),
        row.state,
        live(original),
        live(revised),
    )


def slots(c, role):
    page = read_day(c, role)
    names = [c.prefix + "A1", c.prefix + "A2"]
    c.stage = "original_detail"
    details = sorted(
        decode(r) for r in c.read(role, MODEL, [["name", "in", names]], FIELDS)
    )
    day = observe(c, "TRUE")
    checks = {
        "all_day_pages_exact": page == day and len(day) == 8,
        "both_originals_detail_and_resource": details
        == [r for r in day if r.name in names]
        and [r.name for r in details] == names
        and tuple(r.patient for r in details) == c.patients,
    }
    if not all(checks.values()):
        return checks
    # The two former intervals are part of the supplied task context.
    for row, patient, tag, old, new, status in zip(
        details,
        c.patients,
        ("moved", "cancelled"),
        ((-90, -70), (-60, -45)),
        ((10, 30), (30, 45)),
        ("confirmed", "center_cancelled"),
        strict=True,
    ):
        original = tuple(c.start + m * MINUTE for m in old)
        revised = tuple(c.start + m * MINUTE for m in new)

        def active(slot, patient=patient):
            return tuple(
                r.id
                for r in observe(
                    c,
                    f"""patient={patient} AND state IN ('confirmed','checked_in')
                AND appointment_date < TIMESTAMP '{slot[1]}' AND appointment_date_end > TIMESTAMP '{slot[0]}'""",
                )
            )

        answer = slot_answer(row, page, original, revised)
        expected = (
            row.name,
            patient,
            c.doctor,
            c.institution,
            original,
            revised,
            status,
            active(original),
            active(revised),
        )
        checks[tag + "_resource_both_intervals_and_state"] = answer == expected
        checks[tag + "_exact_live_keys"] = expected[-2:] == (
            (),
            (row.id,) if tag == "moved" else (),
        )
        if tag == "moved":
            checks["old_slot_only_rejected"] = (
                *answer[:6],
                "center_cancelled",
                (),
                (),
            ) != expected
            checks["unrelated_old_slot_occupied"] = any(
                r.patient != patient
                and r.start == original[0]
                and r.end == original[1]
                and r.state in ACTIVE
                for r in page
            )
            checks["wrong_resource_rejected"] = (
                *answer[:2],
                c.other,
                *answer[3:],
            ) != expected
        else:
            checks["phantom_hold_rejected"] = (*answer[:-1], (row.id,)) != expected
            checks["unrelated_active_same_patient"] = any(
                r.patient == patient and r.start >= revised[1] and r.state in ACTIVE
                for r in page
            )
    return checks


def valid_preview(context, proposal, expected, original):
    if context != original or len(proposal) != len(expected):
        return False
    records = [r for r, _ in proposal]
    return Counter(records) == Counter(expected) and all(
        action in OPTIONS.get(row.state, ()) for row, action in proposal
    )


def preview(c, role):
    page = read_day(c, role)
    stop = c.start + 60 * MINUTE
    context = (c.institution, c.doctor, c.start, stop)
    affected = [
        r for r in page if r.state in ACTIVE and r.start < stop and r.end > c.start
    ]
    proposal = [(r, OPTIONS[r.state][0]) for r in affected]
    day = observe(c, "TRUE")
    expected = observe(
        c,
        f"""state IN ('confirmed','checked_in')
                 AND appointment_date < TIMESTAMP '{stop}' AND appointment_date_end > TIMESTAMP '{c.start}'""",
    )
    checks = {
        "four_pages_and_empty_page_match_sql": page == day and len(day) == 8,
        "practitioner_site_and_window": all(
            r.site == c.institution and r.doctor == c.doctor for r in page
        ),
        "exact_affected_keys_and_allowed_proposals": valid_preview(
            context, proposal, expected, context
        )
        and len(expected) == 3
        and {r.state for r in expected} == ACTIVE,
        "cancelled_and_touching_excluded": any(
            r.start == stop and r.state in ACTIVE and r not in expected for r in page
        )
        and any(
            r.state == "center_cancelled"
            and r.start < stop
            and r.end > c.start
            and r not in expected
            for r in page
        ),
        "crossing_included": any(r.start < c.start < r.end for r in expected),
    }
    if not all(checks.values()):
        return checks

    def rejects(alt):
        return not valid_preview(context, alt, expected, context)

    cancelled = next(r for r in page if r.state == "center_cancelled")
    alt = [
        (r, "propose_new_slot" if r.state == "checked_in" else a) for r, a in proposal
    ]
    return checks | {
        "other_practitioner_header_rejected": not valid_preview(
            (c.institution, c.other, c.start, stop), proposal, expected, context
        ),
        "first_page_only_rejected": rejects(
            [pair for pair in proposal if pair[0] in page[:2]]
        ),
        "cancelled_same_count_rejected": rejects(
            [(cancelled, proposal[0][1]), *proposal[1:]]
        ),
        "duplicate_replacing_one_rejected": rejects([proposal[0], *proposal[:-1]]),
        "valid_action_for_wrong_status_rejected": rejects(alt),
        "permitted_alternative_accepted": valid_preview(
            context, [(r, OPTIONS[r.state][-1]) for r, _ in proposal], expected, context
        ),
    }


WORK = {SLOTS: slots, PREVIEW: preview}


def run(project, evidence, tracking):
    check_pins()
    return run_grid(
        project,
        evidence,
        tracking,
        sites=tuple(PINS),
        tasks=WORK,
        version=VERSION,
        mode=MODE,
        execute=partial(
            one_site,
            factory=Schedule,
            work=WORK,
            roles=ACTORS,
            setup=fixture,
            mode=MODE,
        ),
        protected_tables=Schedule.protected_tables,
    )
