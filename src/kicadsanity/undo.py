"""Undo for everything KiCadSanity writes.

Before ``fixes.apply`` changes, creates or deletes a file, a copy of what was there goes into
the cache (``cache/undo/<stamp>/``) with a note of what the change was. ``undo_last()`` puts
the most recent change back - and then the one before it becomes the most recent.

This is what lets changes build on each other without a commit in between (it replaced the
rule that every file had to be committed and unmodified before it could be written). Git stays
what it should be: the user's record of good states, used when THEY choose.

An undo is refused for a file that something else has changed since (KiCad, an editor): the
copy would wipe that out. Then git, or KiCad's own history, is the way back.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .modelfetch import cache_dir

KEEP = 40  # changes


@dataclass
class Change:
    folder: Path
    label: str
    when: str
    # {"path", "existed", "after", "was"?}  (after = sha256 of what was written; was = where
    # the file was before a move that is part of the same change - the copy goes back there)
    files: list[dict]
    moves: list[dict] = field(default_factory=list)  # {"from", "to"}, in the order made


def _home() -> Path:
    return cache_dir().parent / "undo"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def begin(
    label: str,
    paths: list[Path],
    moves: list[tuple[Path, Path]] = (),
    was_at: dict[Path, Path] | None = None,
) -> Path:
    """Copy what is there now. Call before writing; then ``finish`` once the files are written.

    ``moves``: files or folders this change moves (from, to), in order. ``was_at``: for a file
    that is also moved, path after the change -> where it is now (what is copied)."""
    was_at = was_at or {}
    home = _home()
    home.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder = home / stamp
    folder.mkdir()
    files = []
    for index, path in enumerate(dict.fromkeys(paths)):
        source = was_at.get(path, path)
        existed = source.is_file()
        if existed:
            shutil.copy2(source, folder / f"{index}.bak")
        entry = {"path": str(path), "existed": existed, "after": ""}
        if source != path:
            entry["was"] = str(source)
        files.append(entry)
    manifest = {"label": label, "when": datetime.now().strftime("%Y-%m-%d %H:%M"), "files": files,
                "moves": [{"from": str(a), "to": str(b)} for a, b in moves]}  # fmt: skip
    (folder / "change.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return folder


def finish(folder: Path) -> None:
    manifest = json.loads((folder / "change.json").read_text(encoding="utf-8"))
    for entry in manifest["files"]:
        entry["after"] = _sha(Path(entry["path"]))
    (folder / "change.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    for old in sorted(p for p in _home().iterdir() if p.is_dir())[:-KEEP]:
        shutil.rmtree(old, ignore_errors=True)


def history() -> list[Change]:
    """Newest first."""
    found = []
    home = _home()
    for folder in sorted((p for p in home.iterdir() if p.is_dir()), reverse=True) if (
        home.is_dir()
    ) else []:  # fmt: skip
        try:
            data = json.loads((folder / "change.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        found.append(
            Change(folder, data["label"], data["when"], data["files"], data.get("moves", []))
        )
    return found


def moved_by(path: Path, moves: list[tuple[Path, Path]]) -> Path:
    """Where ``path`` is after ``moves`` (a moved folder takes what is in it along)."""
    for src, dst in moves:
        if path == src:
            path = dst
        elif src in path.parents:
            path = dst / path.relative_to(src)
    return path


def move(src: Path, dst: Path) -> None:
    """Move a file or folder; a change of case only (Windows: same name) goes via a step."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and src.resolve() == dst.resolve():
        step = src.with_name(src.name + ".kcs-move")
        src.rename(step)
        src = step
    shutil.move(str(src), str(dst))


def _locks(path: Path) -> list[Path]:
    """KiCad's lock files for ``path``: the file's own, or any inside a folder."""
    if path.is_dir():
        return list(path.rglob("~*.lck"))
    lock = path.with_name(f"~{path.name}.lck")
    return [lock] if lock.exists() else []


def undo_last() -> tuple[Change | None, list[str]]:
    """(the change that was undone, problems). With problems, nothing was touched."""
    changes = history()
    if not changes:
        return None, ["there is nothing to undo"]
    change = changes[0]
    problems = []
    for entry in change.files:
        path = Path(entry["path"])
        if _locks(path):
            problems.append(f"{path.name} is open in KiCad - close it first")
        elif entry["after"] and _sha(path) != entry["after"]:
            problems.append(
                f"{path.name} has been changed since (by KiCad or by hand): putting the old "
                "copy back would lose that - use git or KiCad's history"
            )
    for i, m in enumerate(change.moves):
        # where these are NOW: a later move of the folder they are in took them along
        later = [(Path(x["from"]), Path(x["to"])) for x in change.moves[i + 1 :]]
        src, dst = moved_by(Path(m["from"]), later), moved_by(Path(m["to"]), later)
        if not dst.exists():
            problems.append(f"{dst} is no longer there (moved or deleted since)")
        elif src.exists() and src.resolve() != dst.resolve():  # (a change of case only: fine)
            problems.append(f"something new is at {src} now: it would be overwritten")
        elif any(_locks(dst)):
            problems.append(f"{dst.name} is open in KiCad - close it first")
    if problems:
        return change, problems
    for m in reversed(change.moves):
        move(Path(m["to"]), Path(m["from"]))
    for index, entry in enumerate(change.files):
        path = Path(entry.get("was", entry["path"]))
        if entry["existed"]:
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(change.folder / f"{index}.bak", path)
        elif path.is_file():
            path.unlink()
            if path.parent.is_dir() and not any(path.parent.iterdir()):
                path.parent.rmdir()
    shutil.rmtree(change.folder, ignore_errors=True)
    return change, []
