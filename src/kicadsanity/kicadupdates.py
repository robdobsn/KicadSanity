"""What KiCad's own updates would change on a board - before anyone runs them.

KiCad's *Update Symbols from Library* lists every symbol it re-copies with "OK", and *Update
PCB from Schematic* lists every symbol it "processes"; either marks the files modified whether
or not anything changed (2026-10-19: "I have really no idea what is going on"). On a
finished board both should change nothing (docs/GUIDELINES.md), so this says, per board:

- **symbols** - the schematic's copies that differ from their library's (what *Update Symbols
  from Library* would replace): pins and drawing, fields, footprint filters; with KiCad's own
  ERC ``lib_symbol_mismatch`` added when the scan ran ERC;
- **board** - what *Update PCB from Schematic* would change, read against KiCad's own netlist
  (``kicad-cli sch export netlist``): footprints added, removed or renamed; a footprint's value,
  library link, fields, BOM / position-file / do-not-populate settings; its pads' nets, pin
  names and pin types; and the notes KiCad keeps on a footprint (footprint filters, units),
  marked ``notes`` - they change nothing that is made.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from . import components, kicadcli, sexpr, signatures
from .kicadenv import KiCadEnv
from .project import Project

SYMBOLS, BOARD = "symbols", "board"


@dataclass
class Change:
    update: str  # SYMBOLS | BOARD
    ref: str
    what: str
    notes: bool = False  # only KiCad's notes on the footprint: nothing made changes

    def to_dict(self) -> dict:
        return asdict(self)


# -- the netlist, as KiCad makes it -------------------------------------------------------


def _netlist(env: KiCadEnv, schematic: Path) -> sexpr.SList | None:
    with tempfile.TemporaryDirectory(prefix="kcs-") as tmp, kicadcli.no_new_prl(schematic):
        out = Path(tmp) / "board.net"
        cmd = [str(env.install.cli), "sch", "export", "netlist", "--format", "kicadsexpr",
               "-o", str(out), str(schematic)]  # fmt: skip
        try:
            subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            return sexpr.parse(out.read_text(encoding="utf-8")).root
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return None


def _comps(net: sexpr.SList) -> dict[str, dict]:
    out: dict[str, dict] = {}
    comps = net.find("components")
    for c in comps.find_all("comp") if comps is not None else []:
        fields = {}
        holder = c.find("fields")
        for f in holder.find_all("field") if holder is not None else []:
            name = f.find("name")
            fields[name.arg(0) if name is not None else ""] = (f.atoms() or [""])[0]
        props = {p.find("name").arg(0): (p.find("value").arg(0) if p.find("value") else "")
                 for p in c.find_all("property") if p.find("name") is not None}  # fmt: skip
        sheet = c.find("sheetpath")
        stamps = [t.arg(0) for t in c.find_all("tstamps")] + [
            t.arg(0) for u in c.find_all("units") for t in u.walk() if t.head == "tstamps"]
        out[c.get("ref") or ""] = {
            "value": c.get("value") or "", "footprint": c.get("footprint") or "",
            "fields": fields, "props": props,
            "path": (sheet.get("tstamps") if sheet is not None else "/") or "/",
            "stamps": stamps,
        }  # fmt: skip
    return out


def _nodes(net: sexpr.SList) -> dict[tuple[str, str], tuple[str, str, str]]:
    """(reference, pin) -> (net, pin name, pin type), as KiCad writes them onto the pads."""
    out = {}
    nets = net.find("nets")
    for n in nets.find_all("net") if nets is not None else []:
        name = n.get("name") or ""
        for node in n.find_all("node"):
            out[(node.get("ref") or "", node.get("pin") or "")] = (
                name, node.get("pinfunction") or "", node.get("pintype") or "")
    return out


# -- Update PCB from Schematic ---------------------------------------------------------------

_NOT_COPIED = {"Reference", "Value", "Footprint"}


def _flags(attrs: set[str], props: dict) -> list[str]:
    """What Update PCB would change in the BOM / position-file / DNP settings."""
    said = []
    for prop, attr, on, off in (("exclude_from_bom", "exclude_from_bom", "out of the BOM",
                                 "into the BOM"),
                                ("exclude_from_pos_files", "exclude_from_pos_files",
                                 "out of the position files", "into the position files"),
                                ("dnp", "dnp", "do-not-populate", "populated")):  # fmt: skip
        want = prop in props
        if want != (attr in attrs):
            said.append(on if want else off)
    return said


def board_changes(project: Project, env: KiCadEnv, netlist: sexpr.SList | None = None) -> list[Change] | None:  # noqa: E501
    """What *Update PCB from Schematic* would change; None when KiCad could not make the
    netlist."""
    if project.schematic is None or project.board is None:
        return []
    net = netlist if netlist is not None else _netlist(env, project.schematic.root_file)
    if net is None:
        return None
    comps, nodes = _comps(net), _nodes(net)
    board = sexpr.load(project.board.file).root
    out: list[Change] = []
    seen: set[str] = set()
    for fp in board.find_all("footprint"):
        ref = fp.prop("Reference") or ""
        attr = fp.find("attr")
        attrs = set(attr.atoms()) if attr is not None else set()
        comp = comps.get(ref)
        if comp is None:
            if "board_only" not in attrs:
                out.append(Change(BOARD, ref, "footprint with no symbol: removed if 'Delete "
                                  "footprints with no symbols' is ticked"))  # fmt: skip
            continue
        seen.add(ref)
        if (fp.prop("Value") or "") != comp["value"]:
            out.append(Change(BOARD, ref, f"value {fp.prop('Value')!r} -> {comp['value']!r}"))
        if comp["footprint"] and (fp.arg(0) or "") != comp["footprint"]:
            out.append(Change(BOARD, ref, f"footprint {fp.arg(0)} -> {comp['footprint']}"))
        own = {p.arg(0) or "": p.arg(1) or "" for p in fp.find_all("property")}
        for name, value in comp["fields"].items():
            if name in _NOT_COPIED:
                continue
            if own.get(name, None) != value and not (name == "Datasheet" and value in ("", "~")
                                                     and own.get(name, "") in ("", "~")):  # fmt: skip  # noqa: E501
                was = own.get(name)
                out.append(Change(BOARD, ref, f"field '{name}' "
                                  + (f"{was!r} -> {value!r}" if was is not None else f"added ({value!r})")))  # fmt: skip  # noqa: E501
        for words in _flags(attrs, comp["props"]):
            out.append(Change(BOARD, ref, f"now {words}"))
        filters = comp["props"].get("ki_fp_filters", "")
        if filters and own.get("ki_fp_filters", "") != filters:
            out.append(Change(BOARD, ref, f"footprint filters -> {filters!r}", notes=True))
        for pad in fp.find_all("pad"):
            number = pad.arg(0) or ""
            if not number:
                continue
            want = nodes.get((ref, number))
            if want is None:
                continue  # a pad no pin uses (a mounting tab with no MP pin): left as it is
            has = (pad.get("net") or "", pad.get("pinfunction") or "", pad.get("pintype") or "")
            if has[0] != want[0]:
                out.append(Change(BOARD, ref, f"pad {number} net {has[0] or '(none)'!r} -> "
                                  f"{want[0]!r}"))  # fmt: skip
            if has[1] != want[1] or has[2] != want[2]:
                out.append(Change(BOARD, ref, f"pad {number} pin name / type "
                                  f"{has[1] or '-'}/{has[2] or '-'} -> {want[1]}/{want[2]}",
                                  notes=True))  # fmt: skip
    for ref, comp in sorted(comps.items()):
        if ref not in seen and comp["footprint"] and not ref.startswith("#"):
            out.append(Change(BOARD, ref, f"footprint {comp['footprint']} added"))
    return _merged(out)


def _merged(changes: list[Change]) -> list[Change]:
    """One line per part and kind of note: 'pad 1/2/3/4 pin name / type' as one."""
    out: list[Change] = []
    for c in changes:
        if c.notes and "pin name / type" in c.what:
            twin = next((o for o in out if o.ref == c.ref and o.notes
                         and o.what.startswith("pins' names / types")), None)  # fmt: skip
            if twin is None:
                out.append(Change(c.update, c.ref, "pins' names / types", True))
            continue
        out.append(c)
    return out


# -- Update Symbols from Library ------------------------------------------------------------


def _props(node) -> dict[str, str]:
    return {p.arg(0) or "": p.arg(1) or "" for p in node.find_all("property")
            if (p.arg(0) or "") not in ("Reference", "Value")}  # fmt: skip


def symbol_changes(project: Project, env: KiCadEnv,
                   erc_mismatch: list[str] | None = None) -> list[Change]:  # fmt: skip
    """The schematic's symbol copies that differ from their library's: what *Update Symbols
    from Library* would replace. ``erc_mismatch``: references KiCad's ERC reported as
    'does not match copy in library', when the scan ran ERC."""
    if project.schematic is None:
        return []
    _, tables = env.for_project(project.dir)
    nodes, lib_names = components._embedded_nodes(project)
    out: list[Change] = []
    said: dict[str, list[str]] = {}
    seen: set[str] = set()
    for s in project.schematic.symbols:
        if ":" not in s.lib_id or s.lib_id in seen:
            continue
        seen.add(s.lib_id)
        nick, _, name = s.lib_id.partition(":")
        row = tables.symbols.get(nick)
        own = nodes.get(s.sheet_file, {})
        copy = own.get(lib_names.get(s.uuid, "")) or own.get(s.lib_id)
        if row is None or row.path is None or copy is None:
            continue  # no library to update from: P-SYM-02 / P-SYM-03's
        library = components.library_symbol(row.path, name)
        if library is None:
            continue
        words = []
        verdict, notes = signatures.compare("symbol", copy, library)
        if verdict != signatures.IDENTICAL:
            words += notes[:2]
        mine, theirs = _props(copy), _props(library)
        differ = sorted(k for k in set(mine) | set(theirs) if mine.get(k, "") != theirs.get(k, "")
                        and k != "Footprint")  # fmt: skip
        if differ:
            words.append("fields " + ", ".join(differ[:4]) + (" ..." if len(differ) > 4 else ""))
        if words:
            said[s.lib_id] = words
    refs: dict[str, list[str]] = {}
    for s in project.schematic.symbols:
        refs.setdefault(s.lib_id, []).append(s.ref)
    for lib_id, words in sorted(said.items()):
        who = sorted(set(refs.get(lib_id, [])))
        out.append(Change(SYMBOLS, ", ".join(who[:6]) + (" ..." if len(who) > 6 else ""),
                          f"{lib_id}: {'; '.join(words)}"))  # fmt: skip
    for ref in sorted(set(erc_mismatch or []) - {r for c in out for r in c.ref.split(", ")}):
        out.append(Change(SYMBOLS, ref, "KiCad's ERC: does not match the copy in its library"))
    return out


# -- both, for the scan ----------------------------------------------------------------------


def predict(project: Project, env: KiCadEnv, erc_mismatch: list[str] | None = None) -> dict:
    """The scan's ``kicad_updates`` block."""
    symbols = symbol_changes(project, env, erc_mismatch)
    board = board_changes(project, env)
    out = {"symbols": [c.to_dict() for c in symbols],
           "board": [c.to_dict() for c in board] if board is not None else None}  # fmt: skip
    out["label"] = label(out)
    return out


def label(block: dict) -> str:
    """'nothing to change', or what would: '3 symbol(s); 2 board change(s), 4 note(s)'."""
    symbols, board = block.get("symbols") or [], block.get("board")
    if board is None:
        return f"{len(symbols)} symbol(s); board not checked (KiCad made no netlist)"
    real = [c for c in board if not c.get("notes")]
    notes = len(board) - len(real)
    if not symbols and not board:
        return "nothing to change"
    bits = []
    if symbols:
        bits.append(f"{len(symbols)} symbol(s) from the library")
    if real:
        bits.append(f"{len(real)} board change(s)")
    if notes:
        bits.append(f"{notes} footprint note(s)")
    return "; ".join(bits)


def erc_mismatch_refs(violations: list[dict]) -> list[str]:
    """References in KiCad ERC's 'lib_symbol_mismatch' findings ('Symbol U4 [...]')."""
    out = []
    for v in violations:
        if v.get("type") != "lib_symbol_mismatch":
            continue
        for item in v.get("items", []):
            m = re.match(r"Symbol (\S+)", item.get("description", ""))
            if m:
                out.append(m.group(1))
    return out
