"""Synthetic transfer histories and bidirectional checks on a disposable Desk site."""

if __package__:
    from . import chartlinks_events as e
    from . import paired_marley_worker as paired
else:
    import chartlinks_events as e
    import paired_marley_worker as paired

PERSON, VISIT, STAY, BED, MOVE = (
    "Patient",
    "Patient Encounter",
    "Inpatient Record",
    "Healthcare Service Unit",
    "Inpatient Occupancy",
)
MODELS = (PERSON, VISIT, STAY, BED)
DENIED = ("Lab Test", "Service Request", "Lab Test UOM", "Clinical Note", "Medication Request")
EXTRA_TABLES = (*MODELS, *DENIED, MOVE)


def seed_matrix(frappe, site):
    data = e.fixture(site)
    company = frappe.db.get_value("Company", {}, "name", order_by="name asc")
    zone = frappe.db.get_single_value("System Settings", "time_zone")
    e.check(company and zone, "environment")

    def clock(instant):
        return paired._clock(instant, paired.USER_ZONE, zone)

    def put(kind, code, **fields):
        if frappe.db.exists(kind, code):
            raise ValueError("chartlinks_collision")
        frappe.get_doc(dict(doctype=kind, name=code, **fields)).db_insert()

    dept = data["department"]
    put("Medical Department", dept, department=dept)
    for doc in sorted({a["doctor"] for a in data["admissions"]}):
        put(
            "Healthcare Practitioner",
            doc,
            first_name=doc,
            practitioner_name=doc,
            department=dept,
            status="Active",
        )
    for c in data["charts"]:
        put("Customer", "C" + c["patient"], customer_name=c["title"], customer_type="Individual")
        put(
            PERSON,
            c["patient"],
            first_name=c["title"],
            patient_name=c["title"],
            sex="Female",
            status="Active",
            customer="C" + c["patient"],
            inpatient_status="Admitted",
            inpatient_record=c["current"],
        )
    put(
        BED,
        data["ward"],
        healthcare_service_unit_name=data["ward"],
        is_group=1,
        company=company,
        inpatient_occupancy=0,
        occupancy_status="Vacant",
    )
    for bed in data["beds"]:
        put(
            BED,
            bed["bed"],
            healthcare_service_unit_name=bed["bed"],
            is_group=0,
            company=company,
            parent_healthcare_service_unit=data["ward"],
            inpatient_occupancy=1,
            occupancy_status=bed["state"],
        )
    names = {r["patient"]: r["title"] for r in data["charts"]}
    for a in data["admissions"]:
        core = dict(patient=a["patient"], patient_name=names[a["patient"]], company=company)
        put(
            VISIT,
            a["visit"],
            **core,
            medical_department=dept,
            practitioner=a["doctor"],
            encounter_date=a["day"],
            encounter_time="06:20:00",
            status="Completed",
            docstatus=1,
            submit_orders_on_save=0,
            inpatient_record=a["stay"],
            inpatient_status=a["status"],
        )
        put(
            STAY,
            a["stay"],
            **core,
            admission_encounter=a["visit"],
            admission_practitioner=a["doctor"],
            admitted_datetime=clock(a["admission"]),
            discharge_datetime=clock(a["discharge"]),
            scheduled_date=a["day"],
            gender="Female",
            status=a["status"],
        )
    for m in data["moves"]:
        put(
            MOVE,
            m["row"],
            parent=m["stay"],
            parenttype=STAY,
            parentfield="inpatient_occupancies",
            idx=m["idx"],
            service_unit=m["bed"],
            check_in=clock(m["since"]),
            check_out=clock(m["until"]),
            left=m["left"],
        )


def seen_keys(task, rows):
    e.actor(task)
    return {
        PERSON: {r["patient"] for r in rows["charts"]},
        VISIT: {r["visit"] for r in rows["admissions"]},
        STAY: {r["stay"] for r in rows["admissions"]},
        BED: {r["bed"] for r in rows["beds"]},
    }


def answer(rows, query):
    # Resolve patient -> current stay -> encounter, then separately
    # resolve supplied bed -> effective movement -> stay at the same time.
    (chart,) = [c for c in rows["charts"] if c["patient"] == query["patient"]]
    (stay,) = [
        x
        for x in rows["admissions"]
        if x["patient"] == chart["patient"]
        and x["status"] == "Admitted"
        and x["discharge"] is None
        and x["admission"] <= query["at"]
    ]
    e.check(stay["stay"] == chart["current"], "current")
    (bed,) = [r for r in rows["beds"] if r["bed"] == query["bed"] and r["state"] == "Occupied"]
    active = [
        r
        for r in rows["moves"]
        if r["since"] <= query["at"] and (r["until"] is None or r["until"] > query["at"])
    ]
    (slot,) = [r for r in active if r["bed"] == bed["bed"]]
    (reverse,) = [r for r in active if r["stay"] == stay["stay"]]
    e.check(slot == reverse and not slot["left"] and slot["since"] >= stay["admission"], "reverse")
    return dict(
        patient=chart["patient"],
        stay=stay["stay"],
        encounter=stay["visit"],
        bed=bed["bed"],
        occupancy=slot["idx"],
        since=slot["since"],
        at=query["at"],
    )


def reference(c, d):
    def quoted(records, key):
        return "(" + ",".join(c.quote(r[key]) for r in records) + ")"

    def wall(v):
        return paired._clock(v, c.zone, paired.USER_ZONE)

    people = quoted(d["charts"], "patient")
    beds = quoted(d["beds"], "bed")
    stays = quoted(d["admissions"], "stay")
    visits = quoted(d["admissions"], "visit")
    history = dict(charts=[], admissions=[], beds=[], moves=[])
    c.stage = "chartlinks_people"
    for patient, current, name, status, admitted in c.rows(
        "tab" + PERSON,
        ["name", "inpatient_record", "patient_name", "status", "inpatient_status"],
        f"name IN {people} OR inpatient_record IN {stays} OR patient_name="
        + c.quote(d["charts"][0]["title"]),
    ):
        e.check((status, admitted) == ("Active", "Admitted"), "person")
        history["charts"].append(dict(patient=patient, current=current, title=name))
    c.stage = "chartlinks_encounters"
    docs = c.rows(
        "tab" + VISIT,
        [
            "name",
            "patient",
            "encounter_date",
            "docstatus",
            "status",
            "practitioner",
            "medical_department",
            "inpatient_record",
            "company",
        ],
        f"name IN {visits} OR patient IN {people} OR inpatient_record IN {stays}",
    )
    links = {}
    for code, patient, day, doc, status, doctor, dept, stay, company in docs:
        e.check(
            type(doc) is int
            and doc == 1
            and status == "Completed"
            and dept == d["department"]
            and code not in links
            and company,
            "visit",
        )
        links[code] = (patient, day, doctor, stay, company)
    c.stage = "chartlinks_stays"
    for stay, patient, visit, status, doctor, admission, stop, company in c.rows(
        "tab" + STAY,
        [
            "name",
            "patient",
            "admission_encounter",
            "status",
            "admission_practitioner",
            "admitted_datetime",
            "discharge_datetime",
            "company",
        ],
        f"name IN {stays} OR patient IN {people} OR admission_encounter IN {visits}",
    ):
        p, day, h, s, org = links.pop(visit)
        e.check((p, h, s, org) == (patient, doctor, stay, company) and day <= wall(admission)[:10], "source")
        history["admissions"].append(
            dict(
                patient=patient,
                stay=stay,
                visit=visit,
                day=day,
                doctor=doctor,
                admission=wall(admission),
                discharge=wall(stop),
                status=status,
            )
        )
    e.check(not links, "extra")
    c.stage = "chartlinks_beds"
    for bed, status, name, grp, allowed, parent in c.rows(
        "tab" + BED,
        [
            "name",
            "occupancy_status",
            "healthcare_service_unit_name",
            "is_group",
            "inpatient_occupancy",
            "parent_healthcare_service_unit",
        ],
        f"name IN {beds} OR parent_healthcare_service_unit=" + c.quote(d["ward"]),
    ):
        e.check(name == bed and not grp and allowed == 1 and parent == d["ward"], "bed")
        history["beds"].append(dict(bed=bed, state=status))
    c.stage = "chartlinks_transfers"
    for code, stay, kind, field, idx, bed, start, stop, left in c.rows(
        "tab" + MOVE,
        [
            "name",
            "parent",
            "parenttype",
            "parentfield",
            "idx",
            "service_unit",
            "check_in",
            "check_out",
            "left",
        ],
        f"parent IN {stays} OR service_unit IN {beds}",
    ):
        e.check(kind == STAY and field == "inpatient_occupancies" and left == int(bool(stop)), "movement")
        history["moves"].append(
            dict(row=code, stay=stay, bed=bed, idx=idx, since=wall(start), until=wall(stop), left=left)
        )
    c.stage = "chartlinks_projection"
    e.witness(c.profile, history)
    return history, answer(history, c.query)
