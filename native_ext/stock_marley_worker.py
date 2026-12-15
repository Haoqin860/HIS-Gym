"""Native ERPNext main-store ledger in a disposable Marley profile.

The reader has only Read and Report on the stock ledger with no stock mutation
permission. It navigates ordinary List and Report views. The SQL observer
reconciles voucher documents, lines, movement signs, balances and bin cards.
"""

from __future__ import annotations

import json
import secrets
import sys
from pathlib import Path

if __package__:
    from . import paired_marley_worker as paired
    from . import stock_events as events
    from . import stock_observation as observation
    from . import stock_sql
else:
    import paired_marley_worker as paired
    import stock_events as events
    import stock_observation as observation
    import stock_sql

ward, shared, marley, check = paired.ward, paired.shared, paired.marley, paired.check
ROLE = "Benchmark Inventory Reader"
ACTOR = "stock-reader@example.invalid"
LEDGER = "Stock Ledger Entry"
TABLE = "tab" + LEDGER
BASE = "/app/stock-ledger-entry"
BLOCKED = (*ward.MUTATIONS, "export", "email", "print")
STORE = "MAIN"
UNIT = "Nos"
KINDS = {"receive": "Material Receipt", "issue": "Material Issue"}


def _fixture(profile, zone):
    return dict(records=events.events(profile), profile=profile)


def ordered(entries):
    # Strict local order for same-day movements. No item has a negative balance.
    balances = {}
    for i, r in enumerate(sorted(entries, key=lambda r: (r["day"], r["document"]))):
        delta = r["quantity"] * (1 if r["direction"] == "receive" else -1)
        after = balances.get(r["item"], 0) + delta
        check(after >= 0, "stock_underflow")
        balances[r["item"]] = after
        yield r, f"{8 + i:02}:00:00", delta, after


def _seed(frappe, demo):
    company = frappe.db.get_value("Company", {}, "name")
    group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
    check(company and group and frappe.db.exists("UOM", UNIT), "stock_master")

    def put(model, key, **fields):
        check(not frappe.db.exists(model, key), "stock_key_collision")
        frappe.get_doc(dict(doctype=model, name=key, **fields)).db_insert()

    # Use new, non-standard names scoped to this disposable station. The
    # business purpose still comes from the native Stock Entry Type record.
    for purpose in KINDS.values():
        put("Stock Entry Type", "Main " + purpose, purpose=purpose, is_standard=0)
    edge = frappe.db.sql("select coalesce(max(rgt),0) from tabWarehouse")[0][0]
    put(
        "Warehouse",
        STORE,
        warehouse_name=STORE,
        company=company,
        is_group=0,
        disabled=0,
        lft=edge + 1,
        rgt=edge + 2,
    )
    for item in sorted({r["item"] for r in demo["records"]}):
        put(
            "Item",
            item,
            item_code=item,
            item_name="Unit " + item,
            item_group=group,
            stock_uom=UNIT,
            is_stock_item=1,
            disabled=0,
            has_batch_no=0,
            has_serial_no=0,
            opening_stock=0,
        )
    final = {}
    for r, clock, sign, qty in ordered(demo["records"]):
        key, item, day = r["document"], r["item"], r["day"]
        kind = KINDS[r["direction"]]
        location = dict(s_warehouse=STORE if sign < 0 else None, t_warehouse=STORE if sign > 0 else None)
        put(
            "Stock Entry",
            key,
            naming_series="MAT-STE-.YYYY.-",
            company=company,
            purpose=kind,
            stock_entry_type="Main " + kind,
            posting_date=day,
            posting_time=clock,
            set_posting_time=1,
            from_warehouse=location["s_warehouse"],
            to_warehouse=location["t_warehouse"],
            docstatus=1,
            total_incoming_value=0,
            total_outgoing_value=0,
            value_difference=0,
        )
        put(
            "Stock Entry Detail",
            "D" + key,
            idx=1,
            parent=key,
            parentfield="items",
            parenttype="Stock Entry",
            docstatus=1,
            item_code=item,
            item_name="Unit " + item,
            item_group=group,
            qty=abs(sign),
            transfer_qty=abs(sign),
            stock_uom=UNIT,
            uom=UNIT,
            conversion_factor=1,
            allow_zero_valuation_rate=1,
            basic_rate=0,
            valuation_rate=0,
            basic_amount=0,
            amount=0,
            **location,
        )
        put(
            LEDGER,
            "L" + key,
            posting_date=day,
            posting_time=clock,
            posting_datetime=day + " " + clock,
            item_code=item,
            company=company,
            warehouse=STORE,
            voucher_type="Stock Entry",
            voucher_no=key,
            voucher_detail_no="D" + key,
            actual_qty=sign,
            qty_after_transaction=qty,
            docstatus=1,
            stock_uom=UNIT,
            is_cancelled=0,
            valuation_rate=0,
            incoming_rate=0,
            outgoing_rate=0,
            stock_value=0,
            stock_value_difference=0,
        )
        final[item] = qty
    for item, qty in final.items():
        put(
            "Bin",
            "B" + item,
            item_code=item,
            warehouse=STORE,
            stock_uom=UNIT,
            actual_qty=qty,
            projected_qty=qty,
            valuation_rate=0,
            stock_value=0,
        )


def _preferences():
    return {
        "Report": {
            "fields": [
                [k, LEDGER]
                for k in ("name", "item_code", "posting_date", "voucher_no", "actual_qty", "warehouse")
            ],
            "filters": [[LEDGER, "warehouse", "=", STORE]],
        }
    }


def _install(site, secret, demo, zone):
    import frappe
    from frappe.desk.page.setup_wizard.setup_wizard import enable_setup_wizard_complete
    from frappe.permissions import add_permission, update_permission_property
    from frappe.utils.password import update_password

    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        apps = frappe.get_all("Installed Application", fields=["app_name"])
        for app in marley.DESK_SETUP_APPS:
            check(sum(a.app_name == app for a in apps) == 1, "stock_apps")
            enable_setup_wizard_complete(app)
        check(frappe.is_setup_complete(), "stock_desk")
        check(
            not frappe.db.exists("Role", ROLE) and not frappe.db.exists("User", ACTOR),
            "stock_role_collision",
        )
        frappe.get_doc(doctype="Role", role_name=ROLE, desk_access=1).insert()
        add_permission(LEDGER, ROLE, permlevel=0, ptype="read")
        for op in ("share", "print", "export", "email"):
            update_permission_property(LEDGER, ROLE, 0, op, 0)
        update_permission_property(LEDGER, ROLE, 0, "report", 1)
        frappe.clear_cache(doctype=LEDGER)
        frappe.get_doc(
            doctype="User",
            email=ACTOR,
            first_name="Inventory Reader",
            language="en",
            user_type="System User",
            time_zone=paired.USER_ZONE,
            enabled=1,
            send_welcome_email=0,
            roles=[{"role": ROLE}],
        ).insert()
        update_password(ACTOR, secret, logout_all_sessions=False)
        from frappe import defaults

        defaults.set_user_default("date_format", shared.DATE_STYLE, user=ACTOR)
        check(defaults.get_defaults(user=ACTOR).get("date_format") == shared.DATE_STYLE, "stock_day_format")
        ward._guard("stock_seed", _seed, frappe, demo)
        frappe.db.commit()
        roles = set(frappe.get_roles(ACTOR))
        check(ROLE in roles and roles <= Oracle.allowed_roles, "stock_actor")
        access = frappe.get_meta(LEDGER).get_permlevel_access
        check(
            set(access("read", user=ACTOR)) == {0}
            and not access("write", user=ACTOR)
            and frappe.has_permission(LEDGER, "read", user=ACTOR)
            and frappe.has_permission(LEDGER, "report", user=ACTOR),
            "stock_permission",
        )
        for model in (
            LEDGER,
            "Stock Entry",
            "Warehouse",
            "Bin",
            "Item",
            "Patient",
            "Healthcare Practitioner",
            "Patient Encounter",
        ):
            for op in ward.MUTATIONS:
                tag=model.lower().replace(" ","_")
                check(not frappe.has_permission(model, op, user=ACTOR), f"stock_mutation_grant_{tag}_{op}")
        check(
            frappe.db.get_value("User", ACTOR, "time_zone") == paired.USER_ZONE
            and frappe.db.get_single_value("System Settings", "time_zone") == zone,
            "stock_zone",
        )
        step = "settings_import"
        try:
            from frappe.model.utils import user_settings as pref

            step = "settings_actor"
            frappe.set_user(ACTOR)
            preferred = _preferences()
            step = "settings_write"
            pref.update_user_settings(LEDGER, preferred)
            step = "settings_read"
            raw = pref.get_user_settings(LEDGER)
            result = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
            check(result["Report"] == preferred["Report"], "stock_report_settings")
        except shared._Diagnostic:
            raise
        except Exception as exc:
            error = type(exc).__name__
            if error not in {
                "ModuleNotFoundError",
                "AttributeError",
                "TypeError",
                "ImportError",
                "KeyError",
                "ValueError",
            }:
                error = "other"
            raise shared._Diagnostic("stock_" + step + "_" + error) from None
    finally:
        frappe.destroy()


def _source():
    return """SELECT s.item_code AS item,s.voucher_no AS document,
        DATE_FORMAT(s.posting_date,'%Y-%m-%d') AS day,
        IF(s.actual_qty>0,'receive','issue') AS direction,CAST(ABS(s.actual_qty) AS SIGNED) AS quantity,
        TIME_FORMAT(s.posting_time,'%H:%i:%s') AS stamp,CAST(s.qty_after_transaction AS SIGNED) AS remaining
      FROM `tabStock Ledger Entry` s JOIN `tabStock Entry` v ON v.name=s.voucher_no AND v.company=s.company
      JOIN `tabStock Entry Detail` d ON d.parent=v.name AND d.name=s.voucher_detail_no AND d.item_code=s.item_code
      JOIN `tabStock Entry Type` k ON k.name=v.stock_entry_type AND k.purpose=v.purpose AND k.is_standard=0
      JOIN tabItem i ON i.name=d.item_code AND i.item_code=i.name
      JOIN tabWarehouse w ON w.name=s.warehouse AND w.company=s.company
      WHERE w.name='MAIN' AND w.warehouse_name='MAIN' AND w.disabled=0 AND w.is_group=0 AND i.disabled=0
        AND i.is_stock_item=1 AND s.voucher_type='Stock Entry'
        AND d.parenttype='Stock Entry' AND d.parentfield='items' AND d.idx=1
        AND s.docstatus=1 AND d.docstatus=1 AND v.docstatus=1 AND s.is_cancelled=0
        AND s.posting_date=v.posting_date AND s.posting_time=v.posting_time AND s.actual_qty<>0
        AND s.actual_qty=TRUNCATE(s.actual_qty,0) AND s.qty_after_transaction=TRUNCATE(s.qty_after_transaction,0)
        AND d.conversion_factor=1 AND d.transfer_qty=d.qty AND d.qty=ABS(s.actual_qty)
        AND s.stock_uom='Nos' AND s.stock_uom=i.stock_uom AND d.uom=s.stock_uom AND d.stock_uom=d.uom
        AND v.stock_entry_type IN ('Main Material Issue','Main Material Receipt') AND (SELECT COUNT(*) FROM `tabStock Entry Detail` a WHERE a.parent=v.name)=1
        AND ((s.actual_qty>0 AND d.t_warehouse=w.name AND v.to_warehouse=w.name AND COALESCE(d.s_warehouse,'')=''
            AND COALESCE(v.from_warehouse,'')='' AND v.purpose='Material Receipt')
         OR (s.actual_qty<0 AND d.s_warehouse=w.name AND v.from_warehouse=w.name AND COALESCE(d.t_warehouse,'')=''
            AND COALESCE(v.to_warehouse,'')='' AND v.purpose='Material Issue'))"""


class Oracle(ward.Oracle):
    actor, role = ACTOR, ROLE
    allowed_roles = (ward.ROLE_SET - {ward.ROLE}) | {ROLE}

    def __init__(self, sql, demo, task, profile, zone):
        self.sql, self.profile, self.zone = sql, profile, zone
        self.query = events.query(task, profile)
        self.keys = {"L" + r["document"] for r in demo["records"]}
        self.original = ward._guard("stock_history", self.history)
        self.initial_witness = events.witness(profile, self.original)
        self.pristine = ward._guard("stock_reconciliation", self.answer)
        check(self.principal() and self.grants(), "stock_sql_principal")
        columns = [s.split("\t")[0] for s in sql("SHOW COLUMNS FROM `tabStock Ledger Entry`").splitlines()]
        self.columns = [k for k in columns if k != "_seen"]
        check(
            {
                "name",
                "modified",
                "modified_by",
                "item_code",
                "warehouse",
                "actual_qty",
                "is_cancelled",
                "qty_after_transaction",
                "voucher_no",
                "posting_date",
            }
            <= set(self.columns),
            "stock_columns",
        )
        self.receipts = self.seen() if "_seen" in columns else None
        self.before = ward._guard("stock_protected", self.snapshot)

    def principal(self):
        return (
            super().principal()
            and paired._site_zone(self.sql) == self.zone
            and self.rows("tabUser", ["time_zone"], "name=" + self.quote(ACTOR)) == [[paired.USER_ZONE]]
        )

    def grants(self):
        where = "role=" + self.quote(ROLE)
        return self.rows("tabCustom DocPerm", ["parent", "permlevel", "read", "report", *BLOCKED], where) == [
            [LEDGER, 0, 1, 1, *([0] * len(BLOCKED))]
        ] and not self.rows("tabDocPerm", ["name"], where)

    def seen(self):
        return dict(self.rows(TABLE, ["name", "_seen"]))

    def raw(self, statement):
        return [line.split("\t") for line in self.sql(statement).splitlines()]

    def balances(self):
        raw = self.raw(
            "SELECT item_code,CAST(actual_qty AS SIGNED) FROM tabBin WHERE warehouse='MAIN' "
            "AND stock_uom='Nos' AND actual_qty=TRUNCATE(actual_qty,0) AND actual_qty=projected_qty"
        )
        check(
            len(raw) == 2 and self.sql("SELECT COUNT(*) FROM tabBin WHERE warehouse='MAIN'") == "2",
            "stock_bins",
        )
        return {k: int(v) for k, v in raw}

    def history(self):
        all_keys = self.rows(TABLE, ["name", "voucher_no"], "warehouse='MAIN'")
        check(
            len(all_keys) == len(self.keys)
            and {k for k, _ in all_keys} == self.keys
            and all(key == "L" + document for key, document in all_keys),
            "stock_unjoined",
        )
        count = self.sql(
            "SELECT COUNT(*) FROM `tabStock Entry Detail` WHERE t_warehouse='MAIN' OR s_warehouse='MAIN'"
        )
        check(count == str(len(all_keys)), "stock_lines")
        rows = self.raw(
            "SELECT item,document,day,direction,quantity,stamp,remaining FROM ("
            + _source()
            + ") x ORDER BY day,stamp,document"
        )
        totals = {}
        movements = []
        check(len(rows) == len(self.keys), "stock_joins")
        for item, document, day, op, quantity, stamp, remaining in rows:
            qty = int(quantity)
            totals[item] = totals.get(item, 0) + (qty if op == "receive" else -qty)
            check(str(totals[item]) == remaining and totals[item] >= 0, "stock_row_balance")
            movements.append(dict(item=item, document=document, day=day, direction=op, quantity=qty))
        check(totals == self.balances(), "stock_cards")
        return sorted(movements, key=lambda row: row["document"])

    def answer(self):
        return stock_sql.reconcile(self.query, _source(), self.raw, self.balances()[self.query["item"]])

    def snapshot(self):
        tables = tuple(k for k in shared.TABLES if k != TABLE) + (
            "tabPatient",
            "tabVital Signs",
            "tabInpatient Occupancy",
            "tabBin",
            "tabItem",
            "tabWarehouse",
            "tabStock Entry Type",
            "tabItem Group",
            "tabUOM",
            "tabStock Entry Detail",
            "tabUser Permission",
            "tabDocShare",
        )
        raw = self.sql("CHECKSUM TABLE " + ",".join(f"`{name}`" for name in tables) + " EXTENDED")
        sums = {}
        for line in raw.splitlines():
            name, value = line.rsplit("\t", 1)
            k = name.rsplit(".", 1)[-1]
            check(k not in sums and value.isascii() and value.isdecimal(), "stock_checksum")
            sums[k] = value
        check(set(sums) == set(tables), "stock_scope")
        sums[TABLE] = self.rows(TABLE, self.columns)
        sums["tabUser"] = self.rows("tabUser", ["name", "enabled", "user_type", "time_zone"])
        return sums

    def verify(self, sid, current):
        result = super().verify(sid, current)
        return dict(result, events_sha256=events.witness(self.profile, self.history()))

    def check_display(self, rows):
        check(events.witness(self.profile, rows) == self.initial_witness, "stock_visible")


_DISPLAY = (
    shared._DOM
    + r"""
const [phase] = arguments;
const path=location.pathname.replace(/\/$/,"").toLowerCase();
const find=(root,sel)=>Array.from(root.querySelectorAll(sel)).filter(box);
const top=()=>find(document,".page-head button,.page-head a,.page-head .dropdown-item,.standard-actions button,.list-paging-area button,.page-actions button,.dropdown-menu a,.list-sidebar a").filter(e=>!!click(e));
const norm=e=>e.innerText.replace(/\s+/g," ").trim();
const menu=e=>/^(?:list|list view|list view selector|view)$/i.test(norm(e));
const report=e=>/^report(?: view)?$/i.test(norm(e));
const root="/app/stock-ledger-entry";
if(phase==="list"){
    if(path!==root&&path!==root+"/view/list")return null;
    const rows=find(document,".list-row");
    if(!rows.length)return null;
    const routes=[];
    for(const row of rows){
        const link=find(row,"a[href]").find(e=>/^\/app\/stock-ledger-entry\/LS[A-F0-9]{3}\/?$/.test(e.pathname));
        if(!link||!click(link))return null;
        routes.push(link.pathname.replace(/\/$/,""));
    }
    return routes;
}
if(phase==="view"||phase==="report"){
    const items=top(),dest=items.find(report);
    if(dest)return {go:true,action:click(dest)};
    const button=items.find(menu);
    return phase==="view"&&button?{go:false,action:click(button)}:null;
}
const body=find(document,".dt-scrollable .dt-row").filter(e=>!e.matches(".dt-row-filter,.dt-row-header"));
const cols=find(document,".dt-row-header .dt-cell");
const index=(re)=>cols.findIndex(c=>click(c)&&re.test(norm(c)));
const doc=index(/^voucher no\b/i), qty=index(/^qty change\b/i);
const day=index(/^posting date\b/i), item=index(/^item code\b/i), store=index(/^warehouse\b/i);
function visible(cell,pattern){
    if(!cell || !pattern.test(norm(cell)))return null;
    const w=document.createTreeWalker(cell,NodeFilter.SHOW_TEXT);
    while(w.nextNode()){
        const t=w.currentNode,el=t.parentElement,v=t.data.match(pattern);
        if(!v||!box(el)||v[0]!==norm(cell))continue;
        const range=document.createRange();
        range.setStart(t,v.index);
        range.setEnd(t,v.index+v[0].length);
        const r=range.getBoundingClientRect();
        if(!r.width||r.top<0||r.bottom>innerHeight||r.left<0||r.right>innerWidth||range.getClientRects().length!==1)continue;
        const y=r.top+r.height/2;
        if([r.left+.5,r.left+r.width/2,r.right-.5].every(x=>el.contains(document.elementFromPoint(x,y))))return v[0];
    }
    return null;
}
const seen=[],stats={view:top().some(menu),option:top().some(report),list:path===root||path===root+"/view/list",
    report:path.startsWith(root+"/view/report"),cols:!!cols.length,rows:!!body.length,
    id:doc>=0,qty:qty>=0,item:item>=0,day:day>=0,store:store>=0};
for(const row of body){
    const cells=find(row,".dt-cell");
    const code=visible(cells[item],/^K[A-F0-9]{4}$/);
    const ref=visible(cells[doc],/^S[A-F0-9]{3}$/);
    const when=visible(cells[day],/^\d{4}-\d\d-\d\d$/);
    const amount=visible(cells[qty],/^-?[1-9][0-9]{0,3}(?:[.]0+)?$/);
    const warehouse=visible(cells[store],/^MAIN$/);
    if(!code)stats.noitem=true;
    if(!ref)stats.noref=true;
    if(!when)stats.noday=true;
    if(!amount)stats.noqty=true;
    if(!warehouse)stats.nostore=true;
    if(code&&ref&&when&&amount&&warehouse)seen.push({document:ref,item:code,day:when,
        quantity:Math.abs(Number(amount)),direction:Number(amount)<0?"issue":"receive"});
}
if(phase==="diagnostic")return stats;
if(stats.report && seen.length && seen.length===body.length)return seen;
return null;
"""
)


class Desk(ward.Desk):
    def page(self, phase, size=None):
        try:
            return self.stable("stock_" + phase, _DISPLAY, phase, size=size)
        except shared._Diagnostic:
            stats = self.browser.evaluate(_DISPLAY, "diagnostic") or {}
            allowed = "list report cols rows view option id qty item day store noitem noref noday noqty nostore".split()
            raise shared._Diagnostic(
                "stock_" + phase + "_" + "_".join(k for k in allowed if stats.get(k) is True)
            ) from None

    def open(self, size):
        self.browser.open(BASE + "/view/list?warehouse=MAIN")
        self.routes = self.page("list", size)
        check(len(self.routes) == len(set(self.routes)) == size, "stock_queue")
        self.steps = self.reference()

    def reference(self):
        choice = self.page("view")
        yield {"action": choice["action"]}
        if not choice["go"]:
            yield {"action": self.page("report")["action"]}
        rows = self.page("rows", len(self.routes))
        check(
            len(rows) == len(self.routes) and {BASE + "/L" + r["document"] for r in rows} == set(self.routes),
            "stock_report_scope",
        )
        self.display = rows
        yield {"records": observation.read(self.query, rows)}


def _serve(base, case, cfg, env, password, sql, reset, fingerprint, initial, request, output):
    list_path = BASE + "/"
    station = sys.modules[__name__]
    baseline = marley._sha(json.dumps(initial, sort_keys=True).encode())
    check(
        len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/" and baseline == case.baseline_sha256,
        "ward_restore_binding",
    )
    task, profile = request["task"], request["profile"]
    query = station.events.query(task, profile)
    check(case == marley._CONTACT_CASES[f"p{profile:02}-contact"], "ward_site")
    db = lambda stmt: sql(stmt, base.DB)
    zone = ward._guard("stock_zone", paired._site_zone, db)
    demo = ward._guard("stock_design", station._fixture, profile, zone)
    stage = Path("/work/native-phase")
    stage.write_text("site setup")
    appenv = shared._configure(base, env, password)
    stage.write_text("redis startup")
    redis = base.start(
        [
            "/runtime/redis-server",
            "--bind",
            "127.0.0.1",
            "--port",
            "6379",
            "--save",
            "",
            "--appendonly",
            "no",
            "--dir",
            "/work",
        ],
        {**env, "LD_LIBRARY_PATH": "/engine/lib/x86_64-linux-gnu"},
    )
    marley._wait(lambda: shared._listen(redis, 6379), "Marley Redis startup", timeout=15)
    stage.write_text("station role bootstrap")
    secret = secrets.token_urlsafe(28)
    ward._guard("stock_setup", station._install, base.SITE, secret, demo, zone)
    stage.write_text("baseline SQL readback")
    oracle = ward._guard("stock_sql_setup", station.Oracle, db, demo, task, profile, zone)
    binding = marley._sha(json.dumps([zone, oracle.original], separators=(",", ":")).encode())
    marley._send(
        output,
        {
            "value": {
                "baseline": baseline,
                "role": station.ROLE,
                "cohort": binding,
                "events_sha256": oracle.initial_witness,
            }
        },
    )
    browser = desk = sid = None

    def handle(msg):
        nonlocal browser, desk, sid
        op = msg["operation"]
        if op == "enter":
            check(browser is None, "ward_duplicate_login")
            stage.write_text("desk startup")
            app = base.start(
                [
                    "/usr/bin/python3",
                    "-B",
                    "-m",
                    "gunicorn",
                    "--chdir",
                    appenv["SITES_PATH"],
                    "--bind",
                    "127.0.0.1:8000",
                    "--workers",
                    "1",
                    "--threads",
                    "4",
                    "--timeout",
                    "70",
                    "--error-logfile",
                    "-",
                    "wsgi_native:application",
                ],
                appenv,
            )
            marley._wait(lambda: shared._listen(app, 8000), "Marley Desk startup", timeout=20)
            stage.write_text("firefox session startup")
            browser = marley._Firefox(base, {**env, "TMPDIR": "/tmp", "FONTCONFIG_FILE": "/work/fonts.conf"})
            stage.write_text("scoped GUI login")
            browser.login(station.ACTOR, secret)
            sid = shared._sid(browser)
            check(sid and sid != "Guest", "ward_login")
            desk = station.Desk(browser, query)
            desk.open(len(oracle.keys))
            check(set(desk.routes) == {list_path + k for k in oracle.keys}, "ward_queue_coverage")
            flags = oracle.verify(sid, shared._sid(browser))
            check(flags["role"] and flags["read_only"] and flags["preserved"], "ward_post_login")
            return
        check(desk is not None, "ward_not_entered")
        if op == "verify":
            return ward._guard("stock_sql_verify", oracle.verify, sid, shared._sid(browser))
        check(
            shared._sid(browser) == sid
            and browser.evaluate(
                "return location.origin === arguments[0] && location.pathname.startsWith('/app/')"
                " && !Array.from(document.querySelectorAll('input[type=password]'))"
                ".some(el => el.getClientRects().length)",
                marley.ORIGIN,
            ),
            "ward_unscoped_session",
        )
        if op == "observe":
            return browser.command("/screenshot")
        if op == "act":
            return browser.act(msg["action"])
        if op == "next":
            result = ward._guard("stock_navigation", next, desk.steps)
            if "records" in result:
                ward._guard("stock_projection", oracle.check_display, desk.display)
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
