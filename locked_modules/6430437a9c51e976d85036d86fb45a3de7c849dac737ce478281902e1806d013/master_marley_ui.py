"""Read only foreground Frappe widgets. A URL may guard a transition, never supply an answer."""

import re

if __package__:
    from . import ward_marley_worker as ward
else:
    import ward_marley_worker as ward

shared, check = ward.shared, ward.check

BASE = {
    "bed": "healthcare-service-unit",
    "consulting": "healthcare-service-unit",
    "supplier": "supplier",
    "product": "medication",
}

_VIEW = (
    shared._DOM
    + r"""
const [phase,base,prefix,key,arg,index]=arguments;
const all=(s,root=document)=>Array.from(root.querySelectorAll(s));
const txt=e=>(e.innerText||"").trim();
const path=decodeURIComponent(location.pathname).replace(/\/$/,"");
const list=path.toLowerCase()===base||path.toLowerCase()===base+"/view/list";
const dialogs=all(".modal,[role=dialog]").filter(box);
const overlays=all("#freeze,.modal-backdrop").filter(box);
const opened=all(".grid-row-open").filter(box);
const forms=all(".form-layout").filter(e=>box(e)&&!e.closest(".form-in-grid,.modal"));
const form=forms[0];
const scoped=opened.length===1&&opened[0].closest("[data-fieldname=linked_items]")&&
   opened[0].querySelector(".form-in-grid");
const grid=box(scoped)&&overlays.length===1&&overlays[0].matches("#freeze.modal-backdrop.grid-form")&&
   !txt(overlays[0])?scoped:null;
function visible(e) {
 const b=box(e);if(!b||b.top<0||b.left<0||b.bottom>innerHeight||b.right>innerWidth||
    (e.clientWidth&&e.scrollWidth>e.clientWidth+2)||e.scrollLeft)return false;
 return [.1,.5,.9].every(f=>{
     const h=document.elementFromPoint(b.left+b.width*f,b.top+b.height/2);
     if(!h)return false;
     if(e.contains(h))return true;
     return getComputedStyle(e).pointerEvents==="none"&&h.contains(e);
 });
}
function reveal(e) {
 const r=box(e);if(!r)return null;
 const dy=Math.max(-475,Math.min(475,Math.round(r.y+r.height/2-innerHeight*.52)));
 return Math.abs(dy)>20?{action:{type:"scroll",dx:0,dy}}:null;
}
function extract(e) {
 if(!visible(e))return null;
 if(e.tagName==="SELECT")return e.selectedOptions[0]?.innerText.trim();
 if(e.tagName==="INPUT"&&e.type==="checkbox"){
    // Read-only Frappe formatters paint selection with CSS, not .checked.
    const yes=e.classList.contains("disabled-selected"),no=e.classList.contains("disabled-deselected");
    if(e.indeterminate||yes&&no||no&&e.checked||(yes||no)&&!e.disabled)return null;
    if(yes||no)return Number(yes);
    return getComputedStyle(e).appearance==="none"?null:Number(e.checked);
 }
 if(e.tagName==="INPUT")return e.value.trim();
 return txt(e);
}
function tokens(root){
 if(!root)return [];
 const out=[];
 const walk=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
 while(walk.nextNode()){
    const n=walk.currentNode, p=n.parentElement, t=n.data.trim();
    if(!t||!box(p)||!t.includes(prefix))continue;
    const range=new Range();range.selectNodeContents(n);
    const r=range.getBoundingClientRect();
    if(!r.width||!r.height||r.left<0||r.right>innerWidth||r.top<0||r.bottom>innerHeight)continue;
    if([r.left+1,r.left+r.width/2,r.right-1].every(x=>p.contains(document.elementFromPoint(x,r.y+r.height/2))))out.push(t);
 }
 return [...new Set(out)];
}
const rows=all(".list-row").filter(box);
const ordered=grid||form;
const selector="[data-fieldname='"+(arg||"")+"']";
const widgets=ordered?all(selector,ordered).filter(e=>e.matches(".frappe-control,.form-group")&&
   (grid||!e.closest(".grid-row"))):[];
const controls=c=>all("input:not([type=hidden]),select,.control-value,.like-disabled-input",c).filter(box);
if(phase==="state"){
 const strings=dialogs.map(txt).join(" ");
 const shown=widgets.filter(box);
 const enabled=shown.flatMap(controls);
 const flags=[list?"list":/\/view\/tree/.test(path)?"tree":form?"form":"other",
     dialogs.length?/permi|authori/i.test(strings)?"denied":"dialog":
     grid?"grid":overlays.length?"overlay":"plain",
     rows.length?rows.some(r=>tokens(r).some(s=>s.includes(key)))?"target":"rows":"empty",
     !widgets.length?"absent":!shown.length?"hidden":!enabled.length?"blank":
          enabled.some(visible)?"painted":"clip"];
 return flags.join("_");
}
if(dialogs.length||((overlays.length||opened.length)&&!grid))return null;
if(phase==="screen"){
 if(list&&rows.length&&rows.some(r=>click(r)))return {ready:true};
 return null;
}
if(phase.startsWith("filter")){
 if(!list||grid||base!=="/app/healthcare-service-unit")return null;
 const labels={inpatient_occupancy:"Inpatient Occupancy",service_unit_capacity:"Service Unit Capacity"};
 const label=labels[arg], numeric=arg==="service_unit_capacity";
 if(!label)return null;
 const same=s=>s.trim().replace(/_/g," ").replace(/\s+/g," ")
      .replace(/\s+\(?healthcare service unit\)?$/i,"").toLowerCase()===label.toLowerCase();
 const unique=(s,ok=()=>true)=>{
   const a=all(s).filter(e=>click(e)&&!e.disabled&&!e.readOnly&&ok(e));
   return a.length===1?a[0]:null;
 };
 const button=unique(".filter-selector button.filter-button");
 const count=button&&all(".filter-label",button).filter(e=>box(e)&&txt(e)==="1").length===1;
 if(phase==="filterbegin"){
   const clear=unique(".filter-selector button.filter-x-button");
   if(clear)return {clear:click(clear)};
 }
 if(phase==="filteropen"||phase==="filterbegin"){
   return button&&!count&&/^filters?$/i.test(txt(button))?{action:click(button)}:null;
 }
 if(phase==="filterresult")return count&&/^filters?\s+1$/i.test(txt(button))?{action:click(button)}:null;
 const add=unique("button,a",e=>/^\+?\s*add (a )?filter$/i.test(txt(e)));
 const apply=unique("button",e=>/^apply( filters?)?$/i.test(txt(e)));
 const field=unique(".fieldname-select-area input, .fieldname-select input, .filter-fieldname input, .filter-edit-area .fieldname input");
 if(phase==="filterfield"||phase==="filteradded"){
   if(field)return {focus:click(field)};
   return add&&phase==="filterfield"?{add:click(add)}:null;
 }
 if(!field)return null;
 if(phase==="filterfocus")return document.activeElement===field?{ready:true}:null;
 if(phase==="filteroption"){
   const local=field.closest(".awesomplete");
   const choice=unique(".awesomplete li, [role=option]",e=>visible(e)&&same(txt(e))&&
       !e.closest(".filter-field,.filter-value")&&(!e.closest(".awesomplete")||local===e.closest(".awesomplete")));
   return choice?{action:click(choice)}:null;
 }
 if(!same(field.value))return null;
 const op=unique(".condition select,.filter-condition select,.filter-edit-area select.condition");
 const val=unique(".filter-field select,.filter-field input, .filter-value select,.filter-value input");
 if(!op||!val)return null;
 const shown=e=>e.selectedOptions?.length===1&&visible(e)?e.selectedOptions[0].text.trim():"";
 const equals=/^(equals|=)$/i.test(shown(op));
 if(phase==="filterop")return equals?{ok:true}:{action:click(op)};
 if(!equals)return null;
 const confirmed=numeric?val.tagName==="INPUT"&&visible(val)&&/^0(?:\.0+)?$/.test(val.value.trim()):
   /^(?:No|0)$/i.test(shown(val));
 if(phase==="filtervalue")return confirmed?{ok:true}:{action:click(val)};
 if(!confirmed||!apply)return null;
 if(phase==="filterapply")return {action:click(apply)};
 if(phase==="filterreview"&&count)return {confirmed:true,action:click(apply)};
 return null;
}
if(phase==="row"){
 if(!list||grid)return null;
 const chosen=rows.filter(r=>tokens(r).some(t=>t===key||t.startsWith(key+" - ")));
 if(chosen.length!==1)return null;
 const links=all("a[href]",chosen[0]).filter(a=>click(a)&&decodeURIComponent(a.pathname).startsWith(base+"/"));
 if(!links.length)return null;
 const routes=new Set(links.map(a=>decodeURIComponent(a.pathname).replace(/\/$/,"")));
 if(routes.size!==1)return null;
 const r=chosen[0], titles=tokens(r);
 const identity={action:click(links[0]),path:[...routes][0],titles};
 if(base!=="/app/healthcare-service-unit")return identity;
 const idQuery=all('.standard-filter-section input[data-fieldname=name],.standard-filter-section [data-fieldname=name] input, .standard-filter-section input[placeholder=ID]').filter(e=>click(e)&&!e.disabled&&!e.readOnly);
 const heads=all(".list-row-head").filter(box);
 if(heads.length!==1)return {...identity,area:"header"};
 const columns=all(".list-row-col",heads[0]).filter(box);
 const hits=columns.map((e,i)=>/^ID$/i.test(txt(e))&&visible(e)?i:-1).filter(i=>i>=0);
 const cells=all(".list-row-col",r).filter(box);
 if(hits.length!==1||columns.length!==cells.length)return {...identity,area:hits.length?"count":"column"};
 const c=cells[hits[0]];
 const buttons=all(".filterable",c).map(e=>{
    const a=box(e),b=box(c); if(!a||!b)return null;
    const x=Math.max(a.left,b.left),y=Math.max(a.top,b.top);
    const width=Math.min(a.right,b.right)-x,height=Math.min(a.bottom,b.bottom)-y;
    return width>8&&height>5?click(e,{x,y,width,height}):null;
 }).filter(Boolean);
 const input=idQuery.length===1?idQuery[0]:null;
 // Reading an ID from a column requires the entire text to be visible. When
 // clipped, click the visibly headed filter cell and inspect the ID editor.
 const x=input&&visible(input)?input.value:null;
 const editor=x&&x.startsWith(key+" - ")?x:null;
 return {...identity,cell:buttons.length===1?buttons[0]:null,
   input:input&&input.value?click(input):null,editor,area:!input?"standard":!buttons.length?"cell":"ok"};
}
if(phase==="search"){
 if(!list||grid)return null;
 const input=all('input[data-fieldname=name], [data-fieldname=name] input, input[placeholder=ID]')
  .find(e=>visible(e)&&!e.disabled&&!e.readOnly&&e.type==="text"&&
      (e.placeholder==="ID"||e.closest(".standard-filter-section,.list-filters")));
 if(input&&click(input)&&!input.value)return {action:click(input)};
}
if(phase==="clear"&&list){
 const btn=all(".clear-filters, .filter-x-button, .filter-area .remove-filter, button").find(
  e=>!e.disabled&&click(e)&&(/^(clear filters?|clear all filters?)$/i.test(txt(e))||
    (e.matches(".clear-filters")&&e.closest(".filter-section"))));
 return btn?{action:click(btn)}:null;
}
if(phase!=="searchbox"&&phase!=="pasted"&&(path!==key||list||!form))return null;
if(phase==="back"){
  const link=all("#navbar-breadcrumbs a[href],.breadcrumb a[href], .page-head a[href],.navbar a[href]").find(e=>{
    const route=e.pathname.toLowerCase().replace(/\/$/,"");
    return e.origin===location.origin&&e.target!=="_blank"&&
        (route===base||route===base+"/view/list")&&click(e);
  });
  if(link)return {action:click(link)};
  // Tree-enabled installations may offer only a Tree breadcrumb.
  const search=all("input#navbar-search, .navbar .search-bar input[type=text], .navbar input[type=search]")
      .find(e=>click(e)&&!e.disabled&&!e.readOnly&&!e.value);
  return search?{search:click(search)}:null;
}
if(phase==="lookup"){
 const options=all(".navbar .awesomplete li,.navbar [role=option],#navbar-search-results li").filter(e=>
    visible(e)&&click(e)&&/^(?:healthcare service units? list|list (?:of )?healthcare service units?)$/i
       .test(txt(e).replace(/\s+/g," ")));
 return options.length===1?{action:click(options[0])}:null;
}
if(phase==="heading"){
 const blocks=all(".page-head,.form-sidebar,.breadcrumb,#navbar-breadcrumbs,.form-dashboard-section").filter(box);
 const labels=[...new Set(blocks.flatMap(tokens))];
 const sub=all(".page-head h6").filter(e=>click(e)&&getComputedStyle(e).cursor==="copy");
 return labels.length||sub.length?{labels,copy:sub.length===1?click(sub[0]):null}:null;
}
if(phase==="searchbox"||phase==="pasted"){
 const inputs=all("#navbar-search, .navbar input.search-bar, .navbar .search-bar input").filter(e=>
  e.matches('input:not([type=password])')&&!e.disabled&&!e.readOnly&&visible(e)&&click(e));
 if(inputs.length!==1)return null;
 const el=inputs[0];
 if(phase==="searchbox")return el.value?null:{action:click(el)};
 if(document.activeElement!==el||el.selectionStart!==el.selectionEnd)return null;
 return el.value&&el.value.startsWith(prefix)?{value:el.value}:null;
}
// Frappe omits the autoname field from saved forms. Its displayed
// document title can supply just that field, never an unrelated one.
if(phase==="field"&&!grid&&!widgets.some(box)){
 const names={"generic_name":"/app/medication/","supplier_group_name":"/app/supplier-group/",
              "service_unit_type":"/app/healthcare-service-unit-type/"};
 if(names[arg]&&path.startsWith(names[arg])){
   const labels=[...new Set(all(".page-head .title-text, .page-head .title-area h3").filter(box).flatMap(tokens))];
   if(labels.length===1&&labels[0].startsWith(prefix))return {value:labels[0]};
 }
}
if(phase==="expand"){
 const details=all("[data-fieldname=linked_items] .grid-body .grid-row",form).filter(box);
 if(details.length!==2)return null;
 const row=details[index];
 if(grid){
   if(!row||!row.contains(grid))return null;
   const label=grid.querySelector(".grid-form-heading .grid-form-row-index");
   return label&&extract(label)===String(index+1)?{opened:true}:reveal(label);
 }
 const open=row?.querySelector(".btn-open-row");
 return click(open)?{action:click(open)}:reveal(open||row);
}
if(phase==="collapse"){
 if(!grid)return null;
 const label=grid.querySelector(".grid-form-heading .grid-form-row-index");
 if(!label||extract(label)!==String(index+1))return reveal(label);
 const b=all(".grid-form-heading button.grid-collapse-row",grid).find(e=>click(e)&&!e.disabled);
 if(b)return {action:click(b)};
 if(!label.closest("a,button,.row-actions,input,.dropdown-menu,[role=button]")&&click(label))return {action:click(label)};
 return null;
}
if(!["field","link"].includes(phase)||!!grid!==(index!==null&&index!==undefined))return null;
let move;
for(const c of widgets){
  const tab=c.closest(".tab-pane");
  if(tab&&!box(tab)){
    const link=all('a.nav-link,[role=tab]').find(e=>!!tab.id&&click(e)&&
      (e.hash==="#"+tab.id||e.getAttribute("data-target")==="#"+tab.id||e.getAttribute("aria-controls")===tab.id));
    if(link)return {action:click(link)};
  }
  const section=c.closest(".form-section"),head=section?.querySelector(".section-head.collapsed");
  if(head&&click(head))return {action:click(head)};
  if(!box(c)){move ||= reveal(head);continue;}
  if(phase==="link"){
     const anchors=all("a[href]",c).filter(e=>box(e)&&e.pathname.startsWith(base+"/"));
     for(const a of anchors){
       if(visible(a)&&click(a)&&txt(a))return {action:click(a),value:txt(a),path:decodeURIComponent(a.pathname).replace(/\/$/,"")};
       move ||= reveal(a);
     }
     continue;
  }
  for(const e of controls(c)){
    const v=extract(e);
    if(v!==null&&v!==""&&v!==undefined)return {value:v};
    if(!visible(e))move ||= reveal(e);
  }
}
return move||null;
"""
)


def flag(value):
    if value == "Yes" or value == "1" or type(value) is int and value == 1:
        return 1
    if value == "No" or value == "0" or type(value) is int and value == 0:
        return 0
    raise shared._Diagnostic("marley_directory_flag")


def number(value):
    check(
        type(value) is str and re.fullmatch(r"(?:0|[1-9][0-9]{0,3})(?:\.0+)?", value),
        "marley_directory_number",
    )
    return int(value.split(".")[0])


def native_key(texts, label):
    hits = {x for x in texts if x.startswith(label + " - ") and len(x) > len(label) + 3}
    check(len(hits) == 1, "marley_directory_visible_key")
    return hits.pop()


class Desk(ward.Desk):
    def __init__(self, browser, query):
        super().__init__(browser, query)
        self.target = query["target"]
        self.base = "/app/" + BASE[query["kind"]]
        self.prefix = query["prefix"]

    def probe(self, phase, path=None, field=None, index=None, *, base=None):
        args = (base or self.base, self.prefix, path or self.target, field, index)
        try:
            return self.stable("directory", _VIEW, phase, *args)
        except shared._Diagnostic:
            reason = self.browser.evaluate(_VIEW, "state", *args)
            if not isinstance(reason, str) or not re.fullmatch(
                r"(list|tree|form|other)_(denied|dialog|grid|overlay|plain)_(target|rows|empty)_(absent|hidden|blank|painted|clip)",
                reason,
            ):
                reason = "unknown"
            raise shared._Diagnostic(
                "marley_dir_" + phase + "_" + (field or self.query["kind"]) + "_" + reason
            ) from None

    def open(self):
        self.browser.open(self.base + "/view/list")
        self.probe("screen")
        self.steps = self.reference()

    def field(self, path, name, index=None):
        for _ in range(10):
            step = self.probe("field", path, name, index)
            if "value" in step:
                return step["value"]
            yield step
        raise shared._Diagnostic("marley_directory_scroll_" + name)

    def link(self, path, name, base):
        for _ in range(9):
            step = self.probe("link", path, name, base="/app/" + base)
            yield dict(action=step["action"])
            if "value" in step:
                return step
        raise shared._Diagnostic("marley_directory_link_" + name)

    def return_units(self, path):
        step = self.probe("back", path)
        if "search" in step:
            yield {"action": step["search"]}
            yield {"action": {"type": "type", "text": "Healthcare Service Unit"}}
            yield self.probe("lookup", path)
        else:
            yield step
        self.probe("screen")

    def select(self):
        args = (self.base, self.prefix, self.target, None, None)
        if not self.browser.evaluate(_VIEW, "row", *args):
            reset = self.browser.evaluate(_VIEW, "clear", *args)
            if reset:
                yield reset
            if not self.browser.evaluate(_VIEW, "row", *args):
                search = self.browser.evaluate(_VIEW, "search", *args)
                if search:
                    yield search
                    yield {"action": {"type": "type", "text": self.target}}
                    yield {"action": {"type": "press", "key": "Enter"}}
        row = self.probe("row")
        if self.query["kind"] in ("consulting", "bed") and not any(
            k.startswith(self.target + " - ") for k in row["titles"]
        ):
            if row.get("editor"):
                row["titles"].append(row["editor"])
            elif row.get("cell"):
                path = row["path"]
                yield {"action": row["cell"]}
                row = self.probe("row")
                check(row["path"] == path, "marley_directory_id_changed")
                visible = row.get("editor")
                if not visible and row.get("input"):
                    yield {"action": row["input"]}
                    for key in ("Control+a", "Control+c", "Escape"):
                        yield {"action": {"type": "press", "key": key}}
                    visible = yield from self.pasted(path)
                    row = self.probe("row")
                    check(row["path"] == path, "marley_directory_id_changed")
                if visible:
                    row["titles"].append(native_key([visible], self.target))
        yield {"action": row["action"]}
        return row

    def pasted(self, path):
        yield self.probe("searchbox", path)
        yield {"action": {"type": "press", "key": "Control+v"}}
        visible = self.probe("pasted", path)["value"]
        for key in ("Control+a", "Backspace", "Escape"):
            yield {"action": {"type": "press", "key": key}}
        return visible

    def entry(self, row, label):
        names = row["titles"]
        if not any(x.startswith(label + " - ") for x in names):
            heading = self.probe("heading", row["path"])
            names = names + heading["labels"]
            if not any(x.startswith(label + " - ") for x in names):
                # A narrow Desk may clip the ID. Click the native Copy subtitle
                # and verify its visible text in an initially empty navbar box.
                # No clipboard, DOM attribute or URL is read for its contents.
                check(heading.get("copy"), "marley_directory_id_" + row.get("area", "unknown"))
                yield {"action": heading["copy"]}
                names = [(yield from self.pasted(row["path"]))]
        return native_key(names, label)

    def confirm_zero(self, name, path):
        # Filtering is a second visible observation. Hidden controls alone never
        # count as zero. Reopen the one applied condition and check its value.
        label = {
            "inpatient_occupancy": "Inpatient Occupancy",
            "service_unit_capacity": "Service Unit Capacity",
        }[name]

        def filter_step(phase):
            return self.probe("filter" + phase, field=name)

        def press(key):
            return {"action": {"type": "press", "key": key}}

        action = filter_step("begin")
        if "clear" in action:
            yield {"action": action["clear"]}
            action = filter_step("open")
        yield action
        selector = filter_step("field")
        if "add" in selector:
            yield {"action": selector["add"]}
            selector = filter_step("added")
        yield {"action": selector["focus"]}
        filter_step("focus")
        yield press("Control+a")
        yield {"action": {"type": "type", "text": label}}
        yield filter_step("option")
        op = filter_step("op")
        if not op.get("ok"):
            yield op
            yield press("Home")
            yield press("Enter")
        control = filter_step("value")
        if not control.get("ok"):
            yield control
            if name == "service_unit_capacity":
                yield press("Control+a")
                yield {"action": {"type": "type", "text": "0"}}
                yield press("Tab")
            else:
                yield press("n")
                yield press("Enter")
        yield filter_step("apply")
        reopen = filter_step("result")
        check(self.probe("row")["path"] == path, "marley_directory_result_link")
        yield reopen
        applied = filter_step("review")
        check(applied.get("confirmed"), "marley_directory_unconfirmed")
        yield {"action": applied["action"]}
        filter_step("result")
        check(self.probe("row")["path"] == path, "marley_directory_review_link")
        return 0

    def products(self, path):
        products = []
        for i in range(2):
            for _ in range(9):
                step = self.probe("expand", path, None, i)
                if step.get("opened"):
                    break
                yield step
            else:
                raise shared._Diagnostic("marley_directory_grid_expand")
            code = yield from self.field(path, "item_code", i)
            unit = yield from self.field(path, "stock_uom", i)
            products.append(dict(code=code, unit=unit))
            for _ in range(9):
                step = self.probe("collapse", path, None, i)
                yield step
                if step["action"]["type"] == "click":
                    break
            else:
                raise shared._Diagnostic("marley_directory_grid_close")
        return products

    def reference(self):
        row = yield from self.select()
        path = row["path"]
        kind = self.query["kind"]

        def field(k):
            return self.field(path, k)

        if kind == "product":
            definition = yield from field("generic_name")
            check(definition == self.target, "marley_directory_definition")
            record = dict(
                definition=definition,
                code=(yield from field("national_drug_code")),
                category=(yield from field("medication_class")),
                strength=number((yield from field("strength"))),
                unit=(yield from field("strength_uom")),
                disabled=flag((yield from field("disabled"))),
                products=(yield from self.products(path)),
            )
        elif kind == "supplier":
            supplier = next((x for x in row["titles"] if x == self.target), None)
            check(supplier is not None, "marley_directory_supplier_key")
            name = yield from field("supplier_name")
            category = yield from field("supplier_type")
            disabled = flag((yield from field("disabled")))
            group = yield from self.link(path, "supplier_group", "supplier-group")
            label = yield from self.field(group["path"], "supplier_group_name")
            record = dict(
                supplier=supplier,
                name=name,
                category=category,
                group=group["value"],
                group_name=label,
                enabled=not disabled,
            )
        else:
            label = yield from field("healthcare_service_unit_name")
            check(label == self.target, "marley_directory_unit_name")
            code = yield from self.entry(row, label)
            if kind == "bed":
                company = yield from field("company")
                status = yield from field("occupancy_status")
                branch = yield from self.link(
                    path, "parent_healthcare_service_unit", "healthcare-service-unit"
                )
                parent = branch["value"]
                parent_label = yield from self.field(branch["path"], "healthcare_service_unit_name")
                yield from self.return_units(branch["path"])
                restored = yield from self.select()
                check(
                    restored["path"] == path and (yield from field("healthcare_service_unit_name")) == label,
                    "marley_directory_bed_return",
                )
                check(native_key([parent], parent_label) == parent, "marley_directory_parent")
                unit = yield from self.link(path, "service_unit_type", "healthcare-service-unit-type")
                unit_name = yield from self.field(unit["path"], "service_unit_type")
                check(unit_name == unit["value"], "marley_directory_type_link")
                item = yield from self.link(unit["path"], "item", "item")
                item_code = yield from self.field(item["path"], "item_code")
                item_label = yield from self.field(item["path"], "item_name")
                check(item_code == item["value"], "marley_directory_item_link")
                record = dict(
                    bed=code,
                    number=label,
                    company=company,
                    ward=parent,
                    ward_name=parent_label,
                    unit_type=unit_name,
                    service=item_code,
                    service_name=item_label,
                    status=status,
                )
            elif kind == "consulting":
                unit = yield from field("service_unit_type")
                appointments = flag((yield from field("allow_appointments")))
                overlap = flag((yield from field("overlap_appointments")))
                # Appointment units hide the inpatient switch. Non-overlapping
                # units can also hide their stored capacity.
                saved = number((yield from field("service_unit_capacity"))) if overlap else None
                yield from self.return_units(path)
                check(self.probe("row")["path"] == path, "marley_directory_unit_return")
                inpatient = yield from self.confirm_zero("inpatient_occupancy", path)
                if saved is None:
                    saved = yield from self.confirm_zero("service_unit_capacity", path)
                record = dict(
                    resource=code,
                    label=label,
                    type=unit,
                    appointments=appointments,
                    concurrent=overlap,
                    inpatient=inpatient,
                    stored_capacity=saved,
                    overlap_limit=saved if overlap else None,
                )
            else:
                raise shared._Diagnostic("marley_directory_kind")
        yield dict(records=record)
