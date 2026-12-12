"""Fix plans: work out edits, show them, apply them safely, verify the result (PLAN D2).

Nothing here touches a file until ``apply()``. A plan is built on in-memory copies and holds
the exact before/after text of every file. ``apply()`` keeps an undo copy of every file first
(``undo``) and refuses to write only when that would lose work:

  * the file has changed since the plan was made,
  * KiCad has it open (``~<file>.lck``): KiCad would write its own copy over the change,
  * the result does not parse.

Whether files are committed is the user's business (it used to be a precondition: one change
per commit, and changes could not build on each other). Deletions alone still need git.
"""

from __future__ import annotations

import difflib
import fnmatch
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from . import (
    courtyard,
    embed,
    fieldnames,
    gitops,
    holesym,
    kicadcli,
    libindex,
    modelalign,
    modelfetch,
    modellink,
    pintypes,
    pwrflag,
    sexpr,
    stepgeom,
    swap,
    undo,
)
from .kicadenv import KiCadEnv, LibRow, LibTables, resolve_model
from .project import (
    FootprintUse,
    Pad,
    Project,
    SymbolUse,
    board_from_root,
    instance_reference,
    read_project,
    split_lib_id,
)  # fmt: skip

if TYPE_CHECKING:
    from .library import Library

# which check each fixer is meant to clear - used to verify a fix did its job
TARGETS = {
    "F-FIELDNAMES": ["P-FIELD-01"],
    "F-BLANKFIELDS": ["P-FIELD-03"],
    "F-GITIGNORE": ["P-GIT-01"],
    "F-LINK": ["P-LINK-01"],
    "F-FPFIELD": ["P-LINK-02"],
    "F-BOARDONLY": ["P-LINK-04"],
    "F-HOLESYM": ["P-LINK-09", "P-LINK-11", "P-LINK-12"],
    "F-ATTR": ["P-FP-03"],
    "F-PASTE": ["P-FP-04", "P-FP-05"],
    "F-COURTYARD": ["P-FP-13"],
    "F-PINTYPES": ["P-SYM-06"],
    "F-PWRFLAG": ["P-ERC-02"],
    "F-MODEL-FETCH": ["P-3D-01"],
    "F-EMBED-PRUNE": ["P-3D-10"],
    "F-STD": ["P-STD-01", "P-STD-04", "P-STD-06", "P-STD-07"],
}
DEFAULT_FIXERS = [
    "F-GITIGNORE",
    "F-FIELDNAMES",
    "F-BLANKFIELDS",
    "F-SWAP", "F-REFRESH", "F-HOLESYM", "F-LINK", "F-FPFIELD", "F-BOARDONLY", "F-ATTR",
    "F-HIDEVALUE", "F-PASTE", "F-COURTYARD", "F-PINTYPES", "F-PWRFLAG", "F-MODEL-FETCH",
    "F-MODEL-ALIGN", "F-EMBED-PRUNE", "F-STD",
]  # fmt: skip
# fixers made only when asked for by name - or offered as the follow-up to another change,
# tried on a copy first (cascade): which side of a disagreement is right is for that change
# to say, not for a fixer run on its own
OPT_IN_FIXERS = ["F-SYMFLAGS"]
ALL_FIXERS = DEFAULT_FIXERS + OPT_IN_FIXERS
DESCRIPTIONS = {
    "F-GITIGNORE": "Keep KiCad's working files (.history/, <project>-backups/, .kicad_prl, "
                   "fp-info-cache) out of git: lines in the repository's .gitignore",
    "F-BLANKFIELDS": "Remove empty fields named Field1, Field2 ... (KiCad's names for fields "
                     "nobody named) from the schematic and the board",
    "F-FIELDNAMES": "Give each distributor's part number its standard field name (LCSC Part #, "
                    "Mouser #, Farnell #); the numbers themselves are not changed",
    "F-REFRESH": "Take a fresh copy from the library for footprints KiCad reports as 'does not "
    "match copy in library' - automatically only where the difference is rounding; position, "
    "nets and fields are kept",
    "F-SWAP": "Replace common imported footprints with stock KiCad ones (only where every pad "
    "lines up); symbols keep their wiring, pin numbers follow the pads",
    "F-HOLESYM": "Give mounting holes a schematic symbol (KiCad's Mechanical:MountingHole_Pad, "
    "pin flagged no-connect - wire it to GND in KiCad if the holes should be grounded), so the "
    "schematic is the full record of the board",
    "F-LINK": "Link board footprints to their schematic symbols (by reference designator)",
    "F-FPFIELD": "Fill in each symbol's Footprint field from the footprint used on the board",
    "F-BOARDONLY": "Mark footprints that have no symbol as 'not in schematic' so they survive",
    "F-ATTR": "Set the SMD / through-hole type on footprints that lack it",
    "F-HIDEVALUE": "Hide a footprint's Value where it is shown on the silkscreen (an import "
                   "puts it there; EasyEDA hides it), on the board and in its library copy",
    "F-SYMFLAGS": "Make each symbol's BOM / position-file / do-not-populate settings what its "
                  "footprint on the board says (offered after a change that set the board's)",
    "F-PASTE": "Repair imported solder paste: remove the paste-layer zone inside the footprint "
    "and give the pads normal paste again",
    "F-COURTYARD": "Replace an imported courtyard that is only a marker (or is on the wrong "
    "side) with a real one: a rectangle round the pads, 0.25 mm clear (KiCad's own import rule)",
    "F-PINTYPES": "Give imported symbols electrical pin types (passive parts: passive; others "
    "from their pin names: VDD/GND power input, CLK input, DATA output ...), in the schematic "
    "and in their library",
    "F-PWRFLAG": "Put a PWR_FLAG on each power net ERC has no source for (supply coming in "
    "through a connector)",
    "F-MODEL-FETCH": "Download missing 3D models by JLC id into the footprint's library "
                     "(its .3dshapes folder) and link the footprint to them there",
    "F-EMBED-PRUNE": "Remove 3D model data the board still carries but nothing on it uses any "
                     "more (KiCad keeps it, and saves it again every time)",
    "F-MODEL-ALIGN": "Move 3D models onto their footprints (centre on the body outline, sit on "
    "the board)",
    "F-STD": "Put the standard part in the place of a part that is not it (same kind, package "
    "and value): part numbers and maker, in the schematic and on the board; the value spelt as "
    "the list spells it. Symbol, footprint and wiring stay (PLAN-STANDARDS)",
}
_ATTR_ORDER = ["smd", "through_hole", "board_only", "exclude_from_pos_files", "exclude_from_bom",
               "allow_missing_courtyard", "allow_soldermask_bridges", "dnp"]  # fmt: skip
_DATA_LINE = re.compile(r"^\s*(\(data \|)?[A-Za-z0-9+/=]{40,}\|?\s*$")


def silk_value(footprint: sexpr.SList) -> sexpr.SList | None:
    """The footprint's Value property when it is shown on a silkscreen layer, else None.
    EasyEDA hides a part's value; KiCad's importer puts it on the silkscreen, shown, so every
    part number would be printed on the board (liquid-sensor 2026-11-15)."""
    for prop in footprint.find_all("property"):
        if prop.arg(0) != "Value":
            continue
        layer = prop.get("layer") or ""
        effects = prop.find("effects")
        hidden = prop.get("hide") == "yes" or (effects is not None and (
            effects.find("hide") is not None or "hide" in effects.atoms()))  # fmt: skip
        return prop if layer.endswith(".SilkS") and not hidden else None
    return None


def hide_silk_value(footprint: sexpr.SList) -> None:
    """Hide the Value shown on the silkscreen (KiCad 10: ``(hide yes)`` after its layer)."""
    prop = silk_value(footprint)
    if prop is None:
        return
    prop.insert_after(sexpr.build("hide", "yes", quoted=False), after=prop.find("layer"))


class GateError(RuntimeError):
    """A plan may not be applied; ``problems`` lists why."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass
class Action:
    fixer: str
    target: str
    description: str


@dataclass
class FixPlan:
    project: str
    actions: list[Action] = field(default_factory=list)
    skipped: list[Action] = field(default_factory=list)  # wanted to, could not - with reason
    edits: dict[Path, tuple[str, str]] = field(default_factory=dict)  # path -> (before, after)
    # KiCad DRC violation types that would INCREASE if the plan is applied: type -> (before,
    # after). Filled when the plan changes board geometry (footprint swaps); None = not checked.
    drc_new: dict[str, tuple[int, int]] | None = None
    # with real courtyards (F-COURTYARD): the parts KiCad's DRC then finds on top of each
    # other, "CN5 / TP4". The markers hid these; a dense board may well mean them. None = not
    # checked.
    courtyard_overlaps: list[str] | None = None
    new_refusals: dict[str, str] = field(default_factory=dict)  # swap key -> why refused
    fitted: set[str] = field(default_factory=set)  # swap keys whose pads lined up this time
    # reference -> the KiCad DRC violation types its refused swap would have introduced
    # (what `allow_drc` would have to contain for the swap to go through)
    refusal_types: dict[str, list[str]] = field(default_factory=dict)
    # files to remove. The gate insists each is tracked and unmodified in git, so a deletion
    # is always recoverable from history (PLAN D18); untracked files are never deleted.
    deletes: list[Path] = field(default_factory=list)
    # new binary files the plan creates - 3D model files put into a library's .3dshapes folder
    # (GUIDELINES section 2). One already there with the same bytes is left as it is; one with
    # different bytes stops the write (it would be lost).
    files: dict[Path, bytes] = field(default_factory=dict)
    # parts of the same name that were DIFFERENT, and how each was settled (settle.Conflict)
    conflicts: list = field(default_factory=list)
    # tried on a copy first (cascade.plan): (follow-up action, the new finding it settles) -
    # its action is in ``actions`` too; the new findings nothing here settles; how it was tried
    # (None: not tried)
    followups: list[tuple[Action, str]] = field(default_factory=list)
    consequences: list[dict] = field(default_factory=list)
    cascade: dict | None = None

    @property
    def empty(self) -> bool:
        return not self.edits and not self.deletes and not self.files

    def counts(self) -> dict[str, int]:
        return dict(Counter(a.fixer for a in self.actions))

    def diff(self, context: int = 2) -> str:
        """Unified diff of every edit, with embedded (base64) data collapsed."""
        out: list[str] = []
        for path, (before, after) in self.edits.items():
            a, b = _collapse_data(before), _collapse_data(after)
            out.extend(
                difflib.unified_diff(
                    a, b, f"a/{path.name}", f"b/{path.name}", n=context, lineterm=""
                )
            )
        out.extend(f"new file: {p} ({len(data) // 1024} KB)" for p, data in self.files.items())
        out.extend(f"deleted: {path}" for path in self.deletes)
        return "\n".join(out)

    def to_dict(self) -> dict:
        return {
            "project": self.project,
            "counts": self.counts(),
            "actions": [a.__dict__ for a in self.actions],
            "skipped": [a.__dict__ for a in self.skipped],
            "files": [
                {"path": str(p), "bytes_before": len(b), "bytes_after": len(a)}
                for p, (b, a) in self.edits.items()
            ] + [{"path": str(p), "bytes_before": 0, "bytes_after": len(d)}
                 for p, d in self.files.items()],  # fmt: skip
        }


def _collapse_data(text: str) -> list[str]:
    out: list[str] = []
    run = 0
    for line in text.splitlines():
        if _DATA_LINE.match(line):
            run += 1
            continue
        if run:
            out.append(f"    … {run} lines of embedded data …")
            run = 0
        out.append(line)
    if run:
        out.append(f"    … {run} lines of embedded data …")
    return out


# -- the gate -----------------------------------------------------------------------


def lock_file(path: Path) -> Path:
    return path.with_name(f"~{path.name}.lck")


def gate_problems(paths: list[Path], force: bool = False) -> list[str]:
    """What STOPS a write: only a file that is open in KiCad (KiCad would write its own copy
    over the change at its next save). Whether files are committed is the user's business - the
    tool keeps its own undo copy of everything it changes (``undo``), so changes can build on
    each other; see ``git_notes`` for what is worth mentioning."""
    return [
        f"{path.name} is open in KiCad (lock file present) - close it first"
        for path in paths
        if lock_file(path).exists()
    ]


def git_notes(paths: list[Path]) -> list[str]:
    """For information only: files whose change git could not show or take back."""
    problems = []
    for path in paths:
        folder = path.parent
        while not folder.is_dir() and folder != folder.parent:  # a folder that is yet to be made
            folder = folder.parent

        def git(*args: str, _cwd: Path = folder) -> subprocess.CompletedProcess[str]:
            return subprocess.run(["git", "-C", str(_cwd), *args], capture_output=True, text=True)

        if git("rev-parse", "--show-toplevel").returncode != 0:
            problems.append(f"{path.name} is not in a git repository")
        elif git("rev-parse", "--verify", "-q", "HEAD").returncode != 0:
            problems.append(f"{path.name}: the repository has no baseline commit yet")
        elif not path.exists():
            continue  # a new file: nothing to lose, and git will show it as untracked
        elif git("ls-files", "--error-unmatch", path.name).returncode != 0:
            problems.append(f"{path.name} is not tracked by git")
        elif git("status", "--porcelain", "--", path.name).stdout.strip():
            problems.append(f"{path.name} already has uncommitted changes")
    return problems


def _same_text(a: str, b: str) -> bool:
    """Equal but for line endings (git on Windows rewrites them on checkout - not a change)."""
    return a.replace("\r\n", "\n") == b.replace("\r\n", "\n")


def apply(
    plan: FixPlan, force: bool = False, label: str = "", undo_is_enough: bool = False
) -> list[Path]:
    """Write the plan's edits. Raises GateError and writes nothing if any check fails.

    What is there now is copied first (``undo``), so every write can be taken back - which is
    why the files need not be committed, and changes can build on each other."""
    problems = gate(plan, undo_is_enough)
    if problems:
        raise GateError(problems)
    for path, (_, after) in plan.edits.items():  # never write something that does not parse
        if path.suffix == ".toml":
            tomllib.loads(after)
        elif path.suffix.startswith(".kicad_") or path.name.endswith("-lib-table"):
            sexpr.parse(after)
    new_files = {p: d for p, d in plan.files.items() if not (p.is_file() and p.read_bytes() == d)}
    return _write(plan, label, new_files)


def gate(plan: FixPlan, undo_is_enough: bool = False) -> list[str]:
    """What stops ``apply`` writing the plan (empty: nothing). Asked on its own by a change made
    of two plans, before it writes the first (kcs sync adopt, robot-proto-a 2026-11-15: the
    library's half was written, then the board's half refused - 'not written' was not true)."""
    problems = gate_problems(list(plan.edits) + plan.deletes)
    # DELETING is the one thing held to the old rule: only files git can give back (tracked,
    # committed, unmodified) - an undo copy in a cache is not a strong enough promise for that
    if not undo_is_enough:  # (a person's own choice of parts to delete: PLAN-LIBVIEW §10.3)
        problems += [f"{note}: it will not be deleted" for note in git_notes(plan.deletes)]
    problems += [f"{p.name} is to be deleted but does not exist" for p in plan.deletes
                 if not p.is_file()]  # fmt: skip
    new_files = {p: d for p, d in plan.files.items() if not (p.is_file() and p.read_bytes() == d)}
    problems += [f"{p.name} is already there with other contents: it would be lost"
                 for p in new_files if p.exists()]  # fmt: skip
    for path, (before, _) in plan.edits.items():
        if before == "" and not path.exists():
            continue  # a file the plan creates
        try:
            with open(path, encoding="utf-8", newline="") as f:
                if not _same_text(f.read(), before):
                    problems.append(
                        f"{path.name} has changed since this was worked out (saved in KiCad, or "
                        "another change was made): work it out again"
                    )
        except OSError as e:
            problems.append(f"{path.name}: {e}")
    return problems


def _write(plan: FixPlan, label: str, new_files: dict[Path, bytes]) -> list[Path]:
    what = label or f"{plan.project}: " + ", ".join(f"{k} ×{n}" for k, n in plan.counts().items())
    snapshot = undo.begin(what, list(plan.edits) + list(new_files) + plan.deletes)
    written = []
    for path, data in new_files.items():  # before the files that point at them
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".kcs-tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        written.append(path)
    for path, (_, after) in plan.edits.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".kcs-tmp")
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(after)
        os.replace(tmp, path)
        written.append(path)
    for path in plan.deletes:
        path.unlink()
        parent = path.parent
        if parent.is_dir() and not any(parent.iterdir()):  # a folder emptied by the plan
            parent.rmdir()
        written.append(path)
    undo.finish(snapshot)
    return written


# -- helpers for editing footprints -------------------------------------------------


def _after_header(fp: sexpr.SList) -> sexpr.SList | None:
    """The last of a footprint's header children, after which links/attributes belong."""
    last = None
    for child in fp.lists():
        if child.head in ("layer", "uuid", "at", "descr", "tags", "property", "path",
                          "sheetname", "sheetfile", "units"):  # fmt: skip
            last = child
    return last


def _set_single(fp: sexpr.SList, head: str, value: str, after: sexpr.SList | None) -> sexpr.SList:
    node = fp.find(head)
    if node is None:
        node = fp.insert_after(sexpr.build(head, value), after=after)
    else:
        node.set_arg(0, value, quoted=True)
    return node


def _add_attrs(fp: sexpr.SList, wanted: list[str]) -> None:
    node = fp.find("attr")
    have = node.atoms() if node is not None else []
    merged = [a for a in _ATTR_ORDER if a in have or a in wanted]
    merged += [a for a in have if a not in merged]  # keep anything unknown
    new = sexpr.build("attr", *merged, quoted=False)
    if node is None:
        fp.insert_after(new, after=_after_header(fp))
    else:
        node.items = [sexpr.Atom("attr", ws="")] + [sexpr.Atom(a, ws=" ") for a in merged]


def repair_paste(footprint: sexpr.SList) -> tuple[list[sexpr.SList], list[str]]:
    """EasyEDA's custom paste aperture arrives as a zone on the paste layer, with the pad's own
    paste switched off by a huge negative margin. Put it back to normal: the zones go, those
    pads get KiCad's normal paste. -> (zones removed, pad numbers restored). Nothing is touched
    unless there is such a zone."""
    zones = [z for z in footprint.find_all("zone") if (z.get("layer") or "").endswith(".Paste")]
    restored: list[str] = []
    if not zones:
        return zones, restored
    for zone in zones:
        footprint.remove(zone)
    for pad in footprint.find_all("pad"):
        margin = pad.find("solder_paste_margin")
        size = pad.find("size")
        if margin is None or size is None:
            continue
        smaller = min(float(v) for v in size.atoms()[:2])
        if float(margin.arg(0) or 0) < 0 and -float(margin.arg(0)) >= smaller / 2:
            pad.remove(margin)
            restored.append(pad.arg(0) or "")
    return zones, restored


def _plan_pin_types(plan: FixPlan, sch, docs: _Docs, tables,
                    nets: dict[str, list[tuple[str, str, str]]] | None = None) -> None:  # fmt: skip
    """Untyped embedded symbols get types; the library copy they came from gets the same, so
    that KiCad still sees them as matching. ``nets`` (KiCad's netlist of the schematic as it
    is) keeps a wired pin named NC off 'not connected'."""
    users: dict[str, list[str]] = {}
    for s in sch.symbols:
        if s.ref and not s.ref.startswith("#"):
            users.setdefault(s.lib_id, []).append(s.ref)
    wired: dict[str, set[str]] = {}  # reference -> pin numbers on a net with something else
    for nodes in (nets or {}).values():
        if len(nodes) > 1:
            for ref, pin, _ in nodes:
                wired.setdefault(ref, set()).add(pin)
    library_done: set[tuple[Path, str]] = set()
    for sheet in sch.sheets:
        lib = docs.get(sheet).root.find("lib_symbols")
        for symbol in lib.find_all("symbol") if lib else []:
            found = pintypes.plan(symbol)
            if found.empty:
                continue
            lib_id = symbol.arg(0) or ""
            nick, _, name = lib_id.partition(":")
            row = tables.symbols.get(nick) if nick else None
            if row is not None and row.is_stock:
                continue  # KiCad's own symbol: its types are KiCad's (see P-SYM-06)
            pintypes.keep_wired(found, set().union(*(wired.get(r, set())
                                                     for r in users.get(lib_id, []))))  # fmt: skip
            pintypes.apply(symbol, found)
            target = ", ".join(sorted(users.get(lib_id, [lib_id])))
            text = pintypes.describe(found)
            # the library's file for it: the library itself, or - a .kicad_symdir, one file
            # per symbol - its own file (the shared library: the copies were left untyped)
            lib_file = (libindex.library_symbol_file(row.path, name)
                        if row is not None and row.path is not None and not row.is_stock
                        else None)  # fmt: skip
            if lib_file is not None and lib_file.suffix == ".kicad_sym" and lib_file.is_file() \
                    and (lib_file, name) not in library_done:  # fmt: skip
                library_done.add((lib_file, name))
                branch = gitops.shared_default_branch(lib_file.parent)
                if branch:
                    plan.skipped.append(Action(
                        "F-PINTYPES", target,
                        f"the library {row.path.name} is shared and on its default branch "
                        f"'{branch}', so its copy was not changed: make a branch for it first "
                        "(the schematic's copy was changed; KiCad will report the two as "
                        "differing until the library follows)",
                    ))  # fmt: skip
                else:
                    lib_root = docs.get(lib_file).root
                    source = next(
                        (s for s in lib_root.find_all("symbol") if s.arg(0) == name), None
                    )
                    if source is not None:
                        theirs = pintypes.plan(source)
                        if not theirs.empty:
                            pintypes.apply(source, theirs)
                            where = (f"{row.path.name}/{lib_file.name}" if lib_file != row.path
                                     else row.path.name)  # fmt: skip
                            text += f"; the same in {where}"
            plan.actions.append(Action("F-PINTYPES", target, text))


def _plan_power_flags(
    plan: FixPlan, project: Project, sch, docs: _Docs, env: KiCadEnv, tables
) -> None:
    """Ask KiCad's ERC, on a copy with every edit so far, which power nets have no source."""
    with tempfile.TemporaryDirectory(prefix="kcs-erc-") as tmp:
        folder = Path(tmp)
        for extra in (project.pro, project.dir / "sym-lib-table", project.dir / "fp-lib-table"):
            if extra.is_file():
                shutil.copy2(extra, folder / extra.name)
        for sheet in sch.sheets:
            target = folder / sheet.relative_to(project.dir)
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "w", encoding="utf-8", newline="") as f:
                f.write(docs.get(sheet).dumps())
        root = folder / sch.root_file.relative_to(project.dir)
        violations = kicadcli.erc_violations(env, root)
        nets = kicadcli.netlist_nets(env, root)
    if violations is None or nets is None:
        plan.skipped.append(Action("F-PWRFLAG", project.name,
                                   "KiCad's ERC could not be run on a copy"))  # fmt: skip
        return
    root_doc = docs.get(sch.root_file)
    placed = pwrflag.power_symbols(root_doc.root)
    powers = {ref: net for ref, (net, _, _) in placed.items()}
    held = pwrflag.held_back(violations, nets)
    undriven = pwrflag.undriven_nets(violations, nets, powers, placed)
    wanted = [n for n in undriven if n not in held]
    plan.skipped += [Action("F-PWRFLAG", n, held[n]) for n in undriven if n in held]
    if not wanted:
        return
    row = tables.symbols.get("power")
    power_lib = (
        row.path
        if row is not None and row.path is not None
        else libindex.stock_symbol_library(env.install.share / "symbols", "power")
    )
    done, not_done = pwrflag.add_flags(
        root_doc.root, docs.before[sch.root_file], wanted, power_lib, project.name, nets
    )
    plan.actions += [Action("F-PWRFLAG", net, text) for net, text in done]
    plan.skipped += [Action("F-PWRFLAG", net, text) for net, text in not_done]


def plan_library_pin_types(files: list[Path]) -> FixPlan:
    """Electrical pin types for a library's untyped symbols (L-SYM-05). Writes nothing."""
    plan = FixPlan(project="library symbols")
    for file in files:
        with open(file, encoding="utf-8", newline="") as f:
            before = f.read()
        doc = sexpr.parse(before)
        for symbol in doc.root.find_all("symbol"):
            found = pintypes.plan(symbol)
            if found.empty:
                continue
            pintypes.apply(symbol, found)
            plan.actions.append(Action("F-PINTYPES", symbol.arg(0) or "", pintypes.describe(found)))
        after = doc.dumps()
        if after != before:
            plan.edits[file] = (before, after)
    return plan


def plan_library_field_names(files: list[Path]) -> FixPlan:
    """Standard names for the part number fields of a library's symbols (L-FIELD-01)."""
    plan = FixPlan(project="library symbols")
    for file in fieldnames.symbol_files(files):
        with open(file, encoding="utf-8", newline="") as f:
            before = f.read()
        doc = sexpr.parse(before)
        for symbol in doc.root.find_all("symbol"):
            ops = fieldnames.apply(symbol)
            if not ops.empty:
                plan.actions.append(Action("F-FIELDNAMES", symbol.arg(0) or "", ops.describe()))
            for clash in ops.conflicts:
                plan.skipped.append(Action("F-FIELDNAMES", symbol.arg(0) or "", clash))
        after = doc.dumps()
        if after != before:
            plan.edits[file] = (before, after)
    return plan


def plan_gitignore(repo_root: Path) -> FixPlan:
    """F-GITIGNORE: the lines for KiCad's working folders in the repository's .gitignore
    (made if there is none; existing lines kept). Writes nothing: ``apply`` does."""
    plan = FixPlan(project=repo_root.name)
    missing = gitops.kicad_ignore_missing(repo_root)
    if not missing:
        return plan
    path = repo_root / ".gitignore"
    before = path.read_text(encoding="utf-8") if path.is_file() else ""
    lines = before.splitlines()
    if lines and lines[-1].strip():
        lines.append("")
    lines += ["# KiCad's own working files (KiCadSanity)", *missing]
    plan.edits[path] = (before, "\n".join(lines) + "\n")
    plan.actions.append(Action("F-GITIGNORE", ".gitignore", f"added {', '.join(missing)}"))
    return plan


def plan_library_footprint_fields(files: list[Path], library: Library, env: KiCadEnv) -> FixPlan:
    """The right ``Nick:Name`` in library symbols whose Footprint field names a footprint
    of this library without its nickname, or under a nickname KiCad no longer has (an old
    sub-library that was consolidated away) - L-SYM-01 states ``bare`` and ``renamed`` - or
    is empty while the library has a footprint of the symbol's own name (L-SYM-02). The
    footprint must be in exactly one registered .pretty of the library. Writes nothing."""
    from .library import footprint_homes, resolve_symbol_footprint

    plan = FixPlan(project="library symbols")
    for file in fieldnames.symbol_files(files):
        with open(file, encoding="utf-8", newline="") as f:
            before = f.read()
        doc = sexpr.parse(before)
        for symbol in doc.root.find_all("symbol"):
            if symbol.find("power") is not None or symbol.get("extends"):
                continue
            old = symbol.prop("Footprint") or ""
            state, _detail = resolve_symbol_footprint(old, library, env)
            if state not in ("bare", "renamed", "empty"):
                continue
            name = split_lib_id(old)[1] if state != "empty" else (symbol.arg(0) or "")
            homes = footprint_homes(name, library)
            if state == "empty" and len(homes) != 1:
                continue  # nothing of that name here: a person's choice (L-SYM-02 stays)
            if len(homes) != 1:
                plan.skipped.append(Action("F-FPFIELD", symbol.arg(0) or "",
                                           f"'{name}' is in {len(homes)} registered footprint "
                                           "libraries here: say which"))  # fmt: skip
                continue
            new = f"{homes[0].nicknames[0]}:{name}"
            symbol.set_prop("Footprint", new)
            plan.actions.append(Action("F-FPFIELD", symbol.arg(0) or "",
                                       f"Footprint {old} -> {new}"))  # fmt: skip
        after = doc.dumps()
        if after != before:
            plan.edits[file] = (before, after)
    return plan


def plan_library_link(files: list[Path], library_root: Path, env: KiCadEnv) -> FixPlan:
    """Library footprints whose 3D model is not a file in the library's own model folder
    linked through its path variable (L-STR-04, L-FP-02): an embedded model is taken out into
    ``<Nick>.3dshapes``; a file reached another way (a ${KIPRJMOD} or absolute path, another
    folder or variable) is copied there; a reference to nothing is matched by name to a loose
    model file in the library. Each footprint keeps its offset, scale and rotation, and the same
    model is stored once. Writes nothing; ``apply`` does. Loose files are never deleted here
    (decision 0): other boards may still point at them."""
    from .library import MODEL_SUFFIXES

    plan = FixPlan(project=library_root.name)
    home = modellink.home_for(library_root, env)
    if home.problem:
        plan.skipped.append(Action("F-MODEL-LINK", library_root.name, home.problem))
        return plan
    placer = modellink.Placer(home, plan.files)
    loose: dict[str, Path] = {}
    for p in sorted(library_root.rglob("*")):
        if p.is_file() and p.suffix.lower() in MODEL_SUFFIXES and ".git" not in p.parts:
            loose.setdefault(p.stem.lower(), p)
    for file in files:
        with open(file, encoding="utf-8", newline="") as f:
            before = f.read()
        doc = sexpr.parse(before)
        root = doc.root
        embedded = {e.name: e for e in embed.read_embedded(root)}
        changed = []
        for model in list(root.find_all("model")):
            ref = model.arg(0) or ""
            found = resolve_model(ref, env.variables, None, set(embedded))
            if found.kind == "stock" or (
                found.kind == "library" and found.variable == home.variable
                and home.owns(found.path)
            ):  # fmt: skip
                continue
            note, data, name = "", None, ""
            if found.kind == "embedded":
                name = ref[len(embed.EMBED_SCHEME) :]
                data, note = embedded[name].data, " (was embedded)"
            elif found.path is not None and found.kind != "missing":
                name, data = found.path.name, found.path.read_bytes()
            else:
                source = loose.get(Path(ref.replace("\\", "/")).stem.lower())
                if source is not None:
                    name, data = source.name, source.read_bytes()
                    note = (" (the reference pointed at nothing; a loose file of that name was "
                            f"found: {source.relative_to(library_root).as_posix()})")  # fmt: skip
            if data is None:
                plan.skipped.append(Action("F-MODEL-LINK", file.stem,
                                           f"{ref}: the file is not there and no loose model of "
                                           "that name is in the library - add a model later"))  # fmt: skip  # noqa: E501
                continue
            target = placer.put(name, data)
            model.set_arg(0, target, quoted=True)
            if found.kind == "embedded":
                embed.remove_embedded(root, name)
            changed.append(f"{target} ({len(data) // 1024} KB){note}")
        block = root.find("embedded_files")
        if block is not None and not block.find_all("file"):
            root.remove(block)
        if changed:
            plan.edits[file] = (before, doc.dumps())
            plan.actions.append(Action("F-MODEL-LINK", file.stem, "linked " + "; ".join(changed)))
    return plan


def plan_library_courtyards(files: list[Path]) -> FixPlan:
    """Real courtyards for library footprints whose courtyard is only a marker or is on the
    wrong side (L-FP-04). Writes nothing: ``apply`` does."""
    plan = FixPlan(project="library footprints")
    for file in files:
        with open(file, encoding="utf-8", newline="") as f:
            before = f.read()
        doc = sexpr.parse(before)
        if not courtyard.problem(doc.root):
            continue
        done = courtyard.rebuild(doc.root)
        if done:
            plan.edits[file] = (before, doc.dumps())
            plan.actions.append(Action("F-COURTYARD", file.stem, done))
        else:
            plan.skipped.append(Action("F-COURTYARD", file.stem, "nothing to build one from"))
    return plan


def plan_library_types(files: list[Path]) -> FixPlan:
    """The SMD / through-hole type for library footprints that have none (L-FP-05): every
    copy KiCad places from such a footprint has none either, and a copy given one on a board
    no longer matches its library. Same rule as on a board: any SMD pad = placed by the
    machine = SMD. Writes nothing: ``apply`` does."""
    plan = FixPlan(project="library footprints")
    for file in files:
        with open(file, encoding="utf-8", newline="") as f:
            before = f.read()
        doc = sexpr.parse(before)
        attrs = doc.root.find("attr").atoms() if doc.root.find("attr") else []
        if {"smd", "through_hole"} & set(attrs):
            continue
        if {"exclude_from_pos_files", "exclude_from_bom"} <= set(attrs):
            continue  # unlisted on purpose (a test point, a jumper): no type is the right type
        kinds = {p.arg(1) for p in doc.root.find_all("pad")}
        kind = "smd" if "smd" in kinds else "through_hole" if "thru_hole" in kinds else ""
        if not kind:
            plan.skipped.append(Action("F-ATTR", file.stem, "no pads to tell the type from"))
            continue
        _add_attrs(doc.root, [kind])
        plan.edits[file] = (before, doc.dumps())
        plan.actions.append(Action("F-ATTR", file.stem, f"footprint type set to {kind}"))
    return plan


def _pad_centres(fp: sexpr.SList) -> dict[str, list[tuple[float, float]]]:
    out: dict[str, list[tuple[float, float]]] = {}
    for pad in fp.find_all("pad"):
        at = pad.find("at").atoms() if pad.find("at") else ["0", "0"]
        out.setdefault(pad.arg(0) or "", []).append((float(at[0]), float(at[1])))
    return out


def stock_footprint_for_symbol(fpid: str, ref: str, tables: LibTables) -> tuple[str, str] | None:
    """(stock footprint, why not) for a library symbol with Footprint ``fpid`` and reference
    prefix ``ref`` whose footprint is an imported copy of a stock KiCad footprint (the F-SWAP
    rules, ``data/stock_rules.toml``): the stock one when every pad has the same number at
    the same place (within the swap tolerance), else why not. None when no rule applies."""
    nick, name = split_lib_id(fpid)
    row = tables.footprints.get(nick)
    if row is None or row.path is None or not (row.path / f"{name}.kicad_mod").is_file():
        return None
    try:
        own = sexpr.load(row.path / f"{name}.kicad_mod").root
    except (OSError, sexpr.SexprError):
        return None
    pads = own.find_all("pad")
    like = FootprintUse(ref, "", fpid, "F.Cu", "", None, [], [], set(),
                        [Pad(p.arg(0) or "", p.arg(1) or "", [], None, None) for p in pads],
                        {})  # fmt: skip
    rule = next((r for r in swap.default_rules() if r.matches(like)), None)
    if rule is None or fpid == rule.stock:
        return None
    s_nick, s_name = split_lib_id(rule.stock)
    s_row = tables.footprints.get(s_nick)
    if s_row is None or s_row.path is None or not (s_row.path / f"{s_name}.kicad_mod").is_file():
        return rule.stock, f"stock footprint {rule.stock} is not available"
    theirs = _pad_centres(sexpr.load(s_row.path / f"{s_name}.kicad_mod").root)
    mine = _pad_centres(own)
    if set(mine) != set(theirs):
        return rule.stock, (f"the pads of {rule.stock} are numbered differently: swap it on each "
                            "board instead, where the symbol's pins can follow")  # fmt: skip
    for number, places in mine.items():
        others = list(theirs[number])
        for x, y in places:
            twin = next((o for o in others if abs(o[0] - x) <= swap.TOLERANCE_MM
                         and abs(o[1] - y) <= swap.TOLERANCE_MM), None)  # fmt: skip
            if twin is None:
                return rule.stock, f"pad {number} of {rule.stock} is not where this one's is"
            others.remove(twin)
    return rule.stock, ""


def plan_library_swaps(files: list[Path], env: KiCadEnv | None = None) -> FixPlan:
    """KiCad's stock footprint on library symbols that point at an imported copy of it
    (L-SYM-06): every board placed from the symbol then starts on the stock one, and KiCad's
    'Update Symbols from Library' no longer puts the imported copy back on boards already
    swapped (2026-10-08). The symbol's pins keep their numbers: only footprints whose
    pads carry the same numbers at the same places qualify. Writes nothing: ``apply`` does."""
    from . import kicadenv

    tables = (env or kicadenv.discover()).global_tables()
    plan = FixPlan(project="library symbols")
    for file in fieldnames.symbol_files(files):  # (a folder-style library: its files)
        with open(file, encoding="utf-8", newline="") as f:
            before = f.read()
        doc = sexpr.parse(before)
        for symbol in doc.root.find_all("symbol"):
            if symbol.find("power") is not None or symbol.get("extends"):
                continue
            found = stock_footprint_for_symbol(symbol.prop("Footprint") or "",
                                               symbol.prop("Reference") or "", tables)  # fmt: skip
            if found is None:
                continue
            stock, why_not = found
            if why_not:
                plan.skipped.append(Action("F-SWAP", symbol.arg(0) or "", why_not))
                continue
            old = symbol.prop("Footprint") or ""
            symbol.set_prop("Footprint", stock)
            plan.actions.append(Action("F-SWAP", symbol.arg(0) or "",
                                       f"Footprint {old} -> {stock}"))  # fmt: skip
        after = doc.dumps()
        if after != before:
            plan.edits[file] = (before, after)
    return plan


# every improvement in plain words: (what it is, why one would want it). The ids stay out of
# what people read; "improvement" because many of them repair nothing - the board may well work
# as it is, and is more consistent, or easier to build, afterwards.
IMPROVEMENTS = {
    "F-GITIGNORE": (
        "Keep KiCad's working files out of git",
        "KiCad keeps its local history (.history/, a git repository of its own), backup zips "
        "(<project>-backups/), each person's editor state (.kicad_prl) and a footprint cache "
        "(fp-info-cache) beside the project. Committed, they bloat the repository, change on "
        "every open, and git records the history folder as a submodule pointer. Four lines "
        "in .gitignore.",
    ),
    "F-BLANKFIELDS": (
        "Remove the empty FieldN fields",
        "Some tool once gave every part hundreds of empty fields that KiCad called Field1, "
        "Field2 ... They hold nothing, make the files several MB, and KiCad's schematic "
        "parity reports any one a footprint lacks. Only empty fields of that name go.",
    ),
    "F-FIELDNAMES": (
        "Standard names for the part number fields",
        "Every tool calls them something else ('LCSC Part No', 'JLCPCB Part #', 'Supplier "
        "Part' with 'Supplier' ...). One name each - LCSC Part #, Mouser #, Farnell # - keeps "
        "the BOM and every search simple. Only the field's name changes, in the schematic, its "
        "embedded symbols and on the board; never the number.",
    ),
    "F-SWAP": (
        "Use KiCad's standard footprint",
        "One well-checked footprint for the same part on every board, instead of a copy that "
        "came in with an import. Only where every pad lines up; position, nets and fields are "
        "kept, the symbol's pin numbers follow the pads.",
    ),
    "F-REFRESH": (
        "Take a fresh copy of the footprint from its library",
        "KiCad reports that the board's copy no longer matches the library's. Position, nets "
        "and fields are kept.",
    ),
    "F-HOLESYM": (
        "Give the mounting holes a symbol in the schematic",
        "So that the schematic is the full record of the board and 'Update PCB from schematic' "
        "does not remove them. The pin is flagged 'not connected' - wire it to GND in KiCad if "
        "the holes should be grounded.",
    ),
    "F-LINK": (
        "Link each footprint to its schematic symbol",
        "Without the link KiCad treats symbol and footprint as strangers: 'Update PCB from "
        "schematic' would add the part a second time.",
    ),
    "F-FPFIELD": (
        "Fill in each symbol's Footprint field",
        "The schematic should say which footprint a part uses; it is taken from the board.",
    ),
    "F-BOARDONLY": (
        "Mark footprints that have no symbol as 'not in schematic'",
        "So that 'Update PCB from schematic' leaves them alone, and they stay out of the BOM.",
    ),
    "F-ATTR": (
        "Set the footprint type (SMD / through-hole)",
        "Position files and the BOM depend on it.",
    ),
    "F-HIDEVALUE": (
        "Hide the part's value on the silkscreen",
        "KiCad's EasyEDA importer shows each part's Value (its part number) on the silkscreen, "
        "where EasyEDA had it hidden: it would be printed on the board. Hidden, it stays in the "
        "file. KiCad's own footprints keep it on the fab layer, which is not made.",
    ),
    "F-SYMFLAGS": (
        "Make the symbols say what the board says: in or out of the BOM and placement file",
        "Another change here sets these on the board. KiCad's 'Update PCB from Schematic' "
        "makes the board follow the symbol, so a symbol that still says otherwise would put "
        "the board back.",
    ),
    "F-PASTE": (
        "Give the pads normal solder paste again",
        "The import switched the pads' own paste off and put a zone on the paste layer "
        "instead, which KiCad does not treat as paste.",
    ),
    "F-COURTYARD": (
        "Draw a real courtyard",
        "The imported one is only a marker (or is on the wrong side), so KiCad cannot tell "
        "when this part sits on top of another. The new one: the pads + 0.25 mm.",
    ),
    "F-PINTYPES": (
        "Give the imported symbols electrical pin types",
        "EasyEDA has none, so every pin arrived as 'Unspecified' and ERC warns about every "
        "connection instead of checking it. Passive parts (R, C, connectors, test points) get "
        "passive pins; other parts get types read from their pin names (VDD and GND: power "
        "input, CLK: input, DATA: output) - shown pin by pin so you can check them. Names that "
        "say nothing are left for you. The library's copy is changed the same way, so the "
        "schematic and the library still match.",
    ),
    "F-PWRFLAG": (
        "Mark where the power comes from (PWR_FLAG)",
        "ERC counts only a 'power output' pin as the source of a power net; on a board fed "
        "through a connector there is none, and every VCC and GND gets 'Input Power pin not "
        "driven'. PWR_FLAG is KiCad's own schematic-only marker for 'the power comes from "
        "outside'. One is placed on each such net, at its power symbol.",
    ),
    "F-MODEL-LINK": (
        "Make the 3D model a file in the library",
        "The model is embedded in the footprint, or reached by a path that only works on one "
        "computer. As a file in the library's .3dshapes folder, linked through the library's "
        "path variable, it is in one place for every board, and boards stay small and quick to "
        "save (GUIDELINES section 2).",
    ),
    "F-MODEL-FETCH": (
        "Download the missing 3D model",
        "By its JLC id, into the footprint's library (its .3dshapes folder); the footprint, on "
        "the board and in the library, links to it there.",
    ),
    "F-EMBED-PRUNE": (
        "Remove 3D model data nothing uses",
        "The board still carries embedded models no footprint on it uses (they were replaced "
        "by library files). KiCad does not drop them by itself and saves them again every time.",
    ),
    "F-MODEL-ALIGN": (
        "Move the 3D model onto its footprint",
        "It is off-centre or sunk into the board.",
    ),
    "F-STD": (
        "Use the standard part",
        "The same value is bought as a different part on this board; one part number across "
        "boards keeps the pick-and-place feeders few. The symbol, footprint and wiring stay.",
    ),
    "F-PROMOTE": (
        "Move this project's own parts into the library",
        "Symbols and footprints that exist only inside this project are copied into the home "
        "library and linked to, so that other boards can use the same ones.",
    ),
    "F-RELINK-SYM": (
        "Link symbols to the parts already in the library",
        "The same symbol is already there: use it, do not keep a private copy.",
    ),
    "F-RELINK-FP": (
        "Link footprints to the parts already in the library",
        "The same footprint is already there: use it, do not keep a private copy.",
    ),
}


def improvement(fixer: str) -> tuple[str, str]:
    """(what it is, why) for a fixer id, in plain words."""
    return IMPROVEMENTS.get(fixer, (DESCRIPTIONS.get(fixer, fixer), ""))


def _tried_before(c: swap.Candidate, why: str) -> str:
    # a fresh copy of the part's own footprint is not a swap to KiCad's (U1 on
    # sound-main, 2026-11-13, was told 'KiCad's standard footprint Shared:...')
    what = "A fresh copy of" if c.rule == swap.REFRESH else "KiCad's standard footprint"
    wanted = f"{what} {c.nickname}:{c.name} was tried before"
    if "do not line up" in why:  # geometry: true whatever happens to the board
        return f"{wanted} and does not fit this part: {why}"
    return (
        f"{wanted}: with it KiCad's design-rule check would report: {why}. The board's layout "
        "has not changed since, so it was not checked again - make room for it in KiCad and it "
        "will be (the Decisions tab has the details)"
    )


# what each fixer sets out to do, in a few plain words (for 'this was not done' lines)
AIMS = {
    "cascade": "a follow-up to another change",
    "F-FIELDNAMES": "give the part number field its standard name",
    "F-BLANKFIELDS": "remove the empty FieldN fields",
    "F-SWAP": "change to KiCad's standard footprint",
    "F-REFRESH": "take a fresh copy of the footprint from its library",
    "F-HOLESYM": "give the mounting hole a schematic symbol",
    "F-LINK": "link the footprint to its schematic symbol",
    "F-MODEL-FETCH": "download the 3D model",
    "F-MODEL-ALIGN": "move the 3D model onto the footprint",
    "F-COURTYARD": "draw a real courtyard",
    "F-MODEL-LINK": "make the 3D model a file in the library",
    "F-EMBED-PRUNE": "remove 3D model data nothing uses",
    "F-PINTYPES": "give the symbol electrical pin types",
    "F-PWRFLAG": "mark where the power comes from",
}


def not_done_line(action: Action) -> str:
    """One thing a preview wanted to do and could not, for a person to read."""
    aim = AIMS.get(action.fixer, DESCRIPTIONS.get(action.fixer, action.fixer).split(":")[0])
    return f"{action.target} - {aim}: cannot be made yet. {action.description}."


def courtyard_note(plan: FixPlan) -> list[str]:
    """What real courtyards will show, in plain words (for the preview, before anything is
    written). Empty when no courtyard is being rebuilt or it could not be checked."""
    if plan.courtyard_overlaps is None:
        return []
    if not plan.courtyard_overlaps:
        return ["With real courtyards KiCad's DRC finds no parts on top of each other."]
    return [
        f"With real courtyards KiCad's DRC will report {len(plan.courtyard_overlaps)} "
        "'courtyards overlap' between parts on the same side - real ones, which the markers "
        "hid: " + "; ".join(plan.courtyard_overlaps) + ".",
        "On a small, dense board that is often meant (a test pad placed on a connector's pin). "
        "Look at each in KiCad: move the part, or right-click the marker there and choose "
        "'Exclude this violation' to record that it is deliberate.",
    ]


def _pad_kind(fp: FootprintUse) -> str | None:
    """The type a footprint's pads say it is. A part with any SMD pad is placed by the
    pick-and-place machine, so it is SMD even with through-hole tabs (a USB-C receptacle's
    shell): KiCad's own library and the user's mark such hybrids SMD."""
    kinds = {p.kind for p in fp.pads}
    if "smd" in kinds:
        return "smd"
    return "through_hole" if "thru_hole" in kinds else None


def _library_copy(fp: FootprintUse, tables: LibTables) -> tuple[Path | None, LibRow | None]:
    """The library file the footprint came from, if KiCad can find it."""
    nick, name = swap.split_lib_id(fp.fpid)
    row = tables.footprints.get(nick)
    if row is None or not row.exists or row.path is None:
        return None, None
    file = row.path / f"{name}.kicad_mod"
    return (file, row) if file.is_file() else (None, None)


def _drc_on_copy(project: Project, board_text: str, env: KiCadEnv) -> list[dict] | None:
    """KiCad's DRC violations for ``board_text``, run on a temp copy with the project's rules."""
    with tempfile.TemporaryDirectory(prefix="kcs-drc-") as tmp:
        folder = Path(tmp)
        for extra in (project.pro, project.pro.with_suffix(".kicad_dru")):
            if extra.is_file():  # design rules and severities live beside the board
                shutil.copy2(extra, folder / extra.name)
        board = folder / project.board.file.name
        with open(board, "w", encoding="utf-8", newline="") as f:
            f.write(board_text)
        return kicadcli.drc_violations(env, board)


def _uuid_owner(board_root: sexpr.SList) -> dict[str, str]:
    """uuid of every footprint, pad, graphic... -> the footprint's reference."""
    owner: dict[str, str] = {}
    for fp in board_root.find_all("footprint"):
        ref = fp.prop("Reference") or ""
        for node in fp.walk():
            if node.head == "uuid" and node.arg(0):
                owner[node.arg(0)] = ref
    return owner


def _violation_keys(violations: list[dict], owner: dict[str, str]) -> dict[tuple, dict]:
    """Identify each violation by its type and what it involves (footprint refs, else uuids),
    so the same problem is recognised before and after a footprint has been replaced."""
    keys = {}
    for v in violations:
        involved = sorted(owner.get(i.get("uuid", ""), i.get("uuid", "")) for i in v["items"])
        keys[(v["type"], tuple(involved))] = v
    return keys


def _blame_swaps(
    before: list[dict], after: list[dict], before_root: sexpr.SList, after_root: sexpr.SList,
    swapped_refs: set[str], types: dict[str, set[str]] | None = None,
    warnings_too: bool = False,
) -> dict[str, str]:  # fmt: skip
    """Swapped footprints that introduce a NEW error-level DRC violation -> what it is.
    What counts as an error is the project's own choice (KiCad: Board Setup, Violation
    Severity); new warnings do not hold a change back unless ``warnings_too``.

    Pads lining up is not enough: a stock pad can be bigger than the one the board was routed
    against (seen: a stock SOT-23 pad touching a neighbouring +3V3 track = a short). Nor is
    "no new violation": one the board already had counts too when the swap makes it tighter
    (counter board, 2026-10-27: R18's track clearance went from 0.154 to 0.086 mm, under
    what a fab makes, and was waved through because that pair was already reported).
    """
    old = _violation_keys(before, _uuid_owner(before_root))
    reasons: dict[str, set[str]] = {}
    for key, v in _violation_keys(after, _uuid_owner(after_root)).items():
        if v.get("severity") not in ("error", "warning" if warnings_too else ""):
            continue
        if key in old and not _tighter(old[key], v):
            continue
        for ref in set(key[1]) & swapped_refs:
            if types is not None:
                types.setdefault(ref, set()).add(v["type"])
            others = [i["description"] for i in v["items"] if f" of {ref} " not in i["description"]]
            reasons.setdefault(ref, set()).add(
                f"{v['description']}" + (f" - {others[0]}" if others else "")
            )

    # KiCad reports violations in no fixed order (and words the same clash differently from
    # run to run: "shorting two nets" or a tiny "clearance"): worst first, then alphabetical
    def order(text: str) -> tuple[bool, str]:
        return (not text.startswith("Items shorting"), text)

    return {ref: "; ".join(sorted(found, key=order)[:3]) for ref, found in reasons.items()}


def _actual_mm(violation: dict) -> float | None:
    m = re.search(r"actual (-?[\d.]+) mm", violation.get("description", ""))
    return float(m.group(1)) if m else None


def _tighter(before: dict, after: dict) -> bool:
    """The same violation, now measured smaller than before (beyond KiCad's rounding)."""
    was, now = _actual_mm(before), _actual_mm(after)
    return was is not None and now is not None and now < was - 0.005


def _count_increase(before: list[dict], after: list[dict]) -> dict[str, tuple[int, int]]:
    was, now = Counter(v["type"] for v in before), Counter(v["type"] for v in after)
    return {t: (was.get(t, 0), n) for t, n in sorted(now.items()) if n > was.get(t, 0)}


def _model_data(
    ref: str, known: dict[str, bytes], board_root: sexpr.SList, variables, project_dir: Path
) -> bytes | None:
    """STEP bytes behind a model reference: just fetched, embedded in the board, or a file."""
    if ref in known:
        return known[ref]
    if ref.startswith(embed.EMBED_SCHEME):
        name = ref[len(embed.EMBED_SCHEME) :]
        if name not in known:
            for f in embed.read_embedded(board_root):
                known.setdefault(f.name, f.data)
        return known.get(name)
    found = resolve_model(ref, variables, project_dir, set())
    if found.path is not None and found.path.suffix.lower() in (".step", ".stp"):
        try:
            return found.path.read_bytes()
        except OSError:
            return None
    return None


# -- planning -----------------------------------------------------------------------


class _Docs:
    """Parsed files, loaded once, so several fixers can edit the same file."""

    def __init__(self) -> None:
        self.docs: dict[Path, sexpr.Document] = {}
        self.before: dict[Path, str] = {}

    def get(self, path: Path) -> sexpr.Document:
        if path not in self.docs:
            with open(path, encoding="utf-8", newline="") as f:
                self.before[path] = f.read()
            self.docs[path] = sexpr.parse(self.before[path])
        return self.docs[path]

    def edits(self) -> dict[Path, tuple[str, str]]:
        out = {}
        for path, doc in self.docs.items():
            after = doc.dumps()
            if after != self.before[path]:
                out[path] = (self.before[path], after)
        return out


def plan_project(
    path: Path,
    env: KiCadEnv,
    fixers: list[str] | None = None,
    fetch: Callable[[str], bytes] = modelfetch.fetch_step,
    allow_drc: frozenset[str] = frozenset(),
    remembered_refusals: dict[str, str] | None = None,
    swap_targets: dict[str, str] | None = None,
    warnings_too: bool = False,
    symbol_flags_for: set[str] | None = None,
    swap_refs: list[str] | None = None,
) -> FixPlan:
    """Work out the edits for the chosen fixers. Reads files; writes nothing.

    ``swap_refs``: reference patterns (``R*``, ``C12``); footprint swaps and refreshes are
    proposed for matching parts only - a board's footprints changed a group at a time, so each
    group's copper changes can be checked on their own (robot-proto-a, 2026-11-15).

    ``symbol_flags_for``: the references F-SYMFLAGS is to make agree (None: every part whose
    symbol and footprint disagree).

    ``warnings_too``: a footprint change is also held back when it would add a DRC WARNING
    (normally only a new error does that).

    ``remembered_refusals``: swap key -> reason, from earlier plans of this project; those
    swaps are skipped. Refusals found by this plan are returned in ``plan.new_refusals``.

    ``allow_drc``: KiCad DRC violation types a footprint swap MAY introduce (e.g.
    ``courtyards_overlap`` on a deliberately dense board). Anything else new and error-level
    gets that swap refused.

    ``swap_targets``: reference -> footprint id. F-SWAP then makes exactly these swaps, which
    a person chose, in place of what the stock rules propose (and earlier refusals do not
    count: the board may have changed). Pads must still line up and KiCad's DRC still judges.
    """
    asked = fixers is not None
    fixers = [f for f in ALL_FIXERS if (f in DEFAULT_FIXERS if fixers is None else f in fixers)]
    project: Project = read_project(path)
    plan = FixPlan(project=project.name)
    if project.needs_upgrade or not (project.board or project.schematic):
        return plan
    if not project.board:
        return _plan_schematic_only(plan, project, env, fixers, asked)
    docs = _Docs()
    sch, board = project.schematic, project.board
    board_root = docs.get(board.file).root
    variables, tables = env.for_project(project.dir)
    swapped: dict[str, dict] = {}  # ref -> worker result for footprints swapped to stock

    # F-SWAP runs first, in KiCad itself, on a temp copy. Everything after it works on the
    # result, so a swapped part needs no model fetch, and a refused swap still gets one.
    attribute_notes: dict[str, str] = {}  # reference -> what a fresh copy changes in its attributes
    if "F-SWAP" in fixers or "F-REFRESH" in fixers:
        drc_before = None
        if swap_targets is not None:
            proposals, problems = swap.chosen(board.footprints, tables, swap_targets)
            remembered_refusals = None
        else:
            proposals, problems = [], []
            if "F-SWAP" in fixers:
                proposals, problems = swap.candidates(board.footprints, tables)
            if "F-REFRESH" in fixers:
                # footprints KiCad says differ from their library's copy: where that is only
                # rounding, take a fresh copy; anything more is for a person to decide
                drc_before = _drc_on_copy(project, docs.before[board.file], env)
                stale = set(kicadcli.lib_mismatch_uuids(drc_before or []))
                # ... and footprints whose 3D model is missing: KiCad's DRC does not compare
                # models, but the library's copy may have one - a fresh copy brings it along
                # (IC1 on VL53L5CX-module, 2026-10-17)
                no_model = {
                    f.uuid for f in board.footprints
                    if f.uuid not in stale and f.nickname in tables.footprints and any(
                        resolve_model(m, variables, project.dir, f.embedded).kind == "missing"
                        for m in f.models)
                }  # fmt: skip  (a footprint with no library is F-PROMOTE's, not a refresh)
                stale |= no_model
                # ... and footprints whose model is embedded in the board, or a file reached by
                # a path that works on one computer only, where the library's copy links a
                # library file (GUIDELINES section 2, 2026-10-27): a fresh copy links it too,
                # and F-EMBED-PRUNE then drops the board's copy of the data
                external = {
                    f.uuid for f in board.footprints
                    if f.uuid not in stale and f.nickname in tables.footprints and any(
                        resolve_model(m, variables, project.dir, f.embedded).kind
                        in ("external", "embedded") for m in f.models)
                }  # fmt: skip
                stale |= external
                # (a swap that was refused earlier is dropped below: it does not stand in the way)
                taken = {c.ref for c in proposals if c.key not in (remembered_refusals or {})}
                for fp in [f for f in board.footprints if f.uuid in stale and f.ref not in taken]:
                    node = next(n for n in board_root.find_all("footprint")
                                if n.get("uuid") == fp.uuid)  # fmt: skip
                    found, why_not = swap.chosen([fp], tables, {fp.ref: fp.fpid})
                    if not found:
                        plan.skipped += [Action("F-REFRESH", r, w) for r, w in why_not]
                        continue
                    library_fp = sexpr.load(found[0].library / f"{found[0].name}.kicad_mod").root
                    library_embedded = {f.get("name") for f in library_fp.walk()
                                        if f.head == "file" and f.get("name")}  # fmt: skip
                    library_kinds = [
                        resolve_model(m.arg(0) or "", variables, found[0].library,
                                      library_embedded).kind
                        for m in library_fp.find_all("model")
                    ]  # fmt: skip
                    if fp.uuid in no_model and all(k == "missing" for k in library_kinds):
                        # the library has no model for it either, or names the same missing
                        # file (KiCad ships no JST ZH model: J1/J2 on photogate were
                        # offered a refresh after every refresh, 2026-10-17): nothing to gain
                        continue
                    if fp.uuid in external and not (
                        library_kinds and set(library_kinds) <= {"library", "stock"}
                    ):
                        continue  # the library's copy is no better linked: nothing to gain
                    differs = swap.library_difference(node, library_fp)
                    if differs:
                        plan.skipped.append(
                            Action(
                                "F-REFRESH",
                                fp.ref,
                                "differs from its library copy in more than rounding ("
                                + "; ".join(differs[:3])
                                + ") - which one is right is your call: Decisions tab",
                            )
                        )
                    else:
                        proposals += found
                        changes = swap.attribute_change(node, library_fp)
                        if changes:  # in or out of the BOM / placement file: said, not hidden
                            attribute_notes[fp.ref] = changes
            if sch and "F-SWAP" in fixers:  # loose drilled pads (no symbol) -> mounting holes
                symbol_refs = {s.ref for s in sch.symbols}
                taken = {c.ref for c in proposals}
                proposals += [
                    c for c in swap.mounting_holes(board.footprints, tables, symbol_refs)
                    if c.ref not in taken
                ]  # fmt: skip
        if swap_refs:  # a person's narrowing: these parts' footprints only (e.g. R*, C*, L*)
            def wanted(ref: str) -> bool:
                return any(fnmatch.fnmatchcase(ref, p) for p in swap_refs)

            proposals = [c for c in proposals if wanted(c.ref)]
            problems = [(r, why) for r, why in problems if wanted(r)]
        plan.skipped += [Action("F-SWAP", ref, reason) for ref, reason in problems]
        # swaps KiCad already refused for this board are not tried again (each try costs
        # several KiCad runs); `remembered_refusals=None` or a retry flag starts afresh
        for c in [c for c in proposals if c.key in (remembered_refusals or {})]:
            proposals.remove(c)
            plan.skipped.append(
                Action(
                    "F-REFRESH" if c.rule == swap.REFRESH else "F-SWAP",
                    c.ref,
                    _tried_before(c, remembered_refusals[c.key]),
                )
            )
        keys = {c.ref: c.key for c in proposals}
        fixer_of = {c.ref: "F-REFRESH" if c.rule == swap.REFRESH else "F-SWAP" for c in proposals}
        if proposals:
            original = docs.before[board.file]
            if drc_before is None:
                drc_before = _drc_on_copy(project, original, env)
            refused: set[str] = set()
            result, text, drc_after = {"done": [], "failed": []}, None, None
            for _ in range(4):  # swap, let KiCad's DRC judge, drop the offenders, repeat
                todo = [c for c in proposals if c.ref not in refused]
                if not todo:
                    result, text = {"done": [], "failed": []}, None
                    break
                result, text = swap.run_worker(
                    env, original, board.file.name, todo,
                    [project.pro, project.pro.with_suffix(".kicad_dru")],
                )  # fmt: skip
                if text is None or drc_before is None:
                    break
                drc_after = _drc_on_copy(project, text, env)
                if drc_after is None:
                    break
                judged = [v for v in drc_after if v["type"] not in allow_drc]
                kinds: dict[str, set[str]] = {}
                # a swap may have given the footprint a new reference: KiCad's report uses it
                was = {d.get("new_ref") or d["ref"]: d["ref"] for d in result["done"]}
                blamed = _blame_swaps(
                    drc_before, judged, board_root, sexpr.parse(text).root, set(was), kinds,
                    warnings_too,
                )  # fmt: skip
                if not blamed:
                    break
                kinds = {was[r]: v for r, v in kinds.items()}
                for ref, why in {was[r]: w for r, w in blamed.items()}.items():
                    refused.add(ref)
                    plan.refusal_types[ref] = sorted(kinds.get(ref, ()))
                    plan.new_refusals[keys[ref]] = why
                    plan.skipped.append(
                        Action(
                            fixer_of[ref],
                            ref,
                            "with the new footprint KiCad's design-rule check would report: " + why,
                        )  # fmt: skip
                    )
            else:
                result, text = {"done": [], "failed": []}, None  # never settled: swap nothing
            if drc_before is None or (text is not None and drc_after is None):
                plan.skipped.append(
                    Action(
                        "F-SWAP",
                        project.name,
                        "KiCad's DRC could not be run on a copy, so "
                        "the swaps are unchecked - review the board carefully",
                    )  # fmt: skip
                )
            elif text is not None:
                plan.drc_new = _count_increase(drc_before, drc_after)
            if result.get("error"):
                plan.skipped.append(Action("F-SWAP", project.name, result["error"]))
            plan.skipped += [
                Action(fixer_of.get(f["ref"], "F-SWAP"), f["ref"], f["reason"])
                for f in result["failed"]
            ]
            for f in result["failed"]:
                if f["ref"] in keys and "do not line up" in f["reason"]:  # geometry: permanent
                    plan.new_refusals[keys[f["ref"]]] = f["reason"]
            if text is not None:
                docs.docs[board.file] = sexpr.parse(text)
                board_root = docs.docs[board.file].root
                board = board_from_root(board_root, board.file)
                rule_of = {c.ref: c.rule for c in proposals}
                for item in result["done"]:
                    swapped[item["ref"]] = item
                    if item["ref"] in keys:
                        plan.fitted.add(keys[item["ref"]])
                    renumbered = {k: v for k, v in item["pad_map"].items() if k != v}
                    note = f"; pads renumbered {renumbered}" if renumbered else ""
                    turn = f"; turned {item['rotation']}°" if item["rotation"] else ""
                    name = f"; reference -> {item['new_ref']}" if item.get("new_ref") else ""
                    if rule_of[item["ref"]] == swap.REFRESH:
                        text_of = (f"fresh copy of {item['fpid']} taken from its library (pads "
                                   f"moved by at most {item['max_error_mm']} mm; position, nets "
                                   "and fields kept)")  # fmt: skip
                        if item["ref"] in attribute_notes:
                            text_of += "; " + attribute_notes[item["ref"]]
                    else:
                        fit = f"pads fit within {item['max_error_mm']} mm"
                        text_of = (f"footprint -> {item['fpid']} ({rule_of[item['ref']]}; "
                                   f"{fit}{turn}{note}{name})")  # fmt: skip
                    plan.actions.append(Action(fixer_of[item["ref"]], item["ref"], text_of))

    fp_nodes = {n.get("uuid"): n for n in board_root.find_all("footprint")}
    parts = [s for s in sch.symbols if not s.is_power and s.on_board] if sch else []
    by_ref: dict[str, list[SymbolUse]] = {}
    for s in parts:
        by_ref.setdefault(s.ref, []).append(s)
    symbol_uuids = {s.uuid for s in parts}
    model_bytes: dict[str, bytes] = {}  # model reference -> STEP data, filled as needed
    placers: dict[Path, object] = {}  # library root -> modellink.Placer, or why not

    # mounting holes without a symbol get one (and are then neither unlinked nor board-only)
    in_schematic: set[str] = set()
    if "F-HOLESYM" in fixers and sch:
        every_ref = {s.ref for s in sch.symbols}
        holes = [fp for fp in board.footprints
                 if holesym.is_mounting_hole(fp) and fp.ref not in every_ref]  # fmt: skip
        if holes:
            row = tables.symbols.get(holesym.LIBRARY)
            library_file = libindex.stock_symbol_library(env.install.share / "symbols",
                                                         holesym.LIBRARY)  # fmt: skip
            if row is not None and row.path is not None:
                library_file = row.path
            sheet_doc = docs.get(sch.root_file)
            rel = os.path.relpath(sch.root_file, project.dir).replace("\\", "/")
            done, not_done = holesym.add_symbols(
                sheet_doc.root, docs.before[sch.root_file], board_root, holes, library_file,
                rel, project.name,
            )  # fmt: skip
            plan.actions += [Action("F-HOLESYM", ref, text) for ref, text in done]
            plan.skipped += [Action("F-HOLESYM", ref, text) for ref, text in not_done]
            in_schematic = {ref for ref, _ in done}
        # ... and holes whose (hand-placed) symbol disagrees with the board are put right
        of_ref = {s.ref: s for s in sch.symbols}
        wrong = []
        for fp in board.footprints:
            s = of_ref.get(fp.ref)
            if s is not None and holesym.needs_repair(
                fp, s.lib_id, s.footprint, s.pins, s.in_bom, s.dnp, getattr(s, "in_pos", False)
            ):
                wrong.append(fp)
        if wrong:
            library_file = libindex.stock_symbol_library(env.install.share / "symbols",
                                                         holesym.LIBRARY)  # fmt: skip
            row = tables.symbols.get(holesym.LIBRARY)
            if row is not None and row.path is not None:
                library_file = row.path
            sheet_doc = docs.get(sch.root_file)
            done, not_done = holesym.repair_symbols(
                sheet_doc.root, docs.before[sch.root_file], board_root, wrong, library_file
            )
            plan.actions += [Action("F-HOLESYM", ref, text) for ref, text in done]
            plan.skipped += [Action("F-HOLESYM", ref, text) for ref, text in not_done]

    for fp in board.footprints:
        node = fp_nodes[fp.uuid]
        linked = bool(fp.path) and fp.path.rsplit("/", 1)[-1] in symbol_uuids
        symbols = sorted(by_ref.get(fp.ref, []), key=lambda s: s.unit)
        if fp.ref in in_schematic:
            linked, symbols = True, [None]  # just given a symbol and linked, above

        if "F-LINK" in fixers and not linked and symbols:
            sym = symbols[0]
            link = sym.board_path(fp.ref) or sym.board_path()
            if link is None:
                plan.skipped.append(Action("F-LINK", fp.ref, "symbol has no sheet instance"))
            else:
                anchor = _after_header(node)
                anchor = _set_single(node, "path", link, anchor)
                if sym.sheet_file == sch.root_file:
                    anchor = _set_single(node, "sheetname", "/", anchor)
                rel = os.path.relpath(sym.sheet_file, project.dir).replace("\\", "/")
                _set_single(node, "sheetfile", rel, anchor)
                plan.actions.append(Action("F-LINK", fp.ref, f"linked to symbol {link}"))

        # (a footprint LINKED to a symbol by uuid has one whatever its reference says: seen on
        # VL53L5CX-module, 2026-10-17, where stale Reference properties hid nine linked parts
        # and all nine were marked 'not in schematic' - and left the placement file)
        if "F-BOARDONLY" in fixers and not symbols and not linked and not fp.board_only:
            _add_attrs(node, [_pad_kind(fp) or "", "board_only", "exclude_from_pos_files",
                              "exclude_from_bom"])  # fmt: skip
            plan.actions.append(
                Action("F-BOARDONLY", fp.ref, "marked 'not in schematic', excluded from BOM/pos")
            )
        elif "F-ATTR" in fixers and fp.pads and not {"smd", "through_hole"} & set(fp.attrs):
            kind = _pad_kind(fp)
            unlisted = {"exclude_from_pos_files", "exclude_from_bom"} <= set(fp.attrs)
            unlisted = unlisted or holesym.is_mounting_hole(fp)
            if kind and not fp.board_only and not unlisted:  # (see check P-FP-03)
                # The library's copy has to say the same, or KiCad's DRC reports the board's
                # copy as not matching its library (2026-10-08: J1 on sound-main,
                # a fresh copy of a library footprint that had no type, given one here).
                lib_file, row = _library_copy(fp, tables)
                lib_fp = docs.get(lib_file).root if lib_file is not None else None
                lib_attrs = lib_fp.find("attr").atoms() if lib_fp is not None and lib_fp.find(
                    "attr") else []  # fmt: skip
                lib_kind = next((a for a in lib_attrs if a in ("smd", "through_hole")), "")
                left_out = ["exclude_from_pos_files", "exclude_from_bom"]
                if lib_kind:  # the library knows: the board's copy follows it
                    kind, text = lib_kind, f"footprint type set to {lib_kind}, as in its library"
                elif set(left_out) <= set(lib_attrs):  # KiCad's test points: no type needed
                    _add_attrs(node, left_out)
                    text = ("left out of the BOM and the placement file, as its library copy is "
                            "(it needs no type then)")  # fmt: skip
                    # the symbol may say otherwise: never silently (the wire pads of the
                    # since-removed sound-mic, 2026-10-19 - four P-LINK-14 findings
                    # appeared after this change)
                    said = [s for s in symbols if s is not None]
                    if any(s.in_bom or getattr(s, "in_pos", True) for s in said):
                        text += ("; its symbol puts it in them, so the symbol has to say the same "
                                 "(F-SYMFLAGS) - or KiCad's Update PCB from Schematic puts it "
                                 "back")  # fmt: skip
                    plan.actions.append(Action("F-ATTR", fp.ref, text))
                    continue
                elif lib_fp is not None and row is not None and row.is_stock:
                    plan.skipped.append(Action("F-ATTR", fp.ref, "its library copy (KiCad's own, "
                                               "read-only) has no type, and the board's copy "
                                               "must match it"))  # fmt: skip
                    continue
                elif lib_fp is not None:  # set in the library too, so the two agree
                    _add_attrs(lib_fp, [kind])
                    text = (f"footprint type set to {kind}, in its library copy {fp.fpid} too "
                            "so that the two agree")  # fmt: skip
                else:
                    text = f"footprint type set to {kind}"
                _add_attrs(node, [kind])
                plan.actions.append(Action("F-ATTR", fp.ref, text))

        if "F-HIDEVALUE" in fixers and silk_value(node) is not None:
            hide_silk_value(node)
            text = "its Value on the silkscreen hidden"
            lib_file, row = _library_copy(fp, tables)
            if lib_file is not None and row is not None and not row.is_stock:
                lib_fp = docs.get(lib_file).root
                if silk_value(lib_fp) is not None:
                    hide_silk_value(lib_fp)
                    text += f", in its library copy {fp.fpid} too"
            plan.actions.append(Action("F-HIDEVALUE", fp.ref, text))

        if "F-PASTE" in fixers and any(p.kind == "smd" and p.paste_disabled for p in fp.pads):
            zones, restored = repair_paste(node)
            if zones:
                plan.actions.append(
                    Action(
                        "F-PASTE",
                        fp.ref,
                        f"removed {len(zones)} paste-layer zone(s); pads {', '.join(restored)} "
                        "get normal solder paste again",
                    )
                )

        if "F-COURTYARD" in fixers and fp.courtyard_problem:
            done = courtyard.rebuild(node)
            if done:
                plan.actions.append(Action("F-COURTYARD", fp.ref, done))

        if "F-MODEL-FETCH" in fixers:
            model_id = fp.fields.get("JLC_3DModel", "")
            for ref in fp.models:
                if resolve_model(ref, variables, project.dir, fp.embedded).kind != "missing":
                    continue
                if not model_id:
                    plan.skipped.append(Action("F-MODEL-FETCH", fp.ref, "no JLC model id"))
                    continue
                # the model goes into the footprint's library as a file, never into the board
                # (GUIDELINES section 2): the library copy and the board copy both link to it
                lib_file, row = _library_copy(fp, tables)
                lib_root = modellink.library_root_of(lib_file) if lib_file is not None else None
                if lib_root is None or row is None or row.is_stock:
                    plan.skipped.append(Action("F-MODEL-FETCH", fp.ref, (
                        f"its footprint {fp.fpid} is not in one of your libraries - the model "
                        "belongs with the footprint in a library (kcs model add)")))  # fmt: skip
                    continue
                if lib_root not in placers:
                    home = modellink.home_for(lib_root, env, lib_file.parent)
                    placers[lib_root] = (home.problem or modellink.Placer(home, plan.files))
                placer = placers[lib_root]
                if isinstance(placer, str):
                    plan.skipped.append(Action("F-MODEL-FETCH", fp.ref, placer))
                    continue
                name = ref.replace("\\", "/").rsplit("/", 1)[-1]
                if name.startswith(embed.EMBED_SCHEME):
                    name = name[len(embed.EMBED_SCHEME) :]
                try:
                    data = fetch(model_id)
                except modelfetch.FetchError as e:
                    plan.skipped.append(Action("F-MODEL-FETCH", fp.ref, str(e)))
                    continue
                target = placer.put(name, data)
                for holder in (node, docs.get(lib_file).root):
                    for model in holder.find_all("model"):
                        if model.arg(0) == ref:
                            model.set_arg(0, target, quoted=True)
                model_bytes[target] = data
                plan.actions.append(Action("F-MODEL-FETCH", fp.ref, (
                    f"downloaded into {lib_root.name} as {target} ({len(data) // 1024} KB); "
                    f"{fp.fpid} in the library links to it too")))  # fmt: skip

        if "F-MODEL-ALIGN" in fixers:
            for model in node.find_all("model"):
                ref = model.arg(0) or ""
                if resolve_model(ref, variables, project.dir, fp.embedded).kind == "stock":
                    continue  # stock footprints come with correctly placed stock models
                data = _model_data(ref, model_bytes, board_root, variables, project.dir)
                box = stepgeom.bounding_box(data) if data else None
                if box is None:
                    if data is not None:
                        plan.skipped.append(
                            Action("F-MODEL-ALIGN", fp.ref, "no geometry found in the STEP file")
                        )
                    continue
                through = any(p.kind in ("thru_hole", "np_thru_hole") for p in fp.pads)  # pegs too
                result = modelalign.align(node, model, box, through, stepgeom.vertices(data))
                if result is None:
                    continue  # it sits where it should
                if isinstance(result, str):
                    plan.skipped.append(Action("F-MODEL-ALIGN", fp.ref, result))
                elif result.moved >= modelalign.MIN_CHANGE:
                    modelalign.write_offset(model, result.offset)
                    was = ", ".join(f"{v:g}" for v in result.previous)
                    now = ", ".join(f"{v:g}" for v in result.offset)
                    plan.actions.append(
                        Action("F-MODEL-ALIGN", fp.ref, f"model offset ({was}) -> ({now}) mm")
                    )

    if swapped and sch:
        # the symbols of swapped parts must follow: same footprint name, same pad numbers
        pad_maps = {ref: item["pad_map"] for ref, item in swapped.items()}
        for sheet in sch.sheets:
            root = docs.get(sheet).root
            for ref in swap.renumber_pins(root, pad_maps):
                plan.skipped.append(
                    Action(
                        "F-SWAP",
                        ref,
                        "symbol pins NOT renumbered: its embedded symbol is "
                        "shared with a part that maps differently - check this part",
                    )  # fmt: skip
                )
            for node in root.find_all("symbol"):
                ref = instance_reference(node, project.name)
                if ref in swapped and node.prop("Footprint") != swapped[ref]["fpid"]:
                    node.set_prop("Footprint", swapped[ref]["fpid"])

    if sch:
        _plan_schematic_fixers(plan, project, docs, env, tables, fixers)

    if "F-FPFIELD" in fixers and sch:
        board_fpid = {fp.ref: fp.fpid for fp in board.footprints}
        done: set[str] = set()

        def stock(fpid: str) -> bool:
            row = tables.footprints.get(split_lib_id(fpid)[0])
            return row is not None and row.is_stock

        for sheet in sch.sheets:
            for node in docs.get(sheet).root.find_all("symbol"):
                ref = instance_reference(node, project.name)
                field = node.prop("Footprint") or ""
                if ref.startswith("#") or ref not in board_fpid or field == board_fpid[ref]:
                    continue
                # the board's copy was swapped to KiCad's stock footprint (F-SWAP) and the
                # schematic still names the imported one: the schematic follows, or KiCad's
                # Update PCB from Schematic would swap the board back (2026-10-08)
                followed = field and stock(board_fpid[ref]) and not stock(field)
                # a name with no library nickname, the board's footprint by that name: KiCad
                # cannot find it, and Update PCB would put the bare name on the board too
                # (current-voltage-power J4-J9 '242431', 2026-11-09)
                bare = field and ":" not in field and split_lib_id(board_fpid[ref])[1] == field
                # the other way round: the schematic names a stock footprint the board has not
                # got (a standard's symbol brought it; F-SWAP was not run, or DRC refused the
                # swap). Update PCB from Schematic would make that swap with no copper check
                # (robot-proto-a R8/R47, 2026-11-15): the field says what is on the board
                pending = (field and stock(field) and not stock(board_fpid[ref])
                           and ref not in swapped)  # fmt: skip
                if field and not followed and not bare and not pending:
                    continue
                if node.set_prop("Footprint", board_fpid[ref]) and ref not in done:
                    done.add(ref)
                    what = (f"Footprint field {field} -> {board_fpid[ref]} (the board's, KiCad's "
                            "stock footprint)" if followed else
                            f"Footprint field {field} -> {board_fpid[ref]} (the board's: a name "
                            "with no library KiCad cannot find)" if bare else
                            f"Footprint field {field} -> {board_fpid[ref]} (the board's: the "
                            "stock footprint is F-SWAP's to make, after a copper check, not "
                            "Update PCB's)" if pending else
                            f"Footprint field set to '{board_fpid[ref]}'")  # fmt: skip
                    plan.actions.append(Action("F-FPFIELD", ref, what))

    if "F-SYMFLAGS" in fixers and sch:
        _plan_symbol_flags(plan, project, docs, board, fp_nodes, symbol_flags_for)

    roots = [docs.get(sheet).root for sheet in (sch.sheets if sch else [])] + [board_root]
    _plan_field_fixers(plan, fixers, roots, "schematic, its embedded symbols and the board")
    if "F-EMBED-PRUNE" in fixers:  # last: refreshed footprints may have let go of their data
        size = len(docs.before[board.file])
        dropped = embed.prune_unused_models(board_root)
        if dropped:
            saved = size - len(docs.get(board.file).dumps())
            plan.actions.append(Action("F-EMBED-PRUNE", board.file.name, (
                f"removed {len(dropped)} embedded 3D model(s) nothing uses: "
                + ", ".join(sorted(dropped)[:6]) + (" ..." if len(dropped) > 6 else "")
                + (f" ({saved // 1024} KB)" if saved > 0 else ""))))  # fmt: skip
    plan.edits = docs.edits()
    _plan_gitignore_step(plan, project, fixers)
    if any(a.fixer == "F-COURTYARD" for a in plan.actions) and board.file in plan.edits:
        found = _drc_on_copy(project, plan.edits[board.file][1], env)
        if found is not None:
            plan.courtyard_overlaps = sorted(
                " / ".join(
                    sorted(i.get("description", "").removeprefix("Footprint ") for i in v["items"])
                )
                for v in found
                if v.get("type") == "courtyards_overlap"
            )
    return plan


# the fixers that work on the schematic alone; the others work on the board's footprints
SCHEMATIC_FIXERS = ("F-GITIGNORE", "F-FIELDNAMES", "F-BLANKFIELDS", "F-PINTYPES", "F-PWRFLAG",
                    "F-STD")  # fmt: skip


def _plan_schematic_only(plan: FixPlan, project: Project, env: KiCadEnv, fixers: list[str],
                         asked: bool) -> FixPlan:  # fmt: skip
    """``plan_project`` for a project with a schematic and no board yet - drawn first, or its
    board set aside to be done again (2026-10-24: the Plant Growth schematic came over
    from EasyEDA ahead of its board, and no fixer ran on it). The fixers that need only the
    schematic run; one asked for by name that needs the board says so."""
    docs = _Docs()
    _, tables = env.for_project(project.dir)
    _plan_schematic_fixers(plan, project, docs, env, tables, fixers)
    roots = [docs.get(sheet).root for sheet in project.schematic.sheets]
    _plan_field_fixers(plan, fixers, roots, "schematic and its embedded symbols")
    plan.edits = docs.edits()
    _plan_gitignore_step(plan, project, fixers)
    if asked:
        plan.skipped += [Action(f, project.name, "the project has no board yet: this fixer works "
                                "on the board's footprints")  # fmt: skip
                         for f in fixers if f not in SCHEMATIC_FIXERS]
    return plan


def _plan_schematic_fixers(plan: FixPlan, project: Project, docs: _Docs, env: KiCadEnv,
                           tables, fixers: list[str]) -> None:  # fmt: skip
    """F-PINTYPES, F-PWRFLAG and F-STD: they need the schematic (and F-STD the board too, when
    there is one)."""
    sch = project.schematic
    if "F-PINTYPES" in fixers:
        nets = kicadcli.netlist_nets(env, sch.root_file) if env is not None else None
        _plan_pin_types(plan, sch, docs, tables, nets)

    if "F-PWRFLAG" in fixers and sch.power_nets:
        _plan_power_flags(plan, project, sch, docs, env, tables)

    if "F-STD" in fixers:
        from . import config, standards  # here: standards imports this module

        if standards.exemption(project.dir):
            # the scan raises no P-STD for an exempt board, so nothing is fixed either (robot-main,
            # 2026-11-11: F-STD offered five part changes on a board the user exempted)
            return
        roots = config.load().libraries
        nicknames = {row.path.resolve(): nick for nick, row in tables.symbols.items()
                     if row.path is not None and not row.disabled}  # fmt: skip
        standards.plan_in_project(plan, project, docs, standards.merge(roots), roots,
                                  nicknames=nicknames)  # fmt: skip


def _plan_field_fixers(plan: FixPlan, fixers: list[str], roots: list[sexpr.SList],
                       where: str) -> None:  # fmt: skip
    """F-BLANKFIELDS and F-FIELDNAMES on the parsed files ``roots`` (``where`` says which)."""
    if "F-BLANKFIELDS" in fixers:
        count, refs = fieldnames.drop_blank_fields(roots)
        if count:
            parts = sorted(set(refs) - {"?"})
            text = f"{count} empty FieldN fields removed ({where})"
            plan.actions.append(Action("F-BLANKFIELDS", f"{len(parts)} parts", text))

    if "F-FIELDNAMES" in fixers:
        done, left = fieldnames.plan_documents(roots)
        plan.actions += [Action("F-FIELDNAMES", target, text) for target, text in done]
        plan.skipped += [Action("F-FIELDNAMES", target, text) for target, text in left]


def _plan_gitignore_step(plan: FixPlan, project: Project, fixers: list[str]) -> None:
    if "F-GITIGNORE" in fixers:
        root = gitops.status(project.dir).root
        if root is not None:
            ignore = plan_gitignore(root)
            plan.edits.update(ignore.edits)
            plan.actions += ignore.actions


_FLAG_ORDER = ("exclude_from_sim", "in_bom", "on_board", "in_pos_files", "dnp")
_FLAG_WORDS = {"in_bom": ("in the BOM", "out of the BOM"),
               "in_pos_files": ("in the position files", "out of the position files"),
               "dnp": ("do-not-populate", "populated")}  # fmt: skip


def _plan_symbol_flags(plan, project, docs, board, fp_nodes, refs) -> None:
    """F-SYMFLAGS: each symbol says what its footprint on the board says - in the BOM or not,
    in the position files or not, do-not-populate or not (the flags P-LINK-14 compares)."""
    by_ref = {fp.ref: fp for fp in board.footprints}
    done: set[str] = set()
    for sheet in project.schematic.sheets:
        for node in docs.get(sheet).root.find_all("symbol"):
            ref = instance_reference(node, project.name)
            fp = by_ref.get(ref)
            if fp is None or ref.startswith("#") or (refs is not None and ref not in refs):
                continue
            if fp.board_only or holesym.is_mounting_hole(fp):  # P-LINK-12's, F-HOLESYM's
                continue
            fp_node = fp_nodes.get(fp.uuid)
            attr = fp_node.find("attr") if fp_node is not None else None
            attrs = attr.atoms() if attr is not None else []
            wanted = {"in_bom": "exclude_from_bom" not in attrs,
                      "in_pos_files": "exclude_from_pos_files" not in attrs,
                      "dnp": "dnp" in attrs}  # fmt: skip
            words = []
            for head, yes in wanted.items():
                value = "yes" if yes else "no"
                flag = node.find(head)
                if flag is not None and flag.arg(0) == value:
                    continue
                if flag is not None:
                    flag.set_arg(0, value, quoted=False)
                else:  # an older file without it: where KiCad writes it
                    earlier = [node.find(h) for h in _FLAG_ORDER[: _FLAG_ORDER.index(head)]]
                    after = next((b for b in reversed(earlier) if b is not None), None)
                    if after is None:
                        continue
                    node.insert_after(sexpr.build(head, value, quoted=False), after)
                words.append(_FLAG_WORDS[head][0 if yes else 1])
            if words and ref not in done:
                done.add(ref)
                plan.actions.append(Action("F-SYMFLAGS", ref, "symbol now says " + ", ".join(words)
                                           + ", as its footprint on the board does"))  # fmt: skip


def finding_parts(target: str) -> list[str]:
    """The parts a finding names: 'C1, C2, D7' -> ['C1', 'C2', 'D7']."""
    return [t.strip() for t in (target or "").split(", ") if t.strip()] or [""]


def new_findings(before: dict, after: dict, checks: set[str] | None = None) -> list[dict]:
    """Findings in ``after`` that ``before`` did not have, part by part - a finding that names
    many parts ('C1, C2, ... D7') is new only for the parts it did not name before (mini-board
    2026-10-21: one part more in a field-name finding read as a hundred new ones). Each comes
    back naming only its new parts; optionally only of ``checks``."""
    had = {(i["check"], part) for i in before.get("issues", [])
           for part in finding_parts(i.get("target", ""))}  # fmt: skip
    out = []
    for i in after.get("issues", []):
        if checks is not None and i["check"] not in checks:
            continue
        fresh = [p for p in finding_parts(i.get("target", "")) if (i["check"], p) not in had]
        if fresh:
            out.append(i | {"target": ", ".join(fresh)})
    return out


def verify(before: dict, after: dict, plan: FixPlan) -> dict:
    """Compare scans taken before and after applying ``plan``.

    ``cleared``: targeted checks and how far they dropped. ``regressions``: any check whose
    count went UP - a fix must never make something else worse. ``learned``: findings that
    come from what the PREVIEW found out, not from the files (seen for real: the preview tried
    the standard footprint for two parts, KiCad's DRC refused, and the two remembered refusals
    were reported as 'GOT WORSE - P-FP-10: 0 -> 2' after a change that had nothing to do with
    them). Those are news, not damage: they do not make the result 'not ok'.
    """
    b, a = before["summary"]["by_check"], after["summary"]["by_check"]
    targeted = sorted({c for f in plan.counts() for c in TARGETS.get(f, [])})
    more = {c: {"before": b.get(c, 0), "after": n} for c, n in a.items() if n > b.get(c, 0)}
    regressions = {c: n for c, n in more.items()
                   if c not in LEARNED_BY_PREVIEW and c not in FOLLOWS_ANY_CHANGE}  # fmt: skip
    for found in new_findings(before, after, set(regressions)):  # what they are, by name
        regressions[found["check"]].setdefault("new", []).append(
            {"target": found.get("target", ""), "message": found.get("message", "")})
    return {
        "cleared": {c: {"before": b.get(c, 0), "after": a.get(c, 0)} for c in targeted},
        "regressions": regressions,
        "learned": {c: n for c, n in more.items() if c in LEARNED_BY_PREVIEW},
        "ok": all(a.get(c, 0) == 0 for c in targeted) and not regressions,
    }


# checks whose findings are what a preview learned (remembered refusals), not the files' state
LEARNED_BY_PREVIEW = {"P-FP-10"}
# checks that follow from any change of parts, and say so themselves: never 'more than before'
# (photogate 2026-10-17: F-STD changed one part number, P-ROHS-04 said 'check RoHS again'
# and the apply read as NOT AS HOPED). P-SYNC-05: a part a change placed is not in the sync
# record yet (F-PWRFLAG's PWR_FLAGs on the Sound Sensor Main board, 2026-12-01)
FOLLOWS_ANY_CHANGE = {"P-ROHS-04", "P-SYNC-05"}


def describe_findings(found: list[dict], most: int = 3) -> str:
    """'J1, J2, J3: the symbol and the board disagree ...' - findings named by part and in
    their own words, alike ones together."""
    if not found:
        return "see the Issues tab"
    by_words: dict[str, list[str]] = {}
    for f in found:
        words = re.sub(r"\s*\(on the board: [^)]*\)", "", f.get("message", "")).strip()
        by_words.setdefault(words, []).append(f.get("target", "") or "?")
    lines = [f"{', '.join(sorted(set(refs)))}: {words}" for words, refs in by_words.items()]
    more = len(lines) - most
    return "; ".join(lines[:most]) + (f"; and {more} more" if more > 0 else "")


def verify_lines(result: dict) -> tuple[list[str], list[str]]:
    """(what is more than before and may be the change's doing, what the preview found out) -
    in plain words, for the dashboard and the command line alike."""
    worse = [
        f"{n['after'] - n['before']} new {check} finding(s) ({n['before']} before, {n['after']} "
        "now), so the change may have caused them"
        + (f" - {describe_findings(n['new'])}" if n.get("new") else "")
        + ". Look at them on the Issues tab; if they are not wanted, undo the change."
        for check, n in result.get("regressions", {}).items()
    ]
    learned = [
        f"{check}: {n['after'] - n['before']} new - not caused by this change. While working "
        "out the fixes, KiCadSanity also tried KiCad's standard footprint for these parts and "
        "KiCad's design-rule check refused it; that is now noted as a finding. The Decisions tab "
        "says why for each part, and what can be done."
        for check, n in result.get("learned", {}).items()
    ]
    return worse, learned
