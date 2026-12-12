"""Findings a person has judged acceptable, with a note saying why.

A waiver lives with the thing it is about, in git: a library's in ``kicad-library.toml``, a
project's in ``kicadsanity.toml``, both under ``[waived]`` as ``"CHECK target" = "why"``
(target ``*`` = every target of that check). A waived finding stays visible - it is still
true - but counts as a note, not a warning or error, so a library's Issues tab can read zero
or explained (PLAN.md stage 1, the user 2026-10-17). Nothing here writes anything: ``plan``
returns a plan for ``fixes.apply``.
"""

from __future__ import annotations

from pathlib import Path

from . import manifest as manifest_mod
from . import standards
from .checks import INFO, Issue
from .fixes import Action, FixPlan

TABLE = "waived"
WILDCARD = "*"


def key(check: str, target: str) -> str:
    return f"{check} {target}"


def read(folder: Path) -> dict[str, str]:
    """The waivers of a library (its manifest) or a project (its notes file)."""
    folder = Path(folder)
    if (folder / manifest_mod.FILE).is_file():
        m = manifest_mod.read(folder)
        return dict(m.waived) if m is not None else {}
    table = standards.project_notes(folder).get(TABLE, {})
    return {str(k): str(v) for k, v in table.items()} if isinstance(table, dict) else {}


def apply(issues: list[Issue], waived: dict[str, str]) -> int:
    """Turn the waived findings among ``issues`` into notes, in place. Returns how many.
    Safe to call again on the same list."""
    if not waived:
        return 0
    n = 0
    for i in issues:
        if i.evidence.get("waived"):
            continue
        note = waived.get(key(i.check, i.target))
        if note is None:
            note = waived.get(key(i.check, WILDCARD))
        if note is None:
            continue
        i.evidence["waived"] = note
        i.evidence["was"] = i.severity
        i.severity = INFO
        i.message = f"waived - {note} - {i.message}"
        n += 1
    return n


def plan(folder: Path, check: str, target: str, note: str = "", lift: bool = False) -> FixPlan:
    """Add (or lift) one waiver in the folder's own file. Writes nothing."""
    folder = Path(folder)
    k = key(check, target)
    plan = FixPlan(project=folder.name)
    if (folder / manifest_mod.FILE).is_file():
        path = folder / manifest_mod.FILE
        m = manifest_mod.read(folder) or manifest_mod.Manifest()
        before = path.read_text(encoding="utf-8")
        if lift:
            m.waived.pop(k, None)
        else:
            m.waived[k] = note
        after = manifest_mod.text(m)
    else:
        path = folder / standards.PROJECT_FILE
        before = path.read_text(encoding="utf-8") if path.is_file() else ""
        notes = standards.project_notes(folder)
        table = dict(notes.get(TABLE, {}))
        if lift:
            table.pop(k, None)
        else:
            table[k] = note
        if table:
            notes[TABLE] = table
        else:
            notes.pop(TABLE, None)
        after = standards.notes_text(notes) if notes else ""
    if after == before:
        return plan
    if not after:
        plan.deletes.append(path)
    else:
        plan.edits[path] = (before, after)
    what = f"waiver lifted: {k} counts again" if lift else f"waived: {note or '(no note)'}"
    plan.actions.append(Action("F-WAIVE", k, what))
    return plan
