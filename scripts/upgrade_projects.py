"""Bring every KiCad project under the configured roots to the current (KiCad 10) format,
with the changes on one named branch in each project's git repository - after a review of
what each project folder holds, and with the board's fabrication outputs kept as a control
before anything is touched.

    python scripts/upgrade_projects.py --review  [--roots DIR ...] [--only NAME ...]
    python scripts/upgrade_projects.py --control [--only NAME ...]
    python scripts/upgrade_projects.py [--only NAME ...] [--commit] [--remove-legacy]
    python scripts/upgrade_projects.py --compare [--only NAME ...]

``--only`` names a project (CTL-Foot) or its repository folder (CTL-Foot-Noise); several
repositories hold a project of the same name.

Steps, per project (the default run does all of them; a flag picks one):

* **review** - what the folder holds: project files, sheets (and which legacy sheets have no
  converted twin), boards, the project's own library tables and whether their files exist,
  legacy library files, copies of a shared library kept inside the project, other folders and
  derived files - so a person can say what still matters before anything is changed.
* **control** - the board's fabrication outputs (gerbers, drill, placement, IPC-D-356; BOM
  and netlist too when the schematic is readable) exported into a control folder OUTSIDE
  every repository (``--control-dir``, default ``<roots' parent>/kicadsanity-control/<name>/
  before``), once; a KiCad 6+ project is also recorded for ``kcs outputs compare``.
* **branch** - the repository on ``--branch`` (default ``kicadsanity-tidy``), created from the
  current commit when missing.
* **convert** - a KiCad 6..9 project is rewritten with KiCad's command line on a copy first,
  as ``kcs upgrade`` does (undo copy kept). A KiCad 5 project (``.pro`` + legacy ``.sch``):
  KiCad's command line and its Python cannot read a legacy schematic, so the script opens the
  project in KiCad for you, says what to do, waits until KiCad has closed, checks that the new
  files are there, and finishes the format upgrade itself.
* ``--remove-legacy`` removes, through git, the ``.pro`` and ``.sch`` files a converted
  project no longer needs (never a rescue library). ``--commit`` commits each project's
  upgrade on the branch. ``--dry-run`` lists what would happen.
* **compare** (``--compare``, later) - the outputs exported again into ``after-<stamp>`` and
  compared with the control, file by file, in the file's own terms.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import datetime
from pathlib import Path

SKIP = {".git", ".history", "rescue-backup", "archive", "archived", "old"}
LEGACY = ".pro"
DERIVED = {
    ".net", ".xml", ".csv", ".html", ".tmp", ".bak", ".sch-bak", ".pdf", ".svg", ".d356", ".png",
    ".dxf", ".gbr", ".drl", ".ps", ".brd", ".cmp", ".pos", ".rpt", ".erc", ".drc",
}  # fmt: skip
MODELS = {".step", ".stp", ".wrl"}


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def repo_of(folder: Path) -> Path | None:
    out = git(folder, "rev-parse", "--show-toplevel")
    return Path(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else None


def on_branch(repo: Path, branch: str, dry: bool) -> str:
    """The repository on ``branch`` (created from HEAD when missing). Returns a note."""
    current = git(repo, "branch", "--show-current").stdout.strip()
    if current == branch:
        return f"on {branch}"
    exists = bool(git(repo, "branch", "--list", branch).stdout.strip())
    if dry:
        return f"would {'switch to' if exists else 'create'} {branch} (now on {current or '?'})"
    out = git(repo, "switch", branch) if exists else git(repo, "switch", "-c", branch)
    if out.returncode:
        return f"COULD NOT switch to {branch}: {out.stderr.strip()}"
    return f"{'switched to' if exists else 'created'} {branch} (was on {current or '?'})"


def find_projects(roots: list[Path]) -> list[tuple[Path, str]]:
    """(project file, kind) for every .kicad_pro and every .pro without a .kicad_pro twin."""
    found: list[tuple[Path, str]] = []
    for root in roots:
        stack = [root]
        while stack:
            folder = stack.pop()
            try:
                entries = sorted(folder.iterdir())
            except OSError:
                continue
            for e in entries:
                if e.is_dir():
                    name = e.name
                    if (
                        name not in SKIP
                        and name.lower() not in SKIP
                        and not name.endswith("-backups")
                    ):
                        stack.append(e)
                elif e.suffix == ".kicad_pro":
                    # KiCad writes the .kicad_pro the moment a KiCad 5 project is opened; the
                    # schematic is converted only when it is opened and saved. Until then the
                    # project still needs KiCad (CTL-Foot, 2026-10-17: read as "already
                    # current" with its .sch untouched)
                    legacy_sheet = (e.with_suffix(".sch").is_file()
                                    and not e.with_suffix(".kicad_sch").is_file())  # fmt: skip
                    found.append((e, "legacy" if legacy_sheet else "modern"))
                elif e.suffix == LEGACY and not e.with_suffix(".kicad_pro").is_file():
                    found.append((e, "legacy"))
    return sorted(found)


# -- review --------------------------------------------------------------------------------


def _table_rows(path: Path) -> list[tuple[str, str, str]]:
    """(nickname, type, uri) of a sym-lib-table / fp-lib-table, without parsing it properly."""
    import re

    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    return re.findall(r'\(name "?([^")]+)"?\)\s*\(type "?([^")]+)"?\)\s*\(uri "?([^")]+)"?\)', text)


def review(folder: Path, known_libraries: list[str]) -> None:
    """What the project folder holds, grouped so a person can decide what still matters."""
    files = [p for p in folder.iterdir() if p.is_file()]
    dirs = [p for p in folder.iterdir() if p.is_dir() and p.name != ".git"]
    by_suffix: dict[str, list[Path]] = {}
    for f in files:
        by_suffix.setdefault(f.suffix.lower(), []).append(f)

    def names(suffix: str) -> list[str]:
        return sorted(p.name for p in by_suffix.get(suffix, []))

    print("    project files : " + ", ".join(names(".kicad_pro") + names(".pro")))
    legacy_sheets = by_suffix.get(".sch", [])
    unconverted = [s.name for s in legacy_sheets if not s.with_suffix(".kicad_sch").is_file()]
    print(f"    sheets        : {len(by_suffix.get('.kicad_sch', []))} .kicad_sch, "
          f"{len(legacy_sheets)} legacy .sch" + (f" - {len(unconverted)} with no converted twin: "
          + ", ".join(unconverted) if unconverted else ""))  # fmt: skip
    boards = names(".kicad_pcb")
    print(f"    boards        : {', '.join(boards) or 'none'}"
          + (" - MORE THAN ONE: which is the real one?" if len(boards) > 1 else ""))  # fmt: skip
    for table in ("sym-lib-table", "fp-lib-table"):
        rows = _table_rows(folder / table)
        if rows:
            print(f"    {table:14}: {len(rows)} entries")
            for nick, kind, uri in rows:
                target = Path(uri.replace("${KIPRJMOD}", str(folder)))
                state = "exists" if target.exists() else "MISSING"
                print(f"      {nick:28} {kind:8} {uri}  [{state}]")
    legacy_libs = names(".lib") + names(".dcm") + names(".mod")
    if legacy_libs:
        print(f"    legacy libs   : {', '.join(legacy_libs)}")
    own = names(".kicad_sym") + [d.name for d in dirs if d.suffix in (".pretty", ".kicad_symdir")]
    if own:
        print(f"    own libraries : {', '.join(own)}")
    copies = [d for d in dirs if d.name in known_libraries]
    for d in copies:
        n = sum(1 for _ in d.rglob("*") if _.is_file())
        print(f"    LIBRARY COPY  : {d.name}/ ({n} files) - a copy of the shared library "
              "inside the project; the shared one is the one KiCad is registered with")  # fmt: skip
    models = names(".step") + names(".stp") + names(".wrl")
    if models:
        print(f"    3D files      : {', '.join(models)}")
    other_dirs = [
        d for d in dirs if d not in copies and d.suffix not in (".pretty", ".kicad_symdir")
    ]
    for d in other_dirs:
        n = sum(1 for _ in d.rglob("*") if _.is_file())
        note = {
            ".history": "KiCad's local history (ignore)",
            "rescue-backup": "KiCad rescue backups (old)",
        }.get(d.name, "")
        print(f"    folder        : {d.name}/ ({n} files) {note}".rstrip())
    derived = sorted(
        p.name for p in files if p.suffix.lower() in DERIVED or p.name.endswith(".sch-bak")
    )
    if derived:
        shown = ", ".join(derived[:8]) + (
            f" ... and {len(derived) - 8} more" if len(derived) > 8 else ""
        )
        print(f"    derived files : {len(derived)} ({shown})")
    project_suffixes = (".kicad_pro", ".pro", ".sch", ".kicad_sch", ".kicad_pcb", ".lib", ".dcm",
                        ".mod", ".kicad_sym", ".kicad_prl")  # fmt: skip
    tables = ("sym-lib-table", "fp-lib-table", "fp-info-cache", ".gitignore")
    rest = sorted(p.name for p in files if p.suffix.lower() not in DERIVED | MODELS
                  and p.suffix.lower() not in project_suffixes and p.name not in tables
                  and not p.name.endswith(".sch-bak"))  # fmt: skip
    if rest:
        print(f"    other files   : {', '.join(rest)}")


# -- control outputs -----------------------------------------------------------------------


def control_dir_for(control_root: Path, pro: Path) -> Path:
    """``<control root>/<repository folder>/<project>``: five repositories hold a 'CTL-Foot'."""
    repo = repo_of(pro.parent)
    return control_root / (repo.name if repo else pro.parent.name) / pro.stem


def export_outputs(env, pro: Path, folder: Path) -> list[str]:
    """kicad-cli exports of the board (and the schematic when it is a .kicad_sch) into
    ``folder``. Works for a KiCad 5 project too: its board is readable, its schematic is not."""
    from kicadsanity import outputs

    folder.mkdir(parents=True, exist_ok=True)
    exports = outputs._Exports(env, pro, folder)
    exports.all()
    return exports.problems


def control(env, pro: Path, kind: str, control_root: Path, dry: bool) -> None:
    where = control_dir_for(control_root, pro) / "before"
    if where.is_dir() and any(where.iterdir()):
        print(f"    control       : already kept at {where}")
        return
    if dry:
        print(f"    control       : would export the outputs to {where}")
        return
    problems = export_outputs(env, pro, where)
    n = sum(1 for _ in where.rglob("*") if _.is_file())
    print(f"    control       : {n} file(s) exported to {where}")
    for p in problems:
        if "no schematic" in p and kind == "legacy":
            continue  # expected: a legacy schematic has no BOM / netlist until converted
        print(f"      note: {p}")
    if kind == "modern":
        from kicadsanity import outputs

        rec = outputs.record(pro, env, label="control-before", why="control")
        print(f"    recorded too  : {rec.folder.name} (for 'kcs outputs compare')")


def compare_control(env, pro: Path, control_root: Path) -> None:
    from kicadsanity import outputs, outputs_detail

    before = control_dir_for(control_root, pro) / "before"
    if not before.is_dir():
        print("    no control to compare with - run --control first")
        return
    after = control_dir_for(control_root, pro) / f"after-{datetime.now():%Y%m%d-%H%M%S}"
    problems = export_outputs(env, pro, after)
    for p in problems:
        print(f"      note: {p}")

    def files_under(folder: Path) -> dict[str, Path]:
        # by the layer's current name: KiCad 5 exported B_SilkS, KiCad 10 writes B_Silkscreen
        return {canonical_name(p.relative_to(folder).as_posix()): p
                for p in folder.rglob("*") if p.is_file()}  # fmt: skip

    in_before, in_after = files_under(before), files_under(after)
    rels = sorted(set(in_before) | set(in_after))
    same = 0
    pictures = 0
    for rel in rels:
        a, b = in_before.get(rel, before / rel), in_after.get(rel, after / rel)
        kind = outputs.kind_of(rel)
        if kind == "svg":
            pictures += 1  # pictures carry a date and KiCad's styling: for looking at, not diffing
            continue
        if not a.is_file():
            print(f"    only after    : {rel}")
        elif not b.is_file():
            print(f"    only before   : {rel}")
        else:
            fa, fb = (
                outputs.normalised(a.read_bytes(), kind),
                outputs.normalised(b.read_bytes(), kind),
            )
            if fa == fb:
                same += 1
                continue
            details = outputs_detail.describe(kind, fa, fb)
            if details == [outputs_detail.EQUIVALENT]:
                same += 1
                continue
            print(f"    CHANGED       : {rel}")
            for d in details:
                print(f"      {d}")
    print(f"    {same} of {len(rels) - pictures} output file(s) the same as the control; the rest "
          f"above ({pictures} layer pictures kept for looking at, not compared)")  # fmt: skip


# -- conversion ----------------------------------------------------------------------------


def legacy_in_kicad(pro: Path, kicad: Path, dry: bool) -> bool:
    """Open the KiCad 5 project in KiCad and wait for the person to convert it."""
    if dry:
        print("    KiCad 5 project: would open it in KiCad for you to convert (schematic, board)")
        return False
    print("    KiCad 5 project. Opening it in KiCad - in KiCad, please:")
    print("      1. open the schematic, accept the symbol rescue if it is offered, File > Save")
    print("      2. open the board, press B to refill the zones, File > Save")
    print("      3. close KiCad (this script continues when it has closed)")
    try:
        subprocess.run([str(kicad), str(pro)], check=False)
    except OSError as e:
        print(f"    could not start KiCad: {e}")
        return False
    new_pro = pro.with_suffix(".kicad_pro")
    sheets = sorted(pro.parent.glob("*.sch"))
    missing = [s.name for s in sheets if not s.with_suffix(".kicad_sch").is_file()]
    if not new_pro.is_file():
        print(f"    not converted: {new_pro.name} is not there - skipped")
        return False
    if missing:
        print(f"    not fully converted: no .kicad_sch for {', '.join(missing)} - skipped")
        return False
    print(f"    converted: {new_pro.name} and {len(sheets)} sheet(s) written by KiCad")
    return True


def modern_upgrade(pro: Path, env, dry: bool) -> bool:
    from kicadsanity import fixes, upgrade
    from kicadsanity.project import read_project

    if not read_project(pro).needs_upgrade:
        print("    format        : already current")
        return False
    plan = upgrade.plan_upgrade(pro, env)
    for a in plan.actions:
        print(f"    {a.target}: {a.description}")
    for a in plan.skipped:
        print(f"    {a.target}: {a.description}")
    if plan.empty:
        return False
    if dry:
        print(f"    would rewrite {len(plan.edits)} file(s)")
        return False
    try:
        written = fixes.apply(plan, False, f"upgrade {plan.project} to the current KiCad format")
    except fixes.GateError as e:
        print("    not written: " + "; ".join(e.problems))
        return False
    print(f"    {len(written)} file(s) rewritten (undo copy kept)")
    return True


def tidy_project_libraries(pro: Path, repo: Path, env, remove: bool, dry: bool) -> bool:
    """The project's own library tables after a KiCad 5 conversion: a legacy ``.lib`` row is
    converted to ``.kicad_sym`` with KiCad's converter and repointed; an absolute path inside
    the project becomes ``${KIPRJMOD}/...`` (KiCad's rescue writes the cache library's row
    with the machine's own path). With ``remove``, the ``.lib`` / ``.dcm`` go through git."""
    folder = pro.parent
    changed = False
    for table_name in ("sym-lib-table", "fp-lib-table"):
        table = folder / table_name
        rows = _table_rows(table)
        if not rows:
            continue
        new_rows: list[tuple[str, str, str]] = []
        gone: list[Path] = []
        for nick, kind, uri in rows:
            path = Path(uri.replace("${KIPRJMOD}", str(folder)))
            inside = path.is_absolute() and folder.resolve() in path.resolve().parents
            if "${" not in uri.replace("${KIPRJMOD}", "") and not path.exists():
                # a row that leads nowhere (CTL-Eye's table was copied from CTL-Arm; CTL-Leg's
                # names a file on another person's machine): KiCad warns on every open, and a
                # project row hides the registered library of the same nickname
                print(f"    library       : {nick}: row dropped, {uri} does not exist")
                changed = True
                continue
            if kind == "Legacy" and path.suffix.lower() == ".lib" and path.is_file() and inside:
                new = path.with_suffix(".kicad_sym")
                if not new.is_file() and not dry:
                    cmd = [str(env.install.cli), "sym", "upgrade", "-o", str(new), str(path)]
                    subprocess.run(cmd, capture_output=True, text=True, timeout=300)
                if new.is_file() or dry:
                    rel = new.relative_to(folder).as_posix()
                    print(
                        f"    library       : {nick}: {path.name} -> {new.name} (KiCad's converter)"
                    )
                    new_rows.append((nick, "KiCad", f"${{KIPRJMOD}}/{rel}"))
                    gone += [path, path.with_suffix(".dcm")]
                    changed = True
                    continue
            if inside and "${KIPRJMOD}" not in uri:
                rel = path.resolve().relative_to(folder.resolve()).as_posix()
                print(f"    library       : {nick}: absolute path -> ${{KIPRJMOD}}/{rel}")
                new_rows.append((nick, kind, f"${{KIPRJMOD}}/{rel}"))
                changed = True
                continue
            new_rows.append((nick, kind, uri))
        if new_rows != rows and not dry:
            head = "sym_lib_table" if table_name == "sym-lib-table" else "fp_lib_table"
            lines = [f"({head}", "\t(version 7)"]
            for nick, kind, uri in new_rows:
                lines.append(
                    f'\t(lib (name "{nick}") (type "{kind}") (uri "{uri}") (options "") (descr ""))'
                )
            lines.append(")")
            table.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if remove and not dry:
            for old in gone:
                if old.is_file():
                    out = git(repo, "rm", "-q", "--", str(old))
                    print(f"    {'removed' if out.returncode == 0 else 'left'}: {old.name}")
    return changed


def prefix_legacy_symbols(pro: Path, env, dry: bool) -> None:
    """A KiCad 4 schematic names its symbols without a library (``L R R1``); KiCad 10 then
    has nowhere to look. Where exactly one registered library holds a symbol of that name,
    the line gets the library's nickname (``L Device:R R1``) - the file is git's to give
    back. Names found nowhere, or in several libraries, are listed for a person."""
    import re

    from kicadsanity import libindex

    tables = env.global_tables()
    holders: dict[str, list[str]] = {}
    for nick, row in tables.symbols.items():
        if row.path is None or row.disabled or not row.path.exists():
            continue
        try:
            names = libindex.symbol_names(row.path)
        except OSError:
            continue
        for name in names:
            holders.setdefault(name, []).append(nick)
    line = re.compile(r"^L (\S+) (\S+)(\r?)$", re.MULTILINE)  # (legacy files are CRLF)
    for sheet in sorted(pro.parent.glob("*.sch")):
        text = sheet.read_text(encoding="utf-8", errors="replace", newline="")
        done: dict[str, str] = {}
        several: dict[str, list[str]] = {}
        unfound: set[str] = set()
        out: list[str] = []
        last = 0
        for m in line.finditer(text):
            name, ref, end = m.group(1), m.group(2), m.group(3)
            libs = [] if ":" in name else holders.get(name, [])
            if len(libs) > 1:
                # a power symbol is KiCad's; anything else that a library of the user's own
                # holds came from there (the board's symbols were drawn against it)
                own = [lib for lib in libs if not tables.symbols[lib].is_stock]
                if "power" in libs:
                    libs = ["power"]
                elif len(own) == 1:
                    libs = own
            if len(libs) == 1:
                done[name] = libs[0]
                out += [text[last : m.start()], f"L {libs[0]}:{name} {ref}{end}"]
                last = m.end()
            elif ":" not in name:
                if libs:
                    several[name] = libs
                else:
                    unfound.add(name)
        out.append(text[last:])
        new = "".join(out)
        if done:
            found = ", ".join(f"{n} -> {lib}:{n}" for n, lib in sorted(done.items()))
            print(f"    {sheet.name}: {found}")
        if several:
            both = ", ".join(f"{n} ({', '.join(v)})" for n, v in sorted(several.items()))
            print(f"    {sheet.name}: in several libraries, left alone: {both}")
        if unfound:
            print(f"    {sheet.name}: in no library - KiCad will show these as missing, to be "
                  f"placed again by hand: {', '.join(sorted(unfound))}")  # fmt: skip
        if new != text and not dry:
            sheet.write_text(new, encoding="utf-8", newline="")


LAYER_ALIASES = {  # KiCad 5 file names for layers KiCad 10 names differently
    "_SilkS.": "_Silkscreen.", "_Adhes.": "_Adhesive.", "_CrtYd.": "_Courtyard.",
    "-Dwgs_User.": "-User_Drawings.", "-Cmts_User.": "-User_Comments.",
    "-Eco1_User.": "-User_Eco1.", "-Eco2_User.": "-User_Eco2.",
}  # fmt: skip


def canonical_name(rel: str) -> str:
    for old, new in LAYER_ALIASES.items():
        rel = rel.replace(old, new)
    return rel


def remove_legacy(pro: Path, repo: Path, dry: bool) -> list[str]:
    """The files a converted project no longer needs, removed through git: the ``.pro``, every
    ``.sch`` that has its ``.kicad_sch`` twin, and every ``.lib`` / ``.dcm`` that has its
    ``.kicad_sym`` twin. Forced, because the committed copy is what git gives back and the
    working copy may carry the library prefixes written before the conversion."""
    gone = []
    folder = pro.parent
    candidates = [pro.with_suffix(LEGACY), *folder.glob("*.sch"), *folder.glob("*.lib"),
                  *folder.glob("*.dcm")]  # fmt: skip
    for old in candidates:
        twin = {".sch": ".kicad_sch", ".lib": ".kicad_sym", ".dcm": ".kicad_sym"}.get(old.suffix)
        if twin and not old.with_suffix(twin).is_file():
            continue  # a sheet or library KiCad did not convert: keep it
        if not old.is_file():
            continue
        if dry:
            gone.append(old.name)
            continue
        out = git(repo, "rm", "-q", "-f", "--", str(old))
        if out.returncode:  # untracked: a plain delete would not be recoverable - leave it
            print(f"    left {old.name}: {out.stderr.strip() or 'not tracked by git'}")
        else:
            gone.append(old.name)
    return gone


NEVER_COMMIT = (".history/", "*-backups/", "fp-info-cache", "*.kicad_prl")


def ignore_kicad_noise(repo: Path, dry: bool) -> None:
    """KiCad's local history (a nested git repository), its backup zips, the footprint cache
    and the per-user .kicad_prl are never committed: lines in .gitignore, and anything of
    the kind already in the index taken out again (the file stays on disk)."""
    ignore = repo / ".gitignore"
    have = ignore.read_text(encoding="utf-8").splitlines() if ignore.is_file() else []
    missing = [line for line in NEVER_COMMIT if line not in have]
    if missing and not dry:
        text = "\n".join([*have, "# KiCad's own working files (KiCadSanity)", *missing]) + "\n"
        ignore.write_text(text, encoding="utf-8")
        print(f"    .gitignore    : added {', '.join(missing)}")
    tracked = git(repo, "ls-files", "--", ".history", "*-backups/*", "fp-info-cache",
                  "*.kicad_prl")  # fmt: skip
    for path in [p for p in tracked.stdout.splitlines() if p]:
        if not dry:
            git(repo, "rm", "-q", "-r", "--cached", "--", path)
        print(f"    untracked     : {path}")


def commit_project(repo: Path, pro: Path, message: str, dry: bool) -> None:
    ignore_kicad_noise(repo, dry)
    if dry:
        return
    git(repo, "add", "-A", "--", str(pro.parent), str(repo / ".gitignore"))
    out = git(repo, "commit", "-q", "-m", message)
    print("    committed" if out.returncode == 0 else f"    not committed: {out.stderr.strip()}")


# -- main ----------------------------------------------------------------------------------


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument(
        "--roots", nargs="*", type=Path, help="folders to search (default: the configured roots)"
    )
    p.add_argument("--only", nargs="*", default=[], help="only projects whose name is one of these")
    p.add_argument("--skip", nargs="*", default=[], help="projects (by name) to leave alone")
    p.add_argument("--branch", default="kicadsanity-tidy")
    p.add_argument(
        "--control-dir",
        type=Path,
        help="where the control outputs go (default: <roots' parent>/kicadsanity-control)",
    )
    p.add_argument("--review", action="store_true", help="only say what each project folder holds")
    p.add_argument("--control", action="store_true", help="only export the control outputs")
    p.add_argument(
        "--compare",
        action="store_true",
        help="only export the outputs again and compare with the control",
    )
    p.add_argument(
        "--prefix-legacy",
        action="store_true",
        help="only give a KiCad 4 schematic's symbol names their library (L R R1 -> L Device:R R1)",
    )
    p.add_argument(
        "--tidy-repo",
        action="store_true",
        help="only leave KiCad's working files out of git (.history, backups, caches, .kicad_prl)"
        " and, with --remove-legacy, remove converted legacy files; --commit commits it",
    )
    p.add_argument(
        "--tidy-libs",
        action="store_true",
        help="only tidy the project's own library tables (legacy .lib -> .kicad_sym, machine "
        "paths -> ${KIPRJMOD})",
    )
    p.add_argument(
        "--dry-run", action="store_true", help="say what would happen; open nothing, write nothing"
    )
    p.add_argument(
        "--commit", action="store_true", help="commit each upgraded project on the branch"
    )
    p.add_argument(
        "--remove-legacy",
        action="store_true",
        help="git rm the .pro / .sch a converted project no longer needs",
    )
    args = p.parse_args(argv)

    from kicadsanity import config, kicadenv

    env = kicadenv.discover()
    cfg = config.load()
    kicad = env.install.exe("kicad")
    roots = args.roots or list(cfg.roots)
    control_root = args.control_dir or (
        Path(roots[0]).parent / "kicadsanity-control" if roots else Path("kicadsanity-control")
    )
    known_libraries = [Path(lib).name for lib in cfg.libraries]
    projects = find_projects(roots)
    if args.only:
        # a name that is a repository's folder means that repository (CTL-Foot holds a
        # project called CTL-Foot, and so do four other repositories); otherwise a project
        wanted = {n.lower() for n in args.only}
        repos = {(repo_of(f.parent) or f.parent).name.lower() for f, _ in projects}
        by_repo = wanted & repos
        by_name = wanted - repos
        projects = [
            (f, k) for f, k in projects
            if (repo_of(f.parent) or f.parent).name.lower() in by_repo or f.stem.lower() in by_name
        ]  # fmt: skip
    if args.skip:
        skipped = {n.lower() for n in args.skip}
        projects = [(f, k) for f, k in projects if f.stem.lower() not in skipped]
    one_step = (args.review or args.control or args.compare or args.tidy_libs
                or args.prefix_legacy or args.tidy_repo)  # fmt: skip
    print(
        f"{len(projects)} project(s) under {len(roots)} root(s)"
        + (" (dry run)" if args.dry_run else "")
    )
    upgraded: list[str] = []
    reviewed: set[Path] = set()
    for pro, kind in projects:
        print(f"\n{pro.stem}  ({pro.parent})  [{'KiCad 5' if kind == 'legacy' else 'KiCad 6+'}]")
        if pro.parent not in reviewed:
            review(pro.parent, known_libraries)
            reviewed.add(pro.parent)
        if args.review:
            continue
        repo = repo_of(pro.parent)
        if repo is None:
            print("    not in a git repository - skipped (the branch rule cannot hold here)")
            continue
        if args.compare:
            compare_control(
                env, pro if kind == "modern" else pro.with_suffix(".kicad_pro"), control_root
            )
            continue
        if args.prefix_legacy:
            prefix_legacy_symbols(pro, env, args.dry_run)
            continue
        if args.tidy_libs:
            if tidy_project_libraries(pro, repo, env, args.remove_legacy, args.dry_run):
                if args.commit:
                    message = f"KiCadSanity: {pro.stem}'s project libraries in the current format"
                    commit_project(repo, pro, message, args.dry_run)
            else:
                print("    libraries     : nothing to tidy")
            continue
        if args.tidy_repo:
            if kind == "modern" and args.remove_legacy:
                gone = remove_legacy(pro, repo, args.dry_run)
                if gone:
                    print(f"    {'would remove' if args.dry_run else 'removed'}: {', '.join(gone)}")
            if args.commit:
                commit_project(repo, pro, "KiCadSanity: KiCad's working files left out of git",
                               args.dry_run)  # fmt: skip
            else:
                ignore_kicad_noise(repo, args.dry_run)
            continue
        control(env, pro, kind, control_root, args.dry_run)
        if args.control:
            continue
        note = on_branch(repo, args.branch, args.dry_run)
        print(f"    {repo.name}: {note}")
        if note.startswith("COULD NOT"):
            continue
        if kind == "legacy":
            if not legacy_in_kicad(pro, kicad, args.dry_run):
                continue
            pro = pro.with_suffix(".kicad_pro")
        changed = modern_upgrade(pro, env, args.dry_run)
        if kind == "legacy":
            changed = True  # KiCad wrote the new files
            tidy_project_libraries(pro, repo, env, args.remove_legacy, args.dry_run)
        if args.remove_legacy and kind == "legacy":
            gone = remove_legacy(pro, repo, args.dry_run)
            if gone:
                print(f"    {'would remove' if args.dry_run else 'removed'}: {', '.join(gone)}")
        if changed and args.commit:
            message = f"KiCadSanity: {pro.stem} upgraded to the current KiCad format"
            commit_project(repo, pro, message, args.dry_run)
        if changed:
            upgraded.append(pro.stem)
    if not one_step:
        print(
            f"\n{len(upgraded)} project(s) upgraded"
            + (f": {', '.join(upgraded)}" if upgraded else "")
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
