"""Rename a KiCad project - its files, the folder it is in, and every reference to the name -
and, if wanted, move it to another folder.

What carries the name, and what is changed:

- the files ``<name>.kicad_pro`` / ``.kicad_sch`` / ``.kicad_pcb`` / ``.kicad_prl`` (any
  ``<name>.*``), and the ``<name>-backups`` folder with the zips in it;
- inside them: ``"filename"`` in the project and local-settings files, the root sheet's file
  name where the board and other sheets name it (``(sheetfile ...)``), and ``(project "...")``
  in the symbol instances of every sheet - without that, KiCad loses every reference designator;
- KiCadSanity's own records that are kept by the project's path: the list of projects, the
  decisions you made (state.json), the recorded outputs and the last RoHS check.

Worked out first (nothing written), then made as one change that 'Undo last change' takes back.
Anything else that still mentions the old name (a title block, a text) is listed, not changed.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import config, outputs, rohs, state, undo
from .fixes import GateError, _same_text
from .project import read_project

FORBIDDEN = set('<>:"/\\|?*')
RESERVED = {"con", "prn", "aux", "nul"} | {f"{p}{n}" for p in ("com", "lpt") for n in range(1, 10)}
TEXT_SUFFIXES = (".kicad_pro", ".kicad_prl", ".kicad_sch", ".kicad_pcb", ".kicad_jobset",
                 ".kicad_dru")  # fmt: skip
TABLES = ("sym-lib-table", "fp-lib-table")


@dataclass
class RenamePlan:
    old_pro: Path
    new_pro: Path
    moves: list[tuple[Path, Path]] = field(default_factory=list)  # in the order they are made
    edits: dict[Path, tuple[str, str]] = field(default_factory=dict)  # by where the file is NOW
    changes: list[str] = field(default_factory=list)  # what is done, in words
    left: list[str] = field(default_factory=list)  # still mentions the old name, not changed
    problems: list[str] = field(default_factory=list)

    def after(self, path: Path) -> Path:
        """Where ``path`` is once the moves are made."""
        return undo.moved_by(path, self.moves)


def name_problem(name: str) -> str:
    """Why ``name`` cannot be a project (and folder) name; '' if it can."""
    if not name.strip():
        return "the name is empty"
    if name != name.strip() or name.endswith("."):
        return "a name cannot start or end with a space, or end with a dot"
    bad = sorted({c for c in name if c in FORBIDDEN or ord(c) < 32})
    if bad:
        return f"a name cannot contain {' '.join(bad)}"
    if name.split(".")[0].lower() in RESERVED:
        return f"'{name}' is a name Windows keeps for itself"
    return ""


def _same(a: Path, b: Path) -> bool:
    """The same place - also when only the case differs on a case-blind file system."""
    return a == b or (a.exists() and b.exists() and a.resolve() == b.resolve() and a.samefile(b))


def _read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def plan_rename(
    pro: Path, new_name: str, parent: Path | None = None, rename_folder: bool = True
) -> RenamePlan:
    """``parent``: the folder to move the project's folder into (None: where it is now).
    ``rename_folder``: the folder takes the new name too. ``pro``: the folder or any of its
    project's files."""
    project = read_project(pro)
    pro = project.pro.resolve()
    old, folder = pro.stem, pro.parent
    parent = parent.resolve() if parent else folder.parent
    new_folder = parent / (new_name if rename_folder else folder.name)
    plan = RenamePlan(pro, new_folder / f"{new_name}.kicad_pro")
    p = plan.problems

    why = name_problem(new_name)
    if why:
        p.append(why)
        return plan
    others = sorted(x.name for x in folder.glob("*.kicad_pro") if x != pro)
    if others and new_folder != folder:
        p.append(
            f"the folder {folder.name} holds other projects too ({', '.join(others)}): rename "
            "this project's files only (untick the folder), or move those first"
        )
    if new_name == old and new_folder == folder:
        p.append("that is its name and place already - nothing would change")
    if folder in new_folder.parents:
        p.append("a folder cannot be moved into itself")
    if new_folder != folder and new_folder.exists() and not _same(new_folder, folder):
        p.append(f"{new_folder} already exists")
    locks = sorted(x.name for x in folder.glob("~*.lck"))
    if locks:
        p.append(f"it is open in KiCad ({', '.join(locks)}): close it there first")
    if p:
        return plan

    sheets = list(project.schematic.sheets) if project.schematic else []
    root_uuid = project.schematic.root_uuid if project.schematic else ""

    # -- the files that carry the name --------------------------------------------------
    renamed: dict[str, str] = {}  # old file name -> new, for the references inside files
    if new_name != old:
        backups = folder / f"{old}-backups"
        if backups.is_dir():
            for z in sorted(backups.iterdir()):
                if z.name.startswith(f"{old}-"):
                    plan.moves.append((z, backups / (new_name + z.name[len(old):])))
            plan.moves.append((backups, folder / f"{new_name}-backups"))
        for f in sorted(folder.iterdir()):
            if f.is_file() and f.name.startswith(f"{old}.") and not f.name.startswith("~"):
                to = folder / (new_name + f.name[len(old):])
                if to.exists() and not _same(to, f):
                    p.append(f"{to.name} already exists in the folder")
                plan.moves.append((f, to))
                renamed[f.name] = to.name
        names = ", ".join(sorted(renamed.values()))
        plan.changes.append(f"files renamed: {names}")
        if backups.is_dir():
            plan.changes.append(f"backups folder: {old}-backups -> {new_name}-backups")
    if new_folder != folder:
        plan.moves.append((folder, new_folder))
        plan.changes.append(f"folder: {folder} -> {new_folder}")
    if p:
        return plan

    # -- the references inside them -----------------------------------------------------
    texts = {*sheets, *(f for f in folder.iterdir() if f.is_file() and (
        f.suffix in TEXT_SUFFIXES or f.name in TABLES))}  # fmt: skip
    if project.board:
        texts.add(project.board.file)
    instance = re.compile(r'(\(project\s+")' + re.escape(old) + '"')
    file_ref = (re.compile(r'(?<=["/\\])(' + "|".join(map(re.escape, renamed)) + ')(?=")')
                if renamed else None)  # fmt: skip
    counted = {"instances": 0, "file names": 0}
    for path in sorted(texts):
        before = _read(path)
        after = before
        if path.suffix == ".kicad_sch" and new_name != old:
            after, n = instance.subn(lambda m: m.group(1) + new_name + '"', after)
            counted["instances"] += n
        if file_ref is not None:
            after, n = file_ref.subn(lambda m: renamed[m.group(1)], after)
            counted["file names"] += n
        if after != before:
            plan.edits[path] = (before, after)
        if new_name != old and len(old) >= 3:
            more = after.count(old)
            if more:
                plan.left.append(f"{path.name}: the old name {more} more time(s) (a title, a "
                                 "text, a path) - left as it is")  # fmt: skip
    if counted["instances"]:
        plan.changes.append(f"symbols' project name in the schematic: {counted['instances']}")
    if counted["file names"]:
        plan.changes.append(f"file names named inside the files: {counted['file names']}")

    # -- KiCadSanity's own records --------------------------------------------------------
    new_pro = plan.new_pro
    cfg = config.load()
    before_cfg = _read(cfg.path) if cfg.path.is_file() else ""
    was_listed = False
    for kind in ("projects", "hidden"):
        entries: list[Path] = getattr(cfg, kind)
        for i, entry in enumerate(entries):
            if entry.resolve() == pro:
                entries[i] = new_pro
                was_listed = was_listed or kind == "projects"
    if new_folder != folder:
        cfg.homes = {
            (new_folder / k.relative_to(folder) if k == folder or folder in k.parents else k): v
            for k, v in cfg.homes.items()
        }
    under_root = any(r.resolve() in new_pro.parents for r in cfg.roots)
    if not under_root and not was_listed and new_pro not in cfg.projects:
        cfg.projects.append(new_pro)
        plan.changes.append("added to KiCadSanity's projects (its new place is in no project "
                            "folder it scans)")  # fmt: skip
    after_cfg = config.text(cfg)
    if after_cfg != before_cfg and before_cfg:
        plan.edits[cfg.path] = (before_cfg, after_cfg)

    state_file = state._path()
    if state_file.is_file():
        before_state = _read(state_file)
        data = json.loads(before_state)
        moved = 0
        for section in data.values():
            if isinstance(section, dict) and str(pro) in section:
                section[str(new_pro)] = section.pop(str(pro))
                moved += 1
        if moved:
            plan.edits[state_file] = (before_state, json.dumps(data, indent=2))
            plan.changes.append("your decisions about it, kept under its new name")

    record = outputs.project_home(pro)
    if record.is_dir():
        plan.moves.append((record, outputs.outputs_home() / outputs.id_for(new_pro, root_uuid)))
        plan.changes.append("its recorded outputs")
    report = rohs._report_file(pro)
    if report.is_file():
        plan.moves.append((report, rohs._report_file(new_pro)))
    if any((folder / ".git").exists() or (d / ".git").exists() for d in folder.parents):
        plan.changes.append("git sees deleted and new files until you commit (it then works "
                            "out that they were renamed)")  # fmt: skip
    return plan


def apply_rename(plan: RenamePlan) -> Path:
    """Make it - all of it, or (on any failure part-way) none of it. Returns the new project
    file. Raises GateError, and writes nothing, if something stands in the way."""
    problems = list(plan.problems)
    for path, (before, _) in plan.edits.items():
        try:
            if not _same_text(_read(path), before):
                problems.append(f"{path.name} has changed since this was worked out: work it out "
                                "again")  # fmt: skip
        except OSError as e:
            problems.append(f"{path.name}: {e}")
    locks = sorted(x.name for x in plan.old_pro.parent.glob("~*.lck"))
    if locks:
        problems.append(f"it is open in KiCad ({', '.join(locks)}): close it there first")
    if problems:
        raise GateError(problems)
    label = f"rename project {plan.old_pro.stem} -> {plan.new_pro.stem}"
    finals = {plan.after(p): p for p in plan.edits}
    snapshot = undo.begin(label, list(finals), plan.moves, finals)
    done: list[tuple[Path, Path]] = []
    try:
        for path, (_, after) in plan.edits.items():
            tmp = path.with_name(path.name + ".kcs-tmp")
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                f.write(after)
            tmp.replace(path)
        for src, dst in plan.moves:
            undo.move(src, dst)
            done.append((src, dst))
    except OSError as e:  # put back what was done, then say why
        for src, dst in reversed(done):
            undo.move(dst, src)
        for index, path in enumerate(finals.values()):
            shutil.copy2(snapshot / f"{index}.bak", path)
        shutil.rmtree(snapshot, ignore_errors=True)
        raise GateError([
            f"not done, and everything is as it was: {e} (a file in the folder may be open in "
            "another program - Explorer, an editor)"
        ]) from e  # fmt: skip
    undo.finish(snapshot)
    return plan.new_pro
