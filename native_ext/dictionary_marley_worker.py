"""Read-only template and units review in a disposable Marley site.

The navigator only receives the public query, the browser and the size of
the mixed list. SQL proves the complete configuration again after the run.
"""

from __future__ import annotations

import json
import re
import sys
from urllib.parse import urlencode

if __package__:
    from . import dictionary_events as events
    from . import paired_marley_worker as paired
else:
    import dictionary_events as events
    import paired_marley_worker as paired

ward, shared, marley, check = paired.ward, paired.shared, paired.marley, paired.check
ROLE = "Benchmark Directory Reader"
ACTOR = "directory-reader@example.invalid"
TEMPLATE = "Lab Test Template"
UNIT = "Lab Test UOM"
SAMPLE = "Lab Test Sample"
READ = (TEMPLATE, UNIT)
BASE = "/app/lab-test-template"
GLOSSARY = "/app/lab-test-uom"
READ_ONLY = (*ward.MUTATIONS, "export", "print", "email", "report")
FIELDS = (
    "name",
    "lab_test_name",
    "lab_test_code",
    "lab_test_group",
    "disabled",
    "lab_test_template_type",
    "lab_test_uom",
    "lab_test_normal_range",
    "department",
    "sample",
    "sample_uom",
    "docstatus",
    "link_existing_item",
    "is_billable",
)


def _fixture(profile, zone):
    return dict(records=events.events(profile), units=events.units(profile), series=events.prefix(profile))


def _seed(frappe, demo):
    groups = frappe.get_all("Item Group", fields=["name"], order_by="name asc", limit_page_length=1)
    check(groups and groups[0]["name"] == "All Item Groups", "dictionary_item_group")

    def put(model, key, **data):
        check(not frappe.db.exists(model, key), "dictionary_collision")
        frappe.get_doc(dict(doctype=model, name=key, **data)).db_insert()

    for x in demo["units"]:
        put(UNIT, x["unit"], lab_test_uom=x["unit"], uom_description=x["label"])
    (volume,) = [u["unit"] for u in demo["units"] if u["label"].endswith("-Volume")]
    specimen = demo["series"] + "-Sample"
    dept = demo["series"] + "-Lab"
    put(SAMPLE, specimen, sample=specimen, sample_uom=volume)
    put("Medical Department", dept, department=dept)
    for row in demo["records"]:
        put(
            TEMPLATE,
            row["entry"],
            lab_test_name=row["entry"],
            lab_test_code=row["code"],
            department=dept,
            disabled=int(not row["enabled"]),
            lab_test_group=groups[0]["name"],
            lab_test_template_type="Single",
            docstatus=0,
            lab_test_uom=row["unit"],
            sample=specimen,
            sample_uom=volume,
            lab_test_normal_range=row["reference"],
            link_existing_item=0,
            is_billable=0,
        )


def _check_role(frappe):
    # Only fixed slot names and operation names may appear in the operator receipt.
    for tag, model in (
        ("template", TEMPLATE),
        ("unit", UNIT),
        ("sample", SAMPLE),
        ("lab", "Lab Test"),
        ("patient", "Patient"),
        ("encounter", "Patient Encounter"),
        ("dept", "Medical Department"),
        ("group", "Item Group"),
    ):
        for op in ward.MUTATIONS:
            check(not frappe.has_permission(model, op, user=ACTOR), f"dictionary_mutation_grant_{tag}_{op}")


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
            check(sum(a.app_name == app for a in apps) == 1, "dictionary_apps")
            enable_setup_wizard_complete(app)
        check(frappe.is_setup_complete(), "dictionary_desk")
        check(
            not frappe.db.exists("Role", ROLE) and not frappe.db.exists("User", ACTOR),
            "dictionary_role_collision",
        )
        frappe.get_doc(doctype="Role", role_name=ROLE, desk_access=1).insert()
        for model in READ:
            add_permission(model, ROLE, permlevel=0, ptype="read")
            for op in ("share", "print", "export", "email", "report"):
                update_permission_property(model, ROLE, 0, op, 0)
            frappe.clear_cache(doctype=model)
        frappe.get_doc(
            doctype="User",
            email=ACTOR,
            first_name="Directory Reviewer",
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
        check(
            defaults.get_defaults(user=ACTOR).get("date_format") == shared.DATE_STYLE, "dictionary_day_format"
        )
        ward._guard("dictionary_seed", _seed, frappe, demo)
        frappe.db.commit()
        roles = set(frappe.get_roles(ACTOR))
        check(ROLE in roles and roles <= Oracle.allowed_roles, "dictionary_actor")
        for model in READ:
            access = frappe.get_meta(model).get_permlevel_access
            check(
                set(access("read", user=ACTOR)) == {0}
                and not access("write", user=ACTOR)
                and frappe.has_permission(model, "read", user=ACTOR),
                "dictionary_permission",
            )
        _check_role(frappe)
        check(
            frappe.db.get_value("User", ACTOR, "time_zone") == paired.USER_ZONE
            and frappe.db.get_single_value("System Settings", "time_zone") == zone,
            "dictionary_zone",
        )
    finally:
        frappe.destroy()


def _records(q, rows):
    result = []
    for row in rows:
        if row["lab_test_name"] not in q["entries"]:
            continue
        item = dict(entry=row["lab_test_name"], code=row["lab_test_code"])
        if q["kind"] == "directory":
            item.update(
                group=row["lab_test_group"],
                format=row["lab_test_template_type"],
                enabled=row["disabled"] == 0,
            )
        elif q["kind"] == "rules":
            item.update(field="result", reference=row["lab_test_normal_range"])
        elif q["kind"] == "units":
            item.update(unit=row["lab_test_uom"], label=row["uom_description"])
        else:
            raise shared._Diagnostic("dictionary_kind")
        result.append(item)
    check(sorted(x["entry"] for x in result) == q["entries"], "dictionary_coverage")
    return dict(items=result)


class Oracle(ward.Oracle):
    actor, role = ACTOR, ROLE
    allowed_roles = (ward.ROLE_SET - {ward.ROLE}) | {ROLE}

    def __init__(self, sql, demo, task, profile, zone):
        self.sql, self.zone, self.profile = sql, zone, profile
        self.keys = {r["entry"] for r in demo["records"]}
        self.codes = {r["code"] for r in demo["records"]}
        self.units = {r["unit"] for r in demo["units"]}
        self.series = demo["series"]
        self.query = events.query(task, profile)
        self.original = self.history()
        self.initial_witness = self._witness(self.original)
        self.pristine = self.answer()
        check(self.principal() and self.grants(), "dictionary_sql_role")
        self.columns = {}
        self.tracked = set()
        for model in READ:
            columns = [k.split("\t")[0] for k in sql(f"SHOW COLUMNS FROM `tab{model}`").splitlines()]
            required = FIELDS if model == TEMPLATE else ("name", "lab_test_uom", "uom_description")
            check(set(required) | {"modified", "modified_by"} <= set(columns), "dictionary_columns")
            self.columns[model] = [k for k in columns if k != "_seen"]
            if "_seen" in columns:
                self.tracked.add(model)
        self.receipts = self.seen()
        self.before = self.snapshot()

    def principal(self):
        return (
            super().principal()
            and paired._site_zone(self.sql) == self.zone
            and self.rows("tabUser", ["time_zone"], "name=" + self.quote(ACTOR)) == [[paired.USER_ZONE]]
        )

    def grants(self):
        where = "role=" + self.quote(ROLE)
        grants = self.rows("tabCustom DocPerm", ["parent", "permlevel", "read", *READ_ONLY], where)
        return sorted(grants) == sorted([m, 0, 1, *([0] * len(READ_ONLY))] for m in READ) and not self.rows(
            "tabDocPerm", ["name"], where
        )

    def seen(self):
        return {
            (model, k): value
            for model in self.tracked
            for k, value in self.rows("tab" + model, ["name", "_seen"])
        }

    def seen_ok(self):
        after = self.seen()
        if self.receipts.keys() != after.keys():
            return False
        for pair, value in after.items():
            before = self.receipts[pair]
            if before == value:
                continue
            model, key = pair
            if key not in (self.keys if model == TEMPLATE else self.units):
                return False
            if json.loads(before or "[]") != [] or json.loads(value or "[]") != [self.actor]:
                return False
        return True

    def history(self):
        keys = ",".join(self.quote(k) for k in sorted(self.units))
        codes = ",".join(self.quote(k) for k in sorted(self.codes))
        stem = self.quote(self.series + "-%")
        ext = self.rows(
            "tab" + UNIT,
            ["name", "lab_test_uom", "uom_description"],
            f"name IN ({keys}) OR lab_test_uom IN ({keys}) OR uom_description LIKE {stem}",
        )
        check(len(ext) == 3 and {k for k, u, s in ext if k == u} == self.units, "dictionary_units")
        labels = {k: s for k, u, s in ext}
        specimen = self.series + "-Sample"
        dept = self.series + "-Lab"
        (volume,) = [k for k, label in labels.items() if label == self.series + "-Volume"]
        check(
            self.rows("tab" + SAMPLE, ["name", "sample", "sample_uom"], "name=" + self.quote(specimen))
            == [[specimen, specimen, volume]]
            and self.rows("tabMedical Department", ["name", "department"], "name=" + self.quote(dept))
            == [[dept, dept]],
            "dictionary_material",
        )
        check(
            self.rows("tabItem Group", ["name"], "name='All Item Groups'") == [["All Item Groups"]],
            "dictionary_group",
        )
        rows = self.rows(
            "tab" + TEMPLATE,
            FIELDS,
            f"name LIKE {stem} OR lab_test_name LIKE {stem} OR lab_test_code IN ({codes}) OR "
            f"department={self.quote(dept)} OR sample={self.quote(specimen)}",
        )
        check(len(rows) == 4 and {r[0] for r in rows} == self.keys, "dictionary_sql_scope")
        templates = []
        for values in rows:
            obj = dict(zip(FIELDS, values, strict=True))
            check(
                obj["name"] == obj["lab_test_name"]
                and obj["lab_test_group"] == "All Item Groups"
                and obj["lab_test_template_type"] == "Single"
                and type(obj["disabled"]) is int
                and obj["disabled"] in (0, 1)
                and obj["link_existing_item"] == obj["is_billable"] == obj["docstatus"] == 0
                and obj["department"] == dept
                and obj["sample"] == specimen
                and obj["sample_uom"] == volume
                and obj["lab_test_uom"] in labels
                and obj["lab_test_uom"] != volume,
                "dictionary_metadata",
            )
            templates.append(dict(obj, uom_description=labels[obj["lab_test_uom"]]))
        return dict(records=templates, units=[dict(unit=k, label=s) for k, u, s in ext])

    def _witness(self, data):
        projection = [
            dict(
                entry=x["name"],
                code=x["lab_test_code"],
                enabled=x["disabled"] == 0,
                unit=x["lab_test_uom"],
                reference=x["lab_test_normal_range"],
            )
            for x in data["records"]
        ]
        return events.witness(self.profile, projection, data["units"])

    def answer(self):
        return _records(self.query, self.history()["records"])

    def snapshot(self):
        tables = (
            *shared.TABLES,
            "tabPatient",
            "tabVital Signs",
            "tabInpatient Occupancy",
            "tab" + SAMPLE,
            "tabItem Group",
            "tabLab Test",
        )
        raw = self.sql("CHECKSUM TABLE " + ",".join(f"`{k}`" for k in tables) + " EXTENDED")
        sums = {}
        for line in raw.splitlines():
            table, value = line.rsplit("\t", 1)
            k = table.rsplit(".", 1)[-1]
            check(k not in sums and value.isascii() and value.isdecimal(), "dictionary_checksum")
            sums[k] = value
        check(set(sums) == set(tables), "dictionary_protection")
        for model in READ:
            sums["tab" + model] = self.rows("tab" + model, self.columns[model])
        sums["tabUser"] = self.rows("tabUser", ["name", "enabled", "user_type", "time_zone"])
        return sums

    def verify(self, sid, current):
        result = super().verify(sid, current)
        return dict(result, events_sha256=self._witness(self.history()))

    def check_display(self, clocks):
        target = {
            r["name"]: r["lab_test_code"]
            for r in self.original["records"]
            if r["name"] in self.query["entries"]
        }
        check(clocks == target, "dictionary_display_identity")


_OVERLAY = 'if ([...document.querySelectorAll("#freeze, .modal-backdrop")].some(box)) return null;'
check(ward._DOM.strip().endswith(_OVERLAY), "dictionary_dialog_pin")
_VIEW = (
    ward._DOM.strip().removesuffix(_OVERLAY)
    + r"""
{
const [mode,path,key]=arguments;
const here=location.pathname.replace(/\/$/,"");
const all=(s,n=document)=>[...n.querySelectorAll(s)];
const list=/^\/app\/lab-test-template(?:\/view\/list)?$/;
const form=/^\/app\/lab-test-template\/DX[A-F0-9]{2}-[A-F0-9]{5}$/;
const units=/^\/app\/lab-test-uom(?:\/view\/list)?$/;
const unit=/^\/app\/lab-test-uom\/U[A-F0-9]{5}$/;
const entry=/\bDX[A-F0-9]{2}-[A-F0-9]{5}\b/;
const code=/\bC[A-F0-9]{5}\b/;
const uom=/\bU[A-F0-9]{5}\b/;
const label=/\bDX[A-F0-9]{2}-[A-Za-z]+\b/;
const modal=all(".modal,[role=dialog]").filter(box);
const frozen=all("#freeze,.modal-backdrop").some(box);
const rows=all(".list-row").filter(box);
const page=all(".form-layout").filter(box);
const data=k=>all('.form-layout [data-fieldname="'+k+'"]').filter(box);
const banner=()=>all(".page-head,.form-sidebar").filter(box);
const controls=e=>all("textarea,input,select,.control-value,.control-value a,.like-disabled-input,.static-area",e).filter(box);
const names={entry:"lab_test_name",code:"lab_test_code",flag:"disabled",group:"lab_test_group",
    format:"lab_test_template_type",unit:"lab_test_uom",unit_link:"lab_test_uom",reference:"lab_test_normal_range",label:"uom_description"};
const anchors=all("#navbar-breadcrumbs a[href], .breadcrumb a[href]").filter(e=>click(e));
const trim=p=>p.replace(/\/$/,"");
if(mode==="diagnostic"){
    const msg=modal.map(e=>e.innerText).join(" ");
    const scope=data(names[key]||"none");
    return {list:list.test(here),form:form.test(here),units:units.test(here),unit:unit.test(here),
        at:here===path,dialog:!!modal.length,denied:/permission|not permitted|denied/i.test(msg),
        frozen,rows:!!rows.length,four:rows.length===4,empty:all(".no-result,.msg-box").some(box),
        layout:!!page.length,crumb:!!anchors.length,tabs:all("[role=tab],.nav-tabs a").some(box),
        field:!!scope.length,control:scope.some(e=>controls(e).length),
        check:scope.some(e=>all("input[type=checkbox]",e).some(box)),
        link:scope.some(e=>all("a[href]",e).some(box)),
        clear:all(".clear-filters,.filter-x-button").some(e=>click(e))};
}
if(frozen || modal.length) return null;
if(mode==="list" || mode==="units"){
    const glossary=mode==="units";
    if(!(glossary?units:list).test(here)) return null;
    const valid=glossary?unit:form;
    const result=[];
    for(const r of rows){
        const links=all("a[href]",r).filter(a=>box(a)&&valid.test(trim(a.pathname)));
        const link=links.find(a=>click(a)) || links[0];
        if(!link || new Set(links.map(a=>trim(a.pathname))).size!==1){
            if(glossary) continue;
            return null;
        }
        const action=click(link) || move(link) || move(r);
        if(!action) return null;
        result.push({route:trim(link.pathname),name:token(r,glossary?uom:entry),
            code:token(r,glossary?label:code),action});
    }
    return result.length?result:null;
}
if(here!==path || !(form.test(here)||unit.test(here)) || !page.length) return null;
if(mode==="back"){
    const valid=unit.test(here)?units:list;
    return click(anchors.find(a=>valid.test(trim(a.pathname))));
}
if(mode==="tab"){
    const tabs=all('a[role=tab],.nav-tabs a,.form-tabs .nav-link,button[role=tab]').filter(e=>click(e)&&
        /^result format$/i.test(e.innerText.trim()));
    if(tabs.length===1) return click(tabs[0]);
    return null;
}
function inView(el){
    const r=box(el);
    if(!r||r.left<0||r.right>innerWidth||r.top<0||r.bottom>innerHeight) return false;
    if(el.clientWidth && el.scrollWidth>el.clientWidth+2) return false;
    let surface=el;
    while(surface&&getComputedStyle(surface).pointerEvents==="none") surface=surface.parentElement;
    return surface&&[.1,.5,.9].every(f=>{
        const at=document.elementFromPoint(r.left+f*r.width,r.top+r.height/2);
        return at&&(el.contains(at)||surface===at);
    });
}
function reposition(el){
    const bounds=box(el);
    return bounds && (bounds.top<0 || bounds.bottom>innerHeight)?move(el):null;
}
if(mode==="field"){
    const values=new Set();
    let action=null;
    const pattern={entry,code,unit:uom,label}[key];
    if(key==="entry"||key==="unit"&&unit.test(here)){
        for(const head of banner()){
            const t=token(head,pattern);
            if(t) values.add(t);
        }
    }
    for(const field of data(names[key])){
        if(key==="flag"){
            if(!token(field,/\bDisabled\b/i)) {action ||= reposition(field);continue;}
            for(const e of all("input[type=checkbox]",field)){
                if(!inView(e)||e.indeterminate) continue;
                const yes=e.classList.contains("disabled-selected");
                const no=e.classList.contains("disabled-deselected");
                if(yes&&no || no&&e.checked || (yes||no)&&!e.disabled) return {conflict:true};
                if(yes||no) values.add(!yes);
                else if(getComputedStyle(e).appearance!=="none") values.add(!e.checked);
            }
            action ||= reposition(field);
            continue;
        }
        for(const el of controls(field)){
            if(!inView(el) || el.matches("[type=checkbox],[type=hidden]")) continue;
            const raw=el.tagName==="SELECT"?el.selectedOptions[0]?.text||"":
                el.matches("input,textarea")?el.value:el.innerText;
            const text=raw.trim();
            if(pattern){
                if((text.match(pattern)||[])[0]===text && text) values.add(text);
            } else if(text) values.add(text);
            else if(key==="reference" && token(field,/\bNormal Range\b/i) &&
                    el.matches("textarea,.control-value,.like-disabled-input,.static-area") &&
                    !el.querySelector("input,textarea,select") && !el.textContent.trim()) values.add(null);
        }
        if(key==="unit_link"){
            for(const a of all("a[href]",field)){
                if(click(a)&&unit.test(trim(a.pathname))&&token(a,uom)) return {action:click(a),code:token(a,uom)};
            }
        }
        action ||= reposition(field);
    }
    if(values.size>1) return {conflict:true};
    if(values.size===1) return {value:[...values][0]};
    if(!action){
        for(const c of all('.form-layout [data-fieldname="'+names[key]+'"]')){
            const head=c.closest(".form-section")?.querySelector(".section-head.collapsed");
            if(head && click(head)) {action=click(head);break;}
        }
    }
    return action?{action}:null;
}
return null;
}
"""
)


class Desk(ward.Desk):
    def _probe(self, mode, path=None, key=None):
        try:
            return self.stable(key or mode, _VIEW, mode, path, key)
        except shared._Diagnostic:
            info = self.browser.evaluate(_VIEW, "diagnostic", path, key) or {}
            signals = (
                "list",
                "form",
                "units",
                "unit",
                "at",
                "dialog",
                "denied",
                "frozen",
                "rows",
                "four",
                "empty",
                "layout",
                "crumb",
                "tabs",
                "field",
                "control",
                "check",
                "link",
                "clear",
            )
            detail = "_".join(k for k in signals if info.get(k) is True)
            raise shared._Diagnostic("dictionary_" + (key or mode) + "_" + (detail or "unknown")) from None

    def open(self, size):
        prefix = self.query["entries"][0].split("-")[0]
        # The mixed list contains all four versions, with no status narrowing.
        self.browser.open(BASE + "/view/list?" + urlencode({"department": prefix + "-Lab"}))
        rows = self._probe("list")
        check(len(rows) == len({r["route"] for r in rows}) == size, "dictionary_list_size")
        self.routes = [r["route"] for r in rows]
        self.clocks = {}
        self.steps = self.reference()

    def _read(self, path, key):
        for _ in range(6):
            found = self._probe("field", path, key)
            if "value" in found:
                return found["value"]
            check("action" in found, "dictionary_conflict_" + key)
            yield dict(action=found["action"])
        raise shared._Diagnostic("dictionary_position_" + key)

    def _select(self, name, *, glossary=False):
        for _ in range(6):
            rows = self._probe("units" if glossary else "list")
            if not glossary:
                check(sorted(x["route"] for x in rows) == sorted(self.routes), "dictionary_queue_change")
            choices = [x for x in rows if x["name"] == name]
            check(len(choices) == 1, "dictionary_visible_unit" if glossary else "dictionary_visible_entry")
            choice = choices[0]
            check(choice["route"] == (GLOSSARY if glossary else BASE) + "/" + name, "dictionary_target")
            yield dict(action=choice["action"])
            if choice["action"]["type"] == "click":
                return choice
        raise shared._Diagnostic("dictionary_selection")

    def _unit(self, path, key):
        code = yield from self._read(path, "unit")
        check(code == key and GLOSSARY + "/" + code == path, "dictionary_unit_link")
        value = yield from self._read(path, "label")
        check(re.fullmatch(r"DX[A-F0-9]{2}-[A-Za-z]+", value), "dictionary_unit_label")
        return value

    def reference(self):
        items = []
        names = self.query["entries"]
        kind = self.query["kind"]
        for i, name in enumerate(names):
            row = yield from self._select(name)
            path = row["route"]
            entry = yield from self._read(path, "entry")
            check(entry == name, "dictionary_visible_match")
            code = row.get("code") or (yield from self._read(path, "code"))
            self.clocks[entry] = code
            item = dict(entry=entry, code=code)
            if kind == "directory":
                item["group"] = yield from self._read(path, "group")
                item["enabled"] = yield from self._read(path, "flag")
            yield dict(action=self._probe("tab", path))
            display = yield from self._read(path, "format")
            check(display == "Single", "dictionary_template_type")
            if kind == "directory":
                item["format"] = display
            elif kind == "rules":
                item["field"] = "result"
                item["reference"] = yield from self._read(path, "reference")
            elif kind == "units":
                item["unit"] = yield from self._read(path, "unit")
            else:
                raise shared._Diagnostic("dictionary_kind")
            items.append(item)
            if i + 1 < len(names):
                yield dict(action=self._probe("back", path))
        if kind == "units":
            # The link must be on the result tab, never the sample tab.
            link = self._probe("field", path, "unit_link")
            check(link.get("code") == items[-1]["unit"] and "action" in link, "dictionary_visible_link")
            yield dict(action=link["action"])
            path = GLOSSARY + "/" + link["code"]
            items[-1]["label"] = yield from self._unit(path, link["code"])
            yield dict(action=self._probe("back", path))
            for row in items[:-1]:
                unit = yield from self._select(row["unit"], glossary=True)
                row["label"] = yield from self._unit(unit["route"], row["unit"])
        yield dict(records=dict(items=items))


def _entry(*args):
    try:
        paired._serve(*args, station=sys.modules[__name__], list_path=BASE + "/")
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    marley._run_native = _entry
    marley._worker()
