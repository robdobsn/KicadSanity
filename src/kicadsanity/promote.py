"""Promote a project's library-less parts into a home library and link the project to it.

  footprints  every board footprint with no library ("C0603") is exported by KiCad itself
              (``workers/export_footprints.py``) into ``<Nick>.pretty`` and relinked to
              ``Nick:C0603`` - on the board and in the symbols' Footprint fields
  symbols     every embedded, library-less symbol is written into ``<Nick>.kicad_symdir``, one
              file each (exact duplicates such as X / X_1 / X_2 collapse into one), given a
              proper reference prefix and its footprint, and the schematic is relinked to
              ``Nick:X``. The one-file ``<Nick>.kicad_sym`` form is no longer written (R5,
              2026-10-17): a library gets the canonical layout, whatever it had before.

The result is a ``FixPlan`` spanning the library's files and the project's files, applied
through the same gate as every other fix. Nothing is written while planning.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from . import sexpr
from .fixes import Action, FixPlan, _Docs
from .kicadenv import KiCadEnv
from .project import duplicate_groups, read_project, symbol_fingerprint

WORKER = Path(__file__).parent / "workers" / "export_footprints.py"
DESCRIPTIONS = {
    "F-PROMOTE": "Copy library-less symbols and footprints into the home library and link to them",
    "F-RELINK-SYM": "Link symbols to parts that are already in the home library",
    "F-RELINK-FP": "Link footprints to parts that are already in the home library",
}
SYMDIR = ".kicad_symdir"


@dataclass(frozen=True)
class Destination:
    """Where promoted parts go. One nickname for symbols and footprints (PLAN D16): the
    symbols in ``<Nick>.kicad_symdir`` (one file each), the footprints in ``<Nick>.pretty``.
    A library KiCad already knows under two nicknames, or whose manifest names other
    folders, keeps them: ``symbol_dir`` / ``fp_dir`` and ``fp_nickname`` say so."""

    library_root: Path
    nickname: str  # the symbols' nickname, and the footprints' unless fp_nickname is set
    symbol_dir: str = ""  # folder name, when not <nickname>.kicad_symdir
    fp_nickname: str = ""
    fp_dir: str = ""  # folder name, when not <nickname>.pretty

    @property
    def symbol_file(self) -> Path:
        """The symbol library: the .kicad_symdir folder."""
        return self.library_root / (self.symbol_dir or self.nickname + SYMDIR)

    @property
    def footprint_dir(self) -> Path:
        return self.library_root / (self.fp_dir or f"{self.nickname}.pretty")

    @property
    def footprint_nickname(self) -> str:
        return self.fp_nickname or self.nickname

    def library_symbols(self) -> dict[str, sexpr.SList]:
        """Every symbol already in the library, by name."""
        files = sorted(self.symbol_file.glob("*.kicad_sym")) if self.symbol_file.is_dir() else []
        return {s.arg(0): s for f in files for s in sexpr.load(f).root.find_all("symbol")}


def default_destination(library_root: Path, env: KiCadEnv | None = None) -> Destination:
    """The library's single-nickname pair. The manifest's [layout] names it; without one, the
    symdir with most symbols; failing that, the name of the biggest one-file symbol library
    (the symdir of that name is created on the first write), else the folder's name.

    With ``env``, a layout folder already in KiCad's global library list keeps the nickname
    it is registered under - a library known as 'Lib Symbols' + 'Lib Footprints' is written
    to under those names, never registered a second time under another."""
    from . import manifest  # (manifest -> catalogue; kept out of this module's import time)

    m = manifest.read(library_root)
    base = _layout_destination(library_root, m)
    fp_target = m.footprint_target if m else ""
    if fp_target and "/" not in fp_target and fp_target.endswith(".pretty"):
        base = replace(base, fp_dir=fp_target)
    if env is None:
        return base
    tables = env.global_tables()

    def registered(rows: dict, folder: Path) -> str:
        for nick, row in sorted(rows.items()):
            if row.path is not None and not row.disabled and _same_path(row.path, folder):
                return nick
        return ""

    symbol_folder, footprint_folder = base.symbol_file.name, base.footprint_dir.name
    nickname = registered(tables.symbols, base.symbol_file) or base.nickname
    fp_nick = registered(tables.footprints, base.footprint_dir)
    return Destination(
        library_root,
        nickname,
        symbol_dir=symbol_folder if symbol_folder != nickname + SYMDIR else "",
        fp_nickname=fp_nick if fp_nick != nickname else "",
        fp_dir=footprint_folder if footprint_folder != f"{nickname}.pretty" else "",
    )


def _same_path(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def _layout_destination(library_root: Path, m) -> Destination:
    target = m.symbol_target if m else ""
    if target and "/" not in target and target.endswith((SYMDIR, ".kicad_sym")):
        return Destination(library_root, Path(target).stem)
    dirs = sorted(
        (d for d in library_root.glob(f"*{SYMDIR}") if d.is_dir()),
        key=lambda d: len(list(d.glob("*.kicad_sym"))),
    )
    if dirs:
        return Destination(library_root, dirs[-1].stem)
    candidates = sorted(library_root.glob("*.kicad_sym"), key=lambda p: p.stat().st_size)
    nickname = candidates[-1].stem if candidates else re.sub(r"\W+", "_", library_root.name)
    return Destination(library_root, nickname)


def _export_footprints(
    env: KiCadEnv, board_text: str, board_name: str, exports: list[dict]
) -> tuple[dict[str, str], list[dict], str]:
    """Run KiCad's exporter on a temp copy. Returns ({name: .kicad_mod text}, failed, error)."""
    with tempfile.TemporaryDirectory(prefix="kcs-export-") as tmp:
        folder = Path(tmp)
        board, library = folder / board_name, folder / "export.pretty"
        with open(board, "w", encoding="utf-8", newline="") as f:
            f.write(board_text)
        job, result = folder / "job.json", folder / "result.json"
        job.write_text(json.dumps({"exports": exports}), encoding="utf-8")
        cmd = [str(env.install.python), str(WORKER), str(board), str(library), str(job),
               str(result)]  # fmt: skip
        try:
            run = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        except (OSError, subprocess.TimeoutExpired) as e:
            return {}, [], str(e)
        if not result.is_file():
            lines = [ln for ln in (run.stderr or run.stdout or "").splitlines() if ln.strip()]
            return {}, [], f"KiCad worker failed ({run.returncode}): {' | '.join(lines[-3:])}"
        data = json.loads(result.read_text(encoding="utf-8"))
        texts = {}
        for item in data["done"]:
            with open(item["file"], encoding="utf-8", newline="") as f:
                texts[item["name"]] = f.read()
        return texts, data["failed"], ""


def library_name(name: str) -> str:
    """A footprint name that can be a library item: it is also the .kicad_mod file's name, so
    no path separators or characters a file name cannot hold ("PTSM 0,5/ 2-HH-2,5-SMD")."""
    return re.sub(r'[/\\:*?"<>|]', "_", name)


def _renamed(symbol: sexpr.SList, new: str) -> sexpr.SList:
    """A copy of a library symbol under another name; its units ('X_0_1') follow."""
    old = symbol.arg(0) or ""
    copy = symbol.clone()
    copy.set_arg(0, new, quoted=True)
    for unit in copy.find_all("symbol"):
        name = unit.arg(0) or ""
        if name.startswith(old + "_"):
            unit.set_arg(0, new + name[len(old) :], quoted=True)
    return copy


def _reference_prefix(reference: str) -> str:
    return reference.rstrip("0123456789?") or "U"


def plan_promotion(project_path: Path, env: KiCadEnv, dest: Destination) -> FixPlan:
    project = read_project(project_path)
    plan = FixPlan(project=project.name)
    if project.needs_upgrade:
        return plan
    docs = _Docs()
    nick, fp_nick = dest.nickname, dest.footprint_nickname
    new_files: dict[Path, str] = {}
    promoted_fp: dict[str, str] = {}  # board footprint name -> its name in Nick (Nick:name)

    # -- footprints ---------------------------------------------------------------------
    if project.board:
        board_root = docs.get(project.board.file).root
        everything = [fp for fp in project.board.footprints if not fp.nickname and fp.name]
        # board-only items (mounting pads, logos) have no symbol, so nothing ever asks KiCad
        # for their library; importers give them throw-away names ("Pad_gge2564"). Leave them.
        loose = [fp for fp in everything if not fp.board_only]
        left = sorted(fp.ref for fp in everything if fp.board_only)
        if left:
            plan.skipped.append(
                Action(
                    "F-PROMOTE",
                    ", ".join(left),
                    "board-only footprints (no symbol) are "
                    "left on the board as they are, not added to the library",
                )  # fmt: skip
            )
        first_ref: dict[str, str] = {}
        for fp in loose:
            first_ref.setdefault(fp.name, fp.ref)
        existing = {
            n for n in first_ref
            if (dest.footprint_dir / f"{library_name(n)}.kicad_mod").is_file()
        }  # fmt: skip
        board_name_of = {library_name(n): n for n in first_ref}
        to_export = [
            {"ref": ref, "name": library_name(n)}
            for n, ref in first_ref.items() if n not in existing
        ]  # fmt: skip
        if to_export:
            texts, failed, error = _export_footprints(
                env, docs.before[project.board.file], project.board.file.name, to_export
            )
            if error:
                plan.skipped.append(Action("F-PROMOTE", project.name, error))
            for item in failed:
                plan.skipped.append(Action("F-PROMOTE", item["ref"], item["reason"]))
            for name, text in texts.items():
                new_files[dest.footprint_dir / f"{name}.kicad_mod"] = text
                original = board_name_of[name]
                promoted_fp[original] = name
                users = sorted(fp.ref for fp in loose if fp.name == original)
                renamed = f" - '{original}' cannot be a library name" * (original != name)
                plan.actions.append(
                    Action(
                        "F-PROMOTE",
                        original,
                        f"footprint -> {fp_nick}:{name} (used by {', '.join(users)}){renamed}",
                    )  # fmt: skip
                )
        for original in existing:
            name = promoted_fp[original] = library_name(original)
            plan.actions.append(
                Action(
                    "F-RELINK-FP", original, f"already in the library: linked to {fp_nick}:{name}"
                )  # fmt: skip
            )
        for node in board_root.find_all("footprint"):
            if node.arg(0) in promoted_fp:
                node.set_arg(0, f"{fp_nick}:{promoted_fp[node.arg(0)]}", quoted=True)

    # -- symbols ------------------------------------------------------------------------
    if project.schematic:
        from .libops import one_symbol_file  # (libops -> register -> here)

        in_library = dest.library_symbols()  # a folder: each new symbol is a file of its own
        for sheet in project.schematic.sheets:
            root = docs.get(sheet).root
            lib_symbols = root.find("lib_symbols")
            if lib_symbols is None:
                continue
            instances = [s for s in root.find_all("symbol") if s.find("lib_id") is not None]
            embedded = {s.arg(0): s for s in lib_symbols.find_all("symbol")}
            prints = {
                name: symbol_fingerprint(node)
                for name, node in embedded.items()
                if ":" not in name  # library-less
            }
            # only copies of ONE part collapse (X, X_1, X_2); different parts that merely
            # share a drawing stay separate symbols
            for names in duplicate_groups(prints):
                keep = names[0]
                lib = library_name(keep)  # its name in the library (and its file's)
                digest = prints[keep]
                users = [i for i in instances if i.get("lib_id") in names]
                if not users:
                    continue
                existing_symbol = in_library.get(lib)
                if existing_symbol is not None and lib != keep:
                    existing_symbol = _renamed(existing_symbol, keep)  # compare like for like
                if existing_symbol is not None and symbol_fingerprint(existing_symbol) != digest:
                    plan.skipped.append(
                        Action(
                            "F-PROMOTE",
                            keep,
                            f"a different symbol named '{lib}' is already "
                            f"in {dest.symbol_file.name} - left embedded",
                        )  # fmt: skip
                    )
                    continue
                if existing_symbol is None:
                    library_copy = embedded[keep].clone()
                    first = users[0]
                    library_copy.set_prop("Reference", _reference_prefix(
                        first.prop("Reference") or ""))  # fmt: skip
                    library_copy.set_prop("Value", keep)
                    footprint = first.prop("Footprint") or ""
                    if footprint in promoted_fp:
                        footprint = f"{fp_nick}:{promoted_fp[footprint]}"
                    library_copy.set_prop("Footprint", footprint)
                    library_copy.relayout(1, "\n")
                    if lib != keep:
                        library_copy = _renamed(library_copy, lib)
                    new_files[dest.symbol_file / f"{lib}.kicad_sym"] = one_symbol_file(library_copy)
                    in_library[lib] = library_copy
                    existing_symbol = library_copy
                    refs = ", ".join(sorted(u.prop("Reference") or "" for u in users))
                    merged = f"; merges {', '.join(sorted(set(names) - {keep}))}" * (len(names) > 1)
                    renamed = f" - '{keep}' cannot be a library name" * (lib != keep)
                    plan.actions.append(
                        Action(
                            "F-PROMOTE",
                            keep,
                            f"symbol -> {nick}:{lib} (used by {refs}{merged}){renamed}",
                        )  # fmt: skip
                    )
                else:
                    plan.actions.append(
                        Action(
                            "F-RELINK-SYM", keep, f"already in the library: linked to {nick}:{lib}"
                        )  # fmt: skip
                    )
                # the schematic's embedded copy becomes an exact copy of the library symbol,
                # so KiCad sees no difference between the two
                replacement = _renamed(existing_symbol, lib)
                replacement.set_arg(0, f"{nick}:{lib}", quoted=True)
                sheet_newline = "\r\n" if "\r\n" in docs.before[sheet] else "\n"
                replacement.relayout(2, sheet_newline)
                anchor = embedded[keep]
                lib_symbols.insert_after(replacement, after=anchor)
                replacement.ws = anchor.ws
                for name in names:
                    lib_symbols.remove(embedded[name])
                for inst in users:
                    inst.find("lib_id").set_arg(0, f"{nick}:{lib}", quoted=True)

            # symbols' Footprint fields follow the promoted footprints
            for inst in instances:
                if inst.prop("Footprint") in promoted_fp:
                    inst.set_prop("Footprint", f"{fp_nick}:{promoted_fp[inst.prop('Footprint')]}")

    plan.edits = docs.edits()
    for path, text in new_files.items():
        plan.edits[path] = ("", text)
    return plan
