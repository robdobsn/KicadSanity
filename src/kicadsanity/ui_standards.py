"""The dashboard's Standard parts section (PLAN-STANDARDS S5/S6): the merged list with who
uses each standard, conflicts between libraries' files, and the candidates for
standardisation worked out from every board's records. Reads only; the actions (add,
replace, retire) come later."""

from __future__ import annotations

from collections import Counter

from nicegui import ui

from . import config, partlinks, standards
from .ui_components import STD_COLOR


def _usage(data: dict) -> tuple[Counter, Counter]:
    """How many boards, and how many pieces, use each standard part number."""
    boards: Counter = Counter()
    pieces: Counter = Counter()
    for p in data.get("projects", []):
        if (p.get("standards") or {}).get("exempt"):
            continue
        seen: set[str] = set()
        for c in p.get("components") or []:
            s = c.get("standard") or {}
            if s.get("state") == standards.STANDARD and s.get("standard"):
                pieces[s["standard"]] += 1
                seen.add(s["standard"])
        for mpn in seen:
            boards[mpn] += 1
    return boards, pieces


def list_rows(data: dict, merged: standards.Merged, roots) -> list[dict]:
    boards, pieces = _usage(data)
    rows = []
    for s in merged.standards:
        rows.append({
            "key": s.mpn, "kind": s.kind, "package": s.package,
            "value": standards.display_value(s) if s.is_value_kind else s.role,
            "mpn": s.mpn, "lcsc": s.lcsc, "footprint": s.footprint.split(":")[-1],
            "boards": boards.get(s.mpn, 0), "pieces": pieces.get(s.mpn, 0),
            "symbol": "yes" if standards.symbol_file(s, roots) else "NO SYMBOL",
            "symbol_color": "positive" if standards.symbol_file(s, roots) else "negative",
            "since": s.since, "note": s.note,
            "links": partlinks.links({}, mpn=s.mpn, lcsc=s.lcsc),
            "hover": "\n".join(x for x in (s.role, s.note, f"tier: {s.tier}") if x),
        })  # fmt: skip
    return rows


def candidate_rows(data: dict, merged: standards.Merged) -> list[dict]:
    boards = {p["project"]: p.get("components") or [] for p in data.get("projects", [])
              if p.get("components") and "error" not in p["components"][0]
              and not (p.get("standards") or {}).get("exempt")}  # fmt: skip
    rows = []
    for c in standards.candidates(boards, merged):
        top = c.proposed or {}
        rows.append({
            "key": c.label + c.why, "label": c.label,
            "why": standards.CANDIDATE_WORDS[c.why] + (f" ({c.standard})" if c.standard else ""),
            "boards": len(c.boards), "pieces": c.pieces,
            "parts": "; ".join(f"{p['mpn'] or p['lcsc'] or '?'} ({len(p['boards'])} boards)"
                               for p in c.parts[:4]),  # fmt: skip
            "proposed": f"{top.get('mpn') or ''} {top.get('lcsc') or ''}".strip(),
            "where": ", ".join(c.boards),
        })  # fmt: skip
    return rows


def section(data: dict) -> None:
    """Under the Projects table: what the standard parts are, and what could be one."""
    cfg = config.load()
    merged = standards.merge(cfg.libraries)
    if not merged.sources:
        return
    ui.label("Standard parts").classes("text-subtitle1 q-mt-md")
    ui.label(
        f"{len(merged.standards)} standards from "
        + ", ".join(p.name for p in merged.sources)
        + " - the part to use for each common value unless a board says why not "
        "(a Special field on the instance). `kcs standards` on the command line."
    ).classes("text-caption text-grey-8")
    for conflict in merged.conflicts:
        ui.label(f"Conflict between libraries: {conflict}").classes("text-negative text-caption")
    for problem in merged.problems:
        ui.label(problem).classes("text-negative text-caption")

    rows = candidate_rows(data, merged)
    with ui.expansion(f"Could be standardised ({len(rows)})", icon="lightbulb").classes("w-full"):
        ui.label(
            "Worked out from every board: a value several boards use with no standard, a part "
            "several boards use for a value whose standard is a different part, a part spelt "
            "several ways. The proposed part is the one most boards use - check its RoHS "
            "certificate before adding it to the list."
        ).classes("text-caption text-grey-8")
        columns = [
            {"name": "label", "label": "Value", "field": "label", "sortable": True,
             "align": "left"},
            {"name": "why", "label": "Why", "field": "why", "sortable": True, "align": "left"},
            {"name": "boards", "label": "Boards", "field": "boards", "sortable": True,
             "align": "right"},
            {"name": "pieces", "label": "Pieces", "field": "pieces", "sortable": True,
             "align": "right"},
            {"name": "parts", "label": "Parts in use", "field": "parts", "align": "left"},
            {"name": "proposed", "label": "Proposed", "field": "proposed", "align": "left"},
            {"name": "where", "label": "On", "field": "where", "align": "left"},
        ]  # fmt: skip
        table = ui.table(columns=columns, rows=rows, row_key="key",
                         pagination={"rowsPerPage": 25})  # fmt: skip
        table.classes("w-full").props("dense flat wrap-cells").mark("candidates")

    rows = list_rows(data, merged, cfg.libraries)
    with ui.expansion(f"The list ({len(rows)})", icon="verified").classes("w-full"):
        columns = [
            {"name": "kind", "label": "Kind", "field": "kind", "sortable": True, "align": "left"},
            {"name": "package", "label": "Package", "field": "package", "sortable": True,
             "align": "left"},
            {"name": "value", "label": "Value / role", "field": "value", "sortable": True,
             "align": "left"},
            {"name": "mpn", "label": "Part", "field": "mpn", "sortable": True, "align": "left"},
            {"name": "lcsc", "label": "Part numbers", "field": "lcsc", "sortable": True,
             "align": "left"},
            {"name": "footprint", "label": "Footprint", "field": "footprint", "align": "left"},
            {"name": "boards", "label": "Boards", "field": "boards", "sortable": True,
             "align": "right"},
            {"name": "pieces", "label": "Pieces", "field": "pieces", "sortable": True,
             "align": "right"},
            {"name": "symbol", "label": "Symbol", "field": "symbol", "sortable": True,
             "align": "left"},
            {"name": "note", "label": "Note", "field": "note", "align": "left"},
        ]  # fmt: skip
        table = ui.table(columns=columns, rows=rows, row_key="key",
                         pagination={"rowsPerPage": 50})  # fmt: skip
        table.classes("w-full").props("dense flat wrap-cells").mark("standards")
        table.add_slot("body-cell-lcsc", partlinks.LINKS_CELL)
        table.add_slot("body-cell-mpn", partlinks.hover_cell())
        table.add_slot(
            "body-cell-symbol",
            '<q-td :props="props"><q-badge :color="props.row.symbol_color" class="q-pa-xs">'
            "{{ props.value }}</q-badge></q-td>",
        )
        with ui.row().classes("items-center q-gutter-xs q-mt-xs"):
            for state in standards.STATE_ORDER:
                ui.badge(standards.STATE_WORDS[state], color=STD_COLOR[state])
            ui.label("- the states a board's parts can be in; the Feeders column above counts "
                     "them, and the Parts tab of a board lists them.").classes(
                "text-caption text-grey-8")  # fmt: skip
