"""Optional host-side positioning on a read-only handoff register.

Navigation belongs to preparation. It cannot edit a record or enter the
participant audit. Release still rechecks the complete ledger, role, rendered
fields, inactive controls and the precise frame captured before waiting.
"""

from __future__ import annotations

from ..bundle import require
from ..rubric import fingerprint
from . import ui

SCHEMA = "his/positioned-record/1"
DOCUMENT_SCHEMA = "his/positioned-document/1"


class _Navigator:
    """Handle exactly one selection, with no save or general access method."""

    def __init__(self, table, uid):
        self.expected = table, uid
        self.last = None
        self.failure = None

    def open(self, table, uid):
        if self.failure or self.last or (table, uid) != self.expected:
            self.failure = "wrong_record"
            raise ValueError("Positioning selected an unexpected record")
        self.last = table, uid
        return True

    def save(self, *args):
        self.failure = "save"
        raise ValueError("Positioning cannot write")


def pin(table, row):
    return fingerprint([table, list(row.items())])


def _action(item):
    require(item.count() == 1 and item.is_visible(), "Positioning row unavailable")
    rect = item.bounding_box()
    require(rect and rect["width"] > 0 and rect["height"] > 0, "Invalid positioning geometry")
    x, y = (int(rect[k] + rect[z] / 2) for k, z in (("x", "width"), ("y", "height")))
    require(
        0 <= x < ui.SIZE[0]
        and 0 <= y < ui.SIZE[1]
        and item.evaluate("(node,xy)=>node.contains(document.elementFromPoint(...xy))", [x, y]),
        "Positioning row obscured",
    )
    return dict(type="click", x=x, y=y)


def select(view, table, row, queue_digest):
    from . import note_handoff

    page, binding = view
    ledger = binding["ledger"]
    uid = row["uid"]
    document = ledger.case.task == note_handoff.TASK
    if document:
        require(
            table == "文书簿" and row == note_handoff.orders(ledger.case)[1],
            "Only the existing document may be shown",
        )
    require(
        ledger.last is None
        and not ledger.failure
        and (document or next(iter(ledger.case.tables)) == table)
        and table not in ledger.case.edits
        and row in ledger.case.tables[table],
        "Expected a read-only landing register",
    )
    visitor = _Navigator(table, uid)
    binding["ledger"] = visitor
    try:
        actions = []
        if document:
            actions.append(_action(page.locator('[data-register="文书簿"]')))
            ui.step(view, actions[-1])
            require(
                visitor.last is None
                and not visitor.failure
                and page.locator('[data-register="文书簿"][aria-current=true]').count() == 1,
                "Document list not selected",
            )
        actions.append(_action(page.locator(f'[data-uid="{uid}"]')))
        ui.step(view, actions[-1])
        require(visitor.last == visitor.expected and not visitor.failure, "No positioning click")
    finally:
        binding["ledger"] = ledger
    page.mouse.move(1, 1)
    proof = dict(
        schema=DOCUMENT_SCHEMA if document else SCHEMA,
        actions=len(actions),
        queue_sha256=queue_digest,
        record_sha256=pin(table, row),
        click_sha256=fingerprint(actions if document else actions[0]),
    )
    with ledger.db:
        ledger.db.execute("CREATE TABLE positioning(stage TEXT, register TEXT, record TEXT, receipt TEXT)")
        ledger.db.execute("INSERT INTO positioning VALUES(?,?,?,?)", (proof["schema"], table, uid, fingerprint(proof)))
    return proof


def audit(db, proof, table, row):
    document = table == "文书簿"
    require(
        proof["schema"] == (DOCUMENT_SCHEMA if document else SCHEMA)
        and type(proof["actions"]) is int
        and proof["actions"] == (2 if document else 1)
        and proof["record_sha256"] == pin(table, row)
        and db.execute("SELECT * FROM positioning").fetchall()
        == [(proof["schema"], table, row["uid"], fingerprint(proof))],
        "Positioning evidence changed",
    )


def visible(page, case, profile, layout, table, row):
    from . import store

    observed = page.evaluate("""() => {
      function text(e) {
        if(!e || !e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}))return null;
        const b=e.getBoundingClientRect();
        if(b.x<0||b.y<0||b.right>innerWidth||b.bottom>innerHeight||b.width<=0||b.height<=0
          ||e.scrollWidth>e.clientWidth+1||e.scrollHeight>e.clientHeight+1
          ||!e.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)))return null;
        return e.textContent;
      }
      const all=q=>Array.from(document.querySelectorAll(q));
      return {
        role:text(document.querySelector('#role')),site:text(document.querySelector('#site')),
        layout:document.querySelector('main').className,
        tabs:all('[data-register]').map(n=>n.dataset.register),
        selected:all('[data-register][aria-current=true]').map(n=>n.dataset.register),
        current:all('[data-uid][aria-current]').map(n=>n.dataset.uid),
        available:all('[data-uid]').map(n=>n.dataset.uid),
        details:all('.detail .bar .uid').map(text),
        fields:all('.detail dl .pair').map(n=>[text(n.querySelector("dt")),text(n.querySelector("dd"))]),
        backs:all('.detail [data-back]').length,
        unexpected:all('.notice, [data-field], [data-save], [inert], dialog[open]').length
      };
    }""")
    expected = dict(
        role=case.role,
        site=store.SITES[profile - 1] + " · 演练院区",
        layout=layout,
        tabs=list(case.tables),
        selected=[table],
        current=[row["uid"]] if layout == "ledger" else [],
        available=[x["uid"] for x in case.tables[table]] if layout == "ledger" else [],
        details=[row["uid"]],
        fields=[[k, v] for k, v in row.items() if k != "uid"],
        backs=1,
        unexpected=0,
    )
    require(observed == expected, "Positioned handoff is not fully visible")
