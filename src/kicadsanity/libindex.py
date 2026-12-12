"""What is inside a symbol or footprint library (names only).

Cached on the file's (or folder's) size and modification time, never on the path alone:
the dashboard runs for days, and a part added to a library must show up on the next scan
(seen for real: a freshly added symbol reported as "not in library" until a restart)."""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path

# Top-level symbols in a .kicad_sym sit at one level of indentation; sub-units are deeper.
# A regex is ~50x faster than a full parse for the multi-MB stock libraries, and KiCad
# always writes libraries in this canonical layout.
_TOP_SYMBOL = re.compile(r'^(?:\t| {2})\(symbol "((?:\\.|[^"\\])*)"', re.MULTILINE)


def _names_in_sym_file(path: Path) -> set[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return set()
    return {m.group(1).replace('\\"', '"') for m in _TOP_SYMBOL.finditer(text)}


def _stamp(lib_path: Path) -> tuple:
    try:
        if lib_path.is_dir():
            files = sorted(lib_path.glob("*.kicad_sym")) + sorted(lib_path.glob("*.kicad_mod"))
            return (len(files), max((f.stat().st_mtime_ns for f in files), default=0))
        st = lib_path.stat()
        return (st.st_size, st.st_mtime_ns)
    except OSError:
        return ()


def symbol_names(lib_path: Path) -> frozenset[str]:
    """Symbols in a single-file library, or in a folder-style library (one file per symbol)."""
    return _symbol_names(lib_path, _stamp(lib_path))


def footprint_names(lib_path: Path) -> frozenset[str]:
    return _footprint_names(lib_path, _stamp(lib_path))


@cache
def _symbol_names(lib_path: Path, stamp: tuple) -> frozenset[str]:
    if lib_path.is_dir():
        names: set[str] = set()
        for f in lib_path.glob("*.kicad_sym"):
            names |= _names_in_sym_file(f)
        return frozenset(names)
    return frozenset(_names_in_sym_file(lib_path))


@cache
def _footprint_names(lib_path: Path, stamp: tuple) -> frozenset[str]:
    if not lib_path.is_dir():
        return frozenset()
    return frozenset(f.stem for f in lib_path.glob("*.kicad_mod"))


def library_symbol_file(lib_path: Path, name: str) -> Path:
    """The file of a symbol library that holds symbol ``name``: the library itself (one
    .kicad_sym file), or the symbol's own file in a folder of one file per symbol."""
    return lib_path / f"{name}.kicad_sym" if lib_path.is_dir() else lib_path


def library_symbol(lib_path: Path, name: str):
    """A top-level symbol of a symbol library, one file or a folder of one file per symbol
    (KiCad 10's own libraries: power.kicad_symdir/PWR_FLAG.kicad_sym); None when it is not
    there or cannot be read."""
    from . import sexpr

    file = library_symbol_file(lib_path, name)
    if not file.is_file():
        return None
    try:
        root = sexpr.load(file).root
    except (OSError, ValueError):
        return None
    return next((s for s in root.find_all("symbol") if s.arg(0) == name), None)


def stock_symbol_library(symbols_dir: Path, nickname: str) -> Path:
    """Where KiCad's install keeps a stock symbol library: a folder since KiCad 10, a file
    before."""
    folder = symbols_dir / f"{nickname}.kicad_symdir"
    return folder if folder.is_dir() else symbols_dir / f"{nickname}.kicad_sym"
