"""Put another part in a part's place (F-REPLACE): the numbers and the maker change, in the
schematic and on the board; the symbol, the footprint, the value and the wiring do not.

This is for a replacement of the same kind, package and value (``rohs.alternatives``): the
board stays as it is, only what is bought changes. A new value is a design change and is only
made when asked for (``NewPart.value``: 47R -> 33R to share a standard part). The part's
distributor number, maker's number, maker and datasheet are set on every symbol with the given
references and on their footprints. A number of ANOTHER distributor that the part carried
described the old part, so it is removed and said.

Writes nothing: returns a plan. ``proof.prove`` then shows on a copy what KiCad makes of it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from . import fieldnames, partfields, project, sexpr
from .fixes import Action, FixPlan, _Docs


@dataclass
class NewPart:
    number: str  # the distributor's number, e.g. C98220
    mpn: str
    manufacturer: str = ""
    datasheet: str = ""
    distributor: str = "lcsc"  # which standard field the number goes in (fieldnames.STANDARD)
    value: str = ""  # a new Value too - a design change, only when asked for


def _named(node: sexpr.SList, names: tuple[str, ...]) -> sexpr.SList | None:
    """The property of ``node`` whose name is one of ``names`` (compared loosely)."""
    found = {partfields._norm(p.arg(0) or ""): p for p in node.find_all("property")}
    return next((found[n] for n in names if n in found), None)


def _add(node: sexpr.SList, name: str, value: str) -> None:
    """A new hidden field, laid out like the part's Datasheet field."""
    template = (
        node.prop_node("Datasheet") or node.prop_node("Description") or node.prop_node("Value")
    )
    if template is None:
        return
    new = template.clone()
    new.set_arg(0, name, quoted=True)
    new.set_arg(1, value, quoted=True)
    for child in new.walk():
        if child.head == "uuid" and child.arg(0):
            child.set_arg(0, str(uuid.uuid4()), quoted=True)
    hidden = any(c.head == "hide" for c in new.walk())
    if not hidden:
        holder = new.find("effects") or new
        holder.insert_after(sexpr.build("hide", "yes", quoted=False))
    node.insert_after(new, template)
    new.ws = template.ws


def _set(node: sexpr.SList, names: tuple[str, ...], standard: str, value: str, done: list[str],
         label: str) -> None:  # fmt: skip
    if not value:
        return
    prop = _named(node, names)
    if prop is None:
        _add(node, standard, value)
        done.append(f"{label} {value} (new field '{standard}')")
    elif (prop.arg(1) or "") != value:
        done.append(f"{label} {prop.arg(1) or '(empty)'} -> {value}")
        prop.set_arg(1, value, quoted=True)


def apply(node: sexpr.SList, new: NewPart) -> list[str]:
    """Make one symbol or footprint the new part. Returns what changed, in words."""
    done: list[str] = []
    fields = {p.arg(0) or "": p.arg(1) or "" for p in node.find_all("property")}
    mine = fieldnames.STANDARD[new.distributor]
    # the field that holds this distributor's number now, whatever it is called
    holder = next(
        (name for name, value in fields.items()
         if fieldnames._which(name, value, fields) == new.distributor), None
    )  # fmt: skip
    if holder is None:
        _add(node, mine, new.number)
        done.append(f"{mine} {new.number} (new field)")
    elif fields[holder] != new.number:
        done.append(f"{holder} {fields[holder]} -> {new.number}")
        node.prop_node(holder).set_arg(1, new.number, quoted=True)
    for name, value in fields.items():  # another distributor's number: it was the old part's
        who = fieldnames._which(name, value, fields)
        if who and who != new.distributor and value.strip():
            node.remove(node.prop_node(name))
            done.append(f"'{name}' {value} removed (it was the old part's number)")
    _set(node, partfields.MPN_NAMES, "MPN", new.mpn, done, "maker's number")
    _set(node, partfields.MANUFACTURER_NAMES, "Manufacturer", new.manufacturer, done, "maker")
    if new.value and (node.prop("Value") or "") != new.value:
        done.append(f"value {node.prop('Value') or '(empty)'} -> {new.value}")
        node.set_prop("Value", new.value)
    if new.datasheet:
        sheet = node.prop_node("Datasheet")
        if sheet is not None and (sheet.arg(1) or "") != new.datasheet:
            sheet.set_arg(1, new.datasheet, quoted=True)
            done.append("datasheet set to the new part's")
    return done


def plan_replacement(pro: Path, refs: list[str], new: NewPart) -> FixPlan:
    """The edits that make ``refs`` the new part, in the schematic and on the board."""
    p = project.read_project(pro)
    plan = FixPlan(project=p.name)
    wanted = set(refs)
    docs = _Docs()
    seen_sch: set[str] = set()
    seen_pcb: set[str] = set()
    said: dict[str, list[str]] = {}
    for sheet in p.schematic.sheets if p.schematic else []:
        for symbol in docs.get(sheet).root.find_all("symbol"):
            ref = project.instance_reference(symbol, p.name)
            if symbol.find("lib_id") is None or ref not in wanted:
                continue
            done = apply(symbol, new)
            seen_sch.add(ref)
            if done:
                said.setdefault("; ".join(done), []).append(ref)
    if p.board:
        for fp in docs.get(p.board.file).root.find_all("footprint"):
            ref = fp.prop("Reference") or ""
            if ref in wanted:
                apply(fp, new)
                seen_pcb.add(ref)
    for text, who in said.items():
        where = "schematic and board" if set(who) <= seen_pcb else "schematic"
        plan.actions.append(Action("F-REPLACE", ", ".join(sorted(set(who), key=_ref_key)),
                                   f"{text} - in the {where}"))  # fmt: skip
    for ref in sorted(wanted - seen_sch, key=_ref_key):
        plan.skipped.append(Action("F-REPLACE", ref, "no such part in the schematic"))
    plan.edits = docs.edits()
    return plan


def _ref_key(ref: str) -> tuple[str, int]:
    prefix = ref.rstrip("0123456789")
    digits = ref[len(prefix) :]
    return prefix, int(digits) if digits else 0
