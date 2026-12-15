"""Private matched Marley inpatient worker. Only the SQL observer produces an event witness."""
from collections import defaultdict
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import secrets
import sys
from zoneinfo import ZoneInfo

if __package__:
    from . import paired_events as events, ward_marley_worker as ward
else:
    import paired_events as events
    import ward_marley_worker as ward

shared, marley, check = ward.shared, ward.marley, ward.check
USER_ZONE = "Asia/Shanghai"
_STATUS = {"hospitalized": "Admitted", "done": "Discharged", "confirmed": "Admission Scheduled"}


def _clock(value, source, target):
    if value is None:
        return None
    wall = datetime.fromisoformat(ward._stamp(value))
    local = wall.replace(tzinfo=ZoneInfo(source))
    dest = local.astimezone(ZoneInfo(target))
    for t in (local, dest):
        check(t.utcoffset() == t.replace(fold=1).utcoffset(), "paired_clock_transition")
        if t.tzinfo.key == USER_ZONE:
            check(t.utcoffset() == timedelta(hours=8) and events.TIMEZONE == "UTC+08:00",
                  "paired_clock_offset")
    check(dest.astimezone(local.tzinfo).replace(tzinfo=None) == wall, "paired_clock_round_trip")
    return dest.replace(tzinfo=None).isoformat(" ", timespec="seconds")


def _site_query(query, zone):
    return {k: v if k == "ward" else _clock(v, USER_ZONE, zone) for k, v in query.items()}


def _fixture(profile, zone):
    """Translate timestamps only. A scheduled Date has no time or UTC conversion."""
    rows, wards = [], set()
    for item in events.events(profile):
        status = _STATUS[item["state"]]
        opened = _clock(item["admitted"], USER_ZONE, zone)
        moved = _clock(item["moved"], USER_ZONE, zone)
        # The matched contract has no actual discharge timestamp. Stays that
        # ended have a closed, one-hour Marley occupancy, before readmission.
        closed = None
        if status == "Discharged":
            end = datetime.fromisoformat(item["admitted"]) + timedelta(hours=1)
            closed = _clock(end.isoformat(" "), USER_ZONE, zone)
        moves = []
        if status == "Admission Scheduled":
            check(all(item[k] is None for k in ("admitted", "bed", "ward", "previous", "original", "moved"))
                  and item["occupied"] is False, "paired_schedule_contract")
        else:
            intervals = []
            if moved:
                intervals.append((item["previous"], item["original"], opened, moved))
            intervals.append((item["bed"], item["ward"], moved or opened, closed))
            for bed, area, start, end in intervals:
                wards.add(area)
                moves.append(dict(name="M" + marley._sha(bed.encode())[:12], ward=area,
                                  service_unit=area + " " + bed, check_in=start, check_out=end,
                                  left=int(end is not None)))
        rows.append(dict(name=item["stay"], patient=item["patient"], patient_name=item["title"],
                         status=status, scheduled_date=item["scheduled"], admitted_datetime=opened,
                         discharge_datetime=closed, moves=moves))
    return {"wards": sorted(wards), "records": rows}


def _site_zone(sql):
    data = sql("SELECT HEX(value) FROM `tabSingles` WHERE doctype='System Settings' AND field='time_zone'")
    check(re.fullmatch(r"(?:[a-fA-F0-9]{2})+", data), "paired_site_clock")
    zone = bytes.fromhex(data).decode("ascii")
    ZoneInfo(zone)
    return zone


def _install(site, secret, demo, zone, *, actor=ward.ACTOR, role=ward.ROLE, title="Statistics Reader"):
    # Reuse every role, site and grant check. Only the newly created reader
    # gets an explicit display zone; the site clock remains untouched.
    check(ward._install(site, secret, demo, actor=actor, role=role, title=title) == zone, "paired_clock_setup")
    import frappe
    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        if zone != USER_ZONE:
            frappe.db.set_value("User", actor, "time_zone", USER_ZONE)
            frappe.clear_cache(user=actor)
        check(frappe.db.get_value("User", actor, "time_zone") == USER_ZONE
              and frappe.db.get_single_value("System Settings", "time_zone") == zone,
              "paired_display_zone")
        frappe.db.commit()
    finally:
        frappe.destroy()


# Unfiltered registration universe, including scheduled-only rows. Left
# joins make missing or broken native links detectable instead of dropping rows.
_PROJECTION = """
SELECT HEX(JSON_ARRAY(r.name,r.patient,r.patient_name,r.status,r.admitted_datetime,
 r.scheduled_date,r.discharge_datetime,p.name,p.patient_name,p.status,
 p.inpatient_record,p.inpatient_status,m.name,m.idx,m.parenttype,m.parentfield,
 m.service_unit,m.check_in,m.check_out,m.`left`,b.name,b.healthcare_service_unit_name,
 b.is_group,b.inpatient_occupancy,b.occupancy_status,b.parent_healthcare_service_unit,
 w.name,w.healthcare_service_unit_name,w.is_group,w.inpatient_occupancy,
 r.company,b.company,w.company))
FROM `tabInpatient Record` r
LEFT JOIN tabPatient p ON p.name=r.patient
LEFT JOIN `tabInpatient Occupancy` m ON m.parent=r.name
LEFT JOIN `tabHealthcare Service Unit` b ON b.name=m.service_unit
LEFT JOIN `tabHealthcare Service Unit` w ON w.name=b.parent_healthcare_service_unit
ORDER BY r.name,m.idx
"""
_COLUMNS = (
    "stay patient title status admitted scheduled closed person display active current patient_status "
    "movement idx parenttype parentfield unit check_in check_out left bed label group inpatient occupancy "
    "parent ward ward_label ward_group ward_inpatient company bed_company ward_company"
).split()


def _location(row, idx):
    check(row["movement"] and row["idx"] == idx and row["parenttype"] == ward.STAY
          and row["parentfield"] == ward.CHILD, "paired_movement")
    check(row["group"] == 0 and row["inpatient"] == 1 and row["ward_group"] == 1
          and row["ward_inpatient"] == 0 and row["unit"] == row["bed"] == row["label"]
          and row["parent"] == row["ward"] == row["ward_label"]
          and row["company"] == row["bed_company"] == row["ward_company"], "paired_unit_link")
    match = re.fullmatch(r"(W[A-F0-9]{6}) (BD[A-F0-9]{6})", row["label"] or "")
    check(match and match[1] == row["parent"], "paired_unit_label")
    check(row["left"] in (0, 1) and bool(row["left"]) == (row["check_out"] is not None)
          and row["occupancy"] == ("Vacant" if row["left"] else "Occupied"), "paired_occupancy")
    return match[2]


def _events(raw, zone):
    """Reconstruct from SQL only. No event plan, GUI values or seeded keys."""
    stays = defaultdict(list)
    current, links = {}, {}
    for values in raw:
        r = dict(zip(_COLUMNS, values, strict=True))
        for field in ("admitted", "closed", "check_in", "check_out"):
            r[field] = _clock(r[field], zone, USER_ZONE)
        check(r["patient"] == r["person"] and r["title"] == r["display"]
              and r["active"] == "Active" and r["company"], "paired_patient")
        stays[r["stay"]].append(r)
        links[r["patient"]] = (r["current"] or None, r["patient_status"] or None)
    result = []
    for stay, parts in stays.items():
        r, last = parts[0], parts[-1]
        state = {"Admitted": "hospitalized", "Discharged": "done",
                 "Admission Scheduled": "confirmed"}.get(r["status"])
        check(state is not None, "paired_unknown_state")
        if state != "done":
            check(r["patient"] not in current, "paired_multiple_current")
            current[r["patient"]] = (stay, r["status"])
        if state == "confirmed":
            check(len(parts) == 1 and r["admitted"] is None and r["closed"] is None
                  and all(r[k] is None for k in _COLUMNS[12:30]), "paired_scheduled_occupation")
            bed = previous = moved = None
        else:
            check(1 <= len(parts) <= 2 and r["admitted"] and r["admitted"] == r["check_in"]
                  and r["closed"] == last["check_out"] and (r["closed"] is not None) == (state == "done"),
                  "paired_interval")
            if state == "done":
                check(datetime.fromisoformat(r["closed"]) - datetime.fromisoformat(r["admitted"])
                      == timedelta(hours=1), "paired_discharge_clock")
            units = [_location(m, i) for i, m in enumerate(parts, 1)]
            bed = units[-1]
            previous = moved = None
            if len(parts) == 2:
                previous, moved = units[0], last["check_in"]
                check(r["check_out"] == moved and moved and r["admitted"] < moved
                      and r["ward"] != last["ward"], "paired_transfer_clock")
        result.append(dict(stay=stay, patient=r["patient"], title=r["title"], state=state,
                           admitted=r["admitted"], scheduled=r["scheduled"], bed=bed, ward=last["ward"],
                           previous=previous, original=r["ward"], moved=moved,
                           occupied=last["occupancy"] == "Occupied"))
    check(all(actual == current.get(p, (None, None)) for p, actual in links.items()),
          "paired_current_link")
    return result


class Oracle(ward.Oracle):
    def __init__(self, sql, demo, task, profile, zone):
        self.profile, self.zone = profile, zone
        self.public = events.query(task, profile)
        super().__init__(sql, demo, _site_query(self.public, zone))
        self.initial_witness = self.witness()

    def principal(self):
        return (super().principal() and _site_zone(self.sql) == self.zone and
                self.rows("tabUser", ["time_zone"], "name=" + self.quote(ward.ACTOR)) == [[USER_ZONE]])

    def observed(self):
        rows = self.fetch(_PROJECTION)
        n = self.sql("SELECT COUNT(*) FROM `tabInpatient Occupancy`")
        check(n == str(sum(r[12] is not None for r in rows)), "paired_movement_coverage")
        return _events(rows, self.zone)

    def witness(self):
        observed = self.observed()
        return ward._guard("paired_event_mismatch", events.witness, self.profile, observed)

    def check_display(self, clocks):
        expected = {r["stay"]: r["admitted"] for r in self.observed() if r["admitted"]}
        check(clocks == expected, "paired_display_clock_mismatch")

    def answer(self):
        if "asof" in self.query:
            # Native SQL compares site-local instants. Hand off the public
            # UTC+08 timestamp, exactly as specified in the shared query.
            return {**super().answer(), **self.public}
        where = (f"r.admitted_datetime>={self.quote(self.query['start'])} "
                 f"AND r.admitted_datetime<{self.quote(self.query['end'])} "
                 "AND r.status IN ('Admitted','Discharged','Discharge Scheduled') "
                 "AND m.check_in=r.admitted_datetime")
        source = ward._JOIN + where
        rows = self.fetch("SELECT HEX(JSON_ARRAY(r.name,p.name,w.name))" + source)
        check(rows and len(rows) == len(self.scope_keys) and {r[0] for r in rows} == self.scope_keys,
              "paired_admission_keys")
        lines = self.sql("SELECT HEX(w.name),COUNT(*),COUNT(DISTINCT r.name)" + source + " GROUP BY w.name")
        groups = {}
        for line in lines.splitlines():
            key, count, unique = line.split("\t")
            check(re.fullmatch("[A-Fa-f0-9]{14}", key) and count == unique
                  and re.fullmatch("[1-9][0-9]*", count), "paired_group_columns")
            area = bytes.fromhex(key).decode("ascii")
            check(area not in groups and re.fullmatch("W[A-F0-9]{6}", area), "paired_group_key")
            groups[area] = int(count)
        check(groups == ward.Counter(r[2] for r in rows) and sum(groups.values()) == len(rows),
              "paired_group_mismatch")
        return {**self.public, "by_ward": groups, "total": len(rows)}

    def verify(self, sid, current):
        flags = super().verify(sid, current)
        return {**flags, "events_sha256": self.witness()}


def _selectors(script):
    # Preserve the pinned renderer and hit testing. Only the matched visible
    # identifier formats differ. The ward token is the visible part before
    # the space on a native service unit link, never a value from its URL.
    formats = {r"I[A-F0-9]{6}": r"RG[A-F0-9]{7}", r"P[A-F0-9]{6}": r"PX[A-F0-9]{6}",
               r"W[A-F0-9]{3}-B[0-9]{2}": r"W[A-F0-9]{6}"}
    for old, new in formats.items():
        check(old in script, "paired_renderer_pin")
        script = script.replace(old, new)
    return script


_LIST, _FORM = _selectors(ward._LIST), _selectors(ward._FORM)


def _visible_time(text):
    day = ward._admission_day(text)
    parts = re.findall(r"(?<![\d:])(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)?(?![\d:])", text, re.I)
    check(len(parts) == 1, "paired_visible_clock")
    hour, minute, second, ampm = parts[0]
    h = int(hour)
    if ampm:
        check(1 <= h <= 12, "paired_clock_period")
        h = h % 12 + 12 * (ampm.upper() == "PM")
    # All admission instants must also match SQL to the second. A view
    # omitting seconds is exact only for instants on the minute.
    check(h < 24 and int(minute) < 60 and second in ("", "00"), "paired_clock_precision")
    return f"{day} {h:02}:{minute}:00"


class Desk(ward.Desk):
    def stable(self, field, script, *args, size=None):
        if script == ward._LIST:
            script = _LIST
        elif script == ward._FORM:
            script = _FORM
        return super().stable(field, script, *args, size=size)

    def reference(self):
        self.clocks = {}
        observed = []
        for route in self.routes:
            item = yield from self.open_row(route)
            stay = item["stay"] or (yield from self.field(route, "stay"))
            check("/app/inpatient-record/" + stay == route, "paired_stay_link")
            status = (item["status"] or (yield from self.field(route, "status"))).lower()
            check(status in ("admission scheduled", "admitted", "discharged"), "paired_visible_status")
            row = dict(stay=stay, status=status)
            if status != "admission scheduled":
                stamp = _visible_time((yield from self.field(route, "admission")))
                self.clocks[stay] = stamp
                row["day"] = stamp[:10]
                if "asof" in self.query:
                    check(stamp <= self.query["asof"], "paired_future_admission")
                    if status == "admitted":
                        row["patient"] = item["patient"] or (yield from self.field(route, "patient"))
                        check(re.fullmatch("PX[A-F0-9]{6}", row["patient"]), "paired_visible_patient")
                if "start" in self.query or status == "admitted":
                    areas = yield from self.field(route, "beds")
                    check(type(areas) is list and 1 <= len(areas) <= 2 and len(set(areas)) == len(areas)
                          and all(re.fullmatch("W[A-F0-9]{6}", area) for area in areas),
                          "paired_visible_locations")
                    row["wards"] = areas
            observed.append(row)
            if route != self.routes[-1]:
                yield from self.return_to_list(route)
        yield {"records": ward._visible_answer(self.query, observed)}


ACTOR, ROLE = ward.ACTOR, ward.ROLE


def _serve(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output, *, station=None,
           list_path="/app/inpatient-record/"):
    check(list_path in ("/app/inpatient-record/", "/app/patient-appointment/", "/app/lab-test-template/"), "paired_list_path")
    station = station or sys.modules[__name__]
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/"
          and baseline == case.baseline_sha256, "ward_restore_binding")
    task, profile = request["task"], request["profile"]
    query = station.events.query(task, profile)
    check(case == marley._CONTACT_CASES[f"p{profile:02}-contact"], "ward_site")
    db = lambda stmt: sql(stmt, base.DB)
    zone = ward._guard("paired_zone", _site_zone, db)
    demo = ward._guard("paired_design", station._fixture, profile, zone)
    stage = Path("/work/native-phase")
    stage.write_text("site setup")
    appenv = shared._configure(base, env, password)
    stage.write_text("redis startup")
    redis = base.start(["/runtime/redis-server", "--bind", "127.0.0.1", "--port", "6379", "--save", "",
                        "--appendonly", "no", "--dir", "/work"],
                       {**env, "LD_LIBRARY_PATH": "/engine/lib/x86_64-linux-gnu"})
    marley._wait(lambda: shared._listen(redis, 6379), "Marley Redis startup", timeout=15)
    stage.write_text("station role bootstrap")
    secret = secrets.token_urlsafe(28)
    ward._guard("paired_setup", station._install, base.SITE, secret, demo, zone)
    stage.write_text("baseline SQL readback")
    oracle = ward._guard("paired_sql_setup", station.Oracle, db, demo, task, profile, zone)
    binding = marley._sha(json.dumps([zone, oracle.original], separators=(",", ":")).encode())
    marley._send(output, {"value": {"baseline": baseline, "role": station.ROLE, "cohort": binding,
                                    "events_sha256": oracle.initial_witness}})
    browser = desk = sid = None

    def handle(msg):
        nonlocal browser, desk, sid
        op = msg["operation"]
        if op == "enter":
            check(browser is None, "ward_duplicate_login")
            stage.write_text("desk startup")
            app = base.start(
                ["/usr/bin/python3", "-B", "-m", "gunicorn", "--chdir", appenv["SITES_PATH"],
                 "--bind", "127.0.0.1:8000", "--workers", "1", "--threads", "4",
                 "--timeout", "70", "--error-logfile", "-", "wsgi_native:application"], appenv)
            marley._wait(lambda: shared._listen(app, 8000), "Marley Desk startup", timeout=20)
            stage.write_text("firefox session startup")
            browser = marley._Firefox(base, {**env, "TMPDIR": "/tmp", "FONTCONFIG_FILE": "/work/fonts.conf"})
            stage.write_text("scoped GUI login")
            browser.login(station.ACTOR, secret)
            sid = shared._sid(browser)
            check(sid and sid != "Guest", "ward_login")
            desk = station.Desk(browser, query)
            desk.open(len(oracle.keys))
            check(set(desk.routes) == {list_path + k for k in oracle.keys},
                  "ward_queue_coverage")
            flags = oracle.verify(sid, shared._sid(browser))
            check(flags["role"] and flags["read_only"] and flags["preserved"], "ward_post_login")
            return
        check(desk is not None, "ward_not_entered")
        if op == "verify":
            return ward._guard("paired_sql_verify", oracle.verify, sid, shared._sid(browser))
        check(shared._sid(browser) == sid and browser.evaluate(
            "return location.origin === arguments[0] && location.pathname.startsWith('/app/')"
            " && !Array.from(document.querySelectorAll('input[type=password]'))"
            ".some(el => el.getClientRects().length)", marley.ORIGIN), "ward_unscoped_session")
        if op == "observe":
            return browser.command("/screenshot")
        if op == "act":
            return browser.act(msg["action"])
        if op == "next":
            result = ward._guard("paired_navigation", next, desk.steps)
            if "records" in result:
                ward._guard("paired_clock_check", oracle.check_display, desk.clocks)
            return result
        raise shared._Diagnostic("ward_unknown_command")

    shared._commands(base, handle, sys.stdin, output)


def _entry(*args):
    try:
        _serve(*args)
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    marley._run_native = _entry
    marley._worker()
