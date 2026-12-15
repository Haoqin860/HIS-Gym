"""Read the native unit directory and institution roster without service calls from the policy."""

import re
import sys

if __package__:
    from . import bedcheck_events as events
    from . import bedcheck_observation as visible
    from . import paired_marley_worker as paired
else:
    import bedcheck_events as events
    import bedcheck_observation as visible
    import paired_marley_worker as paired

ward, shared, marley, check = paired.ward, paired.shared, paired.marley, paired.check
ROLE, ACTOR = ward.ROLE, ward.ACTOR


def _fixture(profile, zone):
    return dict(
        paired._fixture(profile, zone),
        extra=(events.query(events.BEDS, profile)["ward"], events.extra(profile)),
    )


def _install(site, secret, demo, zone):
    import frappe

    paired._install(site, secret, demo, zone)
    frappe.init(site=site, sites_path="/work/bench/sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        area, key = demo["extra"]
        name = area + " " + key
        company = frappe.db.get_value(ward.BED, area, "company")
        check(company and not frappe.db.exists(ward.BED, name), "bedcheck_unused")
        frappe.get_doc(
            dict(
                doctype=ward.BED,
                name=name,
                healthcare_service_unit_name=name,
                company=company,
                parent_healthcare_service_unit=area,
                inpatient_occupancy=1,
                is_group=0,
                occupancy_status="Vacant",
            )
        ).db_insert()
        frappe.db.commit()
    finally:
        frappe.destroy()


def _validate(profile, rows, register, units):
    area = events.query(events.BEDS, profile)["ward"]
    check(register["ward"] == area, "bedcheck_public")
    directory = []
    result = []
    for name, label, parent, flag, enabled, group, same_company, stay, patient in units:
        check(
            name == label
            and re.fullmatch(area + " BD[A-F0-9]{6}", name)
            and parent == area
            and enabled == 1
            and group == 0
            and same_company == 1
            and flag in ("Vacant", "Occupied")
            and (flag == "Occupied") == bool(stay) == bool(patient),
            "bedcheck_unit",
        )
        _, bed = name.split(" ")
        directory.append(dict(bed=bed, occupied=flag == "Occupied"))
        result.append(dict(directory[-1], patient=patient, stay=stay))
    actual = {r["bed"]: (r["stay"], r["patient"]) for r in rows if r["occupied"] and r["ward"] == area}
    check(actual == {r["bed"]: (r["stay"], r["patient"]) for r in result if r["stay"]}, "bedcheck_sql_links")
    links = [dict(stay=r["stay"], patient=r["patient"]) for r in result if r["stay"]]
    check(sorted(links, key=lambda x: x["stay"]) == register["entries"], "bedcheck_covered")
    witness = events.witness(profile, dict(stays=rows, beds=directory))
    return witness, dict(ward=area, beds=sorted(result, key=lambda r: r["bed"]), anomalies=[])


class Oracle(paired.Oracle):
    def __init__(self, sql, demo, task, profile, zone):
        self.profile, self.zone = profile, zone
        self.public = events.query(task, profile)
        ward.Oracle.__init__(self, sql, demo, paired._site_query(self.public, zone))
        self.initial_witness, self.initial_beds = self.directory(self.pristine)

    def directory(self, register):
        t = self.quote(self.query["asof"])
        area = self.quote(self.query["ward"])
        # Start with the entire ward, including beds without any movement.
        units = self.fetch(f"""SELECT HEX(JSON_ARRAY(b.name,b.healthcare_service_unit_name,
          b.parent_healthcare_service_unit,b.occupancy_status,b.inpatient_occupancy,b.is_group,
          IF(w.company=b.company AND w.is_group=1,1,0),r.name,r.patient))
          FROM `tabHealthcare Service Unit` b
          LEFT JOIN `tabHealthcare Service Unit` w ON w.name=b.parent_healthcare_service_unit
          LEFT JOIN `tabInpatient Occupancy` m ON m.service_unit=b.name AND m.check_in<={t}
             AND (m.check_out>{t} OR m.check_out IS NULL) AND m.`left`=0
          LEFT JOIN `tabInpatient Record` r ON r.name=m.parent AND r.status='Admitted'
             AND r.admitted_datetime<={t} AND m.parenttype='Inpatient Record' AND m.parentfield='inpatient_occupancies'
          WHERE b.parent_healthcare_service_unit={area} ORDER BY b.name""")
        return _validate(self.profile, self.observed(), register, units)

    def verify(self, sid, current):
        flags = ward.Oracle.verify(self, sid, current)
        seal, records = self.directory(flags["records"])
        check(seal == self.initial_witness and records == self.initial_beds, "bedcheck_drift")
        return dict(flags, records=records, events_sha256=seal)


def _pixel_edges(js):
    # Test both ends on whole device pixels inside the text. Fractional range
    # boundaries can round an otherwise visible final glyph into its neighbour.
    needle = "[r.left+1,r.right-1]"
    check(js.count(needle) == 1, "bedcheck_range")
    return js.replace(needle, "[Math.ceil(r.left+1),Math.floor(r.right-1)]")


# The full visible service unit label includes the parent and the bed code.
_FORM = paired._FORM.replace(r"unit = /\bW[A-F0-9]{6}\b/", r"unit = /\bW[A-F0-9]{6}\s+BD[A-F0-9]{6}\b/")
check(_FORM != paired._FORM, "bedcheck_widget_pin")
_FORM = _pixel_edges(_FORM)
_DIRECTORY = (
    _pixel_edges(ward._DOM)
    + r"""
const [phase,ward,path]=arguments;
const here=decodeURIComponent(location.pathname).replace(/\/$/,"");
const base="/app/healthcare-service-unit", index=/^\/app\/healthcare-service-unit(?:\/view\/list)?\/?$/i;
const find=selector=>[...document.querySelectorAll(selector)].filter(e=>!!click(e));
const unitLabel=/\bW[A-F0-9]{6}\s+BD[A-F0-9]{6}\b/;
const room=/\bW[A-F0-9]{6}\b/;
const state=/\b(?:Vacant|Occupied)\b/i;
if (phase==="search"){
    const box=find("input#navbar-search,.navbar .search-bar input[type=text],.navbar input[type=search]").find(e=>!e.disabled&&!e.readOnly);
    if (box) return {action:click(box),clear:!!box.value};
    if(window.scrollY>0) return {scroll:{type:"scroll",dx:0,dy:-650}};
    return null;
}
if (phase==="suggestion"){
    const items=find(".navbar .awesomplete li,.navbar [role=option],#navbar-search-results li");
    const matches=items.filter(e=>{
        const a=e.querySelector("a[href]");
        if(a && a.origin===location.origin && index.test(a.pathname)) return true;
        const label=(e.querySelector("span")?.innerText||e.innerText).split("\n")[0].replace(/\s+/g," ").trim();
        return /^(?:healthcare service units? list|list (?:of )?healthcare service units?)(?:\s+list)?$/i.test(label);
    });
    if (matches.length===1) return click(matches[0]);
    return null;
}
// Use the public ward label only. Desk's ordinary ID filter brings the
// matching group and its units into one view. This never supplies a bed ID.
const byName=()=>find("input[data-fieldname=name], [data-fieldname=name] input, input[placeholder=ID]")
    .find(e=>e.type==="text" && visible(e) && !e.disabled && !e.readOnly &&
        (e.placeholder==="ID" || !!e.closest(".standard-filter-section,.list-filters")));
if (phase==="diagnostic"){
    const terms=find(".navbar .awesomplete li,.navbar [role=option],#navbar-search-results li");
    const txt=terms.map(e=>e.innerText).join(" ");
    const shown=[...document.querySelectorAll(".list-row")].filter(e=>!!click(e));
    const names=shown.map(e=>token(e,unitLabel)||token(e,room));
    const units=shown.map(e=>[...e.querySelectorAll("a[href]")].filter(a=>box(a)&&a.pathname.startsWith(base+"/")));
    return {filter:!!byName(),applied:byName()?.value===ward,scroll:window.scrollY>0,nolink:units.some(a=>!a.length),masked:units.some(a=>a.length&&!a.some(e=>click(e))),
        missing:names.some(e=>!e),mismatch:names.some((k,i)=>k&&!units[i].some(a=>decodeURIComponent(a.pathname).replace(/\/$/,"")===base+"/"+k)),
        list:index.test(here),tree:/\/tree/i.test(here),form:!!path&&here===path,
        options:!!terms.length,named:/healthcare service unit/i.test(txt),listing:/list/i.test(txt),
        rows:!!document.querySelector(".list-row"),link:!!find(".list-row a[href]").length,
        heading:!!find(".page-head").length,layout:!!find(".form-layout").length,
        status:!!find("[data-fieldname=occupancy_status]").length,table:!!find(".list-view").length};
}
if (phase==="directory"){
    if(/^\/app\/healthcare-service-unit\/view\/tree$/i.test(here)){
        const choices=find(".page-head a,.page-head button,.page-head .dropdown-item,.tree-toolbar a");
        const list=choices.find(e=>/^list(?: view)?$/i.test(e.innerText.trim()) ||
            (e.pathname&&index.test(e.pathname)));
        const selector=choices.find(e=>/^(?:tree(?: view)?|view)$/i.test(e.innerText.trim()));
        const action=click(list||selector);
        return action?{toggle:action}:null;
    }
    if(!index.test(here))return null;
    const field=byName();
    if(field && field.value==="") return {filter:click(field)};
    if(field && field.value!==ward) return null;
    const items=[...document.querySelectorAll(".list-row")].filter(box);
    if(!items.length) return null;
    const lines=[];
    let down=null,up=null;
    const scanned=[];
    for(const [i,item] of items.entries()){
        const rect=box(item);
        const topbar=[...document.querySelectorAll(".page-head,.navbar,.list-row-head")].filter(box)
            .filter(e=>["fixed","sticky"].includes(getComputedStyle(e).position)&&box(e).top<innerHeight/2)
            .reduce((top,e)=>Math.max(top,box(e).bottom),0);
        if(rect.bottom>innerHeight || rect.top<topbar || !click(item)){
            if(rect.y+rect.height/2 > innerHeight/2) down ||= move(item);
            else up=move(item)||up;
            continue;
        }
        scanned.push(i);
        const links=[...item.querySelectorAll("a[href]")].filter(e=>box(e)&&e.pathname.startsWith(base+"/"));
        if(!links.length) return null;
        const label=token(item,unitLabel), area=token(item,room);
        const routeOf=a=>decodeURIComponent(a.pathname).replace(/\/$/,"");
        if(!label){
            if(area&&links.every(a=>routeOf(a)===base+"/"+area)&&links.some(a=>token(a,room)===area)) continue;
            // Existing facility roots can have human-readable names. Count such
            // a row only if the whole linked label is independently visible.
            const external=links.find(e=>visible(e)&&e.innerText.trim()&&
                routeOf(e)===base+"/"+e.innerText.trim()&&!room.test(e.innerText)&&!unitLabel.test(e.innerText));
            if(external&&!area&&!links.some(e=>room.test(routeOf(e))))continue;
            const rect=box(item);
            const wheel=rect && (rect.top<0||rect.bottom>innerHeight) && move(item);
            if(wheel) return {scroll:wheel};
            return null;
        }
        const [parent,bed]=label.split(/\s+/);
        const candidates=links.filter(e=>routeOf(e)===base+"/"+parent+" "+bed);
        if(!candidates.length) return null;
        if(parent!==ward) {
            if(field) return null; // wait for typed filter to finish redrawing
            continue;
        }
        const a=candidates.find(e=>click(e));
        if(!a)return null;
        const parents=[...item.querySelectorAll("a[href]")].filter(e=>
            box(e)&&decodeURIComponent(e.pathname).replace(/\/$/,"")===base+"/"+ward &&
            token(e,room)===ward);
        lines.push({bed,path:routeOf(a),state:token(item,state),action:click(a),parent:parents.length?ward:null});
    }
    if(scanned.length) return {lines,scanned,count:items.length,down,up};
    return null;
}
if (here!==path || !path.startsWith(base+"/") || ![...document.querySelectorAll(".form-layout")].some(box)) return null;
if (phase==="back"){
    const a=find("#navbar-breadcrumbs a[href],.breadcrumb a[href]").find(a=>index.test(a.pathname));
    return a?{action:click(a)}:{search:true};
}
if (phase==="detail"){
    const values={};
    let scroll;
    for(const head of find(".page-head,.form-sidebar")){
        const name=token(head,unitLabel);
        if(name) values.label=name;
    }
    for(const [k,field,pattern] of [["label","healthcare_service_unit_name",unitLabel],
        ["parent","parent_healthcare_service_unit",room],["status","occupancy_status",state]]){
        const els=document.querySelectorAll('.form-layout [data-fieldname="'+field+'"]');
        for(const el of els){
            if(!box(el))continue;
            for(const item of el.querySelectorAll("input,select,.control-value,.like-disabled-input,.static-area")){
                if(!box(item)) continue;
                const text=(item.tagName==="SELECT"?item.selectedOptions[0]?.text:item.tagName==="INPUT"?item.value:item.innerText)||"";
                if(!visible(item)){scroll ||= move(item);continue;}
                const value=text.match(pattern)?.[0];
                if(value){
                    if(values[k]&&values[k]!==value)return null;
                    values[k]=value;
                }
            }
        }
    }
    const heading=find(".form-layout .section-head,.form-layout .section-head a,.form-layout .section-head .section-title")
        .find(e=>/^tree details$/i.test(e.innerText.trim()) &&
            (e.closest(".collapsed,.collapse-button,.collapsed-section") ||
            ![...document.querySelectorAll(".form-layout [data-fieldname=parent_healthcare_service_unit]")].some(box)));
    return {values,scroll:scroll||null,expand:click(heading)};
}
return null;
"""
)


def _state(label):
    check(type(label) is str and label.lower() in {"occupied", "vacant"}, "bedcheck_label")
    return label.lower() == "occupied"


class Desk(paired.Desk):
    def stable(self, key, script, *args, size=None):
        if script == ward._FORM:
            script = _FORM
        return super().stable(key, script, *args, size=size)

    def page(self, phase, path=None):
        try:
            return self.stable("bedcheck_" + phase, _DIRECTORY, phase, self.query["ward"], path)
        except shared._Diagnostic:
            facts = self.browser.evaluate(_DIRECTORY, "diagnostic", self.query["ward"], path) or {}
            tags = (
                "list",
                "tree",
                "form",
                "options",
                "named",
                "listing",
                "rows",
                "link",
                "heading",
                "layout",
                "status",
                "table",
                "scroll",
                "nolink",
                "masked",
                "missing",
                "mismatch",
                "filter",
                "applied",
            )
            raise shared._Diagnostic(
                "bedcheck_" + phase + "_" + "_".join(k for k in tags if facts.get(k) is True)
            ) from None

    def find_directory(self):
        for _ in range(4):
            step = self.page("search")
            if "action" in step:
                yield dict(action=step["action"])
                if step.get("clear"):
                    yield dict(action=dict(type="press", key="Control+a"))
                break
            yield dict(action=step["scroll"])
        else:
            raise shared._Diagnostic("bedcheck_search")
        yield dict(action=dict(type="type", text="Healthcare Service Unit"))
        yield dict(action=self.page("suggestion"))

    def directory(self):
        yield from self.find_directory()
        inventory = []
        expected = None
        scanned = set()
        for _ in range(32):
            listing = self.page("directory")
            if listing.get("filter"):
                yield dict(action=listing["filter"])
                yield dict(action=dict(type="type", text=self.query["ward"]))
                yield dict(action=dict(type="press", key="Tab"))
                continue
            if listing.get("toggle") or listing.get("scroll"):
                yield dict(action=listing.get("toggle") or listing["scroll"])
                continue
            rows = listing["lines"]
            keys = {r["bed"] for r in rows}
            if expected is None:
                expected = listing["count"]
            check(expected == listing["count"] and len(keys) == len(rows), "bedcheck_list_change")
            todo = [r for r in rows if r["bed"] not in {v["bed"] for v in inventory}]
            if not todo:
                scanned.update(listing["scanned"])
                missing = set(range(expected)) - scanned
                if not missing:
                    check(inventory, "bedcheck_empty_list")
                    return inventory
                step = listing["down"] if max(missing) > max(listing["scanned"]) else listing["up"]
                check(step, "bedcheck_list_clipped")
                yield dict(action=step)
                continue
            item = todo[0]
            path = item["path"]
            state = item["state"]
            if not state:
                yield dict(action=item["action"])
                # A separate visible parent link corroborates the embedded ward.
                values = {"parent": item["parent"]} if item.get("parent") else {}
                expanded = False
                for _ in range(7):
                    record = self.page("detail", path)
                    for k, v in record["values"].items():
                        check(values.setdefault(k, v) == v, "bedcheck_identity")
                    if all(k in values for k in ("label", "status", "parent")):
                        break
                    if "parent" not in values and not expanded and record.get("expand"):
                        expanded = True
                        yield dict(action=record["expand"])
                        continue
                    if not record["scroll"]:
                        raise shared._Diagnostic(
                            "bedcheck_missing_"
                            + "_".join(k for k in ("label", "status", "parent") if k not in values)
                        )
                    yield dict(action=record["scroll"])
                check({"label", "status", "parent"} <= values.keys(), "bedcheck_unit_incomplete")
                check(
                    values["label"] == self.query["ward"] + " " + item["bed"]
                    and values["parent"] == self.query["ward"],
                    "bedcheck_unit_label",
                )
                state = values["status"]
                back = self.page("back", path)
                if back.get("search"):
                    # Tree-based forms can lack a List breadcrumb. Reopen
                    # the same native result without typing a bed.
                    yield from self.find_directory()
                else:
                    yield back
            inventory.append(dict(bed=item["bed"], occupied=_state(state)))
        raise shared._Diagnostic("bedcheck_units")

    def reference(self):
        self.clocks = {}
        links = []
        for route in self.routes:
            item = yield from self.open_row(route)
            stay = item["stay"] or (yield from self.field(route, "stay"))
            check("/app/inpatient-record/" + stay == route, "bedcheck_stay")
            status = (item["status"] or (yield from self.field(route, "status"))).lower()
            check(status in {"admitted", "discharged", "admission scheduled"}, "bedcheck_registration")
            if status != "admission scheduled":
                stamp = paired._visible_time((yield from self.field(route, "admission")))
                self.clocks[stay] = stamp
                check(stamp <= self.query["asof"], "bedcheck_time")
                if status == "admitted":
                    locations = yield from self.field(route, "beds")
                    check(
                        1 <= len(locations) <= 2 and len(locations) == len(set(locations)),
                        "bedcheck_locations",
                    )
                    area, bed = locations[-1].split()
                    if area == self.query["ward"]:
                        patient = item["patient"] or (yield from self.field(route, "patient"))
                        links.append(dict(bed=bed, stay=stay, patient=patient))
            if route != self.routes[-1]:
                yield from self.return_to_list(route)
        inventory = yield from self.directory()
        yield dict(records=visible.answer(self.query["ward"], inventory, links))


def _entry(*args):
    try:
        paired._serve(*args, station=sys.modules[__name__])
    except shared._Diagnostic as exc:
        raise RuntimeError("Marley " + str(exc)) from None


if __name__ == "__main__":
    marley._run_native = _entry
    marley._worker()
