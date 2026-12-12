"""Library operations: merge duplicates, rename, move between libraries, mend KiCad's tables.

Every operation is an Improvement: it is worked out on in-memory copies into an ordinary
``FixPlan`` (what changes, in words; who is relinked), shown, and only then applied with an
undo entry. Removing a file stays git-gated (``fixes.apply``). Every known board that uses an
entity by its old lib id is relinked to the new one - schematic instances and their embedded
copy, board footprint ids, symbols' Footprint fields - so nothing the app knows about breaks.
Boards the app does not know cannot be relinked: each plan says so where a copy goes away.

KiCad's library tables are edited only here and in ``register``: with KiCad closed, after an
explicit yes, and (a first) a row may be removed or repointed.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import libindex, register, settle, sexpr, signatures
from .catalogue import FOOTPRINT, MODEL, SYMBOL, Catalogue, Entity
from .fixes import Action, FixPlan, _Docs
from .kicadenv import KiCadEnv
from .project import read_project

DESCRIPTIONS = {
    "F-MERGE": "Keep one copy of a duplicated symbol / footprint / model and point every known "
    "board at it",
    "F-RENAME": "Rename a symbol or footprint in its library and in every known board",
    "F-MOVE": "Move a symbol or footprint to another library and point every known board at it",
    "F-TABLE": "Mend an entry in KiCad's library list (remove it, or point it elsewhere)",
    "F-SPLIT": "Split a one-file symbol library into a .kicad_symdir folder, one symbol per file",
}
IMPROVEMENTS = {
    "F-MERGE": (
        "Keep one copy, point every board at it",
        "The same thing in several places: which copy a board gets depends on the nickname it "
        "used, and the copies drift apart. Every board the app knows is pointed at the kept "
        "copy (its schematic's embedded copy becomes the kept one, so KiCad sees no "
        "difference). Boards the app does not know keep working from their embedded copies.",
    ),
    "F-RENAME": (
        "Rename it, here and in every board",
        "Two different things under one name are a trap; a typo in a name spreads. The "
        "library entry and every known board's use of it change together.",
    ),
    "F-MOVE": (
        "Move it to another library",
        "Consolidating into a few libraries: the entity is copied to its new home, removed "
        "from the old one, and every known board is pointed at the new nickname.",
    ),
    "F-SPLIT": (
        "One symbol per file",
        "KiCad 10's unpacked form: the library becomes a <Nick>.kicad_symdir folder with one "
        ".kicad_sym per symbol, converted by KiCad's own tool and checked symbol by symbol "
        "(nothing about any symbol changes). The nickname stays, so no board anywhere needs "
        "relinking; only KiCad's library entry is pointed at the folder instead of the file - "
        "with KiCad closed, after your yes.",
    ),
    "F-TABLE": (
        "Mend KiCad's library list",
        "An entry that points at nothing, or at the wrong place, is removed or repointed. "
        "KiCad must be closed (it rewrites the list when it exits) and you are asked first.",
    ),
}


def _lib_id(e: Entity) -> str:
    return f"{e.nicknames[0]}:{e.name}" if e.nicknames else ""


def _entity_node(docs: _Docs, e: Entity) -> sexpr.SList | None:
    root = docs.get(Path(e.file)).root
    if e.kind == FOOTPRINT:
        return root
    return next((s for s in root.find_all("symbol") if s.arg(0) == e.name), None)


# -- relinking every known use -----------------------------------------------------------------


def _relink(
    cat: Catalogue, docs: _Docs, plan: FixPlan, fixer: str, old_id: str, new_id: str,
    kind: str, keeper: sexpr.SList | None, only_project: Path | None = None,
    env: KiCadEnv | None = None,
) -> int:  # fmt: skip
    """Point every known use of ``old_id`` at ``new_id`` - or, with ``only_project``, that one
    board's uses (one board at a time: the others keep their copies until their turn).
    Returns how many were relinked."""
    count = 0
    projects = {u.project for u in cat.uses if u.lib_id == old_id}
    if kind == FOOTPRINT:  # symbols whose Footprint field names it: in libraries too
        for e in cat.entities:
            if e.kind == SYMBOL and e.footprint == old_id:
                node = _entity_node(docs, e)
                if node is not None and node.set_prop("Footprint", new_id):
                    plan.actions.append(Action(fixer, e.name, f"Footprint field now {new_id}"))
        projects |= {u.project for u in cat.uses if u.kind == SYMBOL}  # instances' fields
    if only_project is not None:
        projects = {p for p in projects if Path(p).resolve() == only_project.resolve()}
        if not projects and only_project.is_file():
            projects = {str(only_project)}  # a board the catalogue has no uses for yet
    for pro in sorted(projects):
        try:
            project = read_project(Path(pro))
        except Exception as err:
            plan.skipped.append(Action(fixer, Path(pro).stem, f"not relinked: {err}"))
            continue
        refs: list[str] = []
        if kind == SYMBOL and keeper is not None and project.schematic:
            # the board's own copy is replaced by the library's drawing: where the pins are
            # elsewhere the wires no longer reach them (39 pins, 2026-10-11) - not this board
            from .standards import same_drawing

            drawn_otherwise = any(
                not same_drawing(s, keeper)
                for sheet in project.schematic.sheets
                for lib in [docs.get(sheet).root.find("lib_symbols")] if lib is not None
                for s in lib.find_all("symbol") if s.arg(0) == old_id
            )  # fmt: skip
            if drawn_otherwise:
                plan.skipped.append(Action(fixer, project.name, (
                    f"{old_id} -> {new_id}: cannot be made yet - {new_id} is drawn differently "
                    "(pins elsewhere), so relinking would take the pins off the wires")))
                continue
        if project.schematic:
            for sheet in project.schematic.sheets:
                root = docs.get(sheet).root
                newline = "\r\n" if "\r\n" in docs.before[sheet] else "\n"
                for inst in root.find_all("symbol"):
                    if kind == SYMBOL and inst.get("lib_id") == old_id:
                        inst.find("lib_id").set_arg(0, new_id, quoted=True)
                        refs.append(inst.prop("Reference") or "?")
                    elif kind == FOOTPRINT and inst.prop("Footprint") == old_id:
                        inst.set_prop("Footprint", new_id)
                        refs.append(inst.prop("Reference") or "?")
                lib_symbols = root.find("lib_symbols")
                if kind == FOOTPRINT and lib_symbols is not None:  # embedded copies' fields
                    for s in lib_symbols.find_all("symbol"):
                        if s.prop("Footprint") == old_id:
                            s.set_prop("Footprint", new_id)
                if kind == SYMBOL and lib_symbols is not None:
                    old = next(
                        (s for s in lib_symbols.find_all("symbol") if s.arg(0) == old_id), None
                    )
                    new = next(
                        (s for s in lib_symbols.find_all("symbol") if s.arg(0) == new_id), None
                    )
                    if old is not None:
                        if new is None:
                            source = keeper if keeper is not None else old
                            copy = source.clone().relayout(2, newline)
                            copy.set_arg(0, new_id, quoted=True)
                            lib_symbols.insert_after(copy, after=old)
                            copy.ws = old.ws
                        lib_symbols.remove(old)
        if kind == FOOTPRINT and env is not None:
            # the board's own symbol libraries (its sym-lib-table) are libraries too: left
            # naming the old footprint, KiCad's Update Symbols from Library undoes the relink
            # (thermocouple's Library:SK6805-EC15, 2026-10-18)
            for row in env.for_project(project.dir)[1].symbols.values():
                if row.scope != "project" or row.path is None or not row.path.exists():
                    continue
                files = sorted(row.path.glob("*.kicad_sym")) if row.path.is_dir() else [row.path]
                for file in files:
                    for s in docs.get(file).root.find_all("symbol"):
                        if s.prop("Footprint") == old_id and s.set_prop("Footprint", new_id):
                            text = f"Footprint field now {new_id} (the board's own library)"
                            plan.actions.append(Action(fixer, f"{row.nickname}:{s.arg(0)}", text))
        if project.board and kind == FOOTPRINT:
            root = docs.get(project.board.file).root
            for fp in root.find_all("footprint"):
                if fp.arg(0) == old_id:
                    fp.set_arg(0, new_id, quoted=True)
                    refs.append(fp.prop("Reference") or "?")
        if refs:
            count += len(refs)
            named = ", ".join(sorted(set(refs)))
            plan.actions.append(Action(fixer, project.name, f"{named}: {old_id} -> {new_id}"))
    return count


def _unknown_boards_note(fixer: str, target: str, plan: FixPlan, cat: Catalogue) -> None:
    plan.skipped.append(Action(
        fixer, target,
        f"only the {len(cat.projects)} board(s) the app knows about are relinked; a board it "
        "does not know that used this copy keeps working from its embedded copy, but 'Update "
        "from library' would no longer find it",
    ))  # fmt: skip


# -- removing an entity from its library ---------------------------------------------------------


def _remove(docs: _Docs, plan: FixPlan, fixer: str, e: Entity) -> None:
    if e.kind == SYMBOL:
        root = docs.get(Path(e.file)).root
        node = _entity_node(docs, e)
        if node is None:
            plan.skipped.append(Action(fixer, e.name, f"not found in {Path(e.file).name}"))
            return
        derived = [s.arg(0) for s in root.find_all("symbol") if s.get("extends") == e.name]
        if derived:
            plan.skipped.append(Action(fixer, e.name, f"kept: {', '.join(derived)} derive from it"))
            return
        file = Path(e.file)
        if file.parent.suffix == ".kicad_symdir" and len(root.find_all("symbol")) == 1:
            # a symbol folder holds one symbol per file: the file goes, not an empty library
            # left behind (SK6182Side merged into SK6812Side, 2026-10-17)
            plan.deletes.append(file)
            plan.actions.append(Action(fixer, e.name, f"file removed: {file.name}"))
            return
        root.remove(node)
        plan.actions.append(Action(fixer, e.name, f"removed from {file.name}"))
    else:
        plan.deletes.append(Path(e.file))
        plan.actions.append(Action(fixer, e.name, f"file removed: {Path(e.file).name}"))


# -- the operations -----------------------------------------------------------------------------


def plan_merge(
    cat: Catalogue, env: KiCadEnv, keep: Entity, others: list[Entity], remove: bool = True
) -> FixPlan:
    """Point every known use of ``others`` at ``keep``; then, if asked, remove the others."""
    plan = FixPlan(project="libraries")
    docs = _Docs()
    keep_id = _lib_id(keep)
    if not keep_id and keep.kind != MODEL:
        plan.skipped.append(Action("F-MERGE", keep.name,
                                   f"the kept copy ({keep.sub_library}) is not registered in "
                                   "KiCad, so boards cannot be pointed at it: register it first"))  # fmt: skip  # noqa: E501
        return plan
    keeper = _entity_node(docs, keep) if keep.kind == SYMBOL else None
    for other in others:
        if other.key == keep.key or other.kind != keep.kind:
            continue
        if other.logical != keep.logical:
            plan.skipped.append(Action("F-MERGE", other.name,
                                       f"{other.sub_library}: NOT the same thing as the kept "
                                       "copy (logical difference) - not merged"))  # fmt: skip
            continue
        for old_id in [f"{n}:{other.name}" for n in other.nicknames] or [""]:
            if old_id and old_id != keep_id:
                n = _relink(cat, docs, plan, "F-MERGE", old_id, keep_id, keep.kind, keeper)
                if n == 0:
                    plan.actions.append(Action("F-MERGE", other.name,
                                               f"no known board used {old_id}"))  # fmt: skip
        if remove:
            _remove(docs, plan, "F-MERGE", other)
            _unknown_boards_note("F-MERGE", other.name, plan, cat)
    plan.edits = docs.edits()
    return plan


def _rename_in_file(docs: _Docs, plan: FixPlan, e: Entity, new_name: str) -> Path | None:
    """Rename the entity in its own library. Returns the new footprint file, if any."""
    if e.kind == SYMBOL:
        root = docs.get(Path(e.file)).root
        if any(s.arg(0) == new_name for s in root.find_all("symbol")):
            plan.skipped.append(Action("F-RENAME", e.name, f"'{new_name}' already exists there"))
            return None
        node = _entity_node(docs, e)
        node.set_arg(0, new_name, quoted=True)
        for unit in node.find_all("symbol"):
            unit.set_arg(0, re.sub(rf"^{re.escape(e.name)}(_\d+_\d+)$", rf"{new_name}\1",
                                   unit.arg(0) or ""), quoted=True)  # fmt: skip
        for s in root.find_all("symbol"):
            if s.get("extends") == e.name:
                s.find("extends").set_arg(0, new_name, quoted=True)
        if node.prop("Value") == e.name:
            node.set_prop("Value", new_name)
        plan.actions.append(Action("F-RENAME", e.name, f"-> {new_name} in {Path(e.file).name}"))
        return None
    old = Path(e.file)
    new = old.with_name(f"{new_name}.kicad_mod")
    if new.exists():
        plan.skipped.append(Action("F-RENAME", e.name, f"{new.name} already exists"))
        return None
    doc = docs.get(old)
    doc.root.set_arg(0, new_name, quoted=True)
    plan.edits[new] = ("", doc.dumps())
    docs.docs.pop(old)  # the old file is deleted, not edited
    plan.deletes.append(old)
    plan.actions.append(Action("F-RENAME", e.name, f"-> {new.name} (old file removed)"))
    return new


def plan_rename(cat: Catalogue, env: KiCadEnv, e: Entity, new_name: str) -> FixPlan:
    plan = FixPlan(project="libraries")
    docs = _Docs()
    if not re.fullmatch(r"[^\s/\\:]+", new_name or ""):
        plan.skipped.append(Action("F-RENAME", e.name, "a name has no spaces, slashes or colons"))
        return plan
    node = _entity_node(docs, e) if e.kind == SYMBOL else None
    _rename_in_file(docs, plan, e, new_name)
    if plan.skipped:
        return plan
    for nick in e.nicknames:
        _relink(cat, docs, plan, "F-RENAME", f"{nick}:{e.name}", f"{nick}:{new_name}", e.kind, node)
    _unknown_boards_note("F-RENAME", e.name, plan, cat)
    plan.edits |= docs.edits()
    return plan


def _footprint_ids(folder: Path):
    """A bare footprint name -> its id in the library a .kicad_symdir belongs to (the .pretty
    of the same nickname), when it is there."""
    nick = folder.name.removesuffix(SYMDIR)
    pretty = folder.parent / f"{nick}.pretty"
    return lambda fp: f"{nick}:{fp}" if (pretty / f"{fp}.kicad_mod").is_file() else fp


def _settle(
    fixer: str, incoming: sexpr.SList, there_file: Path, source: str, plan: FixPlan,
    choices: dict | None,
) -> tuple[str, sexpr.SList] | None:  # fmt: skip
    """A DIFFERENT symbol of the same name is already in ``there_file`` (a .kicad_symdir file):
    settle it (``settle``) - the choice made, or the advised one. Returns the name boards
    should now use and that symbol as the library will have it, or None if it could not be
    made (the plan says why)."""
    name = incoming.arg(0) or ""
    with open(there_file, encoding="utf-8", newline="") as f:
        before = f.read()
    doc = sexpr.parse(before)
    there = next((s for s in doc.root.find_all("symbol") if s.arg(0) == name), None)
    if there is None:
        plan.skipped.append(Action(fixer, name, f"{there_file.name} has no symbol '{name}'"))
        return None
    c = settle.describe(name, source, there_file.parent.name, incoming, there,
                        _footprint_ids(there_file.parent))  # fmt: skip
    c = settle.chosen(c, choices)
    if c.choice == settle.KEEP:
        if c.fills:
            for field_name, value in c.fills:
                there.set_prop(field_name, value)
            plan.edits[there_file] = (before, doc.dumps())
        linked, kept = name, there
    elif c.choice == settle.REPLACE:
        kept = settle.filled(incoming, c.fills)
        plan.edits[there_file] = (before, one_symbol_file(kept))
        linked = name
    else:
        new = there_file.with_name(f"{c.new_name}.kicad_sym")
        if not re.fullmatch(r"[^\s/\\:]+", c.new_name) or new.exists() or new in plan.edits:
            plan.skipped.append(Action(fixer, name, f"the new name '{c.new_name}' is taken (or "
                                       "not a name): choose another"))  # fmt: skip
            plan.conflicts.append(c)
            return None
        kept = settle.renamed(incoming, c.new_name)
        plan.edits[new] = ("", one_symbol_file(kept))
        linked = c.new_name
    plan.conflicts.append(c)
    plan.actions.append(Action(fixer, name, settle.summary(c)))
    return linked, kept


def _move_into(
    cat: Catalogue, env: KiCadEnv, e: Entity, destination: Path, docs: _Docs, plan: FixPlan,
    choices: dict | None = None,
) -> bool:
    """One entity into ``destination`` (a .kicad_sym file or a .pretty folder), on shared
    documents so that many moves make one plan. False = not moved (the plan says why)."""
    tables = env.global_tables()
    rows = tables.symbols if e.kind == SYMBOL else tables.footprints
    dest_nick = next((n for n, r in rows.items() if r.path is not None
                      and r.path.resolve() == destination.resolve()), "")  # fmt: skip
    if not dest_nick:
        plan.skipped.append(Action("F-MOVE", e.name,
                                   f"{destination.name} is not registered in KiCad: boards could "
                                   "not be pointed at it - register it first (kcs promote does "
                                   "this for a home library)"))  # fmt: skip
        return False
    new_id = f"{dest_nick}:{e.name}"
    if e.kind == SYMBOL and destination.suffix == SYMDIR:
        node = _entity_node(docs, e)
        new = destination / f"{e.name}.kicad_sym"
        if new.exists() or new in plan.edits:
            same = next((x for x in cat.entities if x.file == str(new)), None)
            if (same is None or same.logical != e.logical) and new.exists():
                settled = _settle("F-MOVE", node, new, e.sub_library, plan, choices)
                if settled is None:
                    return False
                new_id = f"{dest_nick}:{settled[0]}"
                node = settled[1]  # what boards' embedded copies become
            elif same is None or same.logical != e.logical:  # two incoming of one name
                plan.skipped.append(Action("F-MOVE", e.name, f"another {e.name} is being moved "
                                           f"into {destination.name} too: move one first"))  # fmt: skip  # noqa: E501
                return False
            else:
                plan.actions.append(
                    Action("F-MOVE", e.name, f"already in {destination.name} (same thing)")
                )
        else:
            plan.edits[new] = ("", one_symbol_file(node))
            plan.actions.append(
                Action("F-MOVE", e.name, f"{new.name} written in {destination.name}")
            )
        _remove(docs, plan, "F-MOVE", e)
        keeper = node
    elif e.kind == SYMBOL:
        node = _entity_node(docs, e)
        dest_root = docs.get(destination).root
        newline = "\r\n" if "\r\n" in docs.before[destination] else "\n"
        there = next((s for s in dest_root.find_all("symbol") if s.arg(0) == e.name), None)
        if there is not None:
            same = next(
                (x for x in cat.entities if x.file == str(destination) and x.name == e.name), None
            )
            if same is None or same.logical != e.logical:
                plan.skipped.append(Action("F-MOVE", e.name,
                                           f"a DIFFERENT {e.name} is already in {destination.name}"))  # fmt: skip  # noqa: E501
                return False
            plan.actions.append(
                Action("F-MOVE", e.name, f"already in {destination.name} (same thing)")
            )
        else:
            copy = node.clone().relayout(1, newline)
            dest_root.insert_after(copy)
            copy.ws = newline + "\t"
            plan.actions.append(Action("F-MOVE", e.name, f"copied into {destination.name}"))
        _remove(docs, plan, "F-MOVE", e)
        keeper = node
    else:
        new = destination / Path(e.file).name
        if new.exists():
            same = next((x for x in cat.entities if x.file == str(new)), None)
            if same is None or same.logical != e.logical:
                plan.skipped.append(
                    Action("F-MOVE", e.name, f"a DIFFERENT {new.name} is already there")
                )
                return False
        else:
            with open(e.file, encoding="utf-8", newline="") as f:
                plan.edits[new] = ("", f.read())
        plan.deletes.append(Path(e.file))
        plan.actions.append(
            Action("F-MOVE", e.name, f"{Path(e.file).parent.name} -> {destination.name}")
        )
        keeper = None
    for nick in e.nicknames:
        _relink(cat, docs, plan, "F-MOVE", f"{nick}:{e.name}", new_id, e.kind, keeper)
    return True


def plan_relink(cat: Catalogue, env: KiCadEnv, kind: str, old_id: str, new_id: str,
                only_project: Path | None = None) -> FixPlan:  # fmt: skip
    """A part was renamed or moved outside the app (KiCad's editors rename the file but tell
    nobody): point every known board, and every library symbol's Footprint field, at the new
    id - or just ``only_project``'s board (one board at a time). Nothing is renamed or removed
    here."""
    plan = FixPlan(project="libraries")
    docs = _Docs()
    nick, name = new_id.partition(":")[0], new_id.partition(":")[2]
    rows = env.global_tables().symbols if kind == SYMBOL else env.global_tables().footprints
    row = rows.get(nick)
    exists = (
        row is not None
        and row.path is not None
        and (
            (row.path / f"{name}.kicad_mod").is_file()
            if kind == FOOTPRINT
            else name in libindex.symbol_names(row.path)
        )
    )
    if not exists:
        plan.skipped.append(Action("F-RELINK", new_id, "not found in that library as KiCad "
                                   "resolves it - check the nickname and the name"))  # fmt: skip
        return plan
    keeper = None
    if kind == SYMBOL:
        target = next((e for e in cat.entities if e.kind == SYMBOL and e.name == name
                       and nick in e.nicknames), None)  # fmt: skip
        keeper = _entity_node(docs, target) if target else None
    n = _relink(cat, docs, plan, "F-RELINK", old_id, new_id, kind, keeper, only_project, env)
    if n == 0 and not plan.actions and not plan.skipped:
        plan.actions.append(Action("F-RELINK", old_id, "no known board or library symbol uses it"))
    plan.edits = docs.edits()
    return plan


def plan_legacy(
    cat: Catalogue, env: KiCadEnv, root: Path, target: Path, choices: dict | None = None
) -> FixPlan:
    """Every legacy .lib under ``root``: convert with KiCad's tool, fold each symbol into the
    target .kicad_symdir (already there, same thing: nothing; a DIFFERENT one: settled as
    ``choices`` says, else as advised - ``settle``), then remove the .lib and its .dcm -
    git-gated. Legacy .mod footprint files are only reported: KiCad's Footprint Editor
    converts those."""
    plan = FixPlan(project=root.name)
    if target.suffix != SYMDIR:
        plan.skipped.append(
            Action("F-UPGRADE-LIB", target.name, "the target must be a .kicad_symdir")
        )  # noqa: E501
        return plan
    existing = {
        e.name: e for e in cat.entities if e.kind == SYMBOL and e.file.startswith(str(target))
    }  # noqa: E501
    for lib in sorted(root.rglob("*.lib")):
        if ".git" in lib.parts:
            continue
        rel = lib.relative_to(root).as_posix()
        with tempfile.TemporaryDirectory(prefix="kcs-legacy-") as tmp:
            converted = Path(tmp) / (lib.stem + ".kicad_sym")
            run = subprocess.run(
                [str(env.install.cli), "sym", "upgrade", "-o", str(converted), str(lib)],
                capture_output=True, text=True, timeout=600,
            )  # fmt: skip
            if not converted.is_file():
                detail = (run.stderr or run.stdout).strip().splitlines()[-1:] or ["no output"]
                plan.skipped.append(
                    Action("F-UPGRADE-LIB", rel, f"KiCad could not convert it ({detail[0]})")
                )  # noqa: E501
                continue
            nodes = list(sexpr.load(converted).root.find_all("symbol"))
        all_in = True
        for node in nodes:
            name = node.arg(0) or ""
            logical, _ = signatures.signatures(SYMBOL, node)
            there = existing.get(name)
            new = target / f"{name}.kicad_sym"
            if there is not None or new in plan.edits:
                if there is not None and there.logical != logical:
                    if _settle("F-UPGRADE-LIB", node, Path(there.file), rel, plan,
                               choices) is None:  # fmt: skip
                        all_in = False
                else:
                    plan.actions.append(
                        Action(
                            "F-UPGRADE-LIB", name, f"{rel}: already in {target.name} (same thing)"
                        )
                    )  # noqa: E501
                continue
            plan.edits[new] = ("", one_symbol_file(node))
            plan.actions.append(Action("F-UPGRADE-LIB", name, f"{rel}: rescued into {target.name}"))
        if all_in:
            plan.deletes.append(lib)
            dcm = lib.with_suffix(".dcm")
            if dcm.is_file():
                plan.deletes.append(dcm)
            plan.actions.append(
                Action(
                    "F-UPGRADE-LIB",
                    rel,
                    "legacy file(s) removed (everything in it is in the target)",
                )
            )  # noqa: E501
    for mod in sorted(root.rglob("*.mod")):
        if ".git" not in mod.parts:
            plan.skipped.append(
                Action(
                    "F-UPGRADE-LIB",
                    mod.relative_to(root).as_posix(),
                    "a legacy footprint library: convert it in KiCad's Footprint Editor (File > Import), then remove it",  # noqa: E501
                )
            )  # noqa: E501
    return plan


def plan_register(env: KiCadEnv, root: Path, lib: dict) -> register.RegistrationPlan:
    """Register every unregistered sub-library that is not excused, under its folder name."""
    from . import manifest as manifest_mod

    m = manifest_mod.read(root)
    rows: list[tuple[str, str, Path]] = []
    for sub in lib.get("sub_libraries", []):
        if sub.get("nicknames"):
            continue
        kind = "symbol" if sub["kind"] == "symbols" else "footprint"
        if m is not None and m.home_of(sub["name"], kind) in (
            manifest_mod.KEEP,
            manifest_mod.LATER,
        ):  # noqa: E501
            continue
        path = Path(sub["path"])
        stem = path.name
        for suffix in (SYMDIR, ".pretty", ".kicad_sym"):
            stem = stem.removesuffix(suffix)
        rows.append((kind, stem, path))
    return register.plan_rows(env, root, rows)


def plan_move(cat: Catalogue, env: KiCadEnv, e: Entity, destination: Path) -> FixPlan:
    return plan_consolidate(cat, env, [e], destination)


SYMDIR = ".kicad_symdir"
_HEADER = (
    '(kicad_symbol_lib\n\t(version 20251024)\n\t(generator "kicadsanity")\n'
    '\t(generator_version "10.0")\n'
)


def one_symbol_file(node: sexpr.SList) -> str:
    """A one-symbol library file, as a .kicad_symdir holds them."""
    copy = node.clone().relayout(1, "\n")
    return _HEADER + "\t" + copy.dumps().lstrip() + "\n)\n"


def _symbols_in(path: Path) -> dict[str, sexpr.SList]:
    return {s.arg(0) or "": s for s in sexpr.load(path).root.find_all("symbol")}


def plan_split(
    cat: Catalogue, env: KiCadEnv, source: Path, root: Path
) -> tuple[FixPlan, TablePlan | None]:
    """A one-file symbol library (or a plain folder of symbol files) -> <Nick>.kicad_symdir.

    A file is converted by KiCad's own tool and every symbol is checked against the original
    by signature; the nickname stays, so nothing is relinked - only KiCad's entry for it is
    pointed at the folder (the TablePlan; KiCad closed, an explicit yes)."""
    plan = FixPlan(project="libraries")
    if source.suffix == SYMDIR:
        plan.skipped.append(Action("F-SPLIT", source.name, "already a .kicad_symdir"))
        return plan, None
    stem = source.name.removesuffix(".kicad_sym")
    target = root / f"{stem}{SYMDIR}"
    if target.exists() and any(target.iterdir()):  # an empty leftover folder is no obstacle
        plan.skipped.append(Action("F-SPLIT", source.name,
                                   f"{target.name} already exists - this was split already; if the "
                                   "page still lists the old file, it is out of date: Rescan"))  # fmt: skip  # noqa: E501
        return plan, None
    files: dict[str, str] = {}
    if source.is_dir():  # a plain folder: the files are already one per symbol - re-home them
        for f in sorted(source.glob("*.kicad_sym")):
            with open(f, encoding="utf-8", newline="") as fh:
                files[f.name] = fh.read()
            plan.deletes.append(f)
        plan.actions.append(
            Action("F-SPLIT", source.name, f"{len(files)} file(s) -> {target.name}")
        )
    else:
        before = _symbols_in(source)
        with tempfile.TemporaryDirectory(prefix="kcs-split-") as tmp:
            out = Path(tmp) / target.name
            run = subprocess.run(
                [str(env.install.cli), "sym", "upgrade", "--force", str(source), "-o", f"{out}/"],
                capture_output=True, text=True, timeout=600,
            )  # fmt: skip
            made = sorted(out.glob("*.kicad_sym")) if out.is_dir() else []
            if not made:
                detail = (run.stderr or run.stdout).strip().splitlines()[-1:] or ["no output"]
                plan.skipped.append(
                    Action("F-SPLIT", source.name, f"KiCad could not convert it ({detail[0]})")
                )  # noqa: E501
                return plan, None
            after: dict[str, sexpr.SList] = {}
            for f in made:
                with open(f, encoding="utf-8", newline="") as fh:
                    files[f.name] = fh.read()
                after |= _symbols_in(f)
        missing = sorted(set(before) - set(after))
        if missing:
            plan.skipped.append(
                Action("F-SPLIT", source.name, f"KiCad's conversion lost: {', '.join(missing[:5])}")
            )  # noqa: E501
            return plan, None
        for name, node in sorted(before.items()):
            verdict, notes = signatures.compare(SYMBOL, node, after[name])
            if verdict == signatures.LOGICAL:
                plan.skipped.append(
                    Action("F-SPLIT", name, "changed by the conversion: " + "; ".join(notes))
                )  # noqa: E501
                return plan, None
        plan.deletes.append(source)
        plan.actions.append(Action("F-SPLIT", source.name,
                                   f"{len(before)} symbols -> {len(files)} files in {target.name}, "
                                   "every one checked unchanged (pins, footprint, drawing)"))  # fmt: skip  # noqa: E501
    for name, text in files.items():
        plan.edits[target / name] = ("", text)
    rows = env.global_tables().symbols
    nick = next(
        (
            n
            for n, r in rows.items()
            if r.path is not None and r.path.resolve() in (source.resolve(), target.resolve())
        ),
        "",
    )  # noqa: E501
    table = None
    if nick and rows[nick].path is not None and rows[nick].path.resolve() == target.resolve():
        plan.actions.append(
            Action("F-SPLIT", nick, f"KiCad's entry '{nick}' already points at {target.name}")
        )
    elif nick:
        row = rows[nick]
        new_uri = (
            row.uri.removesuffix(source.name).rstrip("/") + "/" + target.name
            if source.name in row.uri
            else row.uri + SYMDIR
        )  # noqa: E501
        table = plan_table(cat, env, "symbol", nick, "repoint", new_uri, expect_new=True)
        plan.actions.append(
            Action(
                "F-SPLIT",
                nick,
                f"KiCad's entry '{nick}' -> {new_uri} (after your yes, KiCad closed)",
            )
        )  # noqa: E501
    else:
        plan.skipped.append(
            Action(
                "F-SPLIT",
                target.name,
                "not registered in KiCad yet: register it under its folder name afterwards",
            )
        )  # noqa: E501
    return plan, table


def plan_consolidate(
    cat: Catalogue, env: KiCadEnv, entities: list[Entity], destination: Path,
    choices: dict | None = None,
) -> FixPlan:  # fmt: skip
    """Every entity into ``destination``, as one plan (one undo entry). Loose 3D model files
    are not moved: models belong inside their footprints (embedded)."""
    return plan_consolidate_many(cat, env, [(entities, destination)], choices)


def plan_consolidate_many(
    cat: Catalogue, env: KiCadEnv, groups: list[tuple[list[Entity], Path]],
    choices: dict | None = None,
) -> FixPlan:  # fmt: skip
    """Several sub-libraries, each into its own destination, as ONE plan on shared documents:
    worked out once, made with one write, one undo entry. What cannot be moved is in
    ``skipped`` with its reason and left as it is; everything else is made. A DIFFERENT
    symbol of the same name already there is settled as ``choices`` says, else as advised."""
    plan = FixPlan(project="libraries")
    docs = _Docs()
    moved = 0
    for entities, destination in groups:
        for e in entities:
            if e.kind == MODEL:
                plan.skipped.append(Action("F-MOVE", e.name, "a loose 3D model file: link it from "
                                           "its footprint instead (Make the 3D models library "
                                           "files)"))  # fmt: skip
                continue
            if _move_into(cat, env, e, destination, docs, plan, choices):
                moved += 1
    if moved:
        _unknown_boards_note("F-MOVE", f"{moved} moved", plan, cat)
    # a new footprint file must not be both created (edit) and stale in docs
    plan.edits = {**docs.edits(), **plan.edits}
    return plan


# -- KiCad's library tables ------------------------------------------------------------------------


@dataclass
class TablePlan:
    kind: str  # "symbol" | "footprint"
    nickname: str
    action: str  # "remove" | "repoint"
    edits: dict[Path, tuple[str, str]] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    new_uri: str = ""  # repoint: where to, so the plan can be made again just before writing

    @property
    def ok(self) -> bool:
        return bool(self.edits) and not self.problems


def plan_table(
    cat: Catalogue, env: KiCadEnv, kind: str, nickname: str, action: str, new_uri: str = "",
    expect_new: bool = False,
) -> TablePlan:  # fmt: skip
    plan = TablePlan(kind, nickname, action, new_uri=new_uri.replace("\\", "/"))
    rows = env.global_tables().symbols if kind == "symbol" else env.global_tables().footprints
    row = rows.get(nickname)
    if row is None or row.scope != "global":
        plan.problems.append(f"'{nickname}' is not in KiCad's global {kind} library table")
        return plan
    users = sorted({u.project_name for u in cat.uses if u.lib_id.startswith(nickname + ":")})
    if action == "remove" and users:
        plan.problems.append(
            f"'{nickname}' is used by {', '.join(users)}: point those parts elsewhere first, or "
            "repoint the entry instead of removing it"
        )
        return plan
    if action == "repoint":
        new_uri = new_uri.replace("\\", "/")  # KiCad writes its tables with forward slashes
        target = Path(os.path.expandvars(new_uri.replace("${", "$").replace("}", "")))
        if not new_uri:
            plan.problems.append("say where it should point")
            return plan
        if not target.exists() and "$" not in new_uri and not expect_new:
            plan.problems.append(f"{new_uri} does not exist")
            return plan
    # read the way ``register.apply_registration`` reads (newlines normalised), so that its
    # "changed since the plan was made" check compares like with like
    before = row.table.read_text(encoding="utf-8")
    doc = sexpr.parse(before)
    node = next((n for n in doc.root.find_all("lib") if n.get("name") == nickname), None)
    if node is None:
        plan.problems.append(f"'{nickname}' not found in {row.table}")
        return plan
    if action == "remove":
        doc.root.remove(node)
        plan.notes.append(f"entry '{nickname}' ({row.uri}) removed from {row.table.name}")
    else:
        node.find("uri").set_arg(0, new_uri, quoted=True)
        plan.notes.append(f"'{nickname}': {row.uri} -> {new_uri} in {row.table.name}")
    plan.edits[row.table] = (before, doc.dumps())
    plan.notes.append(
        f"{len(cat.projects)} board(s) known"
        + (f"; {', '.join(users)} use this nickname" if users else "; none of them uses it")
    )
    return plan


def apply_table(plan: TablePlan) -> list[Path]:
    """KiCad closed, and the person has said yes. A backup is left beside the table."""
    fake = register.RegistrationPlan(variable="", variable_is_new=False, library_root=Path("."),
                                     edits=plan.edits, problems=list(plan.problems))  # fmt: skip
    return register.apply_registration(fake)
