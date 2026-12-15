"""A visible-only invoice reference. No application state, document APIs or SQL."""

import re
from datetime import date
from decimal import Decimal

if __package__:
    from . import folio_events as events
    from . import ward_marley_worker as ward
else:
    import folio_events as events
    import ward_marley_worker as ward

check = ward.check
ROOT = "/app/sales-invoice"
PAY = "/app/payment-entry"
_DOM = (
    ward._DOM.split("const stay = ")[0].replace(
        "[r.left+1,r.right-1]", "[Math.ceil(r.left+1),Math.floor(r.right-1)]"
    )
    + r"""
const [root,phase,desired,n,need]=arguments;
const path=p=>decodeURIComponent(p).replace(/\/$/,"");
const here=path(location.pathname);
const index=p=>[root,root+"/view/list"].includes(path(p).toLowerCase());
const all=(s,r=document)=>[...r.querySelectorAll(s)];
const active=(s,r=document)=>all(s,r).filter(e=>!!click(e));
const pay=root==="/app/payment-entry";
const key=pay?/\bE[A-F0-9]{6}\b/:/\bF[A-F0-9]{6}\b/;
const states=pay?/\b(?:Draft|Cancelled|Submitted)\b/i:/\b(?:Draft|Cancelled|Paid|Unpaid|Partly Paid|Overdue|Return)\b/i;
const editing=["child","close"].includes(phase);
if(all("#freeze,.modal-backdrop").some(el=>box(el)&&
   !(editing&&el.matches("#freeze.dark.grid-form")&&!(el.innerText||"").trim())))return null;
const compact=e=>(e.innerText||"").replace(/\s+/g," ").trim();
function act(e){return click(e)||move(e)}
if(phase==="list"){
 if(!index(here))return null;
 const rows=all(".list-row").filter(box);
 if(!rows.length)return null;
 const out=[];
 for(const row of rows){
    const a=all("a[href]",row).find(a=>box(a)&&a.origin===location.origin&&
         path(a.pathname).startsWith(root+"/")&&key.test(path(a.pathname).split("/").pop()));
    if(!a)return null;
    const code=token(row,key),status=token(row,states);
    out.push({route:path(a.pathname),code,status,action:act(a)})
 }
 return out
}
if(phase==="clear"&&index(here)){
 const e=active(".filter-x-button,.filter-section .clear-filters,.filter-section button,.filter-area button")
    .find(e=>!e.disabled&&(e.matches(".filter-x-button,.clear-filters")||/^clear (all )?filters$/i.test(compact(e))));
 return e?click(e):null
}
if(phase==="search"||phase==="back"){
 if(phase==="back"){
    const a=active("a[href]").find(e=>e.origin===location.origin&&index(e.pathname)&&e.target!=="_blank"&&!!compact(e));
    if(a)return {back:click(a)}
 }
 const e=active("input#navbar-search,.navbar .search-bar input[type=text],.navbar input[type=search]").find(e=>!e.disabled&&!e.readOnly);
 if(e)return {action:click(e),clear:!!e.value};
 if(window.scrollY>0)return {scroll:{type:"scroll",dx:0,dy:-600}};
 return null
}
if(phase==="target"){
 const expected=pay?/^(?:payment entr(?:y|ies) list|list (?:of )?payment entr(?:y|ies))$/i:/^(?:sales invoices? list|list (?:of )?sales invoices?)$/i;
 const choices=active(".navbar .awesomplete li,.navbar [role=option],#navbar-search-results li").filter(e=>{
   const a=e.querySelector("a[href]");
   return expected.test(compact(e))||a&&a.origin===location.origin&&index(a.pathname)
 });
 return choices.length===1?click(choices[0]):null
}
if(here!==desired||!all(".form-layout").some(box))return null;
if(phase==="head"){
 const heading=all(".page-head h3,.page-head .title-text,.page-head .page-title,.navbar .breadcrumb-item").filter(box);
 return {code:heading.map(h=>token(h,key)).find(Boolean)||null,
   status:all(".page-head .indicator,.page-head .indicator-pill,.page-head .page-title").filter(box).map(h=>token(h,states)).find(Boolean)||null}
}
function grid(field) {
 const forms=all(".form-layout .frappe-control[data-fieldname='"+field+"']").filter(box);
 const rows=forms.flatMap(el=>all(".grid-body .grid-row",el)).filter(e=>box(e)&&e.closest(".frappe-control[data-fieldname='"+field+"']"));
 return rows;
}
const items=grid("items"), refs=grid("references");
if(editing){
 const expanded=items.filter(r=>r.classList.contains("grid-row-open"));
 if(expanded.length!==1||expanded[0]!==items[n-1])return null;
 if(phase==="close"){
    // The row controls are hidden for submitted invoices. Escape is
    // the client shortcut while the identified grid form is expanded.
    const control=all("button.grid-collapse-row",expanded[0]).find(e=>!e.disabled&&click(e));
    return control?click(control):{type:"press",key:"Escape"}
 }
}
if(phase==="open"){
 const row=items[n-1];
 if(!row)return null;
 const rendered=all(".grid-row-open,.grid-form,.form-in-grid",row).some(box);
 if(rendered)return {opened:true};
 const edit=all(".btn-open-row,.grid-static-col .btn-open-row,.edit-grid-row,.row-actions .btn",row).find(box);
 const num=all(".row-index,.row-index .static-area,.row-index .static-area span",row).find(e=>box(e)&&compact(e)===String(n));
 if(!num||!visible(num)){
    const scroll=move(num||row);
    return scroll?{action:scroll}:null
 }
 const shown=token(row,/\bS[A-F0-9]{6}\b/);
 if(!shown)return null;
 const button=edit||num;
 return {action:act(button),line:Number(compact(num)),product:shown,total:items.length}
}
if(phase==="totals"){
 if(!items.length)return null;
 const amounts=[];
 for(const row of items){
    const a=all("[data-fieldname=amount] .static-area,[data-fieldname=amount].static-area",row).find(visible);
    if(!a){
      const scroll=move(row);
      return scroll?{action:scroll}:null
    }
    amounts.push(compact(a))
 }
 return {amounts}
}
if(phase==="why"){
 if(!refs.length)return all(".form-layout [data-fieldname=references]").some(box)?"empty":"unavailable";
 if(refs.length!==1)return "many";
 const row=refs[0];
 return [token(row,/\bSales Invoice\b/)?"type":"kind",token(row,/\bF[A-F0-9]{6}\b/)?"code":"name",
    all("[data-fieldname=allocated_amount] .static-area,[data-fieldname=allocated_amount].static-area",row).some(visible)?"value":"cell"].join("_")
}
if(phase==="allocation"){
 if(refs.length!==1)return null;
 const row=refs[0], reference=token(row,/\bF[A-F0-9]{6}\b/);
 const amount=all("[data-fieldname=allocated_amount] .static-area,[data-fieldname=allocated_amount].static-area",row).find(visible);
 const kind=token(row,/\bSales Invoice\b/);
 if(reference&&amount&&kind)return {invoice:reference,allocated:compact(amount)};
 const scroll=move(row);
 return scroll?{action:scroll}:null
}
const scope=phase==="child"?items[n-1]:document;
if(!scope)return null;
const result={}, fallback={};
let count=0,hidden=0,empty=0;
for(const k of need){
 const controls=all(".frappe-control[data-fieldname='"+k+"']",scope).filter(el=>phase==="child"?
    el.closest(".grid-row")===scope:!!el.closest(".form-layout")&&!el.closest(".grid-row"));
 for(const c of controls){
   if(!box(c)){hidden+=1;continue}
   ++count;
   const options=all("input:not([type=hidden]),textarea,select,.control-value,.like-disabled-input,.static-area",c).filter(box);
   for(const el of options){
     if(!visible(el)){fallback[k]=move(el)||fallback[k];continue}
     const val=el.tagName==="SELECT"?el.selectedOptions[0]?.text:el.matches("input,textarea")?el.value:compact(el);
     if(!val?.trim()){empty++;continue}
     result[k]=val.trim();
     break;
   }
   if(result[k])break
 }
}
if(Object.keys(result).length)return {fields:result};
const next=need.map(k=>fallback[k]).find(Boolean);
if(next)return {action:next};
const targets=[];
if(need.includes("income_account"))targets.push(/^Accounting Details$/i);
if(need.includes("reference_dn")||need.includes("reference_dt"))targets.push(/^(more )?(item |order )?references?$|^more (information|details)$/i);
if(need.includes("status"))targets.push(/^More Info(?:rmation)?$/i,/^Additional Info(?:rmation)?$/i);
for(const pattern of targets){
 const sec=all(".section-head,.form-section .section-head,.form-tabs-list .nav-link",scope).find(e=>
   box(e)&&pattern.test(compact(e))&&!e.matches(".active")&&
   (e.matches(".nav-link,.collapsed")||e.closest(".form-section")?.classList.contains("collapsed")||
   !all(".section-body",e.closest(".form-section")||e).some(box)));
 if(sec&&act(sec))return {action:act(sec)}
}
return {missing:count?"rendered":hidden?"hidden":"absent",empty:empty>0};
"""
)


def value(raw):
    v = raw.strip().replace("−", "-")
    matched = re.fullmatch(
        r"(?:((?:[-+])?)\s*(?:CN¥|CNY|¥|￥)?\s*([-+]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?))", v
    )
    check(matched and not (matched[1] and matched[2][0] in "+-"), "folio_currency")
    x = Decimal((matched[1] + matched[2]).replace(",", ""))
    check(x.is_finite() and x == x.to_integral_value(), "folio_decimal")
    return int(x)


def key(raw, kind):
    matches = re.findall(r"\b" + kind + r"[A-F0-9]{6}\b", raw)
    check(matches and len(set(matches)) == 1, "folio_visible_id_" + kind)
    return matches[0]


def day(v):
    parsed = date.fromisoformat(v)
    check(parsed.isoformat() == v, "folio_date")
    return v


def reconcile(task, q, seen_bills, seen_entries, detail=None):
    """Reconcile only the values already read by budgeted controls."""
    receipts = []
    channels = []
    refunds = []
    net = 0
    billed = 0
    if task == events.PERIOD:
        amounts = {}
        for b in seen_bills:
            if b["customer"] == q["customer"] and q["start"] <= b["date"] < q["end"]:
                amounts[b["invoice"]] = dict(invoice=b["invoice"], gross=b["gross"], due=b["gross"])
                billed += b["gross"]
        account = q["customer"]
    else:
        check(
            task in (events.ITEM, events.BILL) and detail is not None and len(seen_bills) == 1,
            "folio_ui_account",
        )
        bill = seen_bills[0]
        account = bill["customer"]
        check(
            bill["invoice"] == q["invoice"]
            and detail["qty"] * detail["rate"] == detail["gross"] == bill["gross"],
            "folio_ui_sum",
        )
    for flow in seen_entries:
        if flow["customer"] != account:
            continue
        if task == events.PERIOD:
            check(
                any(x["invoice"] == flow["invoice"] and x["customer"] == account for x in seen_bills),
                "folio_ui_source",
            )
            if flow["date"] >= q["end"]:
                continue
            if flow["invoice"] in amounts:
                amounts[flow["invoice"]]["due"] -= flow["amount"]
            if flow["date"] < q["start"]:
                continue
        elif flow["invoice"] != q["invoice"]:
            continue
        receipts.append({k: flow[k] for k in ("payment", "invoice", "amount")})
        net += flow["amount"]
        if flow["amount"] > 0:
            channels.append(flow["channel"])
        else:
            refunds.append((flow["channel"], abs(flow["amount"])))
    if task == events.PERIOD:
        return dict(
            **q,
            invoices=list(amounts.values()),
            flows=receipts,
            gross=billed,
            net=net,
            due=sum(row["due"] for row in amounts.values()),
        )
    result = dict(**detail, invoice=q["invoice"], patient=bill["patient"], flows=receipts, net=net)
    check(bill["due"] == detail["gross"] - net, "folio_ui_net")
    if task == events.BILL:
        return dict(**result, due=bill["due"], status=bill["status"])
    check(len(channels) == 1, "folio_ui_channel")
    refund = sum(r[1] for r in refunds)
    status = (
        "no_refund"
        if not refunds
        else "other_channel"
        if any(r[0] != channels[0] for r in refunds)
        else "full_refund"
        if net == 0
        else "partial_refund"
    )
    return dict(**result, channel=channels[0], refunded=refund, result=status)


class Desk(ward.Desk):
    def __init__(self, browser, query, task):
        super().__init__(browser, query)
        self.task = task

    def probe(self, root, phase, route=None, n=0, need=None, size=None):
        try:
            return self.stable("folio_" + phase, _DOM, root, phase, route, n, need, size=size)
        except ward.shared._Diagnostic:
            if phase == "allocation":
                hint = self.browser.evaluate(_DOM, root, "why", route, n, need)
                if re.fullmatch(
                    r"(?:empty|unavailable|many|(?:type|kind)_(?:code|name)_(?:value|cell))", hint or ""
                ):
                    phase += "_" + hint
            raise ward.shared._Diagnostic(
                "folio_missing_" + ("pay_" if root == PAY else "bill_") + phase
            ) from None

    def open(self, size):
        self.browser.open(ROOT)
        listing = self.probe(ROOT, "list", size=size)
        if len(listing) < size:
            reset = self.probe(ROOT, "clear")
            check(reset.get("type") == "click", "folio_clear")
            self.browser.act(reset)
            listing = self.probe(ROOT, "list", size=size)
        check(len(listing) == size, "folio_initial_list")
        self.routes = [r["route"] for r in listing]
        self.steps = self.reference()

    def directory(self, root, back=False):
        for _ in range(8):
            state = self.probe(root, "back" if back else "search")
            if state.get("back"):
                yield {"action": state["back"]}
                return
            if state.get("scroll"):
                yield {"action": state["scroll"]}
                continue
            yield {"action": state["action"]}
            if state.get("clear"):
                yield {"action": dict(type="press", key="Control+a")}
            yield {"action": dict(type="type", text="Payment Entry" if root == PAY else "Sales Invoice")}
            yield {"action": self.probe(root, "target")}
            return
        raise ward.shared._Diagnostic("folio_index_search")

    def listing(self, root):
        size = 9 if root == PAY else len(self.routes)
        rows = self.probe(root, "list", size=size)
        if len(rows) < size:
            yield {"action": self.probe(root, "clear")}
            rows = self.probe(root, "list", size=size)
        paths = {r["route"] for r in rows}
        check(
            len(paths) == len(rows) == size and (root == PAY or paths == set(self.routes)), "folio_gui_scope"
        )
        return rows

    def read(self, root, route, fields, n=0):
        data = {}
        for _ in range(20):
            missing = [field for field in fields if field not in data]
            if not missing:
                return data
            step = self.probe(root, "child" if n else "fields", route, n, missing)
            if step.get("fields"):
                data.update(step["fields"])
            elif step.get("action"):
                yield {"action": step["action"]}
            else:
                raise ward.shared._Diagnostic(
                    "folio_field_" + missing[0] + "_" + step["missing"] + ("_empty" if step["empty"] else "")
                )
        raise ward.shared._Diagnostic("folio_scroll_" + missing[0])

    def open_row(self, root, route):
        for _ in range(8):
            rows = yield from self.listing(root)
            (row,) = [r for r in rows if r["route"] == route]
            check(row["action"], "folio_list_anchor")
            yield {"action": row["action"]}
            if row["action"]["type"] == "click":
                break
        else:
            raise ward.shared._Diagnostic("folio_list_scroll")
        head = self.probe(root, "head", route)
        visible = {x for x in [head.get("code"), row.get("code")] if x}
        check(len(visible) == 1 and route == root + "/" + next(iter(visible)), "folio_visible_id")
        state = row.get("status") or head.get("status")
        if not state:
            state = (yield from self.read(root, route, ["status"]))["status"]
        return visible.pop(), state.title()

    def detail(self, route, n):
        for _ in range(12):
            row = self.probe(ROOT, "open", route, n)
            check(row.get("action"), "folio_edit_line")
            yield {"action": row["action"]}
            if row["action"]["type"] == "click":
                break
        else:
            raise ward.shared._Diagnostic("folio_seek_line")
        fields = ["item_code", "qty"]
        is_line = self.task == events.LINE
        fields += (
            ["uom", "stock_uom", "conversion_factor", "stock_qty", "income_account"]
            if is_line
            else ["rate", "amount", "reference_dt", "reference_dn"]
        )
        data = yield from self.read(ROOT, route, fields, n)
        product = key(data["item_code"], "S")
        check(row["line"] == n and row["product"] == product, "folio_selected_row")
        qty = value(data["qty"])
        if is_line:
            return dict(
                product=product,
                qty=qty,
                uom=key(data["uom"], "U"),
                stock_uom=key(data["stock_uom"], "U"),
                stock_qty=value(data["stock_qty"]),
                factor=value(data["conversion_factor"]),
                income=key(data["income_account"], "R"),
            )
        check(data["reference_dt"] == "Patient Encounter" and row["total"] == 1, "folio_lineage")
        yield {"action": self.probe(ROOT, "close", route, n)}
        return dict(
            product=product,
            qty=qty,
            rate=value(data["rate"]),
            gross=value(data["amount"]),
            visit=key(data["reference_dn"], "V"),
        )

    def all_invoices(self):
        for i, route in enumerate(self.routes):
            if i:
                yield from self.directory(ROOT, True)
            code, status = yield from self.open_row(ROOT, route)
            if status in ("Cancelled", "Draft"):
                continue
            check(status in ("Paid", "Unpaid", "Partly Paid", "Overdue"), "folio_invoice_state")
            info = yield from self.read(ROOT, route, ["customer", "posting_date"])
            customer = key(info["customer"], "C")
            if customer != self.query["customer"]:
                continue
            for _ in range(9):
                lines = self.probe(ROOT, "totals", route)
                if "amounts" in lines:
                    break
                yield {"action": lines["action"]}
            else:
                raise ward.shared._Diagnostic("folio_lines")
            total = sum(value(s) for s in lines["amounts"])
            bill = (yield from self.read(ROOT, route, ["total"]))["total"]
            check(total == value(bill), "folio_reconciliation")
            self.bills.append(
                dict(invoice=code, customer=customer, date=day(info["posting_date"]), gross=total)
            )

    def receipts(self):
        yield from self.directory(PAY)
        listing = yield from self.listing(PAY)
        evidence = []
        for i, row in enumerate(listing):
            if i:
                yield from self.directory(PAY, True)
            route = row["route"]
            payment, status = yield from self.open_row(PAY, route)
            if status in ("Draft", "Cancelled"):
                continue
            check(status == "Submitted", "folio_entry_state")
            info = yield from self.read(
                PAY, route, ["party", "posting_date", "mode_of_payment", "payment_type"]
            )
            customer = key(info["party"], "C")
            if customer != self.bills[0]["customer"]:
                continue
            for _ in range(9):
                reference = self.probe(PAY, "allocation", route)
                if "allocated" in reference:
                    break
                yield {"action": reference["action"]}
            else:
                raise ward.shared._Diagnostic("folio_reference_controls")
            amount = value(reference["allocated"])
            check(
                (amount > 0 and info["payment_type"] == "Receive")
                or (amount < 0 and info["payment_type"] == "Pay"),
                "folio_ui_sign",
            )
            evidence.append(
                dict(
                    payment=payment,
                    invoice=reference["invoice"],
                    customer=customer,
                    amount=amount,
                    channel=key(info["mode_of_payment"], "H"),
                    date=day(info["posting_date"]),
                )
            )
        return evidence

    def reference(self):
        self.bills = []
        q = self.query
        detail = None
        if self.task == events.PERIOD:
            yield from self.all_invoices()
        else:
            # The matching identifier must be legible in the list or on a
            # form. Route strings only guard page changes and enumeration.
            listing = yield from self.listing(ROOT)
            matches = [r for r in listing if r["code"] == q["invoice"]]
            check(len(matches) <= 1, "folio_ambiguous")
            for i, row in enumerate(matches or listing):
                if i:
                    yield from self.directory(ROOT, True)
                route = row["route"]
                code, status = yield from self.open_row(ROOT, route)
                if code == q["invoice"]:
                    break
            else:
                raise ward.shared._Diagnostic("folio_lookup")
            check(status in ("Paid", "Partly Paid", "Overdue", "Unpaid"), "folio_submission")
            if self.task == events.LINE:
                details = yield from self.detail(route, q["line"])
                yield {"records": dict(invoice=code, line=q["line"], **details)}
                return
            info = yield from self.read(ROOT, route, ["patient", "customer", "total", "outstanding_amount"])
            detail = yield from self.detail(route, 1)
            self.bills.append(
                dict(
                    invoice=code,
                    patient=key(info["patient"], "P"),
                    customer=key(info["customer"], "C"),
                    gross=value(info["total"]),
                    due=value(info["outstanding_amount"]),
                    status=status,
                )
            )
        payments = yield from self.receipts()
        yield {"records": reconcile(self.task, q, self.bills, payments, detail)}
