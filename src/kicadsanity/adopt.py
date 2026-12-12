"""F-ADOPT (PLAN-SYNC §8): a board's own libraries emptied into shared ones, the board relinked,
its libraries removed.

For every placed part that comes from a board library:

1. look for the same part in a shared library - the home library first, then KiCad's own,
   no other once KiCad knows the home library - by its name and by the names a KiCad 5
   rescue library gives
   (``C-CTL-rescue`` -> ``C``; ``Ferrite_Bead-Device`` -> ``Device:Ferrite_Bead``). A symbol
   matches only with the same pins (numbers, names, types) drawn in the same places (the
   wires must still reach them); a footprint only with the same pads. Found: relinked to it.
2. not found: moved into the home library under its own name - ``<name>_<board>`` when a
   different part has the name - from the BOARD's copy (what is built is what is kept): a
   symbol from the schematic's own copy, a footprint exported by KiCad from the board, its
   3D models put as files in the library's .3dshapes folder and linked. Recorded in the
   library's ``parts-provenance.toml``.
3. the board relinked (``libops._relink``, with its guards), the board library's table rows
   and files removed once nothing in the folder uses them.

Two plans: the library's additions (``plan_library``, written first - nothing uses them until
the board is relinked) and the board's relink and removals (``plan_board``, proved on a copy).
Parts with no library at all are F-PROMOTE's (``kcs promote``).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import components, embed, gitops, libindex, modellink, sexpr, signatures, sync
from .fixes import Action, FixPlan, _Docs
from .kicadenv import KiCadEnv, LibTables, resolve_model
from .libops import one_symbol_file
from .project import Project, read_project
from .promote import Destination, _export_footprints, default_destination

SYMBOL, FOOTPRINT = sync.SYMBOL, sync.FOOTPRINT
MATCHED, MOVED, NOT_DONE = "matched", "moved in", "not done"


@dataclass
class Move:
    kind: str
    old_id: str
    refs: list[str]
    how: str = NOT_DONE
    new_id: str = ""
    why: str = ""  # for a person: what it was matched to, why it was moved in, why not done
    keeper: sexpr.SList | None = None  # the symbol the schematic's copy becomes
    file: Path | None = None  # a moved-in part's new library file
    text: str = ""
    near: list[str] = field(default_factory=list)  # pads in the same places, sized otherwise


@dataclass
class Adoption:
    project: Project
    dest: Destination
    moves: list[Move] = field(default_factory=list)
    libraries: list[sync.BoardLibrary] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    # 3D model files the moved-in footprints link to, for the library's .3dshapes folder
    model_files: dict[Path, bytes] = field(default_factory=dict)


def _candidates(name: str, libraries: set[str] = frozenset(), board: str = "") -> list[tuple[str, str]]:  # noqa: E501
    """(library or '', name) the part may be known by in a shared library: the name itself; a
    part an earlier adoption moved in (``<name>_<board>``); and, for KiCad 5's rescued
    symbols only, the name before the rescue: ``C-CTL-rescue`` -> ``C``,
    ``SK6812Side-Shared-CTL-rescue`` -> ``Shared:SK6812Side``, ``Ferrite_Bead-Device``
    -> ``Device:Ferrite_Bead`` (when 'Device' is a library) - longest name first. A name like
    ``SK6805-EC15`` is never cut down to ``SK6805``: that is another part."""
    out = [("", name)]
    clean = _clean_name(name)
    if board:
        out += [("", f"{clean}_{_safe(board)}"), ("", f"{name}_{_safe(board)}")]
    parts = name.split("-")
    rescued = name.endswith("-rescue")
    for i in range(len(parts) - 1, 0, -1):
        head = "-".join(parts[:i])
        if rescued:
            if parts[i] in libraries:
                out.append((parts[i], head))
            out.append(("", head))
        elif i == len(parts) - 1 and parts[i] in libraries:  # '<name>-<library>'
            out.append((parts[i], head))
    seen: set[tuple[str, str]] = set()
    return [c for c in out if not (c in seen or seen.add(c))]


def _safe(board: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", board)


def _clean_name(name: str) -> str:
    """A moved-in part's name: a rescue library's suffix dropped (``C-CTL-rescue`` -> ``C``,
    ``SK6812Side-Shared-CTL-rescue`` -> ``SK6812Side``)."""
    return name.split("-")[0] if name.endswith("-rescue") and "-" in name else name


def _shared_rows(rows: dict, project_dir: Path, first: str) -> list[tuple[str, object]]:
    """The shared libraries to search: the home library first, then KiCad's own. Once the home
    library is known to KiCad, no other library: a board linked to a library outside its home
    (a person's own, say) would not open on another computer (liquid-sensor 2026-11-15:
    parts matched in 'My Footprints' beside shared-kicad-library)."""
    usable = [(n, r) for n, r in rows.items() if r.path is not None and not r.disabled
              and not sync.is_board_library(r, project_dir)]  # fmt: skip
    home = rows.get(first)
    if home is not None and home.path is not None:
        root = home.path.parent
        usable = [(n, r) for n, r in usable if r.is_stock or r.path.is_relative_to(root)]
    return sorted(usable, key=lambda nr: (nr[0] != first, not nr[1].is_stock, nr[0]))


def _pins(node) -> list:
    return signatures.symbol_logical(node)["pins"]


def _maker_number(node) -> str:
    from . import partfields

    return partfields.mpn({p.arg(0) or "": p.arg(1) or "" for p in node.find_all("property")})


def find_symbol(node, name: str, tables: LibTables, project_dir: Path, first: str,
                board: str = ""):  # fmt: skip
    """(lib id, library symbol) a board's symbol is the same as - same pins drawn in the same
    places, and no other maker's number - or None."""
    from .standards import same_drawing

    rows = _shared_rows(tables.symbols, project_dir, first)
    by_nick = dict(rows)
    mine = re.sub(r"\W", "", _maker_number(node)).lower()
    for lib, wanted in _candidates(name, set(by_nick), board):
        where = [(lib, by_nick[lib])] if lib and lib in by_nick else rows
        for nick, row in where:
            if wanted not in libindex.symbol_names(row.path):
                continue
            other = components.library_symbol(row.path, wanted)
            if other is None or _pins(other) != _pins(node) or not same_drawing(node, other):
                continue
            theirs = re.sub(r"\W", "", _maker_number(other)).lower()
            if mine and theirs and mine != theirs:
                continue  # the same pins, but another part (SK6805 for SK6805-EC15)
            return f"{nick}:{wanted}", other
    return None


def _pads_only_sized(words: list[str]) -> bool:
    """A footprint difference that is only pad sizes: the pads are where the board's are."""
    return bool(words) and all(re.match(r"pad \S+ (width|height):", w) for w in words)


def find_footprint(node, name: str, tables: LibTables, project_dir: Path, first: str,
                   board: str = "", near: list[str] | None = None) -> str:  # fmt: skip
    """The lib id of a shared footprint with the same pads as the board's copy, or ''. KiCad
    renamed its own footprints after KiCad 5 (``R_0603`` -> ``R_0603_1608Metric``), so its
    libraries are searched for names that begin with the old one too. A footprint whose pads
    are in the same places but sized otherwise is a change of copper - not taken, but named in
    ``near`` for a person."""
    rows = _shared_rows(tables.footprints, project_dir, first)
    libraries = {n for n, _ in rows}

    def look(nick: str, row, wanted: str) -> str:
        file = row.path / f"{wanted}.kicad_mod"
        try:
            other = sexpr.load(file).root
        except (OSError, ValueError):
            return ""
        found = components.compare_footprint(node, other)
        if found.state != components.PADS_DIFFER:
            return f"{nick}:{wanted}"
        if near is not None and _pads_only_sized(found.differences):
            near.append(f"{nick}:{wanted}")
        return ""

    names = _candidates(name, libraries, board)
    for lib, wanted in names:
        where = [(n, r) for n, r in rows if n == lib] if lib else rows
        for nick, row in where or rows:
            if (row.path / f"{wanted}.kicad_mod").is_file():
                hit = look(nick, row, wanted)
                if hit:
                    return hit
    for lib, wanted in names:  # KiCad's own, under the name it has had since KiCad 6
        for nick, row in rows:
            if not row.is_stock or (lib and nick != lib):
                continue
            for other in sorted(libindex.footprint_names(row.path)):
                if other.startswith(f"{wanted}_"):
                    hit = look(nick, row, other)
                    if hit:
                        return hit
    return ""


def _free_name(name: str, taken, board: str) -> str:
    if not taken(name):
        return name
    base = f"{name}_{_safe(board)}"
    candidate, n = base, 2
    while taken(candidate):
        candidate, n = f"{base}_{n}", n + 1
    return candidate


def _link_models(node: sexpr.SList, env: KiCadEnv, project: Project, placer: modellink.Placer,
                 board_root: sexpr.SList | None) -> list[str]:  # fmt: skip
    """A moved-in footprint links its 3D models as files in the library's .3dshapes folder
    (GUIDELINES section 2): a model read from a file, or embedded in the board, is put there and
    the footprint pointed at it. Returns what could not be found."""
    variables, _ = env.for_project(project.dir)
    embedded = {f.name: f for f in embed.read_embedded(node) if not f.is_stub}
    missing = []
    for model in list(node.find_all("model")):
        ref = model.arg(0) or ""
        found = resolve_model(ref, variables, project.dir, set(embedded) | _board_names(board_root))
        if found.kind == "stock":
            continue
        data, name = None, ""
        if found.kind == "embedded":
            name = ref[len(embed.EMBED_SCHEME) :]
            hit = embedded.get(name) or next(
                (f for f in (embed.read_embedded(board_root) if board_root is not None else [])
                 if f.name == name and not f.is_stub), None)  # fmt: skip
            data = hit.data if hit is not None else None
        elif found.path is not None and found.path.is_file():
            name, data = found.path.name, found.path.read_bytes()
        if data is None:
            missing.append(ref)
            continue
        model.set_arg(0, placer.put(name, data), quoted=True)
    for block in node.find_all("embedded_files"):
        for entry in list(block.find_all("file")):
            if entry.get("type") == "model":
                block.remove(entry)
        if not block.find_all("file"):
            node.remove(block)
    return missing


def _board_names(board_root: sexpr.SList | None) -> set[str]:
    block = board_root.find("embedded_files") if board_root is not None else None
    return {f.get("name") or "" for f in block.find_all("file")} if block is not None else set()


def plan(project_path: Path, env: KiCadEnv, home: Path) -> Adoption:
    """Work out, for every placed part from a board library, where it goes. Writes nothing."""
    project = read_project(project_path)
    dest = default_destination(home, env)
    found = sync.detect(project, env, home)
    out = Adoption(project, dest, libraries=found.libraries)
    _, tables = env.for_project(project.dir)
    board_libs = {(lib.kind, lib.nickname) for lib in found.libraries}
    board = project.name

    def symbol_taken(n: str) -> bool:
        return (dest.symbol_file / f"{n}.kicad_sym").is_file() or any(
            m.kind == SYMBOL and m.new_id == f"{dest.nickname}:{n}" for m in out.moves)

    def footprint_taken(n: str) -> bool:
        return (dest.footprint_dir / f"{n}.kicad_mod").is_file() or any(
            m.kind == FOOTPRINT and m.new_id == f"{dest.footprint_nickname}:{n}"
            for m in out.moves)  # fmt: skip

    # -- footprints first: a moved-in symbol's Footprint field follows them ----------------
    to_export: list[dict] = []
    home = modellink.home_for(dest.library_root, env, dest.footprint_dir)
    placer = modellink.Placer(home, out.model_files)
    board_root = None
    if project.board:
        board_root = sexpr.load(project.board.file).root
        nodes = {fp.prop("Reference") or "": fp for fp in board_root.find_all("footprint")}
        by_id: dict[str, list[str]] = {}
        for fp in project.board.footprints:
            if (FOOTPRINT, fp.nickname) in board_libs:
                by_id.setdefault(fp.fpid, []).append(fp.ref)
        for old_id, refs in sorted(by_id.items()):
            name = old_id.partition(":")[2]
            move = Move(FOOTPRINT, old_id, sorted(refs, key=sync._ref_key))
            node = nodes.get(move.refs[0])
            near: list[str] = []
            twin = (find_footprint(node, name, tables, project.dir, dest.footprint_nickname,
                                   board, near)
                    if node else "")  # fmt: skip
            if twin:
                move.how, move.new_id, move.why = MATCHED, twin, f"the same pads as {twin}"
            else:
                if near:
                    move.near = near
                new = _free_name(_clean_name(name), footprint_taken, board)
                move.how, move.new_id = MOVED, f"{dest.footprint_nickname}:{new}"
                move.file = dest.footprint_dir / f"{new}.kicad_mod"
                move.why = (f"moved in as {move.new_id}" + ("" if new == name else
                            f" ({name} is another part's name there)"))  # fmt: skip
                to_export.append({"ref": move.refs[0], "name": new})
            out.moves.append(move)
    if to_export:
        texts, failed, error = _export_footprints(
            env, project.board.file.read_text(encoding="utf-8"), project.board.file.name,
            to_export)  # fmt: skip
        if error:
            out.problems.append(error)
        for item in failed:
            out.problems.append(f"{item['ref']}: {item['reason']}")
        for move in out.moves:
            if move.how != MOVED or move.kind != FOOTPRINT:
                continue
            text = texts.get(move.new_id.partition(":")[2])
            if text is None:
                move.how, move.why = NOT_DONE, "KiCad could not export it from the board"
                continue
            node = sexpr.parse(text).root
            if home.problem:
                lost = [m.arg(0) or "" for m in node.find_all("model")]
                move.why += f"; 3D model(s) not linked: {home.problem}"
            else:
                lost = _link_models(node, env, project, placer, board_root)
            if lost and not home.problem:
                move.why += f"; 3D model(s) not found to link: {', '.join(lost)}"
            move.text = node.dumps()
    fp_map = {m.old_id: m.new_id for m in out.moves if m.kind == FOOTPRINT and m.how != NOT_DONE}

    # -- symbols ---------------------------------------------------------------------------
    if project.schematic:
        nodes_by_sheet, _ = components._embedded_nodes(project)
        copies: dict[str, sexpr.SList] = {}
        for sheet_nodes in nodes_by_sheet.values():
            copies.update(sheet_nodes)
        by_id = {}
        for s in project.schematic.symbols:
            nick = s.lib_id.partition(":")[0] if ":" in s.lib_id else ""
            if (SYMBOL, nick) in board_libs:
                by_id.setdefault(s.lib_id, set()).add(s.ref)
        for old_id, refs in sorted(by_id.items()):
            name = old_id.partition(":")[2]
            move = Move(SYMBOL, old_id, sorted(refs, key=sync._ref_key))
            node = copies.get(old_id)
            if node is None:
                move.why = "the schematic has no copy of it"
                out.moves.append(move)
                continue
            twin = find_symbol(node, name, tables, project.dir, dest.nickname, board)
            if twin:
                move.how, move.new_id, move.keeper = MATCHED, twin[0], twin[1]
                move.why = f"the same pins, drawn the same, as {twin[0]}"
            else:
                from .settle import renamed

                new = _free_name(_clean_name(name), symbol_taken, board)
                bare = node.clone()  # the schematic's copy is 'Nick:Name', its units 'Name_0_1'
                bare.set_arg(0, name, quoted=True)
                keeper = renamed(bare, new)
                fp_field = keeper.prop("Footprint") or ""
                if fp_field in fp_map:
                    keeper.set_prop("Footprint", fp_map[fp_field])
                elif fp_field.partition(":")[0] in {n for k, n in board_libs if k == FOOTPRINT}:
                    keeper.set_prop("Footprint", "")  # it named a board library: gone
                move.how, move.new_id, move.keeper = MOVED, f"{dest.nickname}:{new}", keeper
                move.file = dest.symbol_file / f"{new}.kicad_sym"
                move.text = one_symbol_file(keeper)
                move.why = (f"moved in as {move.new_id}" + (
                    "" if new == name else f" ({_clean_name(name)} is another part's name "
                    "there, or one drawn differently)" if new != _clean_name(name) else
                    " (its rescue suffix dropped)"))  # fmt: skip
            out.moves.append(move)
    return out


def plan_library(adoption: Adoption) -> FixPlan:
    """The library's additions: one file per moved-in part, and where each came from."""
    from .parts.record import Provenance, provenance_text

    project = adoption.project
    out = FixPlan(project=adoption.dest.library_root.name)
    out.files.update(adoption.model_files)
    prov_file = adoption.dest.library_root / "parts-provenance.toml"
    prov_text = prov_file.read_text(encoding="utf-8") if prov_file.is_file() else ""
    commit = gitops.head(project.dir)[:12]
    root = gitops._git(project.dir, "rev-parse", "--show-toplevel").stdout.strip()
    try:
        where = project.pro.parent.resolve().relative_to(Path(root).resolve()).as_posix()
        repo = Path(root).name
    except (ValueError, OSError):
        where, repo = project.pro.parent.name, ""
    for move in adoption.moves:
        if move.how != MOVED or not move.text or move.file is None:
            continue
        out.edits[move.file] = ("", move.text)
        out.actions.append(Action("F-ADOPT", move.new_id, f"{move.kind} {move.old_id} "
                                  f"({', '.join(move.refs[:6])}) {move.why}"))  # fmt: skip
        nick, name = move.new_id.split(":", 1)
        prov = Provenance(
            source="board library",
            origin=f"{repo}/{where} @ {commit or 'uncommitted'}: {move.old_id} "
                   f"(the board's copy)",
            retrieved=date.today().isoformat(),
            sha256=hashlib.sha256(move.text.encode()).hexdigest(),
        )  # fmt: skip
        prov_text = provenance_text(prov_text, f"{move.kind}:{nick}/{name}", prov, [])
    moved_in = bool(out.edits)
    _follow_footprints(adoption, out)
    if moved_in:
        before = prov_file.read_text(encoding="utf-8") if prov_file.is_file() else ""
        out.edits[prov_file] = (before, prov_text)
    return out


def _follow_footprints(adoption: Adoption, out: FixPlan) -> None:
    """Symbols already in the home library whose Footprint field names a footprint of the
    board's library follow it to where it went - with the same map as the board and its
    schematic, never by name alone (liquid-sensor 2026-11-15: F-PROMOTE had written 34
    symbols naming the import's own library; a guess by name would have linked U5 to another
    part's SOT-23-3)."""
    fp_map = {m.old_id: m.new_id for m in adoption.moves
              if m.kind == FOOTPRINT and m.how != NOT_DONE}  # fmt: skip
    folder = adoption.dest.symbol_file
    if not fp_map or not folder.is_dir():
        return
    nicknames = {old.partition(":")[0] for old in fp_map}
    for path in sorted(folder.glob("*.kicad_sym")):
        before = path.read_text(encoding="utf-8")
        if not any(f'"{nick}:' in before for nick in nicknames):
            continue
        doc = sexpr.parse(before)
        changed = []
        for symbol in doc.root.find_all("symbol"):
            old = symbol.prop("Footprint") or ""
            if old in fp_map:
                symbol.set_prop("Footprint", fp_map[old])
                changed.append(f"{symbol.arg(0)}: Footprint {old} -> {fp_map[old]}")
        if changed:
            out.edits[path] = (before, doc.dumps())
            out.actions += [Action("F-ADOPT", path.stem, line) for line in changed]


def _without_rows(text: str, nicknames: set[str]) -> str:
    """A library table with the rows for ``nicknames`` taken out (quoted or not)."""
    for nick in nicknames:
        text = re.sub(r'^[ \t]*\(lib \(name "?' + re.escape(nick) + r'"?\).*\r?\n', "", text,
                      flags=re.MULTILINE)  # fmt: skip
    return text


def plan_board(adoption: Adoption, env: KiCadEnv) -> FixPlan:
    """The board relinked to where its parts went, and its own libraries removed - those whose
    every placed part found a home, and that no other project in the folder still uses."""
    from .catalogue import Catalogue
    from .libops import _relink

    project = adoption.project
    out = FixPlan(project=project.name)
    docs = _Docs()
    cat = Catalogue()
    for move in adoption.moves:
        if move.how == NOT_DONE:
            out.skipped.append(Action("F-ADOPT", move.old_id, move.why or "not done"))
            continue
        _relink(cat, docs, out, "F-ADOPT", move.old_id, move.new_id, move.kind,
                move.keeper if move.kind == SYMBOL else None, project.pro, env)  # fmt: skip
    left = {(m.kind, m.old_id.partition(":")[0]) for m in adoption.moves if m.how == NOT_DONE}
    others = [p for p in project.dir.glob("*.kicad_pro") if p.resolve() != project.pro.resolve()]
    for other in others:  # two projects sharing one folder share its tables (CTL-Foot)
        try:
            found = sync.detect(read_project(other), env)
        except Exception:  # an unreadable sibling keeps the libraries where they are
            left |= {(lib.kind, lib.nickname) for lib in adoption.libraries}
            continue
        left |= {(lib.kind, lib.nickname) for lib in found.libraries if lib.refs}
    removed = {"symbol": set(), "footprint": set()}
    for lib in adoption.libraries:
        if (lib.kind, lib.nickname) in left:
            out.skipped.append(Action("F-ADOPT", lib.label, "kept: a part from it found no "
                                      "home, or another project in the folder uses it"))  # fmt: skip  # noqa: E501
            continue
        removed[lib.kind].add(lib.nickname)
        if lib.path is not None and lib.path.exists():
            files = sorted(p for p in lib.path.rglob("*") if p.is_file()) if lib.path.is_dir() \
                else [lib.path]  # fmt: skip
            out.deletes += files
        out.actions.append(Action("F-ADOPT", lib.label, "the board's own library removed: its "
                                  "table row and its files"))  # fmt: skip
    for kind, table_name in (("symbol", "sym-lib-table"), ("footprint", "fp-lib-table")):
        if not removed[kind]:
            continue
        table = project.dir / table_name
        if not table.is_file():
            continue
        text = table.read_text(encoding="utf-8")
        after = _without_rows(text, removed[kind])
        if re.search(r"\(lib ", after):
            out.edits[table] = (text, after)
        else:
            out.deletes.append(table)  # nothing left in it
    out.edits |= docs.edits()
    return out
