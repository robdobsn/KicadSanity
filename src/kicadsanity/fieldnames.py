"""One name for each distributor's part number: ``LCSC Part #``, ``Mouser #``, ``Farnell #``.

Every tool and importer names these fields differently ("LCSC Part No", "JLCPCB Part #",
"Supplier Part" + "Supplier" as EasyEDA does ...). That is read tolerantly (``partfields``),
but the BOM, a search and a person all do better with ONE name. The user's decision, 2026-10-27:
"LCSC Part #" is the standard (it was "LCSC #" from 2026-09-29, until a JLCPCB order showed
that the Fabrication Toolkit plugin reads "LCSC Part #" / "LCSC" / "JLC" and never "LCSC #",
so the BOM went out without numbers); "Mouser #" / "Farnell #" for what LCSC does not supply.

Check P-FIELD-01 / L-FIELD-01 reports a field under another name; F-FIELDNAMES renames it -
in the schematic's symbols and their embedded library copies, on the board's footprints, and
(for a library) in the library's symbols. The value is never changed. Where the standard field
is already there with a DIFFERENT value, nothing is touched and the two are reported.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import partfields, sexpr

STANDARD = {"lcsc": "LCSC Part #", "mouser": "Mouser #", "farnell": "Farnell #"}
_NAMES = {
    "lcsc": partfields.LCSC_NAMES,
    "mouser": partfields.MOUSER_NAMES,
    "farnell": partfields.FARNELL_NAMES,
}
_SUPPLIERS = {"lcsc": "lcsc", "jlcpcb": "lcsc", "jlc": "lcsc", "szlcsc": "lcsc",
              "mouser": "mouser", "mouserelectronics": "mouser",
              "farnell": "farnell", "element14": "farnell", "newark": "farnell"}  # fmt: skip
_GENERIC = ("supplierpart", "supplierpartnumber", "supplierpartno", "supplierpn")
_GENERIC_WHO = ("supplier", "suppliername", "distributor", "vendor")


@dataclass
class Ops:
    rename: list[tuple[str, str]] = field(default_factory=list)  # (old name, standard name)
    drop: list[str] = field(default_factory=list)  # redundant: says what the new name says
    conflicts: list[str] = field(default_factory=list)  # left alone, for a person

    @property
    def empty(self) -> bool:
        return not self.rename and not self.drop

    def describe(self) -> str:
        bits = [f"'{old}' -> '{new}'" for old, new in self.rename]
        bits += [f"'{name}' removed (the field name says it now)" for name in self.drop]
        return "; ".join(bits)


def _which(name: str, value: str, fields: dict[str, str]) -> str:
    """Whose part number a field holds: 'lcsc' / 'mouser' / 'farnell' / '' (not one)."""
    n = partfields._norm(name)
    if n in _GENERIC:  # EasyEDA's pair: "Supplier Part" says the number, "Supplier" says whose
        who = next((partfields._norm(v) for k, v in fields.items()
                    if partfields._norm(k) in _GENERIC_WHO), "")  # fmt: skip
        if who in _SUPPLIERS:
            return _SUPPLIERS[who]
        return "lcsc" if partfields.is_lcsc_number(value) else ""
    for who, names in _NAMES.items():
        if n in names:
            if who == "lcsc" and not partfields.is_lcsc_number(value):
                return ""  # named like it, but it does not hold an LCSC number: leave it
            return who
    return ""


def plan(fields: dict[str, str]) -> Ops:
    """What to rename among a part's fields. Empty values and unknown names are left alone."""
    ops = Ops()
    taken = {name: (value or "").strip() for name, value in fields.items()}
    converted_generic = False
    for name, value in fields.items():
        value = (value or "").strip()
        if not value or value.lower() in partfields._EMPTY:
            continue
        who = _which(name, value, fields)
        if not who:
            continue
        standard = STANDARD[who]
        generic = partfields._norm(name) in _GENERIC
        if name == standard:
            continue
        present = taken.get(standard, "")
        if present and present.upper() != value.upper():
            ops.conflicts.append(
                f"'{name}' says {value} but '{standard}' says {present}: which is right?"
            )
            continue
        if present or any(new == standard for _, new in ops.rename):
            ops.drop.append(name)  # the standard field already holds this very number
        else:
            ops.rename.append((name, standard))
        converted_generic = converted_generic or generic
    if converted_generic:
        ops.drop += [k for k in fields if partfields._norm(k) in _GENERIC_WHO and k not in ops.drop]
    return ops


def _fields(node: sexpr.SList) -> dict[str, str]:
    return {p.arg(0) or "": p.arg(1) or "" for p in node.find_all("property")}


def apply(node: sexpr.SList) -> Ops:
    """Rename the properties of one symbol / footprint node in place. Returns what was done."""
    ops = plan(_fields(node))
    if ops.empty:
        return ops
    renames = dict(ops.rename)
    targets = set(renames.values())
    for prop in list(node.find_all("property")):
        name = prop.arg(0) or ""
        if name in ops.drop:
            node.remove(prop)
        elif name in targets and not (prop.arg(1) or "").strip():
            # an empty field under the standard name already: renaming onto it would make two
            # fields of one name, and KiCad's Update PCB then blanks the number on the board
            # (force S1, 2026-11-09: 'LCSC Part #' "" beside 'JLCPCB Part #' C139797)
            node.remove(prop)
        elif name in renames:
            prop.set_arg(0, renames[name], quoted=True)
    return ops


def _instances(root: sexpr.SList):
    """(what it is called, node) for every part in a schematic or board file."""
    lib = root.find("lib_symbols")
    for symbol in lib.find_all("symbol") if lib else []:
        yield f"symbol {symbol.arg(0)}", symbol
    from .project import instance_reference

    for symbol in root.find_all("symbol"):
        if symbol.find("lib_id") is not None:
            yield instance_reference(symbol) or "?", symbol
    for fp in root.find_all("footprint"):
        yield fp.prop("Reference") or "?", fp


def plan_documents(roots: list[sexpr.SList], fixer: str = "F-FIELDNAMES"):
    """Rename in every part of the given parsed files. Returns (actions, skipped) as
    (target, description) pairs grouped by what was done, so 40 resistors are one line."""
    done: dict[str, list[str]] = {}
    left: dict[str, list[str]] = {}
    for root in roots:
        for who, node in _instances(root):
            ops = apply(node)
            if not ops.empty:
                done.setdefault(ops.describe(), []).append(who)
            for c in ops.conflicts:
                left.setdefault(c, []).append(who)

    def grouped(found: dict[str, list[str]]) -> list[tuple[str, str]]:
        out = []
        for text, whos in found.items():
            refs = sorted({w for w in whos if not w.startswith("symbol ")}, key=_ref_key)
            names = sorted({w for w in whos if w.startswith("symbol ")})
            out.append((", ".join(refs or names), text))
        return out

    return grouped(done), grouped(left)


def _ref_key(ref: str) -> tuple[str, int]:
    prefix = ref.rstrip("0123456789")
    digits = ref[len(prefix) :]
    return prefix, int(digits) if digits else 0


def symbol_files(paths: list[Path]) -> list[Path]:
    """A library's symbol files: a .kicad_sym file, or every file of a .kicad_symdir."""
    files: list[Path] = []
    for p in paths:
        files += sorted(p.glob("*.kicad_sym")) if p.is_dir() else [p]
    return files


def issue_text(ops: Ops) -> str:
    return (
        f"part number field not under its standard name: {ops.describe()} - one name for each "
        "distributor keeps the BOM and the searches simple"
    )


# -- empty fields KiCad named for itself ---------------------------------------------------------

BLANK_NAME = re.compile(r"Field\d+")


def blank_fields(fields: dict[str, str]) -> list[str]:
    """Empty fields called Field1, Field2 ... - what KiCad names a field nobody named. Seen
    for real (2026-10-17): 358 of them on every part of photogate and 743 on
    current-voltage-power, all empty, in the schematic and on the board - several MB of
    nothing, and KiCad's schematic parity reports any one that a footprint lacks."""
    return [k for k, v in fields.items() if BLANK_NAME.fullmatch(k) and not (v or "").strip()]


def drop_blank_fields(roots: list[sexpr.SList]) -> tuple[int, list[str]]:
    """Remove those fields from every placed symbol, embedded symbol and footprint of the given
    parsed files. Returns (fields removed, references of the parts they were on)."""
    removed, refs = 0, []
    for root in roots:
        for node in root.walk():
            if node.head not in ("symbol", "footprint"):
                continue
            blank = [p for p in node.find_all("property")
                     if BLANK_NAME.fullmatch(p.arg(0) or "") and not (p.arg(1) or "").strip()]  # fmt: skip  # noqa: E501
            for prop in blank:
                node.remove(prop)
            if blank:
                removed += len(blank)
                ref = node.prop("Reference") or node.arg(0) or "?"
                refs.append(ref)
    return removed, refs
