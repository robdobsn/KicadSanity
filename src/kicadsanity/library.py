"""Scan a library folder: symbol libraries, footprint libraries, 3D models, legacy files.

A "library" here is a folder the user manages as a unit (usually one git repository). It may
hold several KiCad sub-libraries, each with its own nickname. Read-only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import courtyard, pintypes, sexpr
from .kicadenv import KiCadEnv, LibRow, ModelRef, resolve_model
from .project import split_lib_id

MANIFEST = "kicad-library.toml"
MODEL_SUFFIXES = {".step", ".stp", ".stpz", ".wrl", ".iges", ".igs"}
LEGACY_SUFFIXES = {".lib", ".dcm", ".mod"}
SKIP_DIRS = {".git", ".history", ".venv", "__pycache__"}


@dataclass
class LibSymbol:
    name: str
    footprint: str
    fields: dict[str, str]
    extends: str | None
    is_power: bool
    pin_count: int
    has_footprint_filters: bool
    pins: list[tuple[str, str]] = field(default_factory=list)  # (number, name)
    untyped: str = ""  # what is wrong with the pin types, see pintypes.summary

    def clashing_pin_numbers(self) -> dict[str, list[str]]:
        """Pin numbers carried by pins with DIFFERENT names - on the board they are one pad,
        so those signals would be shorted. (Same name on one number is normal: stacked pins.)

        Names that are only a number, or empty, name no signal (imported connector symbols
        call their pins "5", "6"; two of those on the shared mounting pad "MP" is normal)."""
        names: dict[str, set[str]] = {}
        for number, name in self.pins:
            if number and not (name in ("", "~") or name.isdigit()):
                names.setdefault(number, set()).add(name)
        return {n: sorted(v) for n, v in names.items() if len(v) > 1}


@dataclass
class SymbolLib:
    path: Path  # .kicad_sym file, or folder for a folder-style library
    folder_style: bool
    symbols: list[LibSymbol]
    nicknames: list[str] = field(default_factory=list)  # as registered in KiCad (may be several)
    registered_uri: str = ""
    errors: list[str] = field(default_factory=list)

    @property
    def default_nickname(self) -> str:
        return self.path.stem if not self.folder_style else self.path.name


@dataclass
class LibFootprint:
    name: str
    file: Path
    pad_count: int
    attrs: list[str]
    model_refs: list[str]
    embedded: set[str]
    models: list[ModelRef] = field(default_factory=list)
    courtyard_problem: str = ""  # see courtyard.problem()


@dataclass
class FootprintLib:
    path: Path  # the .pretty folder
    footprints: list[LibFootprint]
    nicknames: list[str] = field(default_factory=list)
    registered_uri: str = ""
    errors: list[str] = field(default_factory=list)

    @property
    def default_nickname(self) -> str:
        return self.path.stem


@dataclass
class Library:
    root: Path
    present: bool
    has_manifest: bool = False
    symbol_libs: list[SymbolLib] = field(default_factory=list)
    footprint_libs: list[FootprintLib] = field(default_factory=list)
    model_files: list[Path] = field(default_factory=list)
    legacy_files: list[Path] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.root.name

    @property
    def symbols(self) -> list[tuple[SymbolLib, LibSymbol]]:
        return [(lib, s) for lib in self.symbol_libs for s in lib.symbols]

    @property
    def footprints(self) -> list[tuple[FootprintLib, LibFootprint]]:
        return [(lib, f) for lib in self.footprint_libs for f in lib.footprints]


def _read_symbols(sym_file: Path) -> list[LibSymbol]:
    root = sexpr.load(sym_file).root
    out = []
    for node in root.find_all("symbol"):
        fields = {p.arg(0) or "": p.arg(1) or "" for p in node.find_all("property")}
        pins = sum(len(unit.find_all("pin")) for unit in node.find_all("symbol"))
        pin_list = [
            ((p.find("number").arg(0) or "") if p.find("number") else "", p.get("name") or "")
            for unit in node.find_all("symbol")
            for p in unit.find_all("pin")
        ]
        out.append(
            LibSymbol(
                name=node.arg(0) or "",
                footprint=fields.get("Footprint", ""),
                fields=fields,
                extends=node.get("extends"),
                is_power=node.find("power") is not None,
                pin_count=pins,
                has_footprint_filters=bool(fields.get("ki_fp_filters", "").strip()),
                pins=pin_list,
                untyped=pintypes.summary(node),
            )
        )
    return out


def _read_footprint(mod_file: Path) -> LibFootprint:
    root = sexpr.load(mod_file).root
    files = root.find("embedded_files")
    attr = root.find("attr")
    return LibFootprint(
        name=mod_file.stem,
        file=mod_file,
        pad_count=len(root.find_all("pad")),
        attrs=attr.atoms() if attr else [],
        model_refs=[m.arg(0) or "" for m in root.find_all("model")],
        embedded={f.get("name") or "" for f in files.find_all("file")} if files else set(),
        courtyard_problem=courtyard.problem(root),
    )


def _same(a: Path | None, b: Path) -> bool:
    if a is None:
        return False
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def _walk(root: Path):
    """Every file under root, skipping VCS/history folders; .pretty folders yielded as one item."""
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = sorted(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir():
                if entry.name in SKIP_DIRS:
                    continue
                yield entry
                if entry.suffix != ".pretty":
                    stack.append(entry)
            else:
                yield entry


def scan_library(root: Path, env: KiCadEnv) -> Library:
    if not root.is_dir() or not any(root.iterdir()):
        return Library(root=root, present=False)
    tables = env.global_tables()
    lib = Library(root=root, present=True, has_manifest=(root / MANIFEST).is_file())

    def rows_for(path: Path, rows: dict[str, LibRow]) -> list[LibRow]:
        return [r for r in rows.values() if _same(r.path, path)]

    # folders registered in KiCad as symbol libraries are folder-style libraries
    folder_libs = {
        r.path.resolve()
        for r in tables.symbols.values()
        if r.path is not None and r.path.is_dir() and root.resolve() in r.path.resolve().parents
    }
    folder_libs |= {  # KiCad 10's unpacked form, registered or not
        p.resolve()
        for p in root.rglob("*.kicad_symdir")
        if p.is_dir() and not (SKIP_DIRS & set(p.parts))
    }
    claimed: set[Path] = set()  # .kicad_sym files that belong to a folder-style library

    for entry in _walk(root):
        if entry.is_dir():
            if entry.suffix == ".pretty":
                fps, errors = [], []
                for mod in sorted(entry.glob("*.kicad_mod")):
                    try:
                        fps.append(_read_footprint(mod))
                    except (sexpr.SexprError, OSError, UnicodeDecodeError) as e:
                        errors.append(f"{mod.name}: {e}")
                for fp in fps:
                    fp.models = [
                        resolve_model(ref, env.variables, None, fp.embedded)
                        for ref in fp.model_refs
                    ]
                rows = rows_for(entry, tables.footprints)
                lib.footprint_libs.append(
                    FootprintLib(
                        entry,
                        fps,
                        [r.nickname for r in rows],
                        rows[0].uri if rows else "",
                        errors,
                    )
                )
            elif entry.resolve() in folder_libs:
                symbols, errors = [], []
                for sym_file in sorted(entry.glob("*.kicad_sym")):
                    claimed.add(sym_file.resolve())
                    try:
                        symbols.extend(_read_symbols(sym_file))
                    except (sexpr.SexprError, OSError, UnicodeDecodeError) as e:
                        errors.append(f"{sym_file.name}: {e}")
                rows = rows_for(entry, tables.symbols)
                lib.symbol_libs.append(
                    SymbolLib(
                        entry,
                        True,
                        symbols,
                        [r.nickname for r in rows],
                        rows[0].uri if rows else "",
                        errors,
                    )
                )
            continue
        suffix = entry.suffix.lower()
        if suffix == ".kicad_sym" and entry.resolve() not in claimed:
            symbols, errors = [], []
            try:
                symbols = _read_symbols(entry)
            except (sexpr.SexprError, OSError, UnicodeDecodeError) as e:
                errors.append(str(e))
            rows = rows_for(entry, tables.symbols)
            lib.symbol_libs.append(
                SymbolLib(
                    entry,
                    False,
                    symbols,
                    [r.nickname for r in rows],
                    rows[0].uri if rows else "",
                    errors,
                )
            )
        elif suffix in MODEL_SUFFIXES:
            lib.model_files.append(entry)
        elif suffix in LEGACY_SUFFIXES:
            lib.legacy_files.append(entry)
    # a folder-style library may be walked after some of its files were seen individually
    lib.symbol_libs = [
        s for s in lib.symbol_libs if s.folder_style or s.path.resolve() not in claimed
    ]
    return lib


def footprint_homes(name: str, library: Library) -> list[FootprintLib]:
    """The .pretty folders of this library that hold a footprint of that name and are
    registered in KiCad - where a symbol's Footprint field should point."""
    return [
        fp_lib
        for fp_lib in library.footprint_libs
        if fp_lib.nicknames and any(f.name == name for f in fp_lib.footprints)
    ]


def resolve_symbol_footprint(footprint: str, library: Library, env: KiCadEnv) -> tuple[str, str]:
    """How a library symbol's Footprint field resolves.

    Returns (state, detail); state is ``ok`` | ``stock`` | ``bare`` | ``renamed`` |
    ``unregistered`` | ``missing`` | ``empty``.
    ``bare``: the field names the footprint without a library, and a registered .pretty of
    this library holds it (write it as ``Nick:Name`` - F-FPFIELD).
    ``renamed``: the field's nickname is not registered, but a registered .pretty of this
    library holds the footprint (an old nickname: F-FPFIELD).
    ``unregistered``: the footprint exists in this library folder, but KiCad does not know
    that nickname, so it would not resolve inside KiCad (F-REGISTER).
    """
    if not footprint.strip():
        return "empty", ""
    nick, name = split_lib_id(footprint)
    row = env.global_tables().footprints.get(nick) if nick else None
    if row is not None and row.exists:
        if (row.path / f"{name}.kicad_mod").is_file():
            return ("stock" if row.is_stock else "ok"), nick
        return "missing", f"'{name}' is not in footprint library '{nick}'"
    homes = footprint_homes(name, library)
    if homes:
        good = f"{homes[0].nicknames[0]}:{name}"
        if not nick:
            return "bare", f"'{name}' names no library: write it as '{good}'"
        return "renamed", (
            f"'{nick}' is not a registered nickname; '{name}' is in {homes[0].path.name}, "
            f"registered as '{homes[0].nicknames[0]}': write it as '{good}'"
        )
    for fp_lib in library.footprint_libs:
        if any(f.name == name for f in fp_lib.footprints) and (
            not nick or nick == fp_lib.default_nickname
        ):
            return "unregistered", (
                f"found in {fp_lib.path.name}, but nickname '{nick or fp_lib.default_nickname}' "
                "is not registered in KiCad"
            )
    if not nick:
        return "missing", f"'{footprint}' has no library nickname"
    return "missing", f"footprint library '{nick}' is not registered and '{name}' was not found"
