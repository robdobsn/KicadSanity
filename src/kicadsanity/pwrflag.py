"""PWR_FLAG for power nets that ERC cannot see a source for.

KiCad's ERC counts only a pin of type "power output" as the source of a power net. A power
symbol (VCC, GND) is a power INPUT, so a board whose supply comes in through a connector - no
regulator on it - gets "Input Power pin not driven by any Output Power pins" for every such
net. KiCad's answer is PWR_FLAG: a schematic-only symbol with one power-output pin, placed on
the net to say "the power comes from outside". It never reaches the board or the BOM.

``undriven_nets()`` reads which nets ERC complains about; ``add_flags()`` puts one PWR_FLAG on
each, at the first power symbol of that net so it is obvious what it belongs to.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from . import libindex, sexpr
from .holesym import _project_name, _snap, _text_property

LIB_ID = "power:PWR_FLAG"
_ITEM = re.compile(r"Symbol (\S+) (?:Hidden )?[Pp]in (\S+)")


def power_symbols(sheet_root: sexpr.SList) -> dict[str, tuple[str, float, float]]:
    """Placed power symbols: reference -> (net it names, x, y). A reference more than one has -
    ``#PWR?`` on a schematic never annotated: 222 of them on robot-proto-a, 2026-11-15 - is
    keyed ``<ref>@<x>,<y>`` so that every one is kept."""
    lib = sheet_root.find("lib_symbols")
    kinds = {s.arg(0): s.find("power") is not None for s in lib.find_all("symbol")} if lib else {}
    found = {}
    for s in sheet_root.find_all("symbol"):
        if not kinds.get(s.get("lib_id") or ""):
            continue
        at = s.find("at")
        try:
            x, y = (float(v) for v in at.atoms()[:2])
        except (AttributeError, ValueError):
            continue
        ref = s.prop("Reference") or ""
        key = ref if ref not in found and not ref.endswith("?") else f"{ref}@{x:g},{y:g}"
        if ref in found and not ref.endswith("?"):  # the first of a repeated one: re-keyed too
            first = found.pop(ref)
            found[f"{ref}@{first[1]:g},{first[2]:g}"] = first
            key = f"{ref}@{x:g},{y:g}"
        found[key] = (s.prop("Value") or "", x, y)
    return found


def _at(item: dict, powers: dict[str, tuple[str, float, float]]) -> str | None:
    """The net of the power symbol an ERC item points at by its position (KiCad gives the
    pin's place; a power symbol's pin is at its origin)."""
    pos = item.get("pos") or {}
    try:
        x, y = float(pos["x"]), float(pos["y"])
    except (KeyError, TypeError, ValueError):
        return None
    hits = {net for net, px, py in powers.values() if abs(px - x) < 0.01 and abs(py - y) < 0.01}
    return hits.pop() if len(hits) == 1 else None


def undriven_nets_item(description: str) -> tuple[str, str] | None:
    """(reference, pin) from an ERC item's text. KiCad 10 writes "Symbol #PWR01 Hidden pin 1
    [+3V3, Power input, Line]" for a power symbol - 'Hidden pin', not 'Pin' (VL53L5CX-module,
    2026-10-17: the planner found nothing while ERC reported two undriven nets)."""
    m = _ITEM.search(description)
    return (m.group(1), m.group(2)) if m else None


def undriven_nets(
    violations: list[dict], nets: dict[str, list[tuple[str, str, str]]], powers: dict[str, str],
    placed: dict[str, tuple[str, float, float]] | None = None,
) -> list[str]:
    """Net names ERC says have no source. ``nets``: net -> (ref, pin, type) from KiCad's
    netlist (which leaves out #-references); ``powers``: power-symbol reference -> net;
    ``placed``: ``power_symbols()``, to find a power symbol whose reference is not its own
    (``#PWR?``) by where ERC points. Without it such a symbol is not guessed at: a flag on
    the wrong net is worse than none (robot-proto-a: GND's went on VBAT, twice)."""
    of_pin = {(ref, pin): net for net, nodes in nets.items() for ref, pin, _ in nodes}
    found: list[str] = []
    for v in violations:
        if v.get("type") != "power_pin_not_driven":
            continue
        for item in v.get("items", []):
            m = _ITEM.search(item.get("description", ""))
            if not m:
                continue
            ref, pin = m.group(1), m.group(2)
            if not ref.startswith("#"):
                net = of_pin.get((ref, pin))
            elif ref in powers and not ref.endswith("?"):
                net = powers[ref]
            else:
                net = _at(item, placed or {})
            if net and net not in found:
                found.append(net)
    return sorted(found)


def held_back(
    violations: list[dict], nets: dict[str, list[tuple[str, str, str]]]
) -> dict[str, str]:
    """Undriven nets that must not get a flag: net -> why. A ground pin ERC also reports as not
    on a ground net (``ground_pin_not_ground``) is a question for the design, not a missing
    source - force's HX717 has its second AGND pin on the bridge's E- net alone, joined
    to GND only inside the chip (2026-11-09); a flag there would silence the one warning
    that says so."""
    of_pin = {(ref, pin): net for net, nodes in nets.items() for ref, pin, _ in nodes}
    held: dict[str, str] = {}
    for v in violations:
        if v.get("type") != "ground_pin_not_ground":
            continue
        for item in v.get("items", []):
            text = item.get("description", "")
            m = _ITEM.search(text)
            net = of_pin.get((m.group(1), m.group(2))) if m else None
            if net and net not in held:
                name = text[text.find("[") + 1:].split(",")[0] if "[" in text else "ground"
                held[net] = (f"{m.group(1)} pin {m.group(2)} ({name}) is a ground pin on {net}, "
                             "not on the ground net: a question for the design - join it to "
                             "ground, or flag the net by hand if it is meant to be apart")
    # a flag's power-output pin against an output / bidirectional / tri-state pin is ERC's
    # pin_to_pin: one warning traded for another. mini-board (2026-11-10): an LDO's VOUT typed
    # 'output' on +3V3, its CE typed 'bidirectional' on VCOMMON - the symbol is what is wrong
    for net, nodes in nets.items():
        clash = next(((r, p, t) for r, p, t in nodes if t in _CLASHES), None)
        if clash and net not in held:
            held[net] = (f"{clash[0]} pin {clash[1]} is typed '{clash[2]}': a flag would clash "
                         "with it (ERC pin_to_pin) - if that pin feeds the net, type it 'power "
                         "output' in its symbol; if it is an input, 'input'")
    return held


_CLASHES = ("output", "bidirectional", "tri_state")


def _ensure_flag_symbol(root: sexpr.SList, power_lib: Path, newline: str) -> bool:
    lib_symbols = root.find("lib_symbols")
    if lib_symbols is None:
        return False
    if any(s.arg(0) == LIB_ID for s in lib_symbols.find_all("symbol")):
        return True
    source = libindex.library_symbol(power_lib, "PWR_FLAG")  # a file, or KiCad 10's folder
    if source is None:
        return False
    copy = source.clone().relayout(2, newline)
    copy.set_arg(0, LIB_ID, quoted=True)
    lib_symbols.insert_after(copy)
    copy.ws = newline + "\t\t"
    return True


def _next_reference(root: sexpr.SList) -> int:
    used = [int(m.group(1)) for s in root.find_all("symbol")
            for m in [re.fullmatch(r"#FLG0*(\d+)", s.prop("Reference") or "")] if m]  # fmt: skip
    return max(used, default=0) + 1


def _instance(ref: str, x: float, y: float, project: str, sheet_path: str) -> str:
    t = "\t\t"
    text = (
        f"(symbol\n{t}(lib_id {sexpr.quote(LIB_ID)})\n{t}(at {x:g} {y:g} 90)\n{t}(unit 1)\n"
        f"{t}(body_style 1)\n{t}(exclude_from_sim no)\n{t}(in_bom yes)\n{t}(on_board yes)\n"
        f'{t}(in_pos_files yes)\n{t}(dnp no)\n{t}(uuid "{uuid.uuid4()}")\n'
    )
    text += _text_property("Reference", ref, x, y, True, t)
    text += _text_property("Value", "PWR_FLAG", _snap(x - 3.81), _snap(y - 1.27), False, t)
    text += _text_property("Footprint", "", x, y, True, t)
    text += _text_property("Datasheet", "", x, y, True, t)
    text += _text_property(
        "Description", "Special symbol for telling ERC where power comes from", x, y, True, t
    )
    text += f'{t}(pin "1"\n{t}\t(uuid "{uuid.uuid4()}")\n{t})\n'
    text += (
        f"{t}(instances\n{t}\t(project {sexpr.quote(project)}\n"
        f"{t}\t\t(path {sexpr.quote(sheet_path)}\n{t}\t\t\t(reference {sexpr.quote(ref)})\n"
        f"{t}\t\t\t(unit 1)\n{t}\t\t)\n{t}\t)\n{t})\n\t)"
    )
    return text


def pin_point(sheet_root: sexpr.SList, ref: str, number: str, project: str
              ) -> tuple[float, float] | None:  # fmt: skip
    """Where a placed symbol's pin ends on this sheet (what a wire reaches), or None. The
    library frame has y up; the instance turns counter-clockwise by its angle, then mirrors.
    Checked on photogate (2026-10-17): 188 of 191 pins land on a wire end, label or
    junction - the three that do not are joined pin to pin."""
    import math

    from .project import instance_reference

    lib = sheet_root.find("lib_symbols")
    if lib is None:
        return None
    symbols = {s.arg(0): s for s in lib.find_all("symbol")}
    for inst in sheet_root.find_all("symbol"):
        if inst.find("lib_id") is None or instance_reference(inst, project) != ref:
            continue
        s = symbols.get(inst.get("lib_name") or inst.get("lib_id") or "")
        at = inst.find("at")
        if s is None or at is None:
            continue
        x, y, *rest = (float(v) for v in at.atoms()[:3])
        angle = math.radians(rest[0] if rest else 0.0)
        mirror = inst.find("mirror")
        unit = inst.get("unit") or "1"
        for body in s.find_all("symbol"):
            parts = (body.arg(0) or "").rsplit("_", 2)
            if len(parts) == 3 and parts[1] not in ("0", unit):
                continue
            for pin in body.find_all("pin"):
                if pin.get("number") != number or pin.find("at") is None:
                    continue
                px, py = (float(v) for v in pin.find("at").atoms()[:2])
                vx, vy = px, -py
                rx = vx * math.cos(angle) + vy * math.sin(angle)
                ry = -vx * math.sin(angle) + vy * math.cos(angle)
                if mirror is not None and mirror.arg(0) == "x":
                    ry = -ry
                if mirror is not None and mirror.arg(0) == "y":
                    rx = -rx
                return round(x + rx, 4), round(y + ry, 4)
    return None


def add_flags(
    sheet_root: sexpr.SList, sheet_text: str, nets: list[str], power_lib: Path, fallback: str,
    nodes: dict[str, list[tuple[str, str, str]]] | None = None,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """One PWR_FLAG per net, at that net's first power symbol on this sheet - or, for a net
    with none (Net-(U1-VDDA) behind a ferrite bead, photogate 2026-10-17), on the end of
    one of its pins, a power-input pin first (``nodes``: the netlist, net -> (ref, pin, type)).
    Edits the sheet in place; returns (done, not done) as (net, text)."""
    done: list[tuple[str, str]] = []
    skipped: list[tuple[str, str]] = []
    root_uuid = sheet_root.get("uuid") or ""
    newline = "\r\n" if "\r\n" in sheet_text else "\n"
    project = _project_name(sheet_root, fallback)
    powers = power_symbols(sheet_root)
    anchor = ([None] + sheet_root.find_all("symbol"))[-1]
    number = _next_reference(sheet_root)
    for net in nets:
        spot = next(((x, y) for _, (value, x, y) in sorted(powers.items()) if value == net), None)
        where = "on its power symbol"
        if spot is None:
            order = sorted((nodes or {}).get(net, []),
                           key=lambda n: (n[2] != "power_in", n[0], n[1]))  # fmt: skip
            for ref, pin, _ in order:
                spot = pin_point(sheet_root, ref, pin, project)
                if spot is not None:
                    where = f"on the end of {ref} pin {pin}"
                    break
        if spot is None:
            skipped.append((net, "no power symbol or pin of that net is on this sheet - place a "
                                 "PWR_FLAG on it by hand"))  # fmt: skip
            continue
        if not root_uuid or not _ensure_flag_symbol(sheet_root, power_lib, newline):
            skipped.append((net, "KiCad's power library (PWR_FLAG) could not be read"))
            continue
        ref = f"#FLG{number:02d}"
        number += 1
        node = sexpr.parse(
            _instance(ref, spot[0], spot[1], project, f"/{root_uuid}").replace("\n", newline)
        ).root
        sheet_root.insert_after(node, anchor)
        node.ws = newline + "\t"
        anchor = node
        done.append((net, f"PWR_FLAG {ref} placed on {net} at ({spot[0]:g}, {spot[1]:g}) mm, "
                          f"{where}"))  # fmt: skip
    return done, skipped
