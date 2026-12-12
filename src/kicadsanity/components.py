"""One record per component: its symbol, its footprint and its 3D models - where each comes
from, whether the board's own copy is the same as the library's, and what else is odd - and
every count is a total of these records (PLAN-COMPONENTS.md).

A component is a reference designator of THIS project: a symbol in a sheet that is used twice
is two components (its instances), a footprint on the board without a symbol is one too. The
board's footprint is joined to its symbol through the board's link to the schematic (its
``path``), else by reference.

Every state is decided here and only here: the dashboard, the Parts tab and ``kcs parts`` show
it, they do not work it out again.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import classify, embed, libindex, modelalign, partfields, sexpr, signatures, stepgeom, swap
from .kicadenv import KiCadEnv, LibRow, resolve_model
from .project import FootprintUse, Project, SymbolUse, read_project, split_lib_id

# -- the states (PLAN-COMPONENTS §4) ---------------------------------------------------------

# a link
RESOLVES = "resolves"
NICKNAME_UNKNOWN = "nickname-unknown"
FOLDER_MISSING = "folder-missing"
NAME_NOT_IN_LIBRARY = "name-not-in-library"
NO_NICKNAME = "no-nickname"
# the board's copy against the library's
IDENTICAL = "identical"
DRAWING_ONLY = "drawing-only"
PINS_DIFFER = "pins-differ"  # numbers or names: what is connected
PIN_TYPES_DIFFER = "pin-types-differ"  # electrical types only: what ERC checks, not the board
FOOTPRINT_FIELD_DIFFERS = "footprint-field-differs"
ATTRIBUTES_DIFFER = "attributes-differ"
PADS_DIFFER = "pads-differ"
DRAWING_DIFFERS = "drawing-differs"
MODEL_REFERENCE_DIFFERS = "model-reference-differs"
NOT_COMPARED = "not-compared"
# a 3D model: where
LIBRARY_FILE, EMBEDDED, KICAD, FILE, NOT_FOUND, NONE, NONE_NEEDED = (
    "library-file", "embedded", "kicad", "file", "not-found", "none", "none-needed",
)  # fmt: skip
# a 3D model against the library footprint's model
SAME_MODEL_SAME_PLACEMENT = "same-model-same-placement"
SAME_MODEL_MOVED = "same-model-moved"
OTHER_MODEL = "other-model"
LIBRARY_HAS_NONE = "library-has-none"
# a 3D model's placement
ON_ITS_PADS, OFF_ITS_PADS, NOT_CHECKED = "on-its-pads", "off-its-pads", "not-checked"


@dataclass
class Link:
    lib_id: str
    state: str
    nickname: str = ""
    library: str = ""  # the folder or file it leads to
    stock: bool = False  # one of KiCad's own libraries
    board_table: bool = False  # this board's own library table defines the nickname
    shadows_global: str = ""  # ... and the global table has it too, leading here
    detail: str = ""


@dataclass
class Compared:
    state: str
    differences: list[str] = field(default_factory=list)


@dataclass
class SymbolPart:
    link: Link
    units: list[int]
    own_copy: bool
    vs_library: Compared
    elsewhere: list[str] = field(default_factory=list)  # "Nick:Name (identical)" ...


@dataclass
class FootprintPart:
    link: Link
    side: str
    vs_library: Compared
    elsewhere: list[str] = field(default_factory=list)


@dataclass
class ModelPart:
    reference: str
    where: str
    vs_library_model: str
    placement: str
    detail: str = ""


@dataclass
class Component:
    ref: str
    value: str
    symbol: SymbolPart | None
    footprint: FootprintPart | None
    models: list[ModelPart]
    fields: dict[str, str] = field(default_factory=dict)
    anomalies: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# -- reading libraries, keyed on what the files are (size + mtime), never on the path alone --

_SYMBOL_FILES: dict[tuple, dict[str, sexpr.SList]] = {}


def _stamp(path: Path) -> tuple:
    st = path.stat()
    return (str(path), st.st_size, st.st_mtime_ns)


def _symbols_in(path: Path) -> dict[str, sexpr.SList]:
    key = _stamp(path)
    if key not in _SYMBOL_FILES:
        _SYMBOL_FILES[key] = {s.arg(0) or "": s for s in sexpr.load(path).root.find_all("symbol")}
    return _SYMBOL_FILES[key]


def library_symbol(lib: Path, name: str) -> sexpr.SList | None:
    """A symbol from a .kicad_sym file or a .kicad_symdir, flattened when it ``extends``
    another (the copy in a schematic is always flattened)."""
    if lib.is_dir():
        file = lib / f"{name}.kicad_sym"
        found = _symbols_in(file).get(name) if file.is_file() else None
        if found is None:  # a file named otherwise
            for f in sorted(lib.glob("*.kicad_sym")):
                found = _symbols_in(f).get(name)
                if found is not None:
                    break
        symbols = {name: found} if found is not None else {}
    else:
        symbols = _symbols_in(lib) if lib.is_file() else {}
    node = symbols.get(name)
    base_name = node.get("extends") if node is not None else None
    if not base_name:
        return node
    base = library_symbol(lib, base_name)
    if base is None and lib.is_file():  # a folder of one-symbol files: the base is a sibling
        base = library_symbol(lib.parent, base_name)
    if base is None:
        return node
    from .settle import renamed  # (its units must carry its own name, or KiCad will not load it)

    flat = renamed(base, name)
    for prop in node.find_all("property"):
        flat.set_prop(prop.arg(0) or "", prop.arg(1) or "")
    return flat


# -- links -----------------------------------------------------------------------------------


def link_of(lib_id: str, rows: dict[str, LibRow], global_rows: dict[str, LibRow], names) -> Link:
    nick, name = split_lib_id(lib_id)
    if not nick:
        return Link(lib_id, NO_NICKNAME, detail="the link names no library")
    row = rows.get(nick)
    if row is None or row.disabled:
        return Link(lib_id, NICKNAME_UNKNOWN, nick,
                    detail=f"KiCad has no library called '{nick}'")  # fmt: skip
    link = Link(lib_id, RESOLVES, nick, str(row.path or row.uri), row.is_stock,
                row.scope == "project")  # fmt: skip
    g = global_rows.get(nick)
    if link.board_table and g is not None and g is not row:
        same = (g.path is not None and row.path is not None
                and g.path.resolve() == row.path.resolve())  # fmt: skip
        if not same:
            link.shadows_global = str(g.path or g.uri)
    if not row.exists:
        why = ("undefined variable " + ", ".join(row.missing_vars) if row.missing_vars
               else f"{row.path} is not there")  # fmt: skip
        link.state, link.detail = FOLDER_MISSING, f"library '{nick}': {why}"
    elif name not in names(row.path):
        link.state, link.detail = NAME_NOT_IN_LIBRARY, f"'{nick}' has no '{name}'"
    return link


# -- comparing ---------------------------------------------------------------------------------


def compare_symbol(own: sexpr.SList, library: sexpr.SList) -> Compared:
    verdict, notes = signatures.compare("symbol", own, library)
    words = [n.replace(" here", " on the board").replace(" there", " in the library")
             for n in notes]  # fmt: skip
    if verdict == signatures.IDENTICAL:
        return Compared(IDENTICAL)
    if verdict == signatures.STYLE:
        return Compared(DRAWING_ONLY, words)
    a, b = signatures.symbol_logical(own)["pins"], signatures.symbol_logical(library)["pins"]
    if a == b:
        return Compared(FOOTPRINT_FIELD_DIFFERS, words)
    if [p[:2] for p in a] == [p[:2] for p in b]:  # same numbers and names: types only
        return Compared(PIN_TYPES_DIFFER, words)
    return Compared(PINS_DIFFER, words)


def compare_footprint(own: sexpr.SList, library: sexpr.SList) -> Compared:
    # how a 3D model is referred to (a path, a variable, embedded) is no difference in the
    # footprint: the models are compared by what they are, in their own part of the record
    differs = [d for d in swap.library_difference(own, library) if not d.startswith("3D model")]
    if not differs:
        change = swap.attribute_change(own, library)
        return Compared(ATTRIBUTES_DIFFER, [change]) if change else Compared(IDENTICAL)
    if any(d.startswith(("pad ", f"{len(own.find_all('pad'))} pads")) for d in differs):
        return Compared(PADS_DIFFER, differs)
    if all(d.startswith("3D model") for d in differs):
        return Compared(MODEL_REFERENCE_DIFFERS, differs)
    return Compared(DRAWING_DIFFERS, differs)


def _sha(data: bytes | None) -> str:
    return hashlib.sha256(data).hexdigest() if data else ""


def _model_bytes(ref: str, holder: sexpr.SList, board_root: sexpr.SList | None, variables,
                 project_dir: Path | None) -> bytes | None:  # fmt: skip
    """The file behind a model reference: embedded in the footprint (or the board), or on disk."""
    if ref.startswith(embed.EMBED_SCHEME):
        name = ref[len(embed.EMBED_SCHEME) :]
        for container in (holder, board_root):
            if container is None:
                continue
            for f in embed.read_embedded(container):
                if f.name == name and f.data and not f.is_stub:  # a stub: the data is elsewhere
                    return f.data
        return None
    found = resolve_model(ref, variables, project_dir, set())
    try:
        return found.path.read_bytes() if found.path is not None else None
    except OSError:
        return None


_WHERE = {"library": LIBRARY_FILE, "embedded": EMBEDDED, "stock": KICAD, "external": FILE,
          "missing": NOT_FOUND}  # fmt: skip


def _placement(model: sexpr.SList) -> tuple:
    return tuple(modelalign._xyz(model, h, d) for h, d in
                 (("offset", 0.0), ("scale", 1.0), ("rotate", 0.0)))  # fmt: skip


def models_of(
    fp: FootprintUse, node: sexpr.SList, library_fp: sexpr.SList | None, board_root, variables,
    project_dir: Path,
) -> list[ModelPart]:  # fmt: skip
    if not fp.models:
        return [ModelPart("", NONE_NEEDED if classify.needs_no_model(fp) else NONE, NOT_COMPARED,
                          NOT_CHECKED)]  # fmt: skip
    library_models = library_fp.find_all("model") if library_fp is not None else []
    out = []
    for index, model in enumerate(node.find_all("model")):
        ref = model.arg(0) or ""
        where = _WHERE.get(resolve_model(ref, variables, project_dir, fp.embedded).kind, NOT_FOUND)
        data = _model_bytes(ref, node, board_root, variables, project_dir)
        part = ModelPart(ref, where, NOT_COMPARED, NOT_CHECKED)
        if library_fp is None:
            part.detail = "the footprint's library copy is not found"
        elif not library_models:
            part.vs_library_model = LIBRARY_HAS_NONE
        elif index < len(library_models):
            theirs = library_models[index]
            other = _model_bytes(theirs.arg(0) or "", library_fp, None, variables, None)
            if data is None or other is None:
                part.detail = "a model file cannot be read, so the two are not compared"
            elif _sha(data) != _sha(other):
                part.vs_library_model = OTHER_MODEL
            elif all(math_close(a, b) for a, b in zip(_placement(model), _placement(theirs),
                                                       strict=True)):  # fmt: skip
                part.vs_library_model = SAME_MODEL_SAME_PLACEMENT
            else:
                part.vs_library_model = SAME_MODEL_MOVED
        is_step = data is not None and data.lstrip()[:13] == b"ISO-10303-21;"
        box = stepgeom.bounding_box(data) if is_step else None
        if box is not None:
            through = any(p.kind in ("thru_hole", "np_thru_hole") for p in fp.pads)  # pegs too
            result = modelalign.align(node, model, box, through, stepgeom.vertices(data))
            if result is None or (not isinstance(result, str)
                                  and result.moved < modelalign.MIN_CHANGE):  # fmt: skip
                part.placement = ON_ITS_PADS
            elif isinstance(result, str):  # off - or it could not be measured
                off = result.startswith("the model sits")
                part.placement, part.detail = (OFF_ITS_PADS if off else NOT_CHECKED), result
            else:
                part.placement = OFF_ITS_PADS
                part.detail = f"{result.moved:.2f} mm from where its outline puts it"
        out.append(part)
    return out


def math_close(a: tuple, b: tuple) -> bool:
    return all(abs(x - y) <= 0.001 for x, y in zip(a, b, strict=True))


# -- elsewhere -----------------------------------------------------------------------------------


def _elsewhere(cat, kind: str, own: sexpr.SList | None, linked_key: str, name: str,
               stock_ids: dict | None = None, linked_id: str = "") -> list[str]:  # fmt: skip
    """The same part in other libraries: same name, or the same logical signature."""
    if cat is None or own is None:
        return []
    logical, style = signatures.signatures(kind, own)
    out = []
    for e in cat.entities:
        if e.kind != kind or e.key == linked_key or not (e.name == name or e.logical == logical):
            continue
        where = (e.nicknames[0] + ":" if e.nicknames else e.sub_library + " ") + e.name
        same = "identical" if (e.logical, e.style) == (logical, style) else (
            "same part, other drawing" if e.logical == logical else "same name, different part")
        out.append(f"{where} ({same})")
    for lib_id in [i for i in (stock_ids or {}).get(logical, []) if i != linked_id][:5]:
        out.append(f"KiCad {lib_id} (same pads)")
    return sorted(set(out))


def _elsewhere_placed(cat, board_node: sexpr.SList, name: str, footprint_rows: dict) -> list[str]:
    """For a footprint whose link leads nowhere: the libraries that hold one of its name,
    each judged against the board's copy as placed (turned, on either side, with its own
    attributes) - a raw signature of a placed copy is not comparable. Seen for real (the user's
    current-voltage-power J4, 2026-10-03): 'same name, different part' for what is the
    same footprint, turned 45 degrees and marked DNP."""
    candidates: dict[str, Path] = {}
    for e in cat.entities if cat is not None else []:
        if e.kind == "footprint" and e.name == name:
            where = (e.nicknames[0] if e.nicknames else e.sub_library) + ":" + name
            candidates[where] = Path(e.file)
    for nick, row in footprint_rows.items():
        if row.is_stock and row.path is not None and (row.path / f"{name}.kicad_mod").is_file():
            candidates[f"KiCad {nick}:{name}"] = row.path / f"{name}.kicad_mod"
    out = []
    for where, file in sorted(candidates.items()):
        try:
            theirs = sexpr.load(file).root
        except (OSError, sexpr.SexprError):
            continue
        differs = swap.library_difference(board_node, theirs)
        if differs and all(d.startswith("3D model") for d in differs):
            out.append(f"{where} (same pads and drawing; the 3D model is referred to "
                       f"differently - {differs[0].removeprefix('3D model: ')})")  # fmt: skip
        elif differs:
            out.append(f"{where} (differs: {differs[0]})")
        elif swap.attribute_change(board_node, theirs):
            out.append(f"{where} (same pads and drawing, other attributes)")
        else:
            out.append(f"{where} (identical)")
    return out


# -- the record -------------------------------------------------------------------------------


def _embedded_nodes(project: Project) -> tuple[dict[Path, dict[str, sexpr.SList]], dict[str, str]]:
    """Per sheet: the schematic's own copies by name; and each symbol's ``lib_name`` (when
    KiCad stored the copy under another name than its link)."""
    nodes: dict[Path, dict[str, sexpr.SList]] = {}
    lib_names: dict[str, str] = {}
    for sheet in project.schematic.sheets if project.schematic else []:
        root = sexpr.load(sheet).root
        lib_symbols = root.find("lib_symbols")
        nodes[sheet] = {s.arg(0) or "": s for s in (lib_symbols.find_all("symbol")
                                                     if lib_symbols else [])}  # fmt: skip
        for s in root.find_all("symbol"):
            if s.get("lib_name"):
                lib_names[s.get("uuid") or ""] = s.get("lib_name") or ""
    return nodes, lib_names


def _instances(project: Project) -> list[tuple[str, SymbolUse]]:
    """(reference, symbol) for every instance of every symbol in THIS project."""
    sch = project.schematic
    root = "/" + (sch.root_uuid if sch else "")
    out = []
    for s in sch.symbols if sch else []:
        if s.is_power:
            continue
        mine = [ref for path, ref in s.instances if path == root or path.startswith(root + "/")]
        for ref in dict.fromkeys(mine or [s.ref]):
            out.append((ref, s))
    return out


def components(
    pro: Path, env: KiCadEnv, cat=None, stock_ids: dict | None = None
) -> list[Component]:
    """The record for every component of the project. ``cat`` (a catalogue) and ``stock_ids``
    (``catalogue.stock_footprints``) add where else the same parts are; without them that
    is left empty."""
    project = read_project(pro)
    variables, tables = env.for_project(project.dir)
    global_tables = env.global_tables()
    own_symbols, lib_names = _embedded_nodes(project)
    by_ref: dict[str, Component] = {}
    seen_refs: Counter = Counter()

    # -- symbols: every instance in this project, units of one reference together --
    units: dict[str, list[SymbolUse]] = {}
    for ref, s in _instances(project):
        units.setdefault(ref, []).append(s)
    for ref, uses in units.items():
        first = uses[0]
        link = link_of(first.lib_id, tables.symbols, global_tables.symbols, libindex.symbol_names)
        stored = lib_names.get(first.uuid) or first.lib_id
        own = own_symbols.get(first.sheet_file, {}).get(stored)
        library = (library_symbol(Path(link.library), split_lib_id(first.lib_id)[1])
                   if link.state == RESOLVES else None)  # fmt: skip
        if own is not None and library is not None:
            compared = compare_symbol(own, library)
        else:
            compared = Compared(NOT_COMPARED, [link.detail] if link.detail else
                                ["the schematic has no copy of it"])  # fmt: skip
        linked_key = ""
        if cat is not None and link.state == RESOLVES and not link.stock:
            linked_key = next((e.key for e in cat.entities if e.kind == "symbol"
                               and e.name == split_lib_id(first.lib_id)[1]
                               and link.nickname in e.nicknames), "")  # fmt: skip
        symbol = SymbolPart(link, sorted({u.unit for u in uses}), own is not None, compared,
                            _elsewhere(cat, "symbol", own, linked_key,
                                       split_lib_id(first.lib_id)[1]))  # fmt: skip
        f = first.fields
        c = Component(ref, first.value, symbol, None, [], {
            "mpn": partfields.mpn(f), "manufacturer": partfields.manufacturer(f),
            "lcsc": partfields.lcsc(f), "mouser": partfields.mouser(f),
            "farnell": partfields.farnell(f), "in_bom": str(first.in_bom),
            "dnp": str(first.dnp), "footprint_field": first.footprint,
            # what a person hovering over the part reads (2026-10-21)
            "description": f.get("Description") or f.get("ki_description") or "",
            "datasheet": f.get("Datasheet") or "",
            # why this part is deliberately not the standard one (PLAN-STANDARDS)
            "special": next((v for k, v in f.items() if k.strip().lower() == "special"), ""),
        })  # fmt: skip
        if len({u.lib_id for u in uses}) > 1:
            c.anomalies.append("its units link to different symbols: "
                               + ", ".join(sorted({u.lib_id for u in uses})))  # fmt: skip
        by_ref[ref] = c

    # -- footprints: joined through the board's link to the schematic, else by reference --
    board = project.board
    board_root = sexpr.load(board.file).root if board else None
    nodes = {n.get("uuid"): n for n in board_root.find_all("footprint")} if board_root else {}
    path_to_ref = {}
    for ref, s in _instances(project):
        p = s.board_path(ref)
        if p:
            path_to_ref[p] = ref
    for fp in board.footprints if board else []:
        seen_refs[fp.ref] += 1
        ref = path_to_ref.get(fp.path or "", fp.ref)
        node = nodes[fp.uuid]
        link = link_of(fp.fpid, tables.footprints, global_tables.footprints,
                       libindex.footprint_names)  # fmt: skip
        library_fp = None
        if link.state == RESOLVES:
            try:
                library_fp = sexpr.load(Path(link.library) / f"{fp.name}.kicad_mod").root
            except (OSError, sexpr.SexprError):
                library_fp = None
        if library_fp is not None:
            compared = compare_footprint(node, library_fp)
        else:
            compared = Compared(NOT_COMPARED, [link.detail or "its library copy is not found"])
        linked_key = ""
        if cat is not None and link.state == RESOLVES and not link.stock:
            linked_key = f"footprint|{Path(link.library) / (fp.name + '.kicad_mod')}|{fp.name}"
        if library_fp is not None:  # the library's copy: comparable by signature
            also = _elsewhere(cat, "footprint", library_fp, linked_key, fp.name, stock_ids,
                              fp.fpid)  # fmt: skip
        elif cat is not None or stock_ids is not None:  # only the board's copy, as placed
            also = _elsewhere_placed(cat, node, fp.name, global_tables.footprints)
        else:
            also = []
        footprint = FootprintPart(link, "back" if fp.layer.startswith("B.") else "front",
                                  compared, also)
        # a graphic (a logo: no pads, or a reference never numbered, 'G***') is a component of
        # its own whatever its reference, and is not missing a symbol
        graphic = not fp.pads or "*" in fp.ref or "?" in fp.ref
        if graphic and ref in by_ref:
            n = 2
            while f"{ref} #{n}" in by_ref:
                n += 1
            ref = f"{ref} #{n}"
        c = by_ref.get(ref)
        if c is None:
            c = by_ref[ref] = Component(ref, fp.value, None, None, [])
            if not (fp.board_only or graphic):
                c.anomalies.append("on the board, but no symbol in the schematic")
        elif c.footprint is not None:
            c.anomalies.append("two footprints on the board for this reference")
        c.footprint = footprint
        c.models = models_of(fp, node, library_fp, board_root, variables, project.dir)
        if c.symbol is not None:
            field_fp = c.fields.get("footprint_field", "")
            if field_fp and field_fp != fp.fpid:
                nick, name = split_lib_id(field_fp)
                if name == fp.name and not nick:
                    c.anomalies.append(f"the symbol's Footprint field names no library "
                                       f"('{field_fp}'); the board has {fp.fpid}")  # fmt: skip
                elif name == fp.name:
                    c.anomalies.append(f"the symbol's Footprint field names another library "
                                       f"({field_fp}); the board has {fp.fpid}")  # fmt: skip
                else:
                    c.anomalies.append(f"the symbol's Footprint field says {field_fp}, the board "
                                       f"has another footprint: {fp.fpid}")  # fmt: skip
            own = own_symbols.get(units[ref][0].sheet_file, {}).get(
                lib_names.get(units[ref][0].uuid) or units[ref][0].lib_id)
            if own is not None:
                pins = {p.find("number").arg(0) or "" for p in signatures._pins(own)}
                pads = {p.number for p in fp.pads if p.number}
                lost = sorted(pins - pads)
                if lost:
                    c.anomalies.append(f"pins with no pad: {', '.join(lost[:8])}")

    for ref, c in by_ref.items():
        if c.symbol is not None and c.footprint is None and c.fields.get("dnp") != "True":
            on_board = any(u.on_board for u in units.get(ref, []))
            if on_board and board is not None:
                c.anomalies.append("in the schematic, but not on the board")
    return [by_ref[r] for r in sorted(by_ref, key=_ref_key)]


def _ref_key(ref: str) -> tuple:
    head = ref.rstrip("0123456789")
    tail = ref[len(head):]
    return (head, int(tail) if tail.isdigit() else 0, ref)


# -- words and weight: one place, for the dashboard and kcs parts alike ------------------------

# state -> (words, weight); weight: good | note (worth knowing) | warn (look at it) | bad | none
WORDS = {
    IDENTICAL: ("same as library", "good"),
    DRAWING_ONLY: ("drawing differs", "note"),
    PIN_TYPES_DIFFER: ("pin types differ", "note"),
    ATTRIBUTES_DIFFER: ("attributes differ", "note"),
    DRAWING_DIFFERS: ("drawing differs", "note"),
    FOOTPRINT_FIELD_DIFFERS: ("footprint field differs", "warn"),
    MODEL_REFERENCE_DIFFERS: ("model reference differs", "note"),
    PINS_DIFFER: ("pins differ", "bad"),
    PADS_DIFFER: ("pads differ", "bad"),
    NOT_COMPARED: ("not compared", "warn"),
    LIBRARY_FILE: ("library file", "good"),
    EMBEDDED: ("embedded in the board", "warn"),
    KICAD: ("KiCad's", "good"),
    FILE: ("file on this PC", "warn"),
    NOT_FOUND: ("not found", "bad"),
    NONE: ("no 3D model", "bad"),
    NONE_NEEDED: ("none needed", "none"),
    SAME_MODEL_SAME_PLACEMENT: ("same as library", "good"),
    SAME_MODEL_MOVED: ("same model, moved", "note"),
    OTHER_MODEL: ("other model than library", "warn"),
    LIBRARY_HAS_NONE: ("library has none", "note"),
    ON_ITS_PADS: ("on its pads", "good"),
    OFF_ITS_PADS: ("off its pads", "bad"),
    NOT_CHECKED: ("not checked", "none"),
}
_ORDER = ("bad", "warn", "note", "good", "none")


def words(state: str) -> str:
    return WORDS.get(state, (state, "none"))[0]


def weight(*states: str) -> str:
    """The heaviest weight among states: what a row's colour shows."""
    found = {WORDS.get(s, ("", "none"))[1] for s in states}
    return next((w for w in _ORDER if w in found), "none")


# -- counts: totals of the records ----------------------------------------------------------


def library_label(link: Link | dict) -> str:
    """How a link is named in a count: the nickname, 'KiCad' for its own libraries."""
    get = link.get if isinstance(link, dict) else lambda k: getattr(link, k)
    if get("state") in (NICKNAME_UNKNOWN, FOLDER_MISSING, NO_NICKNAME):
        return "not linked"
    if get("state") != RESOLVES:
        return f"not in {get('nickname')}"
    if get("stock"):
        return "KiCad"
    return get("nickname") + (" (this board's own)" if get("shadows_global") else "")


def model_summary(models: list) -> str:
    """The models of a component, for a count: the 'worst' place one is in."""
    places = [m["where"] if isinstance(m, dict) else m.where for m in models]
    return next((w for w in (NOT_FOUND, NONE, FILE, EMBEDDED, LIBRARY_FILE, KICAD, NONE_NEEDED)
                 if w in places), NONE)  # fmt: skip


def counts(records: list[Component]) -> dict[str, Counter]:
    """{"symbols": Counter((label, state)), "footprints": ..., "models": Counter(state)} - one
    per component, so every number is a number of components."""
    out = {"symbols": Counter(), "footprints": Counter(), "models": Counter()}
    for c in records:
        if c.symbol is not None:
            out["symbols"][(library_label(c.symbol.link), c.symbol.vs_library.state)] += 1
        if c.footprint is not None:
            out["footprints"][(library_label(c.footprint.link), c.footprint.vs_library.state)] += 1
        if c.models:
            out["models"][model_summary(c.models)] += 1
            if any(m.placement == OFF_ITS_PADS for m in c.models):
                out["models"]["off-its-pads"] += 1
    return out
