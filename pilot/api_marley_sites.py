"""Six existing read-only objectives on six separately restored Marley sites.

Synthetic snapshots are inputs. REST uses attributed local service roles
with broad grants. This test says nothing about posting, GUI or least privilege.
"""

import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote, urlencode

EXTRA_ROLES = {"clinical": ("Physician",), "ledger": ("Accounts User",)}
PREFIX = "Portable-"
START = "2026-11-10"
END = "2026-11-12"
DAY = "2026-11-11"


def seed_matrix(frappe, site):
    global PREFIX
    PREFIX = "Portable-" + site[-3:] + "-"
    site_no = int(site[-2:])
    company = frappe.db.get_value("Company", {}, "name")
    if not company:
        raise ValueError("company_required")

    def put(model, key, **data):
        name = PREFIX + key
        if frappe.db.exists(model, name):
            raise ValueError("existing_fixture")
        doc = frappe.get_doc({"doctype": model, "name": name, **data})
        doc.db_insert()
        if "creation" in data:
            frappe.db.set_value(
                model, name, "creation", data["creation"], update_modified=False
            )

    for key, stamp, sex in (
        ("Old", "2026-11-09 23:59:59", "Female"),
        ("A", START + " 00:00:00", "Female"),
        ("B", DAY + " 23:59:59", "Male"),
        ("C", DAY + " 10:31:00", "Female" if site_no % 2 else "Male"),
        ("Late", END + " 00:00:00", "Male"),
    ):
        put(
            "Customer",
            "Cust" + key,
            customer_name=PREFIX + key,
            customer_type="Individual",
        )
        put(
            "Patient",
            key,
            first_name=PREFIX + key,
            patient_name=PREFIX + key,
            status="Active",
            customer=PREFIX + "Cust" + key,
            sex=sex,
            creation=stamp,
        )
    # The update in the window is not a new registration.
    frappe.db.set_value(
        "Patient", PREFIX + "Old", "modified", DAY + " 12:10:01", update_modified=False
    )
    for key in ("X", "Y", "Z"):
        put("Medical Department", "Dept" + key, department=PREFIX + key)
        put(
            "Healthcare Practitioner",
            "Doc" + key,
            first_name=PREFIX + key,
            practitioner_name=PREFIX + key,
            department=PREFIX + "Dept" + key,
            status="Active",
        )
    for key, patient, doctor, day, state in (
        ("Original", "A", "X", START, 1),
        ("Other", "B", "X", START, 1),
        ("Again", "A", "Y", DAY, 1),
        ("Returning", "Old", "Y" if site_no % 2 else "X", DAY, 1),
        ("Cancelled", "A", "Z", DAY, 2),
        ("LateVisit", "A", "X", END, 1),
        ("Prior", "A", "X", "2026-11-09", 1),
    ):
        put(
            "Patient Encounter",
            key,
            company=company,
            patient=PREFIX + patient,
            practitioner=PREFIX + "Doc" + doctor,
            medical_department=PREFIX + "Dept" + doctor,
            encounter_date=day,
            encounter_time="10:00:00",
            docstatus=state,
        )
    for key, patient, doctor, time, cancel in (
        ("One", "A", "X", 10, False),
        ("Two", "A", "Y", 10, False),
        ("Void", "A", "Z", 10, True),
        ("Separate", "A", "X", 11, False),
        ("Foreign", "B", "Z", 10, False),
    ):
        put(
            "Patient Appointment",
            key,
            patient=PREFIX + patient,
            company=company,
            appointment_for="Practitioner",
            department=PREFIX + "Dept" + doctor,
            practitioner=PREFIX + "Doc" + doctor,
            appointment_date=DAY,
            appointment_time=f"{time}:{site_no:02}:00",
            duration=30,
            status="Cancelled" if cancel else "Confirmed",
        )

    # One posted line per invoice means its actual allocations are unambiguous.
    for key, patient, visit in (("Bill", "A", "Original"), ("Second", "B", "Other")):
        put(
            "Sales Invoice",
            key,
            patient=PREFIX + patient,
            customer=PREFIX + "Cust" + patient,
            company=company,
            posting_date=START,
            posting_time="11:20:00",
            currency="CNY",
            docstatus=1,
            grand_total=120,
            total=120,
            base_grand_total=120,
            outstanding_amount=30 if key == "Bill" else 0,
            status="Partly Paid" if key == "Bill" else "Paid",
        )
        put(
            "Sales Invoice Item",
            key + "Line",
            parent=PREFIX + key,
            parenttype="Sales Invoice",
            parentfield="items",
            idx=1,
            reference_dt="Patient Encounter",
            reference_dn=PREFIX + visit,
            qty=2,
            price_list_rate=65,
            discount_amount=5,
            rate=60,
            amount=120,
            item_name="Synthetic service",
            docstatus=1,
        )
    for key, invoice, kind, value, state in (
        ("Paid", "Bill", "Receive", 120, 1),
        ("Back", "Bill", "Pay", 30, 1),
        ("CancelledPay", "Bill", "Receive", 50, 2),
        ("Pending", "Bill", "Receive", 25, 0),
        ("OtherPay", "Second", "Receive", 120, 1),
    ):
        put(
            "Payment Entry",
            key,
            company=company,
            payment_type=kind,
            docstatus=state,
            party_type="Customer",
            party=PREFIX + ("CustA" if invoice == "Bill" else "CustB"),
            paid_amount=value,
            received_amount=value,
            posting_date=DAY,
            status={0: "Draft", 1: "Submitted", 2: "Cancelled"}[state],
        )
        put(
            "Payment Entry Reference",
            key + "Alloc",
            parent=PREFIX + key,
            parenttype="Payment Entry",
            parentfield="references",
            idx=1,
            docstatus=state,
            reference_doctype="Sales Invoice",
            reference_name=PREFIX + invoice,
            allocated_amount=value if kind == "Receive" else -value,
        )


class Read:
    def __init__(self, api, role, literal, error):
        self.api, self.role, self.literal, self.error = api, role, literal, error
        self.stage = "start"

    def fetch(self, model, key):
        self.stage = "fetch_" + model
        path = (
            "/api/resource/"
            + quote(model, safe="")
            + "/"
            + quote(PREFIX + key, safe="")
        )
        doc = self.api.request(self.role, path)["data"]
        if doc["name"] != PREFIX + key:
            raise self.error("wrong_document")
        return doc

    def select(self, model, fields, filters):
        self.stage = "search_" + model
        q = urlencode(
            {
                "fields": json.dumps(fields),
                "filters": json.dumps([["name", "like", PREFIX + "%"], *filters]),
                "limit_page_length": 50,
            }
        )
        return self.api.request(
            self.role, "/api/resource/" + quote(model, safe="") + "?" + q
        )["data"]

    def sql(self, model, fields, extra=""):
        self.stage = "observe_" + model
        cols = ",".join(chr(96) + k + chr(96) for k in fields)
        query = (
            f"SELECT HEX(JSON_ARRAY({cols})) FROM {chr(96)}tab{model}{chr(96)} WHERE name LIKE {self.literal(PREFIX + '%')} "
            + extra
        )
        return sorted(
            json.loads(bytes.fromhex(row)) for row in self.api.sql(query).splitlines()
        )


def identity(c):
    visit = c.fetch("Patient Encounter", "Original")
    other = c.fetch("Patient Encounter", "Other")
    patient = c.fetch("Patient", "A")
    refs = c.sql(
        "Patient Encounter",
        ["name", "patient", "docstatus"],
        "AND name=" + c.literal(PREFIX + "Original"),
    )
    master = c.sql(
        "Patient", ["name", "patient_name"], "AND name=" + c.literal(PREFIX + "A")
    )
    return {
        "visit_bound": refs == [[visit["name"], visit["patient"], visit["docstatus"]]],
        "unique_original_master": master
        == [[patient["name"], patient["patient_name"]]]
        == [[PREFIX + "A"] * 2],
        "actual_link": visit["patient"] == patient["name"] and visit["docstatus"] == 1,
        "other_visit_not_target": other["patient"] == PREFIX + "B"
        and other["patient"] != visit["patient"],
    }


def conflicts(c):
    fields = [
        "name",
        "patient",
        "practitioner",
        "appointment_date",
        "appointment_time",
        "status",
        "duration",
    ]
    docs = c.select(
        "Patient Appointment",
        fields,
        [["patient", "=", PREFIX + "A"], ["appointment_date", "=", DAY]],
    )
    all_rows = c.sql("Patient Appointment", fields)

    def canon(row):
        row = list(row)
        row[4] = str(row[4]).split(".")[0].zfill(8)
        return row

    rows = sorted(canon([d[f] for f in fields]) for d in docs)
    actual = sorted(canon(r) for r in all_rows if r[1] == PREFIX + "A" and r[3] == DAY)
    hits = [
        r
        for r in rows
        if r[5] == "Confirmed"
        and any(
            q[0] != r[0] and q[2] != r[2] and q[4] == r[4] and q[5] == "Confirmed"
            for q in rows
        )
    ]
    return {
        "exact_target_and_day": rows == actual
        and len(rows) == 4
        and len(all_rows) == 5,
        "both_providers_and_intervals": len(hits) == 2
        and {r[2] for r in hits} == {PREFIX + "DocX", PREFIX + "DocY"}
        and all(r[4] == "10:" + PREFIX[-3:-1] + ":00" for r in hits)
        and len({r[2] for r in hits}) == 2
        and all(r[6] == 30 for r in hits),
        "exclude_cancelled_foreign_and_other_slot": [r[0] for r in hits]
        == [PREFIX + "One", PREFIX + "Two"]
        and any(r[5] == "Cancelled" for r in rows)
        and any(r[1] == PREFIX + "B" for r in all_rows),
    }


def report(c, registration):
    model, stamp, group = (
        ("Patient", "creation", "sex")
        if registration
        else ("Patient Encounter", "encounter_date", "medical_department")
    )
    fields = ["name", group] if registration else ["name", group, "patient"]
    cond = [[stamp, ">=", START], [stamp, "<", END]]
    if not registration:
        cond.append(["docstatus", "=", 1])
    docs = c.select(model, fields, cond)
    observed = sorted([d[f] for f in fields] for d in docs)
    stored = c.sql(
        model,
        fields,
        f"AND {stamp}>='{START}' AND {stamp}<'{END}'"
        + ("" if registration else " AND docstatus=1"),
    )
    expected = (
        {"A", "B", "C"} if registration else {"Original", "Again", "Other", "Returning"}
    )
    counts = Counter(r[1] for r in observed)
    return {
        "exact_interval": observed == stored
        and {r[0] for r in observed} == {PREFIX + x for x in expected},
        "groups_match": counts == Counter(r[1] for r in stored) and len(counts) == 2,
        "totals_without_duplicates": sum(counts.values())
        == len(expected)
        == len({r[0] for r in observed}),
        "boundary_and_control_records": len(c.sql(model, fields))
        == (5 if registration else 7)
        and (registration or sum(r[2] == PREFIX + "A" for r in observed) == 2),
    }


def payments(c, by_item):
    invoice = c.fetch("Sales Invoice", "Bill")
    (line,) = invoice["items"]
    docs = c.select("Payment Entry", ["name"], [["party", "=", invoice["customer"]]])
    flows = [c.fetch("Payment Entry", x["name"].removeprefix(PREFIX)) for x in docs]

    def columns(doc, fields):
        return [doc[f] for f in fields]

    def only(doc, fields, kind, cond):
        return [columns(doc, fields)] == c.sql(kind, fields, cond)

    bill_fields = [
        "name",
        "patient",
        "customer",
        "grand_total",
        "outstanding_amount",
        "currency",
        "docstatus",
        "status",
    ]
    item_fields = [
        "parent",
        "reference_dt",
        "reference_dn",
        "item_name",
        "price_list_rate",
        "discount_amount",
        "qty",
        "rate",
        "amount",
    ]
    payment_fields = [
        "name",
        "party",
        "payment_type",
        "docstatus",
        "paid_amount",
        "received_amount",
    ]
    ref_fields = ["parent", "reference_doctype", "reference_name", "allocated_amount"]
    moves = []
    links = []
    for pay in flows:
        (ref,) = pay["references"]
        moves.append(columns(pay, payment_fields))
        links.append(columns(ref, ref_fields))
    customer = invoice["customer"]
    subset = "AND party=" + c.literal(customer)
    signed = [
        d["references"][0]["allocated_amount"]
        for d in flows
        if d["docstatus"] == 1
        and d["references"][0]["reference_name"] == invoice["name"]
    ]
    gross = (line["price_list_rate"] - line["discount_amount"]) * line["qty"]
    result = {
        "patient_original_invoice_and_visit": invoice["patient"] == PREFIX + "A"
        and customer == PREFIX + "CustA"
        and line["reference_dt"] == "Patient Encounter"
        and line["reference_dn"] == PREFIX + "Original"
        and only(
            invoice,
            bill_fields,
            "Sales Invoice",
            "AND name=" + c.literal(PREFIX + "Bill"),
        ),
        "item_recomputed": line["item_name"] == "Synthetic service"
        and only(
            line,
            item_fields,
            "Sales Invoice Item",
            "AND parent=" + c.literal(invoice["name"]),
        )
        and gross == line["amount"] == invoice["grand_total"] == 120
        and line["qty"] * line["rate"] == gross,
        "all_allocations": len(moves) == 4
        and sorted(moves) == c.sql("Payment Entry", payment_fields, subset)
        and sorted(links)
        == c.sql(
            "Payment Entry Reference",
            ref_fields,
            "AND reference_name=" + c.literal(invoice["name"]),
        ),
        "drop_cancelled_draft_and_other_account": sorted(d["docstatus"] for d in flows)
        == [0, 1, 1, 2]
        and len(c.sql("Payment Entry", payment_fields)) == 5,
        "receipt_and_refund": sorted(signed) == [-30, 120]
        and all(
            r["references"][0]["reference_doctype"] == "Sales Invoice"
            and r["references"][0]["allocated_amount"]
            == r["paid_amount"] * (1 if r["payment_type"] == "Receive" else -1)
            for r in flows
        ),
    }
    if by_item:
        result["partially_refunded_single_item"] = (
            sum(signed) == 90 and 0 < sum(signed) < gross
        )
    else:
        result["balance_and_status"] = (
            gross - sum(signed) == invoice["outstanding_amount"] == 30
            and invoice["status"] == "Partly Paid"
        )
    return result


WORK = {
    "UT-3972D48426CE": ("clinical", identity),
    "N01": ("clinical", conflicts),
    "UT-702CA3EB4BD6": ("clinical", lambda c: report(c, True)),
    "UT-DF2CC9475BE3": ("clinical", lambda c: report(c, False)),
    "UT-07E3F327D6AD": ("ledger", lambda c: payments(c, False)),
    "UT-773D179B8D71": ("ledger", lambda c: payments(c, True)),
}


def measure(api, scope, actors, literal, error, *, work=WORK, roles=EXTRA_ROLES):
    if scope.keys() != work.keys():
        raise error("scope_mismatch")
    results = []
    for task, (role, fun) in work.items():
        c = Read(api, role, literal, error)
        result = {
            "task": task,
            "role": role,
            "role_scope": "service",
            "native_roles": list(roles[role]),
            "business_api": True,
            "independent_sql": False,
        }
        try:
            checks = fun(c)
            result.update(
                status="api_pass"
                if checks and all(x is True for x in checks.values())
                else "api_mismatch",
                checks=checks,
                independent_sql=True,
            )
        except (
            error,
            KeyError,
            IndexError,
            TypeError,
            ValueError,
            OSError,
            RuntimeError,
        ) as exc:
            result.update(
                status="api_error",
                stage=c.stage,
                diagnostic=str(exc) if type(exc) is error else type(exc).__name__,
            )
        results.append(result)
    return results


def run(project, evidence, tracking, *, bank=None):
    from . import api_marley, marley

    mode = "api_marley_sites" if bank is None else bank.__name__.split(".")[-1]
    work = WORK if bank is None else bank.WORK
    version = "marley-read-v1" if bank is None else bank.VERSION
    business = Path(__file__) if bank is None else Path(bank.__file__)
    scope = api_marley.DATA / ("marley-sites-scope.json" if bank is None else bank.SCOPE)
    only_p01 = mode == "api_marley_links"
    keys = ("p01-contact",) if only_p01 else tuple(sorted(marley._CONTACT_CASES))
    site_count = len(keys)
    completion = "all_planned" if only_p01 else "all_six"
    planned = site_count * len(work)
    if (
        set(json.loads(scope.read_text())) != work.keys()
        or len(marley._CONTACT_CASES) != 6
    ):
        raise RuntimeError("invalid grid")
    tracking(phase="preflight", step=1, of=1, unit="grid", m={"planned_cells": planned})
    print(
        "SITE_CONFIG",
        json.dumps(
            {
                "version": version,
                "tasks": list(work),
                "sites": site_count,
                "read_only": True,
                "least_privilege_validated": False,
                "gui": False,
                "synthetic_setup": True,
            }
        ),
        flush=True,
    )
    totals = []
    tracking(phase="eval", step=0, of=site_count, unit="sites")
    bindings = list(marley._CONTACT_CASES.values())
    if any(
        len({getattr(b, k) for b in bindings}) != 6
        for k in ("hospital", "fixture_sha256", "baseline_sha256")
    ):
        raise RuntimeError("non_unique_sites")
    for n, key in enumerate(keys, 1):
        binding = marley._CONTACT_CASES[key]
        folder = evidence / key
        folder.mkdir(mode=0o700)
        try:
            result = api_marley.run(
                project, folder, lambda **kw: None, scope, business, site_key=key
            )
            if (
                not result["cleanup"]
                or result["fixture_sha256"] != binding.fixture_sha256
            ):
                raise RuntimeError("cleanup_or_archive")
            if hasattr(bank, "setup_digest") and (
                result.get("site") != "h30/" + binding.hospital
                or result.get("setup_sha256") != bank.setup_digest(binding.hospital)
            ):
                raise RuntimeError("wrong_site")
            if Counter(r["task"] for r in result["receipts"]) != Counter(work.keys()):
                raise RuntimeError("missing_proof")
            for r in result["receipts"]:
                if r["site"] != "h30/" + binding.hospital:
                    raise RuntimeError("wrong_site")
                if r["status"] == "api_pass" and not (
                    r["independent_sql"]
                    and r["checks"].get("protected_scope_unchanged")
                ):
                    raise RuntimeError("missing_proof")
            totals.extend(result["receipts"])
            print(
                "SITE_AUDIT",
                json.dumps(
                    {
                        "site": binding.hospital,
                        "verified_cold": True,
                        "cleanup": True,
                        "passed": result["api_passed"],
                        "summary_sha256": sha256(
                            (folder / "summary.json").read_bytes()
                        ).hexdigest(),
                    }
                ),
                flush=True,
            )
        except (OSError, RuntimeError, ValueError, IndexError, KeyError) as exc:
            phase = str(exc).split(":", 1)[0]
            allowed = {
                "restore",
                "site_configuration",
                "native_role_setup",
                "patient_reader_setup",
                "census_reader_setup",
                "census_reader_permissions",
                "pharmacy_reader_setup",
                "pharmacy_reader_permissions",
                "patient_reader_permissions",
                "purchase_reader_setup",
                "purchase_reader_permissions",
                "purchase_prerequisites",
                "purchase_fixture_commit",
                "purchase_seed_account",
                "purchase_seed_supplier_group",
                "purchase_seed_supplier",
                "purchase_seed_item",
                "purchase_seed_uom",
                "purchase_seed_uom_conversion_detail",
                "purchase_seed_purchase_order",
                "purchase_seed_purchase_order_item",
                "purchase_seed_purchase_receipt",
                "purchase_seed_purchase_receipt_item",
                "purchase_seed_purchase_invoice",
                "purchase_seed_purchase_invoice_item",
                "links_reader_setup",
                "links_reader_permissions",
                "links_prerequisites",
                "links_seed_registration",
                "links_seed_bed_history",
                "links_seed_lab_history",
                "seed_synthetic_readonly_inputs",
                "app_start",
                "rest_authentication",
                "independent_sql_baseline",
                "workflow_execution",
                "cleanup_or_archive",
                "wrong_site",
                "missing_proof",
            }
            failure = {
                "site": binding.hospital,
                "error_type": type(exc).__name__,
                "stage": phase if phase in allowed else "worker_or_storage",
            }
            print(
                "SITE_FAILURE",
                json.dumps(failure),
                flush=True,
            )
            raise RuntimeError("site verification aborted") from None
        tracking(
            phase="eval",
            step=n,
            of=site_count,
            m={
                "checked": len(totals),
                "api_passed": sum(x["status"] == "api_pass" for x in totals),
            },
        )
    counts = Counter(x["task"] for x in totals if x["status"] == "api_pass")
    summary = {
        "checked": len(totals),
        "api_passed": sum(counts.values()),
        completion: sum(v == site_count for v in counts.values()),
        "sites": site_count,
        "per_task": dict(counts),
        "mode": mode,
        "all_clean": True,
    }
    (evidence / "summary.json").write_text(
        json.dumps({**summary, "receipts": totals}, indent=2)
    )
    print("SITE_SUMMARY", json.dumps(summary), flush=True)
    tracking(
        phase="export", step=1, of=1, unit="summary", m={k: summary[k] for k in ("checked", "api_passed", completion)}
    )
    return 0 if summary["api_passed"] == planned else 1
