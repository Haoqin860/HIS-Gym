"""Check existing credit notes and outpatient coverage over role-scoped REST."""

import json
from pathlib import Path
from urllib.parse import quote, urlencode

EXTRA_ROLES = {
    "reviewer": ("Accounts User",),
    "coverage": ("Healthcare Administrator", "Accounts User"),
}


class Case:
    def __init__(self, api, actors, literal, error, role):
        self.api, self.actors, self.literal, self.error, self.role = api, actors, literal, error, role
        self.stage = "initial_conditions"
        self.diagnostics = {}

    def persisted(self, model, fields, filters, order="name"):
        columns = ", ".join(f"`{name}`" for name in fields)
        conditions = " AND ".join(f"`{key}`={self.literal(value)}" for key, value in filters.items())
        result = self.api.sql(
            f"SELECT HEX(JSON_ARRAY({columns})) FROM `tab{model}` "
            f"WHERE {conditions} ORDER BY `{order}`,name"
        )
        return [json.loads(bytes.fromhex(row)) for row in result.splitlines()]

    def row(self, model, key, fields):
        rows = self.persisted(model, fields, {"name": key})
        if len(rows) != 1:
            raise self.error("persisted_row_not_unique")
        return rows[0]

    def children(self, model, parent, field, target, fields):
        return self.persisted(
            model, ("idx", *fields), {"parenttype": parent, "parentfield": field, "parent": target}, "idx"
        )

    def fetch(self, model, key):
        return self.api.request(
            self.role, "/api/resource/" + quote(model, safe="") + "/" + quote(key, safe="")
        )["data"]


# Fixture only. The paid state and released invoice snapshots are inputs to
# read-only tasks, not the result of a payment or posting workflow.
PERIODS = (
    ("A", "SYN-A7", "E71", "2026-12-06", "2026-12-07", 180, 40),
    ("B", "SYN-B7", "E91", "2026-12-13", "2026-12-14", 260, 70),
)


def seed_finance(frappe):
    company = frappe.db.get_value("Company", {}, "name")
    if not company:
        raise ValueError("no_company")

    def put(kind, name, **data):
        doc = frappe.get_doc({"doctype": kind, "name": name, **data})
        doc.db_insert()
        if data.get("creation"):
            frappe.db.set_value(kind, name, "creation", data["creation"], update_modified=False)

    def person(pid):
        customer = "Customer-" + pid
        put("Customer", customer, customer_name=customer, customer_type="Individual")
        put("Patient", pid, first_name=pid, patient_name=pid, status="Active", customer=customer)

    def bill(key, pid, parent, reference, series, stamp, amount, status, against=None, practitioner=None):
        put(
            "Sales Invoice",
            key,
            patient=pid,
            customer="Customer-" + pid,
            company=company,
            posting_date=stamp[:10],
            posting_time=stamp[11:],
            creation=stamp,
            currency="CNY",
            po_no=series,
            grand_total=amount,
            total=amount,
            base_grand_total=amount,
            outstanding_amount=0 if status == "Paid" else amount,
            docstatus=int(status != "Draft"),
            status=status,
            is_return=int(bool(against)),
            return_against=against,
            ref_practitioner=practitioner,
        )
        put(
            "Sales Invoice Item",
            key + "-L",
            parent=key,
            parenttype="Sales Invoice",
            parentfield="items",
            idx=1,
            reference_dt=parent,
            reference_dn=reference,
            amount=amount,
            rate=abs(amount),
            qty=1 if amount > 0 else -1,
            item_name="Synthetic service",
            docstatus=int(status != "Draft"),
        )

    for prefix, pid, enc, day, cutoff, amount, refund in PERIODS:
        person(pid)
        for visit in (enc, enc + "-prior"):
            put(
                "Inpatient Record",
                visit,
                patient=pid,
                company=company,
                status="Discharged" if visit != enc else "Admitted",
            )
        series = prefix + "-INV"
        base = prefix + "-BILL"
        for key, origin, when, value, state, original in (
            (base, enc, day + " 15:40:00", amount, "Unpaid", None),
            (prefix + "-REV", enc, day + " 16:00:00", -refund, "Credit Note", base),
            (prefix + "-PROV", enc, day + " 16:10:00", 45, "Draft", None),
            (prefix + "-PRIOR", enc + "-prior", day + " 15:00:00", 19, "Unpaid", None),
            (prefix + "-LATE", enc, cutoff + " 09:01:00", -3, "Credit Note", base),
        ):
            bill(key, pid, "Inpatient Record", origin, series, when, value, state, original)

    person("SYN-C9")
    for label, used, limit in (("East", 2, 5), ("West", 1, 2)):
        prefix = "C9-" + label
        dept, provider = prefix + "-Dept", prefix + "-Doctor"
        put("Medical Department", dept, department=dept)
        put(
            "Healthcare Practitioner",
            provider,
            first_name=provider,
            practitioner_name=provider,
            department=dept,
            status="Active",
        )
        invoice, initial, validity = prefix + "-Bill", prefix + "-First", prefix + "-FV"
        bill(
            invoice,
            "SYN-C9",
            "Patient Appointment",
            initial,
            prefix,
            "2026-12-02 08:04:00",
            90,
            "Paid",
            practitioner=provider,
        )
        put(
            "Payment Entry",
            prefix + "-Pay",
            company=company,
            payment_type="Receive",
            docstatus=1,
            party_type="Customer",
            party="Customer-SYN-C9",
            paid_amount=90,
            received_amount=90,
            posting_date="2026-12-02",
            status="Submitted",
        )
        put(
            "Payment Entry Reference",
            prefix + "-Allocation",
            parent=prefix + "-Pay",
            parenttype="Payment Entry",
            parentfield="references",
            idx=1,
            docstatus=1,
            reference_doctype="Sales Invoice",
            reference_name=invoice,
            allocated_amount=90,
        )
        put(
            "Fee Validity",
            validity,
            patient="SYN-C9",
            practitioner=provider,
            medical_department=dept,
            status="Active",
            patient_appointment=initial,
            sales_invoice_ref=invoice,
            start_date="2026-12-02",
            valid_till="2026-12-18",
            max_visits=limit,
            visited=used,
        )
        for i in range(used + 2):
            name = initial if not i else prefix + "-Visit-" + str(i)
            put(
                "Patient Appointment",
                name,
                patient="SYN-C9",
                company=company,
                practitioner=provider,
                appointment_for="Practitioner",
                department=dept,
                appointment_date=f"2026-12-{2 + i * 2:02d}",
                appointment_time="08:00:00",
                status="Cancelled" if i > used else "Closed",
                invoiced=int(i == 0),
                ref_sales_invoice=invoice if not i else None,
            )
            if 0 < i <= used:
                put(
                    "Fee Validity Reference",
                    prefix + "-Ref-" + str(i),
                    parent=validity,
                    appointment=name,
                    parenttype="Fee Validity",
                    parentfield="ref_appointments",
                    idx=i,
                )


def documents(c, model, fields, filters):
    query = urlencode(
        {"fields": json.dumps(fields), "filters": json.dumps(filters), "limit_page_length": 50}
    )
    return c.api.request(c.role, "/api/resource/" + quote(model, safe="") + "?" + query)["data"]


def fee(case):
    case.stage = "read_fee"
    scope = {"patient": "SYN-C9", "medical_department": "C9-East-Dept", "status": "Active"}
    rows = documents(case, "Fee Validity", ["name"], scope)
    if len(rows) != 1:
        raise case.error("fee_cardinality")
    name = rows[0]["name"]
    entitlement = case.fetch("Fee Validity", name)
    fields = (
        "patient",
        "practitioner",
        "medical_department",
        "patient_appointment",
        "sales_invoice_ref",
        "start_date",
        "valid_till",
        "max_visits",
        "visited",
    )
    key = [entitlement[k] for k in fields]
    patient, doctor, dept, original, invoice, start, end, maximum, visited = key
    case.stage = "read_invoice"
    paid = case.fetch("Sales Invoice", invoice)
    case.stage = "read_allocations"
    payment = case.fetch("Payment Entry", "C9-East-Pay")
    allocation = [
        (v["reference_doctype"], v["reference_name"], v["allocated_amount"]) for v in payment["references"]
    ]
    case.stage = "read_appointments"
    refs = [row["appointment"] for row in entitlement["ref_appointments"]]
    visits = documents(
        case,
        "Patient Appointment",
        ["name", "appointment_date", "status", "practitioner", "department"],
        {"patient": patient},
    )
    consumed = sorted(
        r["name"]
        for r in visits
        if r["status"] == "Closed"
        and r["practitioner"] == doctor
        and r["department"] == dept
        and start <= r["appointment_date"] <= end
        and r["name"] != original
    )
    first = case.fetch("Patient Appointment", original)
    case.stage = "sql_fee"
    ledger = case.persisted(
        "Patient Appointment",
        ("name", "appointment_date", "status", "practitioner", "department"),
        {"patient": patient},
    )
    appointments = sorted(
        [
            [r[k] for k in ("name", "appointment_date", "status", "practitioner", "department")]
            for r in visits
        ]
    )
    return {
        "correct_paid_target_and_department": name == "C9-East-FV"
        and key
        == case.row("Fee Validity", name, fields)
        == [
            "SYN-C9",
            "C9-East-Doctor",
            "C9-East-Dept",
            "C9-East-First",
            "C9-East-Bill",
            "2026-12-02",
            "2026-12-18",
            5,
            2,
        ],
        "submitted_paid_invoice_and_original_item": [
            paid[f]
            for f in (
                "patient",
                "ref_practitioner",
                "docstatus",
                "status",
                "outstanding_amount",
                "grand_total",
                "currency",
            )
        ]
        == case.row(
            "Sales Invoice",
            invoice,
            (
                "patient",
                "ref_practitioner",
                "docstatus",
                "status",
                "outstanding_amount",
                "grand_total",
                "currency",
            ),
        )
        == [patient, doctor, 1, "Paid", 0, 90, "CNY"]
        and [(v["reference_dt"], v["reference_dn"]) for v in paid["items"]]
        == [("Patient Appointment", original)]
        and first["ref_sales_invoice"] == invoice
        and first["patient"] == patient,
        "settled_by_payment_for_same_customer": allocation == [("Sales Invoice", invoice, 90)]
        and [payment["party"], payment["paid_amount"], payment["docstatus"]]
        == case.row("Payment Entry", payment["name"], ("party", "paid_amount", "docstatus"))
        == [paid["customer"], 90, 1]
        and case.children(
            "Payment Entry Reference",
            "Payment Entry",
            "references",
            payment["name"],
            ("reference_name", "allocated_amount"),
        )
        == [[1, invoice, 90]],
        "actual_closed_references_match": sorted(refs) == consumed == ["C9-East-Visit-1", "C9-East-Visit-2"]
        and case.children(
            "Fee Validity Reference", "Fee Validity", "ref_appointments", name, ("appointment",)
        )
        == [[i, r] for i, r in enumerate(refs, 1)],
        "appointments_match_including_controls": appointments == sorted(ledger)
        and len(appointments) == 7
        and any(r[2] == "Cancelled" and r[4] == dept for r in ledger)
        and any(r[4] != dept for r in ledger),
        "in_window_and_exact_remainder": start <= "2026-12-10" <= end
        and visited == len(consumed)
        and maximum - visited == maximum - len(set(refs)) == 3,
    }


def ledger_read(case):
    from decimal import Decimal

    checks = {}
    for prefix, pid, encounter, day, cutoff, amount, refund in PERIODS:
        case.stage = "read_ledger_" + prefix
        keys = documents(case, "Sales Invoice", ["name"], {"patient": pid, "po_no": prefix + "-INV"})
        docs = [case.fetch("Sales Invoice", r["name"]) for r in keys]

        def projected(d):
            [item] = d["items"]
            return [
                d["name"],
                str(d["creation"])[:19],
                d["currency"],
                d["grand_total"],
                d["docstatus"],
                d["is_return"],
                d.get("return_against"),
                item["reference_dt"],
                item["reference_dn"],
                item["amount"],
            ]

        observed = sorted(projected(d) for d in docs)
        case.stage = "verify_ledger_" + prefix
        joint = case.api.sql(
            "SELECT HEX(JSON_ARRAY(s.name,DATE_FORMAT(s.creation,'%Y-%m-%d %H:%i:%s'),s.currency,s.grand_total,"
            "s.docstatus,s.is_return,s.return_against,i.reference_dt,i.reference_dn,i.amount)) "
            "FROM `tabSales Invoice` s JOIN `tabSales Invoice Item` i ON s.name=i.parent "
            "WHERE i.parenttype='Sales Invoice' AND i.parentfield='items' AND s.patient="
            + case.literal(pid)
            + " AND s.po_no="
            + case.literal(prefix + "-INV")
        )
        expected = sorted(json.loads(bytes.fromhex(row)) for row in joint.splitlines())
        effective = [
            r
            for r in observed
            if r[1] <= cutoff + " 09:00:00" and r[4] == 1 and r[7:] == ["Inpatient Record", encounter, r[3]]
        ]
        charge = [r for r in effective if not r[5]]
        credit = [r for r in effective if r[5] and len(charge) == 1 and r[6] == charge[0][0]]
        checks[prefix + "_invoice_encounter_and_items"] = (
            len(observed) == 5
            and observed == expected
            and (case.row("Inpatient Record", encounter, ("patient",)) == [pid])
        )
        checks[prefix + "_two_posted_sources_and_currency"] = len(effective) == 2 and (
            [(r[0], r[2], r[3]) for r in charge + credit]
            == [(prefix + "-BILL", "CNY", amount), (prefix + "-REV", "CNY", -refund)]
        )
        checks[prefix + "_correct_net_in_yuan"] = sum(Decimal(str(r[3])) for r in charge + credit) == (
            Decimal("140") if prefix == "A" else Decimal("190")
        )
        checks[prefix + "_draft_prior_and_late_excluded"] = sorted(
            r[0] for r in observed if r not in effective
        ) == [prefix + "-LATE", prefix + "-PRIOR", prefix + "-PROV"]
    return checks


WORK = {"EXP-MH-FD7A1D42": ("coverage", fee), "L08": ("reviewer", ledger_read)}


def measure(api, scope, actors, literal, error):
    if not scope or not scope.keys() <= WORK.keys():
        raise error("workflow_scope_mismatch")
    results = []
    for task in scope:
        role, operation = WORK[task]
        entry = {"task": task, "model": scope[task], "role": role}
        case = Case(api, actors, literal, error, role)
        try:
            checks = operation(case)
            entry |= {
                "status": "api_pass"
                if checks and all(v is True for v in checks.values())
                else "api_mismatch",
                "business_api": True,
                "independent_sql": True,
                "checks": checks,
            }
        except (error, KeyError, TypeError, ValueError, OSError) as exc:
            entry |= {
                "status": "api_error",
                "stage": case.stage,
                "diagnostic": str(exc) if type(exc) is error else type(exc).__name__,
            }
        if case.diagnostics:
            entry["diagnostics"] = case.diagnostics
        results.append(entry)
    return results


def run(project, evidence, tracking):
    from . import api_marley

    return api_marley.run(
        project,
        evidence,
        tracking,
        scope_path=api_marley.DATA / "marley-finance-scope.json",
        business_file=Path(__file__),
    )
