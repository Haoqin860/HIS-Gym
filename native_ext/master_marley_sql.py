"""Independent SQL projections, with no browser dependencies.

Keep the original joins and fixture invariants from 8d30406, bcc74b0,
3b82b7b and 60c27ee. Read only the disposable instance. The browser
receives no database handle, keys, SQL answer or evidence object.
"""

import json
from datetime import datetime

if __package__:
    from . import master_events as events
else:
    import master_events as events

MED, ITEM, LINK = events.MED, events.ITEM, events.LINK


def sql_rows(c, statement):
    return [json.loads(bytes.fromhex(line)) for line in c.sql(statement).splitlines()]


def exact(x, y):
    # Do not let Python equate bool and int, or floats and integers.
    return json.dumps(x, sort_keys=True, allow_nan=False) == json.dumps(y, sort_keys=True, allow_nan=False)


def supplier_truth(c, d, company):
    c.stage = "directory_supplier_sql"
    rows = sql_rows(
        c,
        f"""
      SELECT HEX(JSON_ARRAY(s.name,s.supplier_name,s.supplier_type,g.name,g.supplier_group_name,
          s.disabled,p.name,o.supplier_name,o.company,l.item_code))
        FROM `tabSupplier` s
        JOIN `tabSupplier Group` g ON s.supplier_group=g.name
        JOIN `tabSupplier Group` p ON p.name=g.parent_supplier_group
        JOIN `tabPurchase Order` o ON o.supplier=s.name
        JOIN `tabPurchase Order Item` l ON l.parent=o.name AND l.parenttype='Purchase Order'
        WHERE s.supplier_name LIKE {c.quote(d["prefix"] + "Supplies-%")}
          AND p.is_group=1 AND g.is_group=0 AND p.lft<g.lft AND g.rgt<p.rgt AND g.lft<g.rgt
          AND o.docstatus=1 AND o.status='Closed' AND o.transaction_date='2025-11-18'
          AND l.docstatus=1 AND l.parentfield='items'
        ORDER BY s.name""",
    )
    expected = []
    for r, v in zip(rows, d["vendors"], strict=True):
        if not exact(
            r,
            [
                v["key"],
                v["label"],
                v["kind"],
                v["group"],
                v["group"],
                v["disabled"],
                d["prefix"] + "Suppliers",
                v["label"],
                company,
                d["prefix"] + "Material",
            ],
        ):
            raise ValueError("supplier_history_or_link_mismatch")
        expected.append(
            {
                "supplier": r[0],
                "name": r[1],
                "category": r[2],
                "group": r[3],
                "group_name": r[4],
                "enabled": not r[5],
            }
        )
    return expected


def require_at(c, stage, ok):
    if not ok:
        c.stage = stage
        raise ValueError(stage)


def bed_truth(c, d, company):
    """Cross-check every bed including both distractors without relying on key order."""
    pattern = c.quote(d["prefix"] + "Bed-%")
    c.stage = "bed_directory_projection"
    # Preserve broken links so each failed relationship has a distinct diagnostic.
    rows = sql_rows(
        c,
        f"""
        SELECT HEX(JSON_ARRAY(
          u.name,u.healthcare_service_unit_name,u.company,
          w.name,w.healthcare_service_unit_name,k.name,i.item_code,i.item_name,u.occupancy_status,
          u.is_group,w.is_group,w.company,w.lft,u.lft,u.rgt,w.rgt,
          u.inpatient_occupancy,k.inpatient_occupancy,k.is_billable,k.disabled,
          k.item,k.item_code,i.name,i.disabled,i.is_stock_item,i.is_sales_item))
        FROM `tabHealthcare Service Unit` u
        LEFT JOIN `tabHealthcare Service Unit` w ON w.name=u.parent_healthcare_service_unit
        LEFT JOIN `tabHealthcare Service Unit Type` k ON k.name=u.service_unit_type
        LEFT JOIN `tabItem` i ON k.item=i.name
        WHERE u.healthcare_service_unit_name LIKE {pattern}
        ORDER BY u.name""",
    )
    by_label = {r[1]: r for r in rows}
    require_at(
        c,
        "bed_directory_labels",
        len(rows) == len(by_label) == 3 and set(by_label) == {b["label"] for b in d["beds"]},
    )
    require_at(
        c,
        "bed_native_keys",
        len({r[0] for r in rows}) == 3 and all(r[0] and r[0] != r[1] for r in rows),
    )
    gold = []
    fields = (
        "bed",
        "number",
        "company",
        "ward",
        "ward_name",
        "unit_type",
        "service",
        "service_name",
        "status",
    )
    for x in d["beds"]:
        row = by_label[x["label"]]
        require_at(
            c,
            "bed_ward_parent",
            bool(row[3]) and row[4] == x["ward"] and exact(row[9:11], [0, 1]),
        )
        require_at(c, "bed_institution", row[2] == company and row[11] == company)
        left, inner_left, inner_right, right = row[12:16]
        require_at(
            c,
            "bed_ward_tree",
            all(type(n) is int for n in row[12:16]) and left < inner_left < inner_right < right,
        )
        require_at(c, "bed_type_flags", exact(row[16:20], [1, 1, 1, 0]))
        require_at(c, "bed_item_link", exact([row[6], *row[20:23]], [x["item"]] * 4))
        require_at(c, "bed_item_flags", exact(row[23:], [0, 0, 1]))
        require_at(
            c,
            "bed_type_code_label",
            exact(row[5:8], [x["kind"], x["item"], x["kind"]]),
        )
        require_at(c, "bed_recorded_status", row[8] == x["status"])
        gold.append(dict(zip(fields, row[:9], strict=True)))
    verify_occupancies(c, d, company, gold, pattern)
    return gold


def verify_occupancies(c, d, company, gold, pattern):
    """Every active movement must link to its own admitted patient and stay.

    Start with unfiltered active movements for these units. A missing patient
    link or an orphan stay must not disappear behind an inner join.
    """
    c.stage = "bed_occupancy_projection"
    rows = sql_rows(
        c,
        f"""
        SELECT HEX(JSON_ARRAY(m.service_unit,m.parent,m.parenttype,m.parentfield,m.check_in,
               r.name,r.company,r.status,r.patient,pt.name,pt.inpatient_record,pt.inpatient_status))
          FROM `tabInpatient Occupancy` m
          JOIN `tabHealthcare Service Unit` u ON u.name=m.service_unit
          LEFT JOIN `tabInpatient Record` r ON r.name=m.parent
          LEFT JOIN `tabPatient` pt ON pt.name=r.patient
         WHERE u.healthcare_service_unit_name LIKE {pattern} AND m.`left`=0
         ORDER BY m.service_unit,m.name""",
    )
    active = {r[0]: r for r in rows}
    occupied = {r["bed"] for r in gold if r["status"] == "Occupied"}
    require_at(c, "bed_active_movements", len(active) == len(rows) and set(active) == occupied)
    for index, bed in enumerate(gold):
        if bed["bed"] not in occupied:
            continue
        row = active[bed["bed"]]
        stay = d["prefix"] + "I" + str(index)
        patient = d["prefix"] + "P" + str(index)
        require_at(
            c,
            "bed_movement_parent",
            exact(row[1:4], [stay, "Inpatient Record", "inpatient_occupancies"]),
        )
        require_at(
            c,
            "bed_admission",
            exact(row[5:9], [stay, company, "Admitted", patient]),
        )
        require_at(
            c,
            "bed_patient_backlink",
            exact(row[9:], [patient, stay, "Admitted"]),
        )
        c.stage = "bed_check_in"
        require_at(
            c,
            c.stage,
            datetime.fromisoformat(row[4]) == datetime(2026, 4, index + 1, 9, 30),
        )


def reference(c, d, branch, target):
    """Independent relational readback after setup, including saved tree and type flags."""
    c.stage = "resource_sql"
    sql = f"""SELECT HEX(JSON_ARRAY(
         u.name,u.healthcare_service_unit_name,u.service_unit_type,u.parent_healthcare_service_unit,
         u.is_group,u.allow_appointments,u.overlap_appointments,u.inpatient_occupancy,u.service_unit_capacity,
         t.name,t.service_unit_type,t.disabled,t.allow_appointments,t.overlap_appointments,t.inpatient_occupancy,
         b.name,b.healthcare_service_unit_name,b.is_group,b.lft,u.lft,u.rgt,b.rgt,
         CASE WHEN u.company=b.company AND b.company<>'' THEN 1 ELSE 0 END,
         CASE WHEN t.overlap_appointments=1 THEN u.service_unit_capacity ELSE NULL END))
         FROM `tabHealthcare Service Unit` u
         JOIN `tabHealthcare Service Unit` b ON b.name=u.parent_healthcare_service_unit
         JOIN `tabHealthcare Service Unit Type` t ON t.name=u.service_unit_type
         WHERE b.name={c.quote(branch)} ORDER BY u.name"""
    rows = [json.loads(bytes.fromhex(line)) for line in c.sql(sql).splitlines()]
    if len(rows) != 3 or len({r[0] for r in rows}) != 3 or len({r[19] for r in rows}) != 3:
        raise ValueError("unverified_resource_set")
    expected = {r["label"]: r for r in d["units"]}
    if {r[1] for r in rows} != set(expected):
        raise ValueError("wrong_siblings")
    for row in rows:
        info = expected[row[1]]
        flag = info["concurrent"]
        stored = info["input"] if flag else 0
        if (
            row[2:9] != [info["type"], branch, 0, 1, flag, 0, stored]
            or row[9:15] != [info["type"], info["type"], 0, 1, flag, 0]
            or row[15:18] != [branch, d["branch"], 1]
            or not row[18] < row[19] < row[20] < row[21]
            or row[22] != 1
            or row[23] != (stored if flag else None)
        ):
            raise ValueError("installed_resource_mismatch")
    (selected,) = (r for r in rows if r[0] == target)
    if selected[1] != d["units"][d["target"]]["label"] or rows[0][0] == target:
        raise ValueError("wrong_target")
    if not any(row[8] == 0 for row in rows) or not any(row[8] > 1 for row in rows):
        raise ValueError("capacity_contrast_missing")
    gold = {
        "resource": target,
        "label": selected[1],
        "type": selected[2],
        "appointments": selected[12],
        "concurrent": selected[13],
        "inpatient": selected[14],
        "stored_capacity": selected[8],
        "overlap_limit": selected[23],
    }
    return gold, rows


FIELDS = {
    MED: (
        "name",
        "generic_name",
        "national_drug_code",
        "medication_class",
        "strength",
        "strength_uom",
        "disabled",
    ),
    ITEM: ("name", "item_code", "item_name", "stock_uom", "disabled"),
    LINK: (
        "name",
        "parent",
        "parenttype",
        "parentfield",
        "idx",
        "item",
        "item_code",
        "stock_uom",
        "is_billable",
    ),
}


def project(model, row):
    data = {f: row[f] for f in FIELDS[model]}
    if model == MED:
        value = data["strength"]
        if type(value) not in (float, int) or not 0 < value < 100 or int(value) != value:
            raise ValueError("unexpected_strength")
        data["strength"] = int(value)
    return data


def add(table, model, raw):
    row = project(model, raw)
    if row["name"] in table:
        raise ValueError("duplicate_key")
    table[row["name"]] = row


def installed(site, truth):
    expected = {model: {} for model in FIELDS}
    for model, name, values in events.drug(site):
        if model in expected:
            add(expected[model], model, {"name": name, **values})
    return exact(expected, truth)


def answer(tables, key):
    med = tables[MED][key]
    products = []
    for child in tables[LINK].values():
        if child["parent"] != key:
            continue
        item = tables[ITEM][child["item"]]
        if (child["item_code"], child["stock_uom"]) != (
            item["item_code"],
            item["stock_uom"],
        ):
            raise ValueError("product_link_conflict")
        products.append({"code": item["item_code"], "unit": item["stock_uom"]})
    return {
        "definition": med["name"],
        "code": med["national_drug_code"],
        "category": med["medication_class"],
        "strength": med["strength"],
        "unit": med["strength_uom"],
        "disabled": med["disabled"],
        "products": products,
    }


def joined_answer(c, key):
    """Independent SQL joins the target and both active products by native keys."""
    c.stage = "medication_product_join"
    statement = f"""
        SELECT HEX(JSON_ARRAY(m.name, m.national_drug_code, m.medication_class,
            m.strength, m.strength_uom, m.disabled, i.item_code, i.stock_uom))
        FROM `tabMedication` AS m
        JOIN `tabMedication Linked Item` AS l
          ON l.parent = m.name AND l.parenttype='Medication' AND l.parentfield='linked_items'
        JOIN `tabItem` AS i ON i.name=l.item AND i.item_code=l.item_code
          AND i.stock_uom=l.stock_uom
        WHERE m.name={c.quote(key)} AND m.disabled=0 AND i.disabled=0
        ORDER BY i.item_code
    """
    rows = [json.loads(bytes.fromhex(row)) for row in c.sql(statement).splitlines()]
    if (
        len(rows) != 2
        or rows[0][:6] != rows[1][:6]
        or rows[0][6] == rows[1][6]
        or rows[0][0] != key
        or type(rows[0][3]) not in (int, float)
        or not 0 < rows[0][3] < 100
        or int(rows[0][3]) != rows[0][3]
    ):
        raise ValueError("unverified_target_links")
    return {
        "definition": key,
        "code": rows[0][1],
        "category": rows[0][2],
        "strength": int(rows[0][3]),
        "unit": rows[0][4],
        "disabled": rows[0][5],
        "products": [{"code": row[6], "unit": row[7]} for row in rows],
    }


def directory_rows(c, task, profile):
    site = events.site(profile)
    q = events.query(task, profile)
    enc = c.quote
    if task == events.RESOURCE:
        d = events.resource(site)

        def resolve(label):
            [entry] = c.rows(
                "tabHealthcare Service Unit", ["name"], "healthcare_service_unit_name=" + enc(label)
            )
            return entry[0]

        branch = resolve(d["branch"])
        target = resolve(q["target"])
        gold, projection = reference(c, d, branch, target)
        rows = [
            dict(
                resource=r[0],
                label=r[1],
                type=r[2],
                appointments=r[12],
                concurrent=r[13],
                inpatient=r[14],
                stored_capacity=r[8],
                overlap_limit=r[23],
            )
            for r in projection
        ]
        if not exact([gold], [r for r in rows if r["resource"] == target]):
            raise ValueError("resource_projection")
        if any(x["resource"] == x["label"] for x in rows):
            raise ValueError("unit_identity")
    elif task in (events.SUPPLIER, events.BED):
        company = c.rows("tabCompany", ["name"])[0][0]
        d = events.directory(site)
        rows = (bed_truth if task == events.BED else supplier_truth)(c, d, company)
        if task == events.BED:
            roots = {r["ward_name"]: r["ward"] for r in rows}
            if (
                set(roots) != set(d["wards"])
                or len(set(roots.values())) != 2
                or any(r["ward_name"] == r["ward"] or roots[r["ward_name"]] != r["ward"] for r in rows)
            ):
                raise ValueError("ward_identity")
    elif task == events.DRUG:
        tables = {k: {} for k in FIELDS}
        pattern = enc(q["prefix"] + "%")
        for model, fields in FIELDS.items():
            guard = "name LIKE " + pattern
            if model == LINK:
                guard += " OR (parenttype='Medication' AND parent LIKE " + pattern + ")"
            for raw in c.rows("tab" + model, fields, guard):
                add(tables[model], model, dict(zip(fields, raw, strict=True)))
        if not installed(site, tables):
            raise ValueError("product_membership")
        rows = [answer(tables, k) for k in sorted(tables[MED])]
        for r in rows:
            r["products"].sort(key=lambda product: product["code"])
        projected = joined_answer(c, q["target"])
        if not exact([projected], [r for r in rows if r["definition"] == q["target"]]):
            raise ValueError("product_reconciliation")
    else:
        raise ValueError("master_task")
    return rows
