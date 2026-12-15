"""Sao visible field reads for the two namesake tasks.

Keep the pinned appointment helper unchanged. Only the scripted reference
may inspect visible control geometry. Every click and scroll uses the driver.
"""

from __future__ import annotations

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
// Find the outer scroller via visible hit tests. A hit inside a phone
// subtable is unsuitable even when the outer form is its ancestor.
const areas=new Set();
for (const a of root.querySelectorAll('div, section, form, main, fieldset')) {
    const s=getComputedStyle(a), r=a.getBoundingClientRect();
    if (!r.width||!r.height||r.width<200||r.height<110||!clip(a)||
        a.closest('table,.treeview,.dropdown-menu'))continue;
    const moreY=/auto|scroll/.test(s.overflowY) && a.scrollHeight>a.clientHeight+6;
    const moreX=/auto|scroll/.test(s.overflowX) && a.scrollWidth>a.clientWidth+6;
    if (!moreX&&!moreY) continue;
    for (const fx of [.04,.65,.25,.9]) {
        const x=Math.floor(r.left+fx*a.clientWidth), y=Math.floor(r.top+.42*a.clientHeight);
        const h=document.elementFromPoint(x,y);
        if (!h||!a.contains(h)||h.closest('table,.treeview'))continue;
        if(moreY && a.scrollTop+a.clientHeight<a.scrollHeight-2) plan.push({x,y,dx:0,dy:215});
        if(moreX && a.scrollLeft+a.clientWidth<a.scrollWidth-2) plan.push({x,y,dx:220,dy:0});
        if(moreY && a.scrollTop>1) plan.push({x,y,dx:0,dy:-350});
        if(moreX && a.scrollLeft>1) plan.push({x,y,dx:-350,dy:0});
        break;
    }
}
return {values:[...values],flags:[...flags],plan};
"""


class Reader(base.Reader):
    def _form(self, perform, details, path):
        tried = set()
        flags = set()
        moves = 0
        for turn in range(26):
            time.sleep(0.32)
            ui = self._visible("form")
            path.update(ui.get("flags", ()))
            extra = self.gui.script(_PAINT)
            flags.update(extra["flags"])
            base._collect(details, ui["values"] + extra["values"], self.date_format)
            if len(details) == 3:
                return
            if turn < 2:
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
        raise EpisodeError(base._missing(details, path) + "_" + suffix)
