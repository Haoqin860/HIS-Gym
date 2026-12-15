"""Sao visible field reads for the two namesake tasks.

Keep the pinned appointment helper unchanged. Only the scripted reference
may inspect visible control geometry. Every click and scroll uses the driver.
"""

from __future__ import annotations

import json
import time

from pilot.runner import EpisodeError

from . import gnuhealth as base

# A calendar icon, resize handle or help button can obscure the edge of a
# large input. Require an unobstructed, non-clipped TEXT box in that control.
# A field outside the viewport contributes no text. Do not use IDs, links,
# backing models, accessibility metadata or the DOM of an inactive tab.
_PAINT = r"""
const root = document.querySelector('#tabs');
const values = new Set(), flags = new Set();
const plan = [];
const clip = e => {
    const b = {l:0,t:0,r:innerWidth,b:innerHeight};
    for (let p=e; p; p=p.parentElement) {
        const s=getComputedStyle(p), r=p.getBoundingClientRect();
        if (s.display==='none' || s.visibility!=='visible' || +s.opacity===0 ||
            s.contentVisibility==='hidden' || p.hidden || s.clipPath!=='none') return null;
        if (s.overflowX!=='visible') {
            b.l=Math.max(b.l, r.left+p.clientLeft);
            b.r=Math.min(b.r, r.left+p.clientLeft+p.clientWidth);
        }
        if (s.overflowY!=='visible') {
            b.t=Math.max(b.t, r.top+p.clientTop);
            b.b=Math.min(b.b, r.top+p.clientTop+p.clientHeight);
        }
    }
    return b;
};
const ctx = document.createElement('canvas').getContext('2d');
function painted(el,r) {
    if (!r || !r.width || !r.height) return false;
    const b=clip(el);
    if (!b || r.left < b.l-.25 || r.top < b.t-.25 ||
        r.right>b.r+.25 || r.bottom>b.b+.25) return false;
    const transparent = getComputedStyle(el).pointerEvents==='none';
    for (const fx of [.05,.25,.5,.75,.95]) {
        for (const fy of [.2,.5,.8]) {
            const hit=document.elementFromPoint(r.left+fx*r.width, r.top+fy*r.height);
            if (!hit || !(hit===el || (transparent && hit.contains(el)))) return false;
        }
    }
    return true;
}
function field(el) {
    const r=el.getBoundingClientRect(), s=getComputedStyle(el);
    if (!r.width || !r.height || !clip(el) || s.direction!=='ltr' ||
        s.color==='transparent'||s.color==='rgba(0, 0, 0, 0)'||s.transform!=='none'||
        el.scrollLeft!==0||el.scrollTop!==0 || s.textIndent!=='0px' ||
        !['text','tel','search','number'].includes(el.type)) return;
    const v=el.value.trim();
    if (!v || v!==el.value || v.length>40) return;
    const px=t=>parseFloat(t)||0;
    const fs=px(s.fontSize);
    ctx.font=s.font || (s.fontStyle+' '+s.fontWeight+' '+s.fontSize+' '+s.fontFamily);
    const width=ctx.measureText(v).width+Math.max(0,px(s.letterSpacing))*v.length;
    const l=r.left+el.clientLeft+px(s.paddingLeft), w=el.clientWidth-px(s.paddingLeft)-px(s.paddingRight);
    const t=r.top+el.clientTop+px(s.paddingTop), h=el.clientHeight-px(s.paddingTop)-px(s.paddingBottom);
    if (!(width>0 && fs>=8 && w>=width && h>=fs)) {flags.add('narrow');return;}
    const x=l+(['right','end'].includes(s.textAlign)?w-width:s.textAlign==='center'?(w-width)/2:0);
    if (painted(el,new DOMRect(x,t+(h-fs)/2,width,fs))) {
        flags.add('input');
        values.add(v);
    } else flags.add('obscured');
}
for (const e of root.querySelectorAll('input')) field(e);
const iter=document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
for (let n=iter.nextNode();n;n=iter.nextNode()){
    const p=n.parentElement;
    if (!p || p.closest('script,style,textarea,button,option,select') || !p.getClientRects().length) continue;
    const s=getComputedStyle(p);
    if (parseFloat(s.fontSize)<8 || s.color==='rgba(0, 0, 0, 0)' || s.textTransform!=='none') continue;
    const text=n.textContent;
    const candidates=/(?:\b\d{8}\b|\b\d{11}\b|\b\d{1,4}[-./]\d{1,2}[-./]\d{1,4}\b)/g;
    for (const part of text.matchAll(candidates)) {
        const range=document.createRange();
        range.setStart(n,part.index); range.setEnd(n,part.index+part[0].length);
        const rects=range.getClientRects();
        if (rects.length===1 && painted(p,rects[0])) {
            flags.add('painted'); values.add(part[0]);
        }
    }
}
// Only click an explicitly named, actually visible sidebar toggle while the
// left navigation still takes space. A generic menu button is never sufficient.
let widen=null;
const rect=root.getBoundingClientRect();
if(rect.left>115) {
    for(const button of document.querySelectorAll('button,a[role=button]')) {
        if(root.contains(button)||button.disabled) continue;
        const label=[button.title,button.getAttribute('aria-label'),
            button.getAttribute('data-original-title'),button.innerText];
        if(!label.some(v=>/^(?:toggle|hide|collapse|show\/hide) (?:main )?(?:menu|side ?bar|navigation)\b/i.test((v||'').trim()))) continue;
        const r=button.getBoundingClientRect(), x=Math.floor(r.left+r.width/2),y=Math.floor(r.top+r.height/2);
        const hit=document.elementFromPoint(x,y);
        if(r.width && r.height && hit && button.contains(hit) && clip(button)){
            widen={type:'click',x,y};break;
        }
    }
}
// Find the outer scroller via visible hit tests. A hit inside a phone
// subtable is unsuitable even when the outer form is its ancestor.

const containers=new Set(root.querySelectorAll('div, section, form, main, fieldset, .tab-content'));
for(let ancestor=root; ancestor;ancestor=ancestor.parentElement) containers.add(ancestor);
for (const a of containers) {
    const s=getComputedStyle(a), r=a.getBoundingClientRect();
    if (!r.width||!r.height||r.width<200||r.height<110||!clip(a)||
        a.closest('.treeview,.dropdown-menu'))continue;
    const moreY=/auto|scroll/.test(s.overflowY) && a.scrollHeight>a.clientHeight+6;
    const moreX=/auto|scroll/.test(s.overflowX) && a.scrollWidth>a.clientWidth+6;
    if (!moreX&&!moreY) continue;
    for (const fx of [.04,.65,.25,.9]) {
        const x=Math.floor(r.left+fx*a.clientWidth), y=Math.floor(r.top+.42*a.clientHeight);
        const h=document.elementFromPoint(x,y);
        if (!h||!a.contains(h)||h.closest('.treeview,td[data-title],.dropdown-menu'))continue;
        if(moreY && a.scrollTop+a.clientHeight<a.scrollHeight-2) plan.push({x,y,dx:0,dy:215});
        if(moreX && a.scrollLeft+a.clientWidth<a.scrollWidth-2) plan.push({x,y,dx:220,dy:0});
        if(moreY && a.scrollTop>1) plan.push({x,y,dx:0,dy:-350});
        if(moreX && a.scrollLeft>1) plan.push({x,y,dx:-350,dy:0});
        break;
    }
}

// This summary never contains a label, a DOM identifier, a row value or a
// caller-supplied string. Only rendered labels and field boxes participate.
// A focused read-only text field can show different spans after horizontal scrolling.
// Return only characters fully painted in this frame. No suffix from an
// unfocused or ellipsized box can complete a partial prefix.
function dateSpan(el){
    const r=el.getBoundingClientRect(), s=getComputedStyle(el);
    const px=t=>parseFloat(t)||0;
    const l=r.left+el.clientLeft+px(s.paddingLeft),w=el.clientWidth-px(s.paddingLeft)-px(s.paddingRight);
    const t=r.top+el.clientTop+px(s.paddingTop),h=el.clientHeight-px(s.paddingTop)-px(s.paddingBottom);
    const fs=px(s.fontSize), center=t+(h-fs)/2;
    if(el.type!=='text'||el.disabled||s.direction!=='ltr'||s.fontVariantLigatures==='historical-ligatures'||
       s.transform!=='none'||s.textIndent!=='0px'||!['start','left'].includes(s.textAlign)||
       s.color==='transparent'||s.color==='rgba(0, 0, 0, 0)'||s.pointerEvents==='none'||
       px(s.letterSpacing)!==0||fs<8||w<32||h<fs||!painted(el,new DOMRect(l,center,w,fs))) return null;
    const click={type:'click',x:Math.round(l+w/3),y:Math.round(center+fs/2)};
    if(document.activeElement!==el || s.textOverflow!=='clip') return {click};
    const a=el.value, valid=/^(?:\d{2}[-./]\d{2}[-./]\d{4}|\d{4}[-./]\d{2}[-./]\d{2})$/;
    if(!valid.test(a)||el.selectionStart!==el.selectionEnd)return {click};
    const first=el.scrollLeft===0;
    const last=el.scrollLeft>0&&el.scrollLeft+el.clientWidth>=el.scrollWidth;
    if(!first&&!last)return {click};
    ctx.font=s.font || (s.fontStyle+' '+s.fontWeight+' '+s.fontSize+' '+s.fontFamily);
    let shown='';
    for(let i=0;i<a.length;i++) {
        const glyph=ctx.measureText(a[i]);
        const x=ctx.measureText(a.slice(0,i)).width-el.scrollLeft;
        const start=x-glyph.actualBoundingBoxLeft;
        const end=x+glyph.actualBoundingBoxRight;
        const visible=(start>=0&&end<=w&&end>start&&painted(el,new DOMRect(l+start,center,end-start,fs)));
        shown+=visible?a[i]:'?';
    }
    return {click,shown,edge:first?'home':'end'};
}
const spans=[];
const stats = {};
const inc = k => stats[k]=Math.min(40,(stats[k]||0)+1);
const inputs = [];
for (const el of root.querySelectorAll('input:not([type=hidden]):not([type=password]),textarea,select')) {
    const r=el.getBoundingClientRect();
    if (!r.width||!r.height||!clip(el))continue;
    const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
    if (!hit || !(hit===el||el.contains(hit)||hit.contains(el))) continue;
    const typ=el.type==='date'?'calendar':el.type==='text'?'text':el.type==='number'?'numeric':'other';
    const result=el.value===''?'blank':el.clientWidth+2<el.scrollWidth?'narrow':values.has(el.value.trim())?'readable':'other';
    inputs.push({el,r,typ,result,active:!el.disabled, width:el.clientWidth});
    inc('field_'+typ+'_'+result);
}
for (const el of root.querySelectorAll('label,.form-label,.control-label')) {
    const r=el.getBoundingClientRect();
    if(!r.width||!r.height||!clip(el)||!painted(el,r))continue;
    const t=el.innerText.trim();
    const k=/^(?:(?:party |patient )?code|puid|party id|unique (?:id|identifier))\b/i.test(t)?'code':
        /\b(?:date of birth|birth ?date|dob|born)\b/i.test(t)?'date':null;
    if (!k)continue;
    const toRight=inputs.filter(v=>v.r.left>=r.right-3 && v.r.left<r.right+145 &&
        v.r.top<=r.top+.5*r.height && v.r.bottom>=r.top+.5*r.height)
        .sort((a,b)=>a.r.left-b.r.left);
    const v=toRight[0];
    inc(k+'_'+(v?v.typ+'_'+v.result:'unpaired'));
    if(k==='date'&&v){
        const part=dateSpan(v.el);if(part)spans.push(part);
        inc(v.active?'date_focusable':'date_disabled');
        inc(v.width<50?'date_tiny':v.width<90?'date_short':v.width<130?'date_medium':'date_large');
    }
}
return {values:[...values],flags:[...flags],plan,stats,widen,dateView:spans.length===1?spans[0]:null};
"""


def _joined(home, end):
    if not home or not end or home.get("edge") != "home" or end.get("edge") != "end":
        return None
    a, b = home.get("shown", ""), end.get("shown", "")
    if home["click"] != end["click"] or len(a) != 10 or len(b) != 10:
        return None
    if a.startswith("?") or b.endswith("?") or sum("?" not in z for z in zip(a, b)) < 2:
        return None
    if any(x != y and x != "?" and y != "?" for x, y in zip(a, b)):
        return None
    full = "".join(y if x == "?" else x for x, y in zip(a, b))
    return full if "?" not in full else None


class Reader(base.Reader):
    def enter(self):
        # Both policies and scripts start with the same desktop geometry.
        super().enter()
        self.gui.command("POST", "/window/rect", {"width": 3840, "height": 1280})
        self._await("queue")
        self.screen = base.dimensions(super().observe())
        if self.screen[0] < 3700:
            raise EpisodeError("gnu_narrow_desktop")

    def _form(self, perform, details, path):
        tried = set()
        flags = set()
        seen = []
        moves = 0
        widened = False
        date_tried = False
        for turn in range(26):
            time.sleep(0.8 if turn in (0, 1) else 0.45)
            ui = self._visible("form")
            path.update(ui.get("flags", ()))
            extra = self.gui.script(_PAINT)
            flags.update(extra["flags"])
            stats = extra.get("stats", {})
            if stats and stats not in seen:
                seen.append(stats)
            base._collect(details, ui["values"] + extra["values"], self.date_format)
            if len(details) == 3:
                return
            if turn < 2:
                continue
            if extra.get("widen") and not widened:
                widened = True
                perform(extra["widen"])
                continue
            span = extra.get("dateView")
            if span and "birthDate" not in details and not date_tried:
                date_tried = True
                perform(span["click"])
                parts = []
                for dx in (-240, 240):
                    perform(dict(type="scroll", dx=dx, dy=0))
                    time.sleep(0.35)
                    parts.append(self.gui.script(_PAINT).get("dateView"))
                full = _joined(*parts)
                if full:
                    base._collect(details, [full], self.date_format)
                    if len(details) == 3:
                        return
                perform(dict(type="press", key="Escape"))
                continue
            tab = next(
                (
                    t
                    for key in ("birthDate", "code", "telephone")
                    if key not in details
                    for t in ui[key]
                    if t["slot"] not in tried
                ),
                None,
            )
            if tab:
                tried.add(tab["slot"])
                path.add(tab["kind"])
                perform(tab["click"])
                continue
            plan = extra["plan"]
            if not plan or moves >= 12:
                break
            direction = plan[moves % len(plan)]
            flags.add("hscroll" if direction["dx"] else "vscroll")
            perform(dict(type="move", x=direction["x"], y=direction["y"]))
            perform(dict(type="scroll", dx=direction["dx"], dy=direction["dy"]))
            moves += 1
        codes = ("input", "painted", "narrow", "obscured", "hscroll", "vscroll")
        suffix = "".join(x[0] for x in codes if x in flags) or "none"
        if seen:
            print("GNU_PARTY_WIDGETS", json.dumps(_sanitized(seen), sort_keys=True), flush=True)
        raise EpisodeError(base._missing(details, path) + "_" + suffix)


def _sanitized(items):
    labels = {"field", "code", "date"}
    kinds = {"numeric", "text", "calendar", "other"}
    outcomes = {"blank", "narrow", "readable", "other"}
    allowed = {"_".join((label, k, r)) for label in labels for k in kinds for r in outcomes}
    allowed.update(
        {
            "code_unpaired",
            "date_unpaired",
            "date_focusable",
            "date_disabled",
            "date_tiny",
            "date_short",
            "date_medium",
            "date_large",
        }
    )
    return [
        {k: v for k, v in view.items() if k in allowed and type(v) is int and 0 < v <= 40}
        for view in items[:10]
    ]
