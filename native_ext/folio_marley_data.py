"""Independent native readback of the invoice, its ledger and the actor.

The worker passes answers from this module only to the evaluator. Synthetic
receipts are single-allocation documents. This is never a posting workflow.
"""

import json
import re
from decimal import Decimal

if __package__:
    from . import folio_events as events
    from . import folio_marley_seed as seed
    from . import ward_marley_worker as ward
else:
    import folio_events as events
    import folio_marley_seed as seed
    import ward_marley_worker as ward

shared, marley, check = ward.shared, ward.marley, ward.check
ROLE, ACTOR, install = seed.ROLE, seed.ACTOR, seed.install
BILL = "tabSales Invoice"
ITEM = "tabSales Invoice Item"
ENTRY = "tabPayment Entry"
REFERENCE = "tabPayment Entry Reference"
DOCS = (BILL, ITEM, ENTRY, REFERENCE)
RELATED = {
    "tabCustomer",
    "tabPatient",
    "tabPatient Encounter",
    "tabAccount",
    "tabMode of Payment",
    "tabItem",
    "tabUOM",
    "tabUOM Conversion Detail",
    "tabGL Entry",
    "tabPayment Ledger Entry",
}


def whole(number):
    v = Decimal(str(number))
    check(v.is_finite() and v == v.to_integral_value(), "folio_integer")
    return int(v)


def keys(items, q):
    check(items, "folio_keys")
    return "(" + ",".join(map(q, sorted(items))) + ")"


def answer(task, query, rows):
    issued = {r["invoice"]: r for r in rows["invoices"] if r["posted"] == 1}
    lines = rows["items"]
    postings = [
        r
        for r in rows["flows"]
        if r["posted"] == 1 and r["invoice"] in issued and r["customer"] == issued[r["invoice"]]["customer"]
    ]
    if task == events.LINE:
        bill = query["invoice"]
        check(bill in issued, "folio_submitted")
        (line,) = [v for v in lines if v["invoice"] == bill and v["line"] == query["line"]]
        return {
            k: line[k]
            for k in (
                "invoice",
                "line",
                "product",
                "qty",
                "uom",
                "stock_uom",
                "factor",
                "stock_qty",
                "income",
            )
        }

    def entries(recs):
        return [dict(payment=x["payment"], invoice=x["invoice"], amount=x["amount"]) for x in recs]

    if task == events.PERIOD:
        record = query["customer"]
        start, end = query["start"], query["end"]
        flows = entries([r for r in postings if start <= r["date"] < end and r["customer"] == record])
        bills = []
        for key, r in issued.items():
            if start <= r["date"] < end and r["customer"] == record:
                gross = sum(v["amount"] for v in lines if v["invoice"] == key)
                paid = sum(v["amount"] for v in postings if v["invoice"] == key and v["date"] < end)
                bills.append(dict(invoice=key, gross=gross, due=gross - paid))
        return dict(
            **query,
            flows=flows,
            invoices=bills,
            net=sum(v["amount"] for v in flows),
            gross=sum(v["gross"] for v in bills),
            due=sum(v["due"] for v in bills),
        )
    key = query["invoice"]
    original = issued[key]
    (line,) = [v for v in lines if v["invoice"] == key]
    matched = [r for r in postings if r["invoice"] == key]
    net = sum(r["amount"] for r in matched)
    check(line["amount"] - net == original["due"], "folio_due")
    result = dict(
        invoice=key,
        patient=original["patient"],
        visit=line["visit"],
        product=line["product"],
        qty=line["qty"],
        rate=line["rate"],
        gross=line["amount"],
        net=net,
        flows=entries(matched),
    )
    if task == events.BILL:
        return dict(**result, due=original["due"], status=original["status"])
    check(task == events.ITEM, "folio_query")
    (credit,) = [r for r in matched if r["direction"] == "Receive"]
    debits = [r for r in matched if r["direction"] == "Pay"]
    refunded = -sum(r["amount"] for r in debits)
    reason = "no_refund"
    if debits:
        reason = "partial_refund" if refunded < credit["amount"] else "full_refund"
        if not all(r["channel"] == credit["channel"] for r in debits):
            reason = "other_channel"
    return dict(**result, channel=credit["channel"], refunded=refunded, result=reason)


def triggers(i, table, cols):
    stable = set(cols) - {"_seen"}
    check(
        {"name", "modified", "modified_by"} <= stable
        and all(re.fullmatch("[A-Za-z0-9_]+", v) for v in stable),
        "folio_columns",
    )
    condition = " AND ".join(f"(BINARY OLD.`{k}` <=> BINARY NEW.`{k}`)" for k in sorted(stable))
    for op in ("INSERT", "UPDATE", "DELETE"):
        value = f"CREATE TRIGGER folio_{i}_{op} AFTER {op} ON `{table}` FOR EACH ROW INSERT INTO folio_audit(idx) "
        yield value + (f"SELECT {i} FROM DUAL WHERE NOT ({condition})" if op == "UPDATE" else f"VALUES ({i})")


class Oracle(ward.Oracle):
    actor, role, allowed_roles = ACTOR, ROLE, seed.ALLOWED

    def __init__(self, sql, task, profile, zone):
        self.sql, self.task, self.profile, self.zone = sql, task, profile, zone
        self.query = events.query(task, profile)
        self.original = ward._guard("folio_sql_initial", self.projection)
        self.initial_witness = ward._guard("folio_witness", events.witness, profile, self.original)
        self.keys = {r["invoice"] for r in self.original["invoices"]}
        self.by_model = {BILL: self.keys, ENTRY: {r["payment"] for r in self.original["flows"]}}
        self.pristine = ward._guard("folio_sql_answer", answer, task, self.query, self.original)
        check(self.principal() and self.grants(), "folio_principal")
        self.sql("CREATE TABLE folio_audit (seq INT AUTO_INCREMENT PRIMARY KEY,idx INT NOT NULL)")
        self.columns = {}
        for idx, table in enumerate((*DOCS, *sorted(RELATED)), 1):
            cols = [s.split("\t")[0] for s in sql(f"SHOW COLUMNS FROM `{table}`").splitlines()]
            self.columns[table] = cols
            for stmt in triggers(idx, table, cols):
                ward._guard("folio_trigger_" + str(idx), sql, stmt)
        self.receipts = self.seen()
        self.before = ward._guard("folio_protected", self.snapshot)

    def grants(self):
        if self.rows("tabUser", ["time_zone"], "name=" + self.quote(ACTOR)) != [[self.zone]]:
            return False
        for model in (BILL, ENTRY):
            where = "role=" + self.quote(ROLE) + " AND permlevel=0 AND parent=" + self.quote(model[3:])
            standard = self.rows("tabDocPerm", ["read"], where)
            custom = self.rows("tabCustom DocPerm", ["read"], where)
            if not standard or not all(r == [1] for r in standard + custom):
                return False
        return True

    def projection(self):
        observed = {"items": [], "flows": [], "invoices": []}
        people = set()
        bills = {}
        companies = set()
        conditions = "name customer patient posting_date docstatus status grand_total outstanding_amount total company currency"
        for key, cust, pt, day, posted, state, gross, due, total, company, currency in self.rows(
            BILL, conditions.split()
        ):
            check(gross == total and currency == "CNY" and posted in (1, 2), "folio_invoice")
            bills[key] = dict(
                invoice=key,
                customer=cust,
                patient=pt,
                date=day,
                gross=whole(gross),
                due=whole(due),
                status=state,
                posted=posted,
            )
            companies.add(company)
            people.add((pt, cust))
        check(len(companies) == 1 and len(bills) == 5 and len(people) == 2, "folio_cohort")
        for pt, cust in people:
            check(
                self.rows("tabPatient", ["customer", "status"], "name=" + self.quote(pt))
                == [[cust, "Active"]]
                and self.rows("tabCustomer", ["customer_name"], "name=" + self.quote(cust)) == [[cust]],
                "folio_patient",
            )
        products = set()
        columns = "parent parenttype parentfield idx docstatus reference_dt reference_dn item_code uom stock_uom conversion_factor stock_qty income_account qty rate amount"
        for (
            bill,
            parent,
            field,
            idx,
            doc,
            kind,
            visit,
            sku,
            uom,
            stock,
            factor,
            stock_qty,
            income,
            qty,
            rate,
            amount,
        ) in self.rows(ITEM, columns.split()):
            check(
                bill in bills
                and doc == bills[bill]["posted"]
                and parent == "Sales Invoice"
                and field == "items"
                and kind == "Patient Encounter",
                "folio_line_parent",
            )
            check(qty * rate == amount and factor * qty == stock_qty, "folio_extension")
            check(bills[bill].setdefault("visit", visit) == visit, "folio_multiple_visits")
            products.add((sku, uom, stock, whole(factor), income))
            observed["items"].append(
                dict(
                    invoice=bill,
                    visit=visit,
                    line=idx,
                    product=sku,
                    uom=uom,
                    stock_uom=stock,
                    factor=whole(factor),
                    stock_qty=whole(stock_qty),
                    income=income,
                    qty=whole(qty),
                    rate=whole(rate),
                    amount=whole(amount),
                )
            )
        for sku, uom, stock, factor, income in products:
            check(
                self.rows("tabItem", ["stock_uom", "disabled"], "name=" + self.quote(sku)) == [[stock, 0]],
                "folio_product",
            )
            check(
                self.rows(
                    "tabUOM Conversion Detail",
                    ["conversion_factor"],
                    "parenttype='Item' AND parentfield='uoms' AND parent="
                    + self.quote(sku)
                    + " AND uom="
                    + self.quote(uom),
                )
                == [[factor]],
                "folio_conversion",
            )
            check(
                self.rows("tabAccount", ["root_type", "disabled", "company"], "name=" + self.quote(income))
                == [["Income", 0, next(iter(companies))]],
                "folio_income",
            )
        for key, bill in sorted(bills.items()):
            check(
                bill["gross"] == sum(r["amount"] for r in observed["items"] if r["invoice"] == key),
                "folio_bill_total",
            )
            (visit,) = self.rows(
                "tabPatient Encounter",
                ["patient", "encounter_date", "docstatus", "company"],
                "name=" + self.quote(bill["visit"]),
            )
            check(visit[0] == bill["patient"] and visit[2] == 1 and visit[3] in companies, "folio_identity")
            bill["visit_date"] = visit[1]
            observed["invoices"].append(bill)
        references = {}
        columns = (
            "parent parenttype parentfield idx docstatus reference_doctype reference_name allocated_amount"
        )
        for pay, kind, field, idx, status, ref, bill, allocated in self.rows(REFERENCE, columns.split()):
            check(
                pay not in references
                and kind == "Payment Entry"
                and field == "references"
                and idx == 1
                and ref == "Sales Invoice"
                and bill in bills,
                "folio_reference",
            )
            references[pay] = (status, bill, whole(allocated))
        accounts = []
        for index, kind in enumerate(("Receivable", "Cash")):
            name = events.code(self.profile, "A", index)
            check(
                self.rows(
                    "tabAccount",
                    ["root_type", "account_type", "disabled", "is_group", "account_currency", "company"],
                    "name=" + self.quote(name),
                )
                == [["Asset", kind, 0, 0, "CNY", next(iter(companies))]],
                "folio_asset",
            )
            accounts.append(name)
        check(len(set(accounts)) == 2, "folio_asset_distinct")
        columns = "name party_type party posting_date mode_of_payment payment_type docstatus status paid_amount received_amount company paid_from paid_to paid_from_account_currency paid_to_account_currency"
        for (
            pay,
            who,
            person,
            day,
            mode,
            way,
            doc,
            state,
            given,
            taken,
            company,
            sender,
            receiver,
            source,
            dest,
        ) in self.rows(ENTRY, columns.split()):
            check(pay in references and company in companies and who == "Customer", "folio_payment")
            status, bill, allocated = references.pop(pay)
            check(
                source == dest == "CNY"
                and [sender, receiver] == (accounts if allocated > 0 else accounts[::-1]),
                "folio_asset_direction",
            )
            check(
                status == doc
                and person == bills[bill]["customer"]
                and mode
                and given == taken == abs(allocated)
                and way == ("Pay" if allocated < 0 else "Receive"),
                "folio_allocation",
            )
            check(
                self.rows("tabMode of Payment", ["enabled"], "name=" + self.quote(mode)) == [[1]],
                "folio_channel",
            )
            observed["flows"].append(
                dict(
                    payment=pay,
                    invoice=bill,
                    customer=person,
                    date=day,
                    direction=way,
                    channel=mode,
                    amount=allocated,
                    posted=doc,
                    status=state,
                )
            )
        check(not references, "folio_orphan")
        observed["items"].sort(key=lambda r: (r["invoice"], r["line"]))
        for key, bill in bills.items():
            check(
                bill["gross"] - bill["due"]
                == sum(r["amount"] for r in observed["flows"] if r["posted"] == 1 and r["invoice"] == key),
                "folio_due",
            )
        return observed

    def seen(self):
        return {
            t: dict(self.rows(t, ["name", "_seen"])) for t, cols in self.columns.items() if "_seen" in cols
        }

    def seen_ok(self):
        now = self.seen()
        for t, prior in self.receipts.items():
            if prior.keys() != now[t].keys():
                return False
            for key, old in prior.items():
                if old != now[t][key] and not (
                    key in self.by_model.get(t, ())
                    and json.loads(old or "[]") == []
                    and json.loads(now[t][key] or "[]") == [ACTOR]
                ):
                    return False
        return True

    def snapshot(self):
        extra = {
            "tabDocShare",
            "tabUser Permission",
            "tabEvent",
            "tabLab Test",
            "tabVital Signs",
            "tabFile",
            "tabSales Order",
            "tabJournal Entry",
            "tabJournal Entry Account",
            "tabInpatient Record",
        }
        present = {
            r[0]
            for r in self.fetch(
                "SELECT HEX(JSON_ARRAY(TABLE_NAME)) FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN "
                + keys(extra, self.quote)
            )
        }
        scope = (set(ward._TABLES) | present | set(self.columns)) - self.by_model.keys()
        raw = self.sql("CHECKSUM TABLE " + ",".join(f"`{t}`" for t in sorted(scope)) + " EXTENDED")
        checks = {}
        for line in raw.splitlines():
            nam, value = line.rsplit("\t", 1)
            check(value.isascii() and value.isdecimal(), "folio_checksum")
            checks[nam.rsplit(".", 1)[-1]] = value
        check(checks.keys() == scope, "folio_protection")
        checks["tabUser"] = self.rows("tabUser", ["name", "enabled", "user_type", "time_zone"])
        for t in self.by_model:
            checks[t] = self.rows(t, [k for k in self.columns[t] if k != "_seen"])
        return checks

    def verify(self, sid, current):
        active = self.sql(
            "SELECT COUNT(*) FROM `tabSessions` WHERE user="
            + self.quote(ACTOR)
            + " AND sid="
            + self.quote(sid)
        )
        actor = bool(sid and current == sid and active == "1" and self.principal() and self.grants())
        projection = self.projection()
        witness = ward._guard("folio_drift", events.witness, self.profile, projection)
        records = answer(self.task, self.query, projection)
        intact = self.snapshot() == self.before and records == self.pristine and self.seen_ok()
        audit = self.sql("SELECT COUNT(*) FROM folio_audit") == "0"
        watches = self.sql(
            "SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE() AND LEFT(TRIGGER_NAME,6)='folio_'"
        ) == str(3 * len(self.columns))
        return dict(
            records=records,
            role=actor,
            read_only=actor and intact and audit and watches,
            preserved=intact,
            tables=len(self.before),
            events_sha256=witness,
        )
