"""Structural checks: is this library in the canonical form?

The canonical form (PLAN-LIBRARIES.md section 6):

    <root>/                     a git repository, with kicad-library.toml
      <Nick>.kicad_symdir/      symbol library, one symbol per file (KiCad 10's unpacked form)
      <Nick>.pretty/            footprint library, one footprint per file
      <Nick>.3dshapes/          its 3D models, as files: footprints link them through the
                                library's path variable (manifest ``variable``), never embedded

Every sub-library registered in KiCad under its folder name; no loose model folders, legacy
files, stray single-file symbol libraries or nested library folders - unless the manifest
marks a sub-library ``keep`` or ``later``. A library that is not canonical gets one proposal,
the restructure, and library writes that are not part of it wait until it is done. Reports,
board work and undo are never gated.
"""

from __future__ import annotations

from pathlib import Path

from . import libchecks, modellink
from . import manifest as manifest_mod
from .checks import INFO, WARNING, Issue
from .kicadenv import KiCadEnv
from .library import MODEL_SUFFIXES, Library

SYMDIR = ".kicad_symdir"
CANONICAL, RESTRUCTURE = "canonical", "needs restructure"
_BLOCKING = {"L-STR-01", "L-STR-02", "L-STR-03", "L-STR-04", "L-STR-05", "L-STR-06"}


def _excused(m, sub: str, kind: str) -> bool:
    return m is not None and m.home_of(sub, kind) in (manifest_mod.KEEP, manifest_mod.LATER)


def _stem(name: str) -> str:
    for suffix in (SYMDIR, ".pretty", ".kicad_sym"):
        name = name.removesuffix(suffix)
    return name


def check_structure(
    lib: Library, stock_copies: set[str] = frozenset(), env: KiCadEnv | None = None
) -> list[Issue]:
    """L-STR-01..11. Each names the restructure step that clears it. Without ``env``, whether
    the library's path variable is defined on this computer (L-STR-11) is not checked."""
    found: list[Issue] = []
    root = lib.root
    m = manifest_mod.read(root)
    model_home = modellink.home_for(root, env)
    if m is not None and not m.variable:
        found.append(
            Issue(
                "L-STR-10",
                WARNING,
                root.name,
                "the manifest names no path variable for the library (variable = "
                f"\"{manifest_mod.variable_name(root)}\" in {manifest_mod.FILE}): footprints link "
                "their 3D models through it, and every computer must call it the same",
                [],
                {"suggested": manifest_mod.variable_name(root)},
            )
        )
    elif m is not None and env is not None and model_home.problem:
        found.append(
            Issue("L-STR-11", WARNING, root.name, model_home.problem, ["F-LIBVAR"],
                  {"variable": m.variable})
        )  # fmt: skip
    if m is None:
        found.append(
            Issue(
                "L-STR-01",
                WARNING,
                root.name,
                "no manifest (kicad-library.toml): the library has no declared role, targets "
                "or exceptions",
                ["F-MANIFEST"],
            )
        )
    for s in lib.symbol_libs:
        rel = s.path.relative_to(root).as_posix()
        excused = _excused(m, rel, "symbol")
        home = m.home_of(rel, "symbol") if m is not None else ""
        # its own .kicad_symdir as home is a SPLIT; any other target is a consolidate
        bound_elsewhere = (
            home not in ("", manifest_mod.KEEP, manifest_mod.LATER)
            and home != _stem(s.path.name) + SYMDIR
        )  # noqa: E501  # noqa: E501
        if not s.folder_style and not excused and not bound_elsewhere:
            found.append(
                Issue(
                    "L-STR-02",
                    WARNING,
                    rel,
                    f"a symbol library kept as ONE file ({len(s.symbols)} symbols): the "
                    f"canonical form is a {SYMDIR} folder with one symbol per file (git diffs "
                    "per part, no merge conflicts, like .pretty)",
                    ["F-SPLIT"],
                    {"symbols": len(s.symbols), "path": str(s.path)},
                )
            )
        elif s.folder_style and s.path.suffix != SYMDIR and not excused:
            found.append(
                Issue(
                    "L-STR-02",
                    WARNING,
                    rel,
                    f"a folder of symbol files without the {SYMDIR} extension: KiCad 10 reads "
                    f"one-symbol-per-file libraries only from a folder named <Nick>{SYMDIR}",
                    ["F-SPLIT"],
                    {"path": str(s.path)},
                )
            )
        if "/" in rel and not excused:
            found.append(
                Issue(
                    "L-STR-03",
                    WARNING,
                    rel,
                    "a symbol library nested inside a sub-folder: sub-libraries live directly "
                    "in the root",
                    ["F-CONSOLIDATE"],
                )
            )
    # what linking can do (fixes.plan_library_link): an embedded model or a file that is there,
    # or - for a reference to nothing - a loose model of that name in the library. A model that
    # is nowhere is a missing model (L-FP-01), not a step that could ever be done here.
    loose = {p.stem.lower() for p in lib.model_files}
    # and those left in a .pretty folder (a move takes footprints along, not their models)
    loose |= {p.stem.lower() for f in lib.footprint_libs for p in f.path.iterdir()
              if p.suffix.lower() in MODEL_SUFFIXES}  # fmt: skip

    def linkable(mo) -> bool:
        if libchecks.linked_here(mo, model_home):
            return False
        if mo.kind != "missing":
            return True
        return Path(mo.ref.replace("\\", "/")).stem.lower() in loose

    folder_name = model_home.folder.name if model_home.folder is not None else "<Nick>.3dshapes"
    for f in lib.footprint_libs:
        rel = f.path.relative_to(root).as_posix()
        if _excused(m, rel, "footprint"):
            continue
        if "/" in rel:
            found.append(
                Issue(
                    "L-STR-03",
                    WARNING,
                    rel,
                    "a footprint library nested inside a sub-folder: sub-libraries live "
                    "directly in the root",
                    ["F-CONSOLIDATE"],
                )
            )
        unlinked = [fp for fp in f.footprints if any(linkable(mo) for mo in fp.models)]
        if unlinked:
            embedded = sum(any(mo.kind == "embedded" for mo in fp.models) for fp in unlinked)
            names = [fp.name for fp in unlinked]
            found.append(
                Issue(
                    "L-STR-04",
                    WARNING,
                    rel,
                    f"{len(unlinked)} footprint(s) whose 3D model is not a file in {folder_name} "
                    f"linked through ${{{model_home.variable or 'LIBRARY_VARIABLE'}}} ({embedded} "
                    f"embedded, {len(unlinked) - embedded} by another path; e.g. "
                    + ", ".join(names[:3]) + "): an embedded model is copied into every "
                    "board and makes it big and slow to save, a path works on one computer only",
                    ["F-MODEL-LINK"],
                    {"footprints": names},
                )
            )
    referenced = {
        mo.path.name.lower()
        for f in lib.footprint_libs
        for fp in f.footprints
        for mo in fp.models
        if mo.path is not None and not libchecks.linked_here(mo, model_home)
    }
    folders = sorted({p.parent.relative_to(root).as_posix() for p in lib.model_files})
    for folder in folders:
        if _excused(m, folder, "model") or folder == folder_name:
            continue
        files = [p for p in lib.model_files if p.parent.relative_to(root).as_posix() == folder]
        still = [p.name for p in files if p.name.lower() in referenced]
        if still:
            found.append(
                Issue(
                    "L-STR-04",
                    WARNING,
                    folder,
                    f"{len(files)} 3D model file(s) outside {folder_name}, {len(still)} still "
                    f"used by a footprint here: models live in {folder_name}",
                    ["F-MODEL-LINK"],
                )
            )
        else:
            found.append(
                Issue(
                    "L-STR-08",
                    INFO,
                    folder,
                    f"{len(files)} loose 3D model file(s) no footprint here uses any more (now "
                    f"in {folder_name}, or never used): the folder can go - your decision, once "
                    "every board is known",
                    [],
                )
            )
    if lib.legacy_files:
        found.append(
            Issue(
                "L-STR-05",
                WARNING,
                root.name,
                f"{len(lib.legacy_files)} legacy library file(s) (.lib/.dcm/.mod): convert, "
                "then remove",
                ["F-UPGRADE-LIB"],
            )
        )
    for kind, subs in (("symbol", lib.symbol_libs), ("footprint", lib.footprint_libs)):
        for s in subs:
            rel = s.path.relative_to(root).as_posix()
            if _excused(m, rel, kind):
                continue
            home = m.home_of(rel, kind) if m is not None else ""
            if home and home != rel and home != _stem(s.path.name) + SYMDIR:
                continue  # bound for a target: it is consolidated away, not registered
            stem = _stem(s.path.name)
            if not s.nicknames:
                found.append(
                    Issue(
                        "L-STR-06",
                        WARNING,
                        rel,
                        "not registered in KiCad: nothing can use it",
                        ["F-REGISTER"],
                        {"nickname": stem},
                    )
                )
            elif stem not in s.nicknames:
                found.append(
                    Issue(
                        "L-STR-09",
                        INFO,
                        rel,
                        f"registered as '{', '.join(s.nicknames)}', not under its folder name "
                        f"'{stem}'",
                        ["F-REGISTER"],
                        {"nickname": stem},
                    )
                )
    for sub in sorted(stock_copies):
        if not _excused(m, sub, "footprint"):
            found.append(
                Issue(
                    "L-STR-07",
                    INFO,
                    sub,
                    "a copy of an old KiCad stock library: mark it 'later' (or 'keep') in the "
                    "manifest - whether to retire it is your decision once every board is known",
                    [],
                )
            )
    return found


def verdict(issues: list) -> str:
    def check(i) -> str:
        return i["check"] if isinstance(i, dict) else i.check

    return RESTRUCTURE if any(check(i) in _BLOCKING for i in issues) else CANONICAL


def write_blockers(lib: dict) -> list[str]:
    """For a library write that is NOT a restructure step (add a part or model, merge, rename,
    move, fold back): one line saying why it waits, or nothing."""
    st = lib.get("structure") or {}
    if st.get("verdict", CANONICAL) == CANONICAL:
        return []
    return [
        f"this library is not in the canonical form yet ({st.get('count', 0)} structural "
        "finding(s) on its page): restructure it first - then every later change has one "
        "layout to deal with"
    ]
