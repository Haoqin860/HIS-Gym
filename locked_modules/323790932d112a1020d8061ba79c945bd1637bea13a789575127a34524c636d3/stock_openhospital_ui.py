"""Read the active stock browser by native date filters and displayed columns."""

from __future__ import annotations

import re
from datetime import date, datetime

from pilot.runner import EpisodeError

from .clinic_openhospital_ui import _key
from .stock_observation import read

BROWSER = "MovStockBrowser"
MAIN = "MainMenu"


def check(ok, label):
    if not ok:
        raise EpisodeError("stock_" + label)


def unique(controls, label):
    matches = [c for c in controls if c.kind == "button" and c.label.strip().casefold() == label]
    return matches[0] if len(matches) == 1 else None


def pharmacy(controls):
    return unique(controls, "pharmacy")


def filters(cells):
    return sorted(
        (
            c
            for c in cells
            if c.kind == "field" and c.window == BROWSER and re.fullmatch(r"\d{2}/\d{2}/\d{4}", c.text)
        ),
        key=lambda c: (c.y, c.x),
    )


def column(label):
    key = _key(label)
    if key in ("refno", "ref", "refn"):
        return "document"
    if key in ("date", "type", "qty"):
        return key
    if key.startswith("pharm") and "pharmaceutical".startswith(key):
        return "item"
    return ""


def day(text):
    for fmt, pattern in (
        ("%d/%m/%Y", r"[0-9]{2}/[0-9]{2}/[0-9]{4}"),
        ("%Y-%m-%d", r"[0-9]{4}-[0-9]{2}-[0-9]{2}"),
        ("%d-%m-%Y", r"[0-9]{2}-[0-9]{2}-[0-9]{4}"),
    ):
        m = re.match("^(" + pattern + r")(?:\s|[.]{3}|$)", text)
        if m:
            try:
                return datetime.strptime(m[1], fmt).date().isoformat()
            except ValueError:
                break
    return None


def parse(cells, *, filtered_day=None):
    check(cells and all(c.window == BROWSER for c in cells), "table_origin")
    tables = {c.table for c in cells if c.kind == "cell" and column(c.title) == "item"}
    check(len(tables) == 1, "table")
    relevant = [c for c in cells if c.table in tables]
    check(not any(c.kind == "scroll" for c in relevant), "scroll")
    check(not any(c.kind == "blocked" for c in relevant), "blocked")
    raw = {}
    for c in relevant:
        if c.kind != "cell":
            continue
        k = column(c.title)
        row = raw.setdefault(c.row, {})
        check(k and k not in row, "column")
        row[k] = c.text
    check(raw and sorted(raw) == list(range(len(raw))), "contiguous")
    result = []
    for _, row in sorted(raw.items()):
        for key in ("document", "date", "type", "qty", "item"):
            check(key in row, "missing_" + key)
        check(re.fullmatch("S[A-F0-9]{3}", row["document"]), "document")
        check(row["type"] in ("In", "Out"), "type")
        check(re.fullmatch("[1-9][0-9]{0,4}", row["qty"]), "qty")
        check(re.fullmatch("Unit K[A-F0-9]{4}", row["item"]), "item")
        shown = day(row["date"])
        if not shown:
            if not filtered_day:
                raise EpisodeError("stock_truncated_clock")
            # A fully visible equal from/to pair plus the corresponding
            # displayed day prefix can witness a truncated time stamp.
            full = date.fromisoformat(filtered_day).strftime("%d/%m/%Y")
            check(
                row["date"].endswith("...") and len(row["date"]) >= 8 and full.startswith(row["date"][:-3]),
                "truncated_day",
            )
            shown = filtered_day
        check(filtered_day is None or filtered_day == shown, "day_range")
        result.append(
            dict(
                document=row["document"],
                day=shown,
                item=row["item"].split()[1],
                direction={"In": "receive", "Out": "issue"}[row["type"]],
                quantity=int(row["qty"]),
            )
        )
    return result


class Visible:
    def _main(self):
        check(self._window({MAIN}, set()), "main")
        self._press(self.act, MAIN, ("pharmacy",), "pharmacy")
        found = self._wait(
            lambda: unique(self._view(), "pharmaceutical stock"), "stock_menu", seconds=10, required=False
        )
        check(found, "menu")
        self._click(self.act, found)
        check(
            self._wait(
                lambda: self._window({BROWSER}, {MAIN, found.window}),
                "stock_table",
                seconds=15,
                required=False,
            ),
            "open",
        )
        cells = self._frame()
        check(len(filters(cells)) == 2, "date_filters")
        check(not any(c.kind == "cell" for c in cells), "start_filter")

    def _edit_range(self, perform, pair):
        # Keep focus transitions inside the visible stock window. A slow first
        # focus can leave the old date in place. Re-select that complete field
        # at most once. Never issue a filter for an unknown or partial range.
        def geometry(c):
            return c.window, c.x, c.y, c.width, c.height

        old = filters(self._frame())
        check(len(old) == 2, "filter_start")

        def read_range():
            cells = self._frame()
            accepted = filters(cells)
            accepted.extend(
                c
                for c in cells
                if c.kind == "filter" and c.title in {"blank", "clipped", "partial"} and not c.text
            )
            options = [[c for c in accepted if geometry(c) == geometry(field)] for field in old]
            if any(len(items) != 1 for items in options):
                return []
            return [items[0] for items in options]

        for i, value in enumerate(pair):

            def resolved():
                fields = read_range()
                if len(fields) == 2 and [f.text for f in fields[:i]] == pair[:i]:
                    return fields

            for attempt in range(2):
                fields = self._wait(resolved, "stock_filter_pair", seconds=4, required=False)
                check(fields, "filter_pair")
                if fields[i].text == value:
                    break
                click = self._position(fields[i], None)
                perform(dict(click, type="move"))
                fresh = resolved()
                check(fresh == fields and self._position(fresh[i], None) == click, "filter_moved")
                perform(click)
                perform({"type": "press", "key": "Ctrl+a"})
                parts = (
                    [value]
                    if not attempt or fields[i].kind == "field"
                    else [value[:3], value[3:6], value[6:]]
                )
                for part in parts:
                    perform({"type": "type", "text": part})
                perform({"type": "press", "key": "Home"})
                perform({"type": "press", "key": "Tab"})

                def changed():
                    current = resolved()
                    return current and current[i].text == value

                if self._wait(changed, "stock_edit", seconds=2, required=False):
                    break
                current = read_range()
                where = "from" if i == 0 else "through"
                check(len(current) == 2, where + "_incomplete")
                check([f.text for f in current[:i]] == pair[:i], where + "_other")
                for j, field in enumerate(current):
                    if field.kind == "filter" and (j != i or attempt):
                        check(False, where + ("_other_" if j != i else "_") + field.title)
                check(
                    attempt == 0,
                    where + "_unchanged" if current[i].text == fields[i].text else where + "_different",
                )

    def _filter(self, perform, start, end):
        pair = [date.fromisoformat(d).strftime("%d/%m/%Y") for d in (start, end)]
        self._edit_range(perform, pair)

        def dates(cells):
            return [f.text for f in filters(cells)] == pair

        check(
            self._wait(lambda: dates(self._frame()), "stock_readback", seconds=4, required=False),
            "filter_dates",
        )
        self._press(perform, BROWSER, ("filter",), "apply")

        def painted():
            cells = self._frame()
            if dates(cells) and any(c.kind == "cell" for c in cells):
                return cells

        cells = self._wait(painted, "stock_rows", seconds=6, required=False)
        if not cells:
            frame = self._frame()
            info = {
                "frame": bool(frame),
                "dates": dates(frame),
                "grid": any(c.title == "table" for c in frame),
                "scroll": any(c.kind == "scroll" for c in frame),
                "blocked": any(c.kind == "blocked" for c in frame),
                "cell": any(c.kind == "cell" for c in frame),
            }
            for k in ("document", "date", "type", "qty", "item"):
                info[k] = any(c.kind == "label" and column(c.title) == k for c in frame)
            check(False, "no_rows_" + "_".join(k for k, v in info.items() if v))
        return parse(cells, filtered_day=start if start == end else None)

    def reference(self, perform):
        check(self._ready, "handoff")
        q = self.query
        self._reference_projection = None
        try:
            entries = self._filter(perform, q["first"], q["last"])
        except EpisodeError as exc:
            if str(exc) != "stock_truncated_clock":
                raise
            entries = []
            for d in ("first", "start", "through", "last"):
                entries.extend(self._filter(perform, q[d], q[d]))
        answer = read(q, entries)
        self._reference_projection = entries
        return answer
