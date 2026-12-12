"""Scan results kept on disk, used again while nothing they depend on has changed.

A full scan reads every board, asks KiCad for netlists, compares every part with its library -
seconds per board, minutes for all of them, when usually one board or nothing has changed (the user,
2026-10-19). A board's result depends on its own files, the libraries, KiCad's library tables,
KiCadSanity's own settings and this code; a fingerprint of all of those is taken from file
sizes and modification times only (no file is read), and a board whose fingerprint is the same
as when it was last scanned gets that scan's result back.

What counts (``board_inputs``):
- every file in the board's folder and below, but KiCad's working folders (.history, backups)
  and git's own; the git state (HEAD, index, refs), since a result says committed or not;
- every file of every configured library (``libraries_stamp``, once per full scan);
- KiCad's global library tables and path variables;
- KiCadSanity's config, its state (decisions taken), and the board's last RoHS report;
- KiCadSanity's own code and data files - a new version scans afresh;
- the KiCad version, and whether ERC / DRC were asked for.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

SKIP_DIRS = {".git", ".history", "__pycache__", "node_modules"}
VERSION = 1


def _stat_lines(root: Path, skip_dirs=SKIP_DIRS) -> list[str]:
    """'relative path|size|mtime' for every file under ``root`` (sorted), skipping folders that
    do not change a scan."""
    out = []
    if root.is_file():
        st = root.stat()
        return [f"{root.name}|{st.st_size}|{st.st_mtime_ns}"]
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in skip_dirs and not d.endswith("-backups")]
        for name in files:
            path = Path(folder) / name
            try:
                st = path.stat()
            except OSError:
                continue
            out.append(f"{path.relative_to(root).as_posix()}|{st.st_size}|{st.st_mtime_ns}")
    return sorted(out)


def _files(paths: list[Path]) -> list[str]:
    out = []
    for p in paths:
        try:
            st = p.stat()
            out.append(f"{p}|{st.st_size}|{st.st_mtime_ns}")
        except OSError:
            out.append(f"{p}|-")
    return out


def _digest(lines: list[str]) -> str:
    return hashlib.sha1("\n".join(lines).encode("utf-8", "replace")).hexdigest()


def _git_files(folder: Path) -> list[Path]:
    """The git files that say what is committed, on which branch, and how far from origin."""
    for d in (folder, *folder.parents):
        git = d / ".git"
        if git.is_dir():
            refs = [p for p in (git / "refs").rglob("*") if p.is_file()]
            return [git / "HEAD", git / "index", git / "packed-refs", *sorted(refs)]
        if git.is_file():  # a worktree: points elsewhere; HEAD and index are reached there
            return [git]
    return []


def code_stamp() -> str:
    """KiCadSanity's own code and data: a changed tool scans afresh."""
    package = Path(__file__).parent
    return _digest(_stat_lines(package))


def libraries_stamp(libraries: list[Path]) -> str:
    return _digest([f"{root}:{_digest(_stat_lines(Path(root)))}" for root in libraries])


def environment_stamp(env) -> str:
    """KiCad's tables and variables, KiCadSanity's config and state."""
    from . import config, state

    files = [env.config_dir / n for n in ("sym-lib-table", "fp-lib-table", "kicad_common.json")]
    files += [config.config_dir() / n for n in (config.LOCAL_FILE, config.SECRETS_FILE)]
    files += [state._path(), env.install.cli]  # an in-place KiCad update changes kicad-cli
    return _digest([env.install.version, *_files(files)])


def board_inputs(pro: Path, libraries_digest: str, environment_digest: str, rules: bool,
                 detail: bool) -> str:  # fmt: skip
    from . import rohs

    folder = pro.parent
    lines = [f"v{VERSION}", f"rules={rules}", f"detail={detail}", libraries_digest,
             environment_digest, code_stamp(), *_stat_lines(folder),
             *_files(_git_files(folder)), *_files([rohs._report_file(pro)])]  # fmt: skip
    return _digest(lines)


def _home() -> Path:
    from .modelfetch import cache_dir

    return cache_dir().parent / "scans"


def _file(pro: Path) -> Path:
    name = hashlib.sha1(str(pro.resolve()).lower().encode()).hexdigest()[:16]
    return _home() / f"{pro.stem}-{name}.json"


def get(pro: Path, key: str) -> dict | None:
    try:
        kept = json.loads(_file(pro).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return kept.get("result") if kept.get("key") == key else None


def put(pro: Path, key: str, result: dict) -> None:
    file = _file(pro)
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        tmp = file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"key": key, "result": result}), encoding="utf-8")
        os.replace(tmp, file)
    except (OSError, TypeError, ValueError):
        pass  # a cache that cannot be written is only slower


def scan(pro: Path, env, rules: bool, detail: bool, cat=None, stock=None,
         libraries: list[Path] | None = None, libraries_digest: str = "",
         environment_digest: str = "", fresh: bool = False) -> dict:
    """``scan_project``, or its kept result when nothing it depends on has changed."""
    from . import config
    from .scan import scan_project

    pro = Path(pro)
    if libraries_digest == "":
        libraries_digest = libraries_stamp(libraries if libraries is not None
                                           else config.load().libraries)  # fmt: skip
    environment_digest = environment_digest or environment_stamp(env)
    try:
        real = next(pro.glob("*.kicad_pro"), pro) if pro.is_dir() else pro
        key = board_inputs(real, libraries_digest, environment_digest, rules, detail)
    except OSError:
        return scan_project(pro, env, rules, detail, cat, stock)
    if not fresh:
        kept = get(real, key)
        if kept is not None:
            return kept
    result = scan_project(pro, env, rules, detail, cat, stock)
    put(real, key, result)
    return result


def library_key(root: Path, environment_digest: str) -> str:
    return _digest([f"v{VERSION}", environment_digest, code_stamp(),
                    *_stat_lines(Path(root))])  # fmt: skip


def _pickle_file(kind: str, path: Path) -> Path:
    name = hashlib.sha1(str(Path(path).resolve()).lower().encode()).hexdigest()[:16]
    return _home() / kind / f"{Path(path).stem}-{name}.pickle"


def get_pickle(kind: str, path: Path, key: str):
    """A kept catalogue piece (a library's parts, a board's uses) - our own files, written by
    ``put_pickle`` - when ``key`` is still the same."""
    import pickle

    try:
        kept_key, value = pickle.loads(_pickle_file(kind, path).read_bytes())
    except Exception:  # missing, unreadable, from an older version of the classes
        return None
    return value if kept_key == key else None


def put_pickle(kind: str, path: Path, key: str, value) -> None:
    import pickle

    file = _pickle_file(kind, path)
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        tmp = file.with_suffix(".tmp")
        tmp.write_bytes(pickle.dumps((key, value)))
        os.replace(tmp, file)
    except Exception:
        pass


def clear() -> int:
    """Forget every kept scan (``kcs scan --fresh`` / the dashboard's full rescan)."""
    n = 0
    for f in _home().rglob("*") if _home().is_dir() else []:
        if f.is_file() and f.suffix in (".json", ".pickle"):
            f.unlink(missing_ok=True)
            n += 1
    return n
