"""F-HOLESYM: give mounting holes a schematic symbol.

A mounting hole that exists on the board only ("not in schematic") works, but the schematic is
then not the full record - and for a PLATED hole nothing says what its copper is connected to.
This adds KiCad's stock ``Mechanical:MountingHole_Pad`` (one pin; ``MountingHole`` for holes
without a numbered pad) for each such footprint, in a free row of the root sheet, links symbol
and footprint, and clears "not in schematic". The pin gets a no-connect flag: whether a hole is
ground, chassis or isolated is a design decision - the flag records "isolated, on purpose"
until a person wires it up.

The only fixer that ADDS something to a schematic; everything it writes is modelled on what
KiCad 10 itself writes for a placed symbol.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from . import libindex, sexpr
from .project import FootprintUse

LIBRARY = "Mechanical"
HOLE_LIBRARY = "MountingHole"  # footprints
GRID = 1.27
SPACING = 15.24  # between the new symbols
CAPTION = "Mounting holes"
PAPER_MM = {"A5": (210, 148), "A4": (297, 210), "A3": (420, 297), "A2": (594, 420),
            "A1": (841, 594), "A0": (1189, 841), "A": (279.4, 215.9), "B": (431.8, 279.4),
            "C": (558.8, 431.8), "D": (863.6, 558.8), "E": (1117.6, 863.6),
            "USLetter": (279.4, 215.9), "USLegal": (355.6, 215.9),
            "USLedger": (431.8, 279.4)}  # fmt: skip
_MARGIN = 15.0  # drawing frame
_TITLE_BLOCK = (120.0, 45.0)  # bottom-right corner that must stay free (w, h)


def is_mounting_hole(fp: FootprintUse) -> bool:
    return fp.nickname == HOLE_LIBRARY or fp.name.startswith("MountingHole")


def _snap(value: float) -> float:
    return round(round(value / GRID) * GRID, 4)


def _paper(root: sexpr.SList) -> tuple[float, float]:
    paper = root.find("paper")
    atoms = paper.atoms() if paper else ["A4"]
    if atoms and atoms[0] == "User" and len(atoms) >= 3:
        return float(atoms[1]), float(atoms[2])
    w, h = PAPER_MM.get(atoms[0] if atoms else "A4", PAPER_MM["A4"])
    return (h, w) if "portrait" in atoms else (w, h)


def _extent(root: sexpr.SList) -> tuple[float, float, float, float] | None:
    """Bounding box of everything drawn on the sheet (positions, not text sizes)."""
    xs: list[float] = []
    ys: list[float] = []
    for item in root.lists():
        if item.head in ("lib_symbols", "title_block", "sheet_instances", "paper"):
            continue
        for node in item.walk():
            if node.head in ("at", "xy", "start", "end", "center"):
                try:
                    x, y = (float(v) for v in node.atoms()[:2])
                except ValueError:
                    continue
                xs.append(x)
                ys.append(y)
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def _free_row(root: sexpr.SList, count: int) -> tuple[float, float] | None:
    """(x of the first symbol, y of the row), below the drawing if there is room, else above."""
    width, height = _paper(root)
    box = _extent(root)
    x0 = _snap(max(_MARGIN + 10, box[0]) if box else _MARGIN + 10)
    if x0 + (count - 1) * SPACING > width - _TITLE_BLOCK[0] - _MARGIN:
        x0 = _snap(_MARGIN + 10)
    if x0 + (count - 1) * SPACING > width - _TITLE_BLOCK[0] - _MARGIN:
        return None
    if box is None:
        return x0, _snap(_MARGIN + 20)
    below = _snap(box[3] + 20.32)
    if below + 5.08 <= height - _MARGIN:
        return x0, below
    above = _snap(box[1] - 12.7)
    if above - 8.89 >= _MARGIN:
        return x0, above
    return None


def _text_property(name: str, value: str, x: float, y: float, hide: bool, tabs: str) -> str:
    hidden = f"\n{tabs}\t(hide yes)" if hide else ""
    return (
        f'{tabs}(property "{name}" {sexpr.quote(value)}\n'
        f"{tabs}\t(at {x:g} {y:g} 0){hidden}\n"
        f"{tabs}\t(show_name no)\n{tabs}\t(do_not_autoplace no)\n"
        f"{tabs}\t(effects\n{tabs}\t\t(font\n{tabs}\t\t\t(size 1.27 1.27)\n{tabs}\t\t)\n{tabs}\t)\n"
        f"{tabs})\n"
    )


def _instance(lib_id: str, ref: str, value: str, fpid: str, description: str, x: float,
              y: float, with_pin: bool, project_name: str, sheet_path: str, symbol_uuid: str,
              ) -> str:  # fmt: skip
    t = "\t\t"
    text = (
        f"(symbol\n{t}(lib_id {sexpr.quote(lib_id)})\n{t}(at {x:g} {y:g} 0)\n{t}(unit 1)\n"
        f"{t}(body_style 1)\n{t}(exclude_from_sim no)\n{t}(in_bom no)\n{t}(on_board yes)\n"
        f'{t}(in_pos_files no)\n{t}(dnp no)\n{t}(uuid "{symbol_uuid}")\n'
    )
    text += _text_property("Reference", ref, x, _snap(y - 6.35), False, t)
    # the value is the footprint's (long) name, so that board and schematic agree; hidden, or
    # neighbouring symbols would be written over
    text += _text_property("Value", value, x, y - 4.445, True, t)
    text += _text_property("Footprint", fpid, x, y, True, t)
    text += _text_property("Datasheet", "", x, y, True, t)
    text += _text_property("Description", description, x, y, True, t)
    if with_pin:
        text += f'{t}(pin "1"\n{t}\t(uuid "{uuid.uuid4()}")\n{t})\n'
    text += (
        f"{t}(instances\n{t}\t(project {sexpr.quote(project_name)}\n"
        f"{t}\t\t(path {sexpr.quote(sheet_path)}\n{t}\t\t\t(reference {sexpr.quote(ref)})\n"
        f"{t}\t\t\t(unit 1)\n{t}\t\t)\n{t}\t)\n{t})\n\t)"
    )
    return text


def _project_name(root: sexpr.SList, fallback: str) -> str:
    for symbol in root.find_all("symbol"):
        instances = symbol.find("instances")
        project = instances.find("project") if instances else None
        if project is not None and project.arg(0):
            return project.arg(0)
    return fallback


def _ensure_lib_symbol(root: sexpr.SList, library_file: Path, name: str, newline: str) -> bool:
    lib_symbols = root.find("lib_symbols")
    lib_id = f"{LIBRARY}:{name}"
    if lib_symbols is None:
        return False
    if any(s.arg(0) == lib_id for s in lib_symbols.find_all("symbol")):
        return True
    source = libindex.library_symbol(library_file, name)  # a file, or KiCad 10's folder
    if source is None:
        return False
    copy = source.clone().relayout(2, newline)
    copy.set_arg(0, lib_id, quoted=True)  # units keep their bare names, as KiCad writes them
    lib_symbols.insert_after(copy)
    copy.ws = newline + "\t\t"
    return True


def add_symbols(
    sheet_root: sexpr.SList,
    sheet_text: str,
    board_root: sexpr.SList,
    holes: list[FootprintUse],
    library_file: Path,
    sheet_file_name: str,
    fallback_project: str,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Edit both documents in place. Returns (done, skipped) as (reference, text) pairs."""
    done: list[tuple[str, str]] = []
    skipped: list[tuple[str, str]] = []
    usable = []
    for fp in holes:
        if not re.fullmatch(r"[A-Za-z]+\d+", fp.ref):
            skipped.append((fp.ref, "its reference is not a designator (H1 ...): swap it to a "
                                    "stock mounting hole first"))  # fmt: skip
        elif any(p.net and not p.net.startswith("unconnected-") for p in fp.pads):
            net = next(p.net for p in fp.pads if p.net)
            skipped.append((fp.ref, f"it is connected to {net} on the board: place the symbol "
                                    "by hand and wire its pin to that net"))  # fmt: skip
        else:
            usable.append(fp)
    if not usable:
        return done, skipped
    root_uuid = sheet_root.get("uuid")
    place = _free_row(sheet_root, len(usable))
    if not root_uuid or place is None or not library_file.exists():
        why = ("no free row was found on the sheet - place the symbols by hand" if root_uuid
               and library_file.exists() else "the schematic or KiCad's Mechanical library "
               "could not be read")  # fmt: skip
        return done, skipped + [(fp.ref, why) for fp in usable]

    newline = "\r\n" if "\r\n" in sheet_text else "\n"
    project_name = _project_name(sheet_root, fallback_project)
    nodes = {n.get("uuid"): n for n in board_root.find_all("footprint")}
    anchor = ([None] + sheet_root.find_all("symbol"))[-1]
    x, y = place
    if not any(t.arg(0) == CAPTION for t in sheet_root.find_all("text")):
        caption = sexpr.parse(
            f"(text {sexpr.quote(CAPTION)}\n\t\t(exclude_from_sim no)\n"
            f"\t\t(at {_snap(x - 5.08):g} {_snap(y - 10.16):g} 0)\n\t\t(effects\n\t\t\t(font\n"
            f"\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n\t\t\t(justify left bottom)\n\t\t)\n"
            f'\t\t(uuid "{uuid.uuid4()}")\n\t)'.replace("\n", newline)
        ).root
        sheet_root.insert_after(caption, anchor)
        anchor = caption
    for fp in sorted(usable, key=lambda f: [int(v) if v.isdigit() else v
                                            for v in re.findall(r"\d+|\D+", f.ref)]):  # fmt: skip
        with_pin = any(p.number for p in fp.pads)
        name = "MountingHole_Pad" if with_pin else "MountingHole"
        if not _ensure_lib_symbol(sheet_root, library_file, name, newline):
            skipped.append((fp.ref, f"symbol {LIBRARY}:{name} is not available"))
            continue
        symbol_uuid = str(uuid.uuid4())
        text = _instance(
            f"{LIBRARY}:{name}", fp.ref, fp.value or name, fp.fpid,
            fp.fields.get("Description", ""),  # as on the board: KiCad compares the two
            x, y, with_pin, project_name, f"/{root_uuid}", symbol_uuid,
        )  # fmt: skip
        node = sexpr.parse(text.replace("\n", newline)).root
        sheet_root.insert_after(node, anchor)
        node.ws = newline + "\t"
        anchor = node
        if with_pin:  # "isolated, on purpose" until a person connects it
            flag = sexpr.parse(
                f"(no_connect{newline}\t\t(at {x:g} {_snap(y + 2.54):g}){newline}"
                f'\t\t(uuid "{uuid.uuid4()}"){newline}\t)'
            ).root
            sheet_root.insert_after(flag, anchor)
            flag.ws = newline + "\t"
            anchor = flag

        board_fp = nodes[fp.uuid]
        _link(board_fp, f"/{symbol_uuid}", sheet_file_name)
        if with_pin:
            _unconnected_net(board_fp, fp.ref)
        flagged = ", pin flagged no-connect" if with_pin else ""
        done.append(
            (
                fp.ref,
                f"schematic symbol {LIBRARY}:{name} added at ({x:g}, {y:g}) mm{flagged}; "
                "footprint linked to it and no longer 'not in schematic'",
            )
        )
        x = _snap(x + SPACING)
    return done, skipped


def needs_repair(fp: FootprintUse, lib_id: str, symbol_footprint: str, pins: list[str],
                 in_bom: bool = False, dnp: bool = False,
                 in_pos: bool = False) -> bool:  # fmt: skip
    """A mounting hole that HAS a symbol (placed by hand, usually) which disagrees with the
    board: another footprint, no pin for the pad, still flagged 'not in schematic', or BOM /
    position-file / do-not-populate settings that are not a mounting hole's."""
    if not is_mounting_hole(fp) or not lib_id.startswith(f"{LIBRARY}:MountingHole"):
        return False
    pinless = any(p.number for p in fp.pads) and not pins
    return (symbol_footprint != fp.fpid or pinless or fp.board_only
            or flags_differ(fp.attrs, in_bom, dnp, in_pos))  # fmt: skip


def repair_symbols(
    sheet_root: sexpr.SList,
    sheet_text: str,
    board_root: sexpr.SList,
    holes: list[FootprintUse],
    library_file: Path,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Make existing mounting-hole symbols agree with the board. The BOARD is taken as right:
    the holes are physical (and usually locked); a symbol placed from the library carries
    whatever footprint was picked in a dialog."""
    done: list[tuple[str, str]] = []
    skipped: list[tuple[str, str]] = []
    newline = "\r\n" if "\r\n" in sheet_text else "\n"
    nodes = {n.get("uuid"): n for n in board_root.find_all("footprint")}
    from .project import instance_reference

    symbols = {instance_reference(s): s for s in sheet_root.find_all("symbol")}
    for fp in holes:
        symbol = symbols.get(fp.ref)
        if symbol is None:  # on another sheet: not handled (yet)
            skipped.append((fp.ref, "its symbol is not on the root sheet - repair it by hand"))
            continue
        notes = []
        if symbol.prop("Footprint") != fp.fpid:
            notes.append(f"symbol's footprint '{symbol.prop('Footprint')}' -> the board's "
                         f"'{fp.fpid}'")  # fmt: skip
            symbol.set_prop("Footprint", fp.fpid)
        pad_numbers = [p.number for p in fp.pads if p.number]
        if pad_numbers and not symbol.find_all("pin"):
            at = symbol.find("at").atoms()
            turned = len(at) > 2 and float(at[2]) != 0 or symbol.find("mirror") is not None
            if turned:
                why = ("its symbol has no pin for the pad, and is rotated or mirrored: swap it "
                       "for MountingHole_Pad by hand")  # fmt: skip
                skipped.append((fp.ref, why))
            elif not _ensure_lib_symbol(sheet_root, library_file, "MountingHole_Pad", newline):
                skipped.append((fp.ref, f"symbol {LIBRARY}:MountingHole_Pad is not available"))
            else:
                x, y = float(at[0]), float(at[1])
                symbol.find("lib_id").set_arg(0, f"{LIBRARY}:MountingHole_Pad", quoted=True)
                if symbol.prop("Value") == "MountingHole":  # the library's default: follow it
                    symbol.set_prop("Value", "MountingHole_Pad")
                if symbol.prop("Description") == "Mounting Hole without connection":
                    symbol.set_prop("Description", "Mounting Hole with connection")
                pin = sexpr.parse(
                    f'(pin "1"{newline}\t\t\t(uuid "{uuid.uuid4()}"){newline}\t\t)'
                ).root
                before = symbol.find("instances")
                last = symbol.items[symbol.items.index(before) - 1] if before else None
                symbol.insert_after(pin, last)
                flag = sexpr.parse(  # exactly on the pin's end, wherever the symbol was put
                    f"(no_connect{newline}\t\t(at {x:g} {round(y + 2.54, 4):g}){newline}"
                    f'\t\t(uuid "{uuid.uuid4()}"){newline}\t)'
                ).root
                sheet_root.insert_after(flag, symbol)
                _unconnected_net(nodes[fp.uuid], fp.ref)
                notes.append("symbol had no pin for the pad: now MountingHole_Pad, pin "
                             "flagged no-connect")  # fmt: skip
        # text fields: the schematic is where they are edited, so the board follows - what
        # 'Update PCB from Schematic' does when the footprint is not locked
        board_fp = nodes[fp.uuid]
        for name in ("Value", "Description"):
            wanted = symbol.prop(name) or ""
            if (board_fp.prop(name) or "") == wanted:
                continue
            if board_fp.set_prop(name, wanted):
                notes.append(f"board {name} -> '{wanted}'")
            elif symbol.set_prop(name, ""):  # the board has no such field to fill in
                notes.append(f"symbol {name} cleared (the footprint has none)")
        attr = nodes[fp.uuid].find("attr")
        if attr is not None and "board_only" in attr.atoms():
            _clear_board_only(nodes[fp.uuid])
            notes.append("no longer 'not in schematic' (it has a symbol)")
        if _align_flags(symbol, board_fp):
            notes.append(
                "kept out of the BOM and position files, not 'do not populate' - the same on "
                "symbol and board (a hole is not a part that gets placed)"
            )
        if notes:
            done.append((fp.ref, "; ".join(notes)))
    return done, skipped


_HOLE_ATTRS = ("exclude_from_pos_files", "exclude_from_bom")


def flags_differ(attrs: list[str], in_bom: bool, dnp: bool, in_pos: bool = False) -> bool:
    """A mounting hole belongs in neither the BOM nor the position files, and is not a 'do
    not populate' part - on the board as in the schematic (KiCad compares the two). The
    symbol's position-file flag counts too: KiCad's parity does not report it, but Update
    PCB from Schematic copies it to the board (force H1/H2, 2026-11-09)."""
    return in_bom or in_pos or dnp or "dnp" in attrs or not set(_HOLE_ATTRS) <= set(attrs)


def _align_flags(symbol: sexpr.SList, board_fp: sexpr.SList) -> bool:
    changed = False
    for head, value in (("in_bom", "no"), ("in_pos_files", "no"), ("dnp", "no")):
        node = symbol.find(head)
        if node is not None and node.arg(0) != value:
            node.set_arg(0, value, quoted=False)
            changed = True
    attr = board_fp.find("attr")
    have = attr.atoms() if attr is not None else []
    wanted = [a for a in have if a != "dnp"] + [a for a in _HOLE_ATTRS if a not in have]
    order = ("smd", "through_hole", "board_only", *_HOLE_ATTRS)  # as KiCad writes them
    wanted.sort(key=lambda a: order.index(a) if a in order else len(order))
    if wanted != have:
        if attr is None:
            after = ([None] + board_fp.find_all("property"))[-1]
            board_fp.insert_after(sexpr.build("attr", *wanted, quoted=False), after)
        else:
            attr.items = [sexpr.Atom("attr", ws="")] + [sexpr.Atom(a, ws=" ") for a in wanted]
        changed = True
    return changed


def _clear_board_only(board_fp: sexpr.SList) -> None:
    attr = board_fp.find("attr")
    if attr is not None:
        for atom in [a for a in attr.items if isinstance(a, sexpr.Atom)]:
            if atom.value == "board_only":
                attr.remove(atom)


def _unconnected_net(board_fp: sexpr.SList, ref: str) -> None:
    """What 'Update PCB from Schematic' would give the pads of a no-connect pin - written now,
    so that KiCad finds board and schematic in agreement straight away. A pad that already
    has a net (a hole someone grounded on the board) is left alone."""
    for pad in board_fp.find_all("pad"):
        number = pad.arg(0) or ""
        if not number or pad.find("net") is not None:
            continue
        after = pad.find("layers")
        for head, value in (
            ("net", f"unconnected-({ref}-Pad{number})"),
            ("pinfunction", number),
            ("pintype", "input+no_connect"),
        ):
            old = pad.find(head)
            if old is not None:
                pad.remove(old)
            after = pad.insert_after(sexpr.build(head, value), after)


def _link(board_fp: sexpr.SList, path: str, sheet_file: str) -> None:
    """(path)(sheetname)(sheetfile) after the properties, and 'board_only' off."""
    for head in ("path", "sheetname", "sheetfile"):
        old = board_fp.find(head)
        if old is not None:
            board_fp.remove(old)
    after = ([None] + board_fp.find_all("property"))[-1]
    for head, value in (("path", path), ("sheetname", "/"), ("sheetfile", sheet_file)):
        after = board_fp.insert_after(sexpr.build(head, value), after)
    _clear_board_only(board_fp)
