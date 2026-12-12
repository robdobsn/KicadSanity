"""The catalogue: every symbol, footprint and 3D model in the configured libraries, and
which board uses what.

One index that every library question is answered from - duplicates (same name or same
thing), what is unused, what a move or rename would touch, what a project overrides. Each
entity carries its logical and style signatures (see ``signatures``); each use is a project's
symbol or footprint pointing at an entity by its lib id.

Built from files, cached per file (size + mtime) under ``cache/catalogue/``, so a rescan of
an unchanged library costs nothing. Only the user's own libraries are catalogued in full;
KiCad's stock libraries are known by name (``libindex``), enough to resolve a use.

"Used by no board" means no board the app knows about - other boards exist. Nothing here
removes anything; that is a person's decision, made elsewhere with that caveat in view.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import libindex, sexpr, signatures
from .kicadenv import KiCadEnv, LibRow
from .library import LEGACY_SUFFIXES, MODEL_SUFFIXES, SKIP_DIRS
from .modelfetch import cache_dir
from .project import read_project, split_lib_id

SYMBOL, FOOTPRINT, MODEL = "symbol", "footprint", "model"
_CACHE_VERSION = 2


@dataclass
class Entity:
    kind: str  # symbol | footprint | model
    name: str
    root: str  # the library root it lives in
    sub_library: str  # relative to the root: "Shared.pretty", "Samsys/SamacSys_Parts.pretty"
    file: str
    logical: str = ""  # signature hashes, see signatures.py
    style: str = ""
    footprint: str = ""  # a symbol's Footprint field
    value: str = (
        ""  # a symbol's Value (its part number, for imported one-part-per-symbol libraries)
    )
    models: list[str] = field(default_factory=list)  # a footprint's model references
    extends: str = ""
    nicknames: list[str] = field(default_factory=list)  # how KiCad can reach it (global table)

    @property
    def key(self) -> str:
        return f"{self.kind}|{self.file}|{self.name}"

    def lib_ids(self) -> list[str]:
        return [f"{n}:{self.name}" for n in self.nicknames]


@dataclass
class Use:
    kind: str  # symbol | footprint
    project: str  # .kicad_pro path
    project_name: str
    where: str  # sheet or board file name
    ref: str
    lib_id: str
    entity: str = ""  # Entity.key when resolved to a user library
    stock: bool = False  # resolves to one of KiCad's own libraries
    override: bool = False  # resolved through the project's own library table


@dataclass
class Catalogue:
    entities: list[Entity] = field(default_factory=list)
    uses: list[Use] = field(default_factory=list)
    projects: list[str] = field(default_factory=list)  # every project that was read
    problems: list[str] = field(default_factory=list)

    # .. lookups ..

    def by_key(self) -> dict[str, Entity]:
        return {e.key: e for e in self.entities}

    def by_lib_id(self, kind: str) -> dict[str, list[Entity]]:
        found: dict[str, list[Entity]] = {}
        for e in self.entities:
            if e.kind == kind:
                for lib_id in e.lib_ids():
                    found.setdefault(lib_id, []).append(e)
        return found

    def users_of(self, entity: Entity) -> list[Use]:
        return [u for u in self.uses if u.entity == entity.key]

    def used_by_text(self, entity: Entity) -> str:
        """'Sound Sensor Main Board (U1, U3); Pi Hat (U1)' - or ''."""
        by_project: dict[str, list[str]] = {}
        for u in self.users_of(entity):
            by_project.setdefault(u.project_name, []).append(u.ref)
        return "; ".join(
            f"{p} ({', '.join(sorted(set(r)))})" for p, r in sorted(by_project.items())
        )

    def unused(self, root: str, kind: str | None = None) -> list[Entity]:
        used = {u.entity for u in self.uses if u.entity}
        # a footprint named by a used symbol, or a model named by a used footprint, is in use
        named_fp = {e.footprint for e in self.entities if e.kind == SYMBOL and e.key in used}
        for e in self.entities:
            if e.kind == FOOTPRINT and any(lib_id in named_fp for lib_id in e.lib_ids()):
                used.add(e.key)
        named_models = {Path(m).name.lower() for e in self.entities
                        if e.kind == FOOTPRINT and e.key in used for m in e.models}  # fmt: skip
        return [
            e for e in self.entities
            if e.root == root and (kind is None or e.kind == kind) and e.key not in used
            and not (e.kind == MODEL and e.name.lower() in named_models)
        ]  # fmt: skip

    def same_name(self, kind: str) -> list[list[Entity]]:
        """Groups of entities of one kind sharing a name, in more than one place."""
        groups: dict[str, list[Entity]] = {}
        for e in self.entities:
            if e.kind == kind:
                groups.setdefault(e.name.lower(), []).append(e)
        return [sorted(g, key=lambda e: e.file) for g in groups.values() if len(g) > 1]

    def same_thing(self, kind: str) -> list[list[Entity]]:
        """Groups with no logical difference, whatever they are called or wherever they are."""
        groups: dict[str, list[Entity]] = {}
        for e in self.entities:
            if e.kind == kind and e.logical:
                groups.setdefault(e.logical, []).append(e)
        return [sorted(g, key=lambda e: (e.name, e.file)) for g in groups.values() if len(g) > 1]

    def unresolved(self) -> list[Use]:
        return [u for u in self.uses if not u.entity and not u.stock and u.lib_id]


# -- reading files, with a cache -------------------------------------------------------------


def _cache_file(path: Path) -> Path:
    key = hashlib.sha1(str(path.resolve()).lower().encode()).hexdigest()[:20]
    return cache_dir().parent / "catalogue" / f"{key}.json"


def _stamp(path: Path) -> str:
    st = path.stat()
    return f"{_CACHE_VERSION}:{st.st_size}:{st.st_mtime_ns}"


def _cached(path: Path, reader) -> list[dict]:
    try:
        stamp = _stamp(path)
    except OSError:
        return []
    cache = _cache_file(path)
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
        if data.get("stamp") == stamp:
            return data["entities"]
    except (OSError, ValueError, KeyError):
        pass
    entities = reader(path)
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"stamp": stamp, "entities": entities}), encoding="utf-8")
    except OSError:
        pass
    return entities


def _read_symbol_file(path: Path) -> list[dict]:
    root = sexpr.load(path).root
    nodes = {s.arg(0) or "": s for s in root.find_all("symbol")}
    out = []
    for name, node in nodes.items():
        parent = node.get("extends") or ""
        source = nodes.get(parent, node) if parent else node
        logical, style = signatures.signatures(SYMBOL, source)
        if parent:  # a derived symbol: its parent's pins, its own footprint
            own = signatures.symbol_logical(source) | {"footprint": node.prop("Footprint") or ""}
            logical = signatures._digest(own)
        out.append({"kind": SYMBOL, "name": name, "logical": logical, "style": style,
                    "footprint": node.prop("Footprint") or "", "extends": parent,
                    "value": node.prop("Value") or ""})  # fmt: skip
    return out


def _read_footprint(path: Path) -> list[dict]:
    root = sexpr.load(path).root
    logical, style = signatures.signatures(FOOTPRINT, root)
    return [{"kind": FOOTPRINT, "name": path.stem, "logical": logical, "style": style,
             "models": [m.arg(0) or "" for m in root.find_all("model")]}]  # fmt: skip


def _read_model(path: Path) -> list[dict]:
    try:
        data = path.read_bytes()
    except OSError:
        return []
    return [{"kind": MODEL, "name": path.name, "logical": signatures.model_logical(data),
             "style": hashlib.sha256(data).hexdigest()[:16]}]  # fmt: skip


def _walk(root: Path):
    for path in sorted(root.rglob("*")):
        if SKIP_DIRS & set(path.parts) or not path.is_file():
            continue
        yield path


class _Nicknames:
    """The nicknames KiCad's table gives a library folder or file. Every row's path is
    resolved once, not once per library file: resolving is a system call on Windows, and with
    a few hundred rows and a few hundred files it took 45 of a scan's 57 seconds."""

    def __init__(self, rows: dict[str, LibRow]):
        self.by_path: dict[Path, list[str]] = {}
        for name, row in rows.items():
            if row.path is not None:
                try:
                    self.by_path.setdefault(row.path.resolve(), []).append(name)
                except OSError:
                    continue
        self.resolved: dict[Path, Path] = {}

    def __call__(self, path: Path) -> list[str]:
        if path not in self.resolved:
            self.resolved[path] = path.resolve()
        return sorted(self.by_path.get(self.resolved[path], []))


def read_library(root: Path, env: KiCadEnv, problems: list[str]) -> list[Entity]:
    tables = env.global_tables()
    symbol_nicks, footprint_nicks = _Nicknames(tables.symbols), _Nicknames(tables.footprints)
    out: list[Entity] = []
    for path in _walk(root):
        try:
            if path.suffix == ".kicad_sym":
                in_dir = path.parent.suffix == ".kicad_symdir"
                sub = (path.parent if in_dir else path).relative_to(root).as_posix()
                nicks = symbol_nicks(path.parent if in_dir else path)
                if not nicks and not in_dir:  # an older folder-style library, registered by folder
                    nicks = symbol_nicks(path.parent)
                rows = _cached(path, _read_symbol_file)
            elif path.suffix == ".kicad_mod" and path.parent.suffix == ".pretty":
                sub = path.parent.relative_to(root).as_posix()
                nicks = footprint_nicks(path.parent)
                rows = _cached(path, _read_footprint)
            elif path.suffix.lower() in MODEL_SUFFIXES:
                sub, nicks = path.parent.relative_to(root).as_posix(), []
                rows = _cached(path, _read_model)
            elif path.suffix.lower() in LEGACY_SUFFIXES:
                continue
            else:
                continue
        except (OSError, sexpr.SexprError, UnicodeDecodeError) as e:
            problems.append(f"{path.name}: {e}")
            continue
        for row in rows:
            out.append(Entity(root=str(root), sub_library=sub, file=str(path), nicknames=nicks,
                              **row))  # fmt: skip
    return out


# -- projects: who uses what ------------------------------------------------------------------


def _resolve(lib_id: str, kind: str, rows: dict[str, LibRow], by_id: dict[str, list[Entity]],
             global_rows: dict[str, LibRow]) -> tuple[str, bool, bool]:  # fmt: skip
    """(entity key or '', is stock, resolved through a project-table override)"""
    nick, name = split_lib_id(lib_id)
    if not nick:
        return "", False, False
    row = rows.get(nick)
    override = row is not None and row.scope == "project"
    if row is None or row.path is None:
        return "", False, override
    if row.is_stock:
        names = (
            libindex.symbol_names(row.path)
            if kind == SYMBOL
            else libindex.footprint_names(row.path)
        )
        return "", name in names, override
    for e in by_id.get(lib_id, []):
        if (
            Path(e.file).resolve() == row.path.resolve()
            or Path(e.file).parent.resolve() == row.path.resolve()
        ):
            return e.key, False, override
    # the row points at a file the catalogue knows under another nickname (project table)
    for lib_id2, entities in by_id.items():
        if lib_id2.endswith(":" + name):
            for e in entities:
                if (
                    Path(e.file).resolve() == row.path.resolve()
                    or Path(e.file).parent.resolve() == row.path.resolve()
                ):
                    return e.key, False, override
    return "", False, override


def read_uses(pro: Path, env: KiCadEnv, cat: Catalogue) -> list[Use]:
    project = read_project(pro)
    _, tables = env.for_project(project.dir)
    global_rows = env.global_tables()
    by_symbol, by_footprint = cat.by_lib_id(SYMBOL), cat.by_lib_id(FOOTPRINT)
    # a nickname KiCad does not know at all, read as a sub-library's folder name - the nickname
    # it gets when it is registered (the restructure's last step) - when exactly one known
    # library has a sub-library of that name. Seen for real (2026-10-02): boards say
    # 'Shared_Graphics:Shared_Logo_Small', KiCad has that folder only as 'Graphics', and
    # the library's 'Used by' column said no board used the logo.
    by_folder: dict[tuple[str, str, str], list[str]] = {}
    for e in cat.entities:
        if "/" not in e.sub_library:
            by_folder.setdefault((e.kind, Path(e.sub_library).stem, e.name), []).append(e.key)
    # ... and failing that, by name alone, when exactly one known library part has the name:
    # the sub-library a board's nickname names may since have been folded into the layout
    # target. Seen for real (2026-10-17): photogate says 'Shared_Opto:SK6812Side';
    # Shared_Opto.pretty had gone into Shared.pretty in stage 1, the use resolved to
    # nothing, the footprint read as unused and was deleted - with 41 others boards still use.
    by_name: dict[tuple[str, str], list[str]] = {}
    for e in cat.entities:
        by_name.setdefault((e.kind, e.name), []).append(e.key)

    def resolve(lib_id: str, kind: str, rows: dict, by_id: dict, global_table: dict):
        key, stock, override = _resolve(lib_id, kind, rows, by_id, global_table)
        nick, name = split_lib_id(lib_id)
        if not key and not stock and nick and rows.get(nick) is None:
            found = by_folder.get((kind, nick, name), [])
            if len(found) != 1:
                found = by_name.get((kind, name), [])
            key = found[0] if len(found) == 1 else ""
        return key, stock, override

    uses: list[Use] = []
    if project.schematic:
        for s in project.schematic.symbols:
            if not s.ref or s.ref.startswith("#") or not s.lib_id:
                continue
            key, stock, override = resolve(
                s.lib_id, SYMBOL, tables.symbols, by_symbol, global_rows.symbols
            )
            uses.append(Use(SYMBOL, str(pro), project.name, s.sheet_file.name, s.ref, s.lib_id,
                            key, stock, override))  # fmt: skip
    if project.board:
        for fp in project.board.footprints:
            if not fp.fpid:
                continue
            key, stock, override = resolve(
                fp.fpid, FOOTPRINT, tables.footprints, by_footprint, global_rows.footprints
            )
            uses.append(Use(FOOTPRINT, str(pro), project.name, project.board.file.name, fp.ref,
                            fp.fpid, key, stock, override))  # fmt: skip
    return uses


# -- building -------------------------------------------------------------------------------------


def build(env: KiCadEnv, libraries: list[Path], projects: list[Path],
          cached: bool = False) -> Catalogue:  # fmt: skip
    """Every library's parts and every board's uses of them. ``cached``: a library's parts and
    a board's uses are kept on disk and read again while nothing they depend on has changed
    (scancache) - 57 s down to under one for a dashboard of 23 boards (2026-10-19)."""
    from . import scancache

    cat = Catalogue()
    environment = scancache.environment_stamp(env) if cached else ""
    for root in libraries:
        if not root.is_dir():
            continue
        key = scancache.library_key(root, environment) if cached else ""
        kept = scancache.get_pickle("library", root, key) if cached else None
        if kept is None:
            problems: list[str] = []
            kept = (read_library(root, env, problems), problems)
            if cached:
                scancache.put_pickle("library", root, key, kept)
        cat.entities += kept[0]
        cat.problems += kept[1]
    libraries_digest = scancache.libraries_stamp(libraries) if cached else ""
    for pro in projects:
        try:
            key = (scancache.board_inputs(pro, libraries_digest, environment, False, False)
                   if cached else "")  # fmt: skip
            uses = scancache.get_pickle("uses", pro, key) if cached else None
            if uses is None:
                uses = read_uses(pro, env, cat)
                if cached:
                    scancache.put_pickle("uses", pro, key, uses)
            cat.uses += uses
            cat.projects.append(str(pro))
        except Exception as e:  # one unreadable project must not hide the rest
            cat.problems.append(f"{pro.name}: {type(e).__name__}: {e}")
    return cat


def _folder_stamp(folder: Path) -> str:
    parts = []
    for f in sorted(folder.glob("*.kicad_mod")):
        st = f.stat()
        parts.append(f"{f.name}:{st.st_size}:{st.st_mtime_ns}")
    return f"{_CACHE_VERSION}:" + hashlib.sha1("|".join(parts).encode()).hexdigest()


def stock_footprints(env: KiCadEnv) -> dict[str, list[str]]:
    """Logical signature -> KiCad stock footprint ids with that signature. About 15,000
    footprints: some 20 s the first time, then from a cache keyed by each folder's contents."""
    found: dict[str, list[str]] = {}
    for nick, row in sorted(env.global_tables().footprints.items()):
        if not row.is_stock or row.path is None or not row.path.is_dir():
            continue
        cache = _cache_file(row.path)
        try:
            stamp = _folder_stamp(row.path)
        except OSError:
            continue
        rows = None
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if data.get("stamp") == stamp:
                rows = data["rows"]
        except (OSError, ValueError, KeyError):
            pass
        if rows is None:
            rows = []
            for f in sorted(row.path.glob("*.kicad_mod")):
                try:
                    rows.append([f.stem, signatures.signatures(FOOTPRINT, sexpr.load(f).root)[0]])
                except (OSError, sexpr.SexprError, UnicodeDecodeError):
                    continue
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps({"stamp": stamp, "rows": rows}), encoding="utf-8")
            except OSError:
                pass
        for name, logical in rows:
            found.setdefault(logical, []).append(f"{nick}:{name}")
    return found


def usage_block(cat: Catalogue, root: Path) -> dict:
    """What the dashboard and ``kcs usage`` show for one library."""
    mine = [e for e in cat.entities if e.root == str(root)]
    unused = cat.unused(str(root))
    return {
        "boards_known": len(cat.projects),
        "entities": len(mine),
        "used": len(mine) - len(unused),
        "unused": len(unused),
        "unused_rows": [
            {"kind": e.kind, "sub_library": e.sub_library, "name": e.name, "file": e.file}
            for e in sorted(unused, key=lambda e: (e.kind, e.sub_library, e.name))
        ],
        "used_by": {
            e.key: cat.used_by_text(e) for e in mine if e.key not in {u.key for u in unused}
        },
        "unresolved": [asdict(u) for u in cat.unresolved()],
        "problems": cat.problems,
    }
