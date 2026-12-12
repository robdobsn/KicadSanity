"""Library nicknames: the names boards use to reach a library, and where they go wrong
(PLAN-COMPONENTS §6).

KiCad does not allow one nickname twice in one table, so a clash is always a board's own
library table against KiCad's global one. What is checked:

- on a board: its own table gives a nickname another meaning than KiCad's list does
  (P-TBL-02), or has an entry that leads nowhere (P-TBL-01);
- on a library: boards ask for one of its sub-libraries by a name KiCad does not know - the
  folder's own name - while KiCad has it under another (L-NICK-01); a sub-library is known
  under two nicknames (L-NICK-02).

Seen for real (2026-10-02/03): pi-hat's own table says 'Shared' is
old-pcbs/KiCad_Libs/footprints/Shared_library.pretty, mini-board's points it at
/home/someone/...; thermocouple and robot-main have entries for folders that are not there;
six boards ask for 'Shared_Graphics:...' where KiCad has that folder as 'Graphics'.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from .catalogue import Catalogue
from .checks import ERROR, INFO, WARNING, Issue
from .kicadenv import KiCadEnv, LibRow
from .project import Project, split_lib_id


def _uses(project: Project) -> tuple[Counter, Counter]:
    """How many symbols / footprints of the project name each nickname."""
    sym = Counter(split_lib_id(s.lib_id)[0] for s in project.schematic.symbols
                  if not s.is_power) if project.schematic else Counter()  # fmt: skip
    fp = Counter(f.nickname for f in project.board.footprints) if project.board else Counter()
    return sym, fp


def _where(row: LibRow) -> str:
    if row.path is None:
        return f"{row.uri} (an undefined variable: {', '.join(row.missing_vars)})"
    if not row.path.exists():  # as written: another machine's path reads best as it was
        return f"{row.uri} - which is not there"
    return str(row.path)


def project_issues(project: Project, env: KiCadEnv) -> list[Issue]:
    """What is wrong with the board's own library tables."""
    _, tables = env.for_project(project.dir)
    global_tables = env.global_tables()
    sym_uses, fp_uses = _uses(project)
    found: list[Issue] = []
    for kind, rows, global_rows, uses in (
        ("symbol", tables.symbols, global_tables.symbols, sym_uses),
        ("footprint", tables.footprints, global_tables.footprints, fp_uses),
    ):  # fmt: skip
        for nick, row in sorted(rows.items()):
            if row.scope != "project":
                continue
            n = uses.get(nick, 0)
            used = f"{n} {kind}(s) on this board use it" if n else "nothing on this board uses it"
            g = global_rows.get(nick)
            if g is not None:
                same = (g.path is not None and row.path is not None
                        and g.path.resolve() == row.path.resolve())  # fmt: skip
                if same:
                    continue
                found.append(Issue(
                    "P-TBL-02", WARNING if n else INFO, f"{kind} library '{nick}'",
                    f"this board's own library table says '{nick}' is {_where(row)}; KiCad's "
                    f"list says {_where(g)}. On this board the parts named '{nick}:...' come "
                    f"from its own entry, not from the library of that name ({used})",
                    [], {"nickname": nick, "kind": kind, "own": row.uri, "global": g.uri,
                         "users": n},
                ))  # fmt: skip
            elif not row.exists:
                found.append(Issue(
                    "P-TBL-01", ERROR if n else WARNING, f"{kind} library '{nick}'",
                    f"this board's own library table has an entry '{nick}' for "
                    f"{_where(row)} ({used})",
                    [], {"nickname": nick, "kind": kind, "uri": row.uri, "users": n},
                ))  # fmt: skip
    return found


def library_issues(cat: Catalogue, env: KiCadEnv, roots: list[Path]) -> dict[str, list[Issue]]:
    """Per library root: boards asking for a sub-library by a name KiCad does not have, and
    a sub-library known under two nicknames."""
    tables = env.global_tables()
    known = set(tables.symbols) | set(tables.footprints)
    found: dict[str, list[Issue]] = {str(r): [] for r in roots}
    # sub-libraries by folder stem: root, the sub-library, its nicknames
    subs: dict[str, list[tuple[str, str, list[str]]]] = {}
    names: dict[tuple[str, str], set[str]] = {}  # (root, sub-library) -> the names in it
    for e in cat.entities:
        if e.root in found and "/" not in e.sub_library:
            entry = (e.root, e.sub_library, e.nicknames)
            stem = Path(e.sub_library).stem
            if entry not in subs.setdefault(stem, []):
                subs[stem].append(entry)
            names.setdefault((e.root, e.sub_library), set()).add(e.name)
    asked: dict[str, dict[str, set[str]]] = {}  # nickname -> part name -> boards
    for u in cat.uses:
        nick, name = split_lib_id(u.lib_id)
        if nick and nick not in known:
            asked.setdefault(nick, {}).setdefault(name, set()).add(u.project_name)
    for nick, wanted in sorted(asked.items()):
        for root, sub, nicknames in subs.get(nick, []):
            if not nicknames:
                continue  # not registered at all: the register step says so (L-REG-01)
            # only the parts the folder really holds: a name alone proves nothing (EasyEDA
            # calls every board's own library 'Library')
            held = {n: b for n, b in wanted.items() if n in names.get((root, sub), set())}
            if not held:
                continue
            boards = sorted(set().union(*held.values()))
            found[root].append(Issue(
                "L-NICK-01", WARNING, sub,
                f"boards ask for '{nick}:...' ({', '.join(boards)}) - {len(held)} of the "
                f"{len(wanted)} part name(s) they ask for are in this folder - and KiCad knows "
                f"it only as '{', '.join(nicknames)}', so on those boards KiCad does not find "
                "them. Register the folder under its own name (as the restructure does), or "
                "relink the boards",
                [], {"asked_as": nick, "registered_as": nicknames, "boards": boards,
                     "parts": sorted(held)},
            ))  # fmt: skip
    seen: set[tuple[str, str]] = set()
    for entries in subs.values():
        for root, sub, nicknames in entries:
            if len(nicknames) > 1 and (root, sub) not in seen:
                seen.add((root, sub))
                found[root].append(Issue(
                    "L-NICK-02", INFO, sub,
                    f"KiCad knows this sub-library under {len(nicknames)} nicknames "
                    f"({', '.join(nicknames)}): boards made with one do not match boards made "
                    "with the other, and 'Update from library' follows whichever a board has",
                    [], {"nicknames": nicknames},
                ))  # fmt: skip
    return found


def library_nicknames(lib: dict) -> list[tuple[str, str]]:
    """(nickname, what it reaches) for a library block of the scan: e.g. ('Shared',
    'symbols, footprints'), ('Graphics', 'Shared_Graphics.pretty')."""
    reach: dict[str, list[str]] = {}
    for s in lib.get("sub_libraries", []):
        for nick in s.get("nicknames", []):
            reach.setdefault(nick, []).append(s)
    out = []
    for nick, subs in sorted(reach.items(), key=lambda x: (-len(x[1]), x[0])):
        stems = {Path(s["name"]).stem for s in subs}
        if stems == {nick}:  # its own name: say what kinds
            what = ", ".join(sorted({"symbols" if s["kind"] == "symbols" else "footprints"
                                     for s in subs}))  # fmt: skip
        else:
            what = ", ".join(sorted(s["name"] for s in subs))
        out.append((nick, what))
    return out
