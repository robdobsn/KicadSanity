"""Where each symbol, footprint and 3D model in a project is sourced from (PLAN 3.4)."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from . import libindex
from .kicadenv import KiCadEnv, LibRow, resolve_model
from .project import FootprintUse, Project, SymbolUse, split_lib_id

# source classes
LIBRARY, STOCK, EMBEDDED, LOCAL, EXTERNAL, MISSING, NONE = (
    "library", "stock", "embedded", "local", "external", "missing", "none",
)  # fmt: skip
EXEMPT = "exempt"  # no 3D model, and none needed: not a shortcoming

# footprints that legitimately have no 3D model: there is nothing to see on a mounting hole,
# a test point, a fiducial, a logo, a net tie or a bare pad
_NO_MODEL_NAMES = re.compile(
    r"test.?point|\btp\b|mounting.?hole|fiducial|logo|graphic|net.?tie|solder.?jumper|^pad_",
    re.IGNORECASE,
)


def needs_no_model(fp: FootprintUse) -> bool:
    if fp.board_only or _NO_MODEL_NAMES.search(fp.name) or _NO_MODEL_NAMES.search(fp.ref):
        return True
    return len(fp.pads) <= 1  # bare pads, holes, single test points


@dataclass(frozen=True)
class Source:
    kind: str
    library: str = ""  # nickname, when kind is library/stock
    detail: str = ""


def _classify_lib_item(lib_id: str, rows: dict[str, LibRow], names, has_local_copy: bool) -> Source:
    nick, name = split_lib_id(lib_id)
    if not nick:
        return Source(LOCAL if has_local_copy else MISSING, detail="no library nickname")
    row = rows.get(nick)
    if row is None or row.disabled:
        kind = LOCAL if has_local_copy else MISSING
        return Source(kind, nick, f"library '{nick}' is not registered in KiCad")
    if not row.exists:
        why = (
            "undefined variable " + ", ".join(row.missing_vars)
            if row.missing_vars
            else f"{row.path} not found"
        )
        return Source(LOCAL if has_local_copy else MISSING, nick, f"library '{nick}': {why}")
    if name in names(row.path):
        return Source(STOCK if row.is_stock else LIBRARY, nick)
    return Source(MISSING, nick, f"'{name}' is not in library '{nick}'")


@dataclass
class ProjectSources:
    symbols: dict[str, tuple[SymbolUse, Source]] = field(default_factory=dict)  # by symbol uuid
    footprints: dict[str, tuple[FootprintUse, Source]] = field(default_factory=dict)  # by fp uuid
    models: dict[str, list[Source]] = field(default_factory=dict)  # by fp uuid

    def counts(self) -> dict[str, Counter]:
        return {
            "symbols": Counter(s.kind for u, s in self.symbols.values() if not u.is_power),
            "footprints": Counter(s.kind for _, s in self.footprints.values()),
            "models": Counter(s.kind for group in self.models.values() for s in group),
        }


def classify_project(project: Project, env: KiCadEnv) -> ProjectSources:
    variables, tables = env.for_project(project.dir)
    out = ProjectSources()
    if project.schematic:
        for sym in project.schematic.symbols:
            local = sym.lib_id in project.schematic.embedded_symbols.get(sym.sheet_file, [])
            out.symbols[sym.uuid] = (
                sym,
                _classify_lib_item(sym.lib_id, tables.symbols, libindex.symbol_names, local),
            )
    if project.board:
        for fp in project.board.footprints:
            # a footprint on a board is always a local copy
            out.footprints[fp.uuid] = (
                fp,
                _classify_lib_item(fp.fpid, tables.footprints, libindex.footprint_names, True),
            )
            if not fp.models:
                out.models[fp.uuid] = [Source(EXEMPT if needs_no_model(fp) else NONE)]
                continue
            found = []
            for ref in fp.models:
                m = resolve_model(ref, variables, project.dir, fp.embedded)
                found.append(Source(m.kind, detail=f"{ref} ({m.detail})" if m.detail else ref))
            out.models[fp.uuid] = found
    return out
