"""The Parts tab, built on one record per component (PLAN-COMPONENTS, phase C3).

Above the table: the totals - each a count of components, and a chip that shows exactly the
components it counts. The table: per component, where its symbol and footprint come from and
whether the board's copy is the same as the library's, its 3D models, and what else is odd.
A row opens the part: the whole record in words, then the ways to act on it.
"""

from __future__ import annotations

from collections import Counter

from nicegui import ui

from . import components as comp
from . import partlinks

COLOR = {"good": "positive", "note": "info", "warn": "warning", "bad": "negative",
         "none": "grey-6"}  # fmt: skip
ROW_TEXT = "Click a part to see its record - what differs from the library, and where else it is."


def _symbol_cell(c: dict) -> tuple[str, str]:
    s = c.get("symbol")
    if not s:
        return "no symbol", "none"
    state = s["vs_library"]["state"]
    return f"{comp.library_label(s['link'])} · {comp.words(state)}", comp.weight(state)


def _footprint_cell(c: dict) -> tuple[str, str]:
    f = c.get("footprint")
    if not f:
        return "not on the board", "none"
    state = f["vs_library"]["state"]
    side = " · back" if f["side"] == "back" else ""
    return f"{comp.library_label(f['link'])} · {comp.words(state)}{side}", comp.weight(state)


def _model_cell(c: dict) -> tuple[str, str]:
    models = c.get("models") or []
    if not models:
        return "", "none"
    m = models[0]
    bits = [comp.words(m["where"])]
    if m["vs_library_model"] not in (comp.NOT_COMPARED, comp.SAME_MODEL_SAME_PLACEMENT):
        bits.append(comp.words(m["vs_library_model"]))
    if m["placement"] == comp.OFF_ITS_PADS:
        bits.append(comp.words(m["placement"]))
    more = f" (+{len(models) - 1})" if len(models) > 1 else ""
    states = [x for mm in models for x in (mm["where"], mm["vs_library_model"], mm["placement"])]
    return " · ".join(bits) + more, comp.weight(*states)


def numbers_of(c: dict) -> dict[str, str]:
    """A record's part-number fields under the names ``partfields`` reads."""
    f = c.get("fields") or {}
    names = (("MPN", "mpn"), ("LCSC Part #", "lcsc"), ("Mouser #", "mouser"),
             ("Farnell #", "farnell"), ("Manufacturer", "manufacturer"))  # fmt: skip
    return {name: f[key] for name, key in names if f.get(key)}


def hover_of(c: dict) -> str:
    f = c.get("fields") or {}
    link = (c.get("footprint") or {}).get("link") or {}
    fp = link.get("lib_id") or f.get("footprint_field", "")
    return partlinks.hover(c.get("value", ""), f.get("description", ""), numbers_of(c), fp,
                           f.get("datasheet", ""))  # fmt: skip


def rows_of(records: list[dict], issues: list[dict]) -> list[dict]:
    """The table's rows: one per component, with what each filter chip matches on."""
    count = Counter(t.strip() for i in issues for t in i["target"].split(","))
    rows = []
    for c in records:
        sym, sym_w = _symbol_cell(c)
        fp, fp_w = _footprint_cell(c)
        model, model_w = _model_cell(c)
        s, f = c.get("symbol"), c.get("footprint")
        rows.append({
            "ref": c["ref"], "value": c.get("value", ""),
            # the part's numbers, each a link to its page; and what hovering shows
            "part": " ".join(n for n in (numbers_of(c).get("MPN"), numbers_of(c).get("LCSC Part #"))
                             if n),
            "links": partlinks.links(numbers_of(c)), "hover": hover_of(c),
            "symbol": sym, "symbol_color": COLOR[sym_w],
            "footprint": fp, "footprint_color": COLOR[fp_w],
            "model": model, "model_color": COLOR[model_w],
            "anomalies": len(c.get("anomalies", [])),
            "issues": count.get(c["ref"], 0),
            # what the chips filter on
            "_sym": (comp.library_label(s["link"]), s["vs_library"]["state"]) if s else None,
            "_fp": (comp.library_label(f["link"]), f["vs_library"]["state"]) if f else None,
            "_sym_label": comp.library_label(s["link"]) if s else None,
            "_fp_label": comp.library_label(f["link"]) if f else None,
            "_model": comp.model_summary(c["models"]) if c.get("models") else None,
            "_off": any(m["placement"] == comp.OFF_ITS_PADS for m in c.get("models", [])),
            # against the standard parts list (PLAN-STANDARDS), when a library has one
            "standard": _standard_cell(c),
            "standard_color": STD_COLOR.get((c.get("standard") or {}).get("state"), COLOR["none"]),
            "_std": (c.get("standard") or {}).get("state"),
        })  # fmt: skip
    return rows


STD_COLOR = {"standard": COLOR["good"], "special": COLOR["none"], "non-standard": COLOR["warn"],
             "retired": COLOR["bad"], "other": COLOR["none"]}  # fmt: skip


def _standard_cell(c: dict) -> str:
    s = c.get("standard")
    if not s:
        return ""
    from . import standards

    state = s["state"]
    if state == "non-standard" and s.get("standard"):
        return f"non-standard (standard is {s['standard']})"
    if state in ("non-standard", "retired"):
        return f"{standards.STATE_WORDS[state]}: {s['standard']}" if s.get("standard") else state
    if state == "standard" and (s.get("footprint_differs") or s.get("spelling_differs")):
        return "standard (other footprint)" if s.get("footprint_differs") else "standard (spelling)"
    return standards.STATE_WORDS.get(state, state)


def chips(rows: list[dict]) -> list[tuple[str, str, object, int, str]]:
    """(group, words, what it matches, how many, colour) - every chip a count of components."""
    out = []
    for group, field in (("Symbols", "_sym"), ("Footprints", "_fp")):
        for (label, state), n in Counter(r[field] for r in rows if r[field]).most_common():
            out.append((group, f"{label} · {comp.words(state)}", (field, (label, state)), n,
                        COLOR[comp.weight(state)]))  # fmt: skip
    for where, n in Counter(r["_model"] for r in rows if r["_model"]).most_common():
        out.append(("3D models", comp.words(where), ("_model", where), n,
                    COLOR[comp.weight(where)]))  # fmt: skip
    off = sum(1 for r in rows if r["_off"])
    if off:
        out.append(("3D models", "off its pads", ("_off", True), off, COLOR["bad"]))
    odd = sum(1 for r in rows if r["anomalies"])
    if odd:
        out.append(("Other", "something odd", ("anomalies", "any"), odd, COLOR["warn"]))
    if any(r["_std"] for r in rows):
        from . import standards

        by_state = Counter(r["_std"] for r in rows if r["_std"])
        for state in standards.STATE_ORDER:
            if by_state[state]:
                out.append(("Standard parts", standards.STATE_WORDS[state], ("_std", state),
                            by_state[state], STD_COLOR[state]))  # fmt: skip
    return out


def project_cells(p: dict) -> dict[str, list[dict]]:
    """The Projects table's Symbols / Footprints / 3D models cells: one chip per library (or
    per place a model is), each a count of parts, coloured by its most serious state, and
    what it filters the project's Parts tab to when clicked."""
    rows = rows_of(p.get("components") or [], [])
    cells: dict[str, list[dict]] = {"symbols": [], "footprints": [], "models": []}
    for cell, field, label_field in (("symbols", "_sym", "_sym_label"),
                                     ("footprints", "_fp", "_fp_label")):  # fmt: skip
        by_label: dict[str, Counter] = {}
        for r in rows:
            if r[field]:
                by_label.setdefault(r[label_field], Counter())[r[field][1]] += 1
        for label, states in sorted(by_label.items(), key=lambda x: -x[1].total()):
            # (a part that could not be compared is not counted as differing)
            differ = states.total() - states[comp.IDENTICAL] - states[comp.NOT_COMPARED]
            cells[cell].append({
                "text": f"{label} {states.total()}" + (f" ({differ} differ)" if differ else ""),
                "color": COLOR[comp.weight(*states)], "field": label_field, "value": label,
            })  # fmt: skip
    for where, n in Counter(r["_model"] for r in rows if r["_model"]).most_common():
        cells["models"].append({"text": f"{comp.words(where)} {n}",
                                "color": COLOR[comp.weight(where)], "field": "_model",
                                "value": where})  # fmt: skip
    off = sum(1 for r in rows if r["_off"])
    if off:
        cells["models"].append({"text": f"off its pads {off}", "color": COLOR["bad"],
                                "field": "_off", "value": True})  # fmt: skip
    cells["feeders"] = []
    if any(r["_std"] for r in rows):
        from . import standards

        by_state = Counter(r["_std"] for r in rows if r["_std"])
        for state in standards.STATE_ORDER:
            if by_state[state] and state != "other":
                text = f"{standards.STATE_WORDS[state]} {by_state[state]}"
                cells["feeders"].append({"text": text, "color": STD_COLOR[state],
                                         "field": "_std", "value": state})  # fmt: skip
    return cells


def matches(row: dict, chosen: tuple | None) -> bool:
    if chosen is None:
        return True
    field, value = chosen
    if field == "anomalies":
        return row["anomalies"] > 0
    return row[field] == value


def record_view(c: dict) -> None:
    """The whole record of one component, in words."""
    for label, part in (("Symbol", c.get("symbol")), ("Footprint", c.get("footprint"))):
        if part is None:
            ui.label(f"{label}: " + ("none - the part is on the board only" if label == "Symbol"
                                     else "not on the board")).classes("text-caption")  # fmt: skip
            continue
        link, vs = part["link"], part["vs_library"]
        with ui.row().classes("items-center q-gutter-sm no-wrap"):
            ui.label(f"{label}:").classes("text-weight-medium")
            ui.label(link["lib_id"] or "(no link)")
            ui.badge(comp.words(vs["state"]), color=COLOR[comp.weight(vs["state"])])
            if label == "Footprint" and part.get("side") == "back":
                ui.badge("on the back", color="grey-6")
        where = link.get("library") or ""
        text = {
            comp.RESOLVES: f"from {comp.library_label(link)}" + (f": {where}" if where else ""),
        }.get(link["state"], link.get("detail") or link["state"])
        ui.label(text).classes("text-caption text-grey-8 q-ml-md")
        if link.get("shadows_global"):
            ui.label(f"This board's own library table gives '{link['nickname']}' its own meaning; "
                     f"KiCad's list has it as {link['shadows_global']}.").classes(
                "text-caption text-warning q-ml-md")  # fmt: skip
        for d in vs.get("differences", []):
            ui.label(f"• {d}").classes("text-caption q-ml-md")
        for e in part.get("elsewhere", []):
            ui.label(f"also in {e}").classes("text-caption text-grey-7 q-ml-md")
    for m in c.get("models", []):
        with ui.row().classes("items-center q-gutter-sm no-wrap"):
            ui.label("3D model:").classes("text-weight-medium")
            ui.badge(comp.words(m["where"]), color=COLOR[comp.weight(m["where"])])
            if m["vs_library_model"] != comp.NOT_COMPARED:
                ui.badge(comp.words(m["vs_library_model"]),
                         color=COLOR[comp.weight(m["vs_library_model"])])  # fmt: skip
            if m["placement"] != comp.NOT_CHECKED:
                ui.badge(comp.words(m["placement"]), color=COLOR[comp.weight(m["placement"])])
        if m.get("reference"):
            ui.label(m["reference"]).classes("text-caption text-grey-8 q-ml-md")
        if m.get("detail"):
            ui.label(m["detail"]).classes("text-caption q-ml-md")
    for a in c.get("anomalies", []):
        ui.label(f"! {a}").classes("text-caption text-warning")
    given = c.get("fields") or {}
    if given.get("description"):
        ui.label(given["description"]).classes("text-caption")
    found = partlinks.links(numbers_of(c))
    if found:
        with ui.row().classes("items-center q-gutter-sm"):
            ui.label("Part numbers:").classes("text-weight-medium")
            for link in found:
                ui.link(link["text"], link["url"], new_tab=True).tooltip(
                    {"lcsc": "LCSC's page", "mpn": "search LCSC for the maker's number",
                     "mouser": "Mouser's page", "farnell": "search Farnell"}[link["who"]])
    shown_already = {"mpn", "lcsc", "mouser", "farnell", "description"}
    fields = {k: v for k, v in given.items()
              if v and k not in ("in_bom", "dnp", "footprint_field", *shown_already)}  # fmt: skip
    flags = ["do not populate"] if given.get("dnp") == "True" else []
    if given.get("in_bom") == "False":
        flags.append("left out of the BOM")
    if fields or flags:
        ui.label(" · ".join([f"{k.upper() if len(k) < 6 else k}: {v}" for k, v in fields.items()]
                            + flags)).classes("text-caption text-grey-7")  # fmt: skip


class PartsTab:
    def __init__(self, dashboard):
        self.dashboard = dashboard

    def panel(self, key: str, p: dict) -> None:
        records = p.get("components") or []
        if records and "error" in records[0]:
            ui.label(f"The parts could not be read: {records[0]['error']}").classes("text-negative")
            return
        rows = rows_of(records, p.get("issues", []))
        chosen = {"value": self.dashboard.parts_filter.pop(key, None)}
        ui.label(
            "Each part's symbol, footprint and 3D models: where they come from, and whether the "
            "board's copy is the same as the library's. Each number below is a count of parts - "
            "click one to see just those."
        ).classes("text-caption text-grey-8")
        with ui.row().classes("items-center q-gutter-xs"):
            all_chip = ui.chip(f"all {len(rows)}", color="primary", text_color="white",
                               on_click=lambda: pick(None)).props("dense clickable")  # fmt: skip
            all_chip.mark("chip-all")
            group = None
            for g, text, what, n, color in chips(rows):
                if g != group:
                    ui.label(g + ":").classes("text-caption text-grey-7 q-ml-sm")
                    group = g
                chip = ui.chip(f"{text} {n}", color=color, text_color="white",
                               on_click=lambda w=what: pick(w))  # fmt: skip
                chip.props("dense clickable outline")
        columns = [
            {"name": "ref", "label": "Ref", "field": "ref", "sortable": True, "align": "left"},
            {"name": "value", "label": "Value", "field": "value", "sortable": True,
             "align": "left"},
            {"name": "part", "label": "Part numbers", "field": "part", "sortable": True,
             "align": "left"},
            {"name": "symbol", "label": "Symbol", "field": "symbol", "sortable": True,
             "align": "left"},
            {"name": "footprint", "label": "Footprint", "field": "footprint", "sortable": True,
             "align": "left"},
            {"name": "model", "label": "3D model", "field": "model", "sortable": True,
             "align": "left"},
            {"name": "standard", "label": "Standard", "field": "standard", "sortable": True,
             "align": "left"},
            {"name": "anomalies", "label": "Odd", "field": "anomalies", "sortable": True,
             "align": "right"},
            {"name": "issues", "label": "Findings", "field": "issues", "sortable": True,
             "align": "right"},
        ]  # fmt: skip
        search = ui.input(placeholder="Filter parts…").props("dense clearable outlined")
        from .ui import paged, rows_shown  # (ui imports this module)

        table = paged(ui.table(columns=columns, rows=rows, row_key="ref",
                               pagination=rows_shown()))  # fmt: skip
        table.classes("w-full cursor-pointer").props("dense flat").mark("parts")
        table.bind_filter_from(search, "value")
        for column in ("symbol", "footprint", "model", "standard"):
            table.add_slot(
                f"body-cell-{column}",
                f'<q-td :props="props"><q-badge v-if="props.value" '
                f':color="props.row.{column}_color" class="q-pa-xs" '
                'style="white-space: normal">{{ props.value }}</q-badge></q-td>',
            )
        table.add_slot("body-cell-part", partlinks.LINKS_CELL)
        for column in ("ref", "value"):
            table.add_slot(f"body-cell-{column}", partlinks.hover_cell())
        table.on("rowClick", lambda e: self.open(key, p, e.args[1]["ref"]))
        shown = ui.label("").classes("text-caption text-grey-7")
        ui.label(ROW_TEXT).classes("text-caption text-grey-7")

        def pick(what) -> None:
            chosen["value"] = what
            table.rows = [r for r in rows if matches(r, what)]
            table.update()
            shown.text = (f"Showing {len(table.rows)} of {len(rows)} parts" if what is not None
                          else "")  # fmt: skip

        if chosen["value"] is not None:  # opened from a number on the Projects table
            pick(chosen["value"])

    def open(self, key: str, p: dict, ref: str) -> None:
        record = next((c for c in p.get("components", []) if c.get("ref") == ref), None)
        old = next((r for r in p.get("parts", []) if r["ref"] == ref), None) or {
            "ref": ref, "value": (record or {}).get("value", ""), "symbol": "", "footprint": "",
            "model_kind": "", "footprint_kind": "",
        }  # fmt: skip
        self.dashboard.part_dialog(key, p, old, record)
