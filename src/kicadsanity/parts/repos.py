"""Source: part repositories - a vendor's (or anybody's) KiCad library in a git repository.

The user adds them by URL as they find them (PLAN-PARTS PP4); each is cloned shallowly into the
cache, searched like a library, and updated on request. Nothing in a clone is ever executed,
and nothing is copied from it except through the intake and its checks:

    add(url)          clone into the cache, remember it in the local configuration
    update(name)      fast-forward to what the remote has now
    remove(name)      forget it and delete the clone
    files(...)        its symbol libraries, for ``search``
    bundle(...)       ONE symbol + the footprint it names + that footprint's 3D model, laid out
                      as a folder with a ``kcs-source.json`` - what ``intake.look`` takes
"""

from __future__ import annotations

import json
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .. import config, sexpr
from ..modelfetch import cache_dir
from .lcsc import SOURCE_FILE

TIER = "part repositories"
_URL = re.compile(r"^(https://|git@|ssh://)[\w.@:/~+-]+$")
_LICENCES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "LICENCE.md", "COPYING")


class RepoError(RuntimeError):
    pass


@dataclass
class Repo:
    name: str
    url: str
    path: Path
    present: bool
    commit: str = ""
    updated: str = ""
    symbol_files: int = 0
    footprints: int = 0
    licence: str = ""


def _home() -> Path:
    return cache_dir().parent / "sources" / "git"


def _git(*args: str, cwd: Path | None = None, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        # longpaths: vendor repositories nest deeply, and Windows stops at 260 characters
        ["git", "-c", "core.symlinks=false", "-c", "core.longpaths=true",
         "-c", "protocol.file.allow=user", *args],
        cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout,
    )  # fmt: skip


def _slug(text: str) -> str:
    return re.sub(r"[^\w.-]+", "-", text).strip("-.") or "repo"


def name_for(url: str) -> str:
    if Path(url).is_dir():
        return _slug(Path(url).name)
    tail = url.rstrip("/").removesuffix(".git").replace(":", "/").split("/")
    return _slug("-".join(tail[-2:]) if len(tail) >= 2 else tail[-1])


def _licence(path: Path) -> str:
    for name in _LICENCES:
        file = path / name
        if file.is_file():
            head = file.read_text(encoding="utf-8", errors="replace").strip().splitlines()[:3]
            return " ".join(" ".join(head).split())[:160]
    return ""


def _walk(path: Path, pattern: str) -> list[Path]:
    return sorted(p for p in path.rglob(pattern) if ".git" not in p.parts)


def describe(name: str, url: str) -> Repo:
    path = _home() / _slug(name)
    repo = Repo(name, url, path, (path / ".git").is_dir())
    if repo.present:
        log = _git("log", "-1", "--format=%h|%cs", cwd=path).stdout.strip()
        repo.commit, _, repo.updated = log.partition("|")
        repo.symbol_files = len(_walk(path, "*.kicad_sym"))
        repo.footprints = len(_walk(path, "*.kicad_mod"))
        repo.licence = _licence(path)
    return repo


def listing(cfg: config.LocalConfig | None = None) -> list[Repo]:
    cfg = cfg or config.load()
    return [describe(name, url) for name, url in cfg.sources.items()]


def add(url: str, name: str = "", allow_local: bool = False) -> Repo:
    """Clone ``url`` and remember it. ``allow_local``: a folder path as URL (tests)."""
    url = url.strip()
    if not (_URL.match(url) or (allow_local and Path(url).is_dir())):
        raise RepoError("a git URL starts with https://, git@ or ssh://")
    cfg = config.load()
    name = _slug(name or name_for(url))
    if name in cfg.sources:
        raise RepoError(f"a repository called '{name}' is already there")
    path = _home() / name
    _delete(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    done = _git("clone", "--depth", "1", "--no-tags", "--single-branch", url, str(path))
    if done.returncode != 0:
        _delete(path)
        tail = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["git clone failed"]
        raise RepoError(f"could not clone {url}: {tail[0]}")
    repo = describe(name, url)
    if not (repo.symbol_files or repo.footprints):
        _delete(path)
        raise RepoError("there are no KiCad symbols or footprints in that repository")
    cfg.sources[name] = url
    config.save(cfg)
    return repo


def update(name: str) -> Repo:
    cfg = config.load()
    if name not in cfg.sources:
        raise RepoError(f"no repository called '{name}'")
    path = _home() / _slug(name)
    if not (path / ".git").is_dir():  # the cache was cleared: clone it again
        url = cfg.sources.pop(name)
        config.save(cfg)
        return add(url, name, allow_local=Path(url).is_dir())
    # the clone is a read-only cache, one commit deep: take what the remote has now
    # (a shallow history cannot be fast-forwarded - the new tip has no parent here)
    for step in (("fetch", "--depth", "1", "origin"), ("reset", "--hard", "FETCH_HEAD")):
        done = _git(*step, cwd=path)
        if done.returncode != 0:
            tail = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["git failed"]
            raise RepoError(f"could not update {name}: {tail[0]}")
    return describe(name, cfg.sources[name])


def _delete(path: Path) -> None:
    def writable(func, target, _):  # git marks pack files read-only on Windows
        Path(target).chmod(stat.S_IWRITE)
        func(target)

    if path.is_dir() and _home() in path.resolve().parents:
        shutil.rmtree(path, onexc=writable)


def remove(name: str) -> None:
    cfg = config.load()
    if cfg.sources.pop(name, None) is None:
        raise RepoError(f"no repository called '{name}'")
    config.save(cfg)
    _delete(_home() / _slug(name))


def files(cfg: config.LocalConfig | None = None) -> dict[Path, tuple[str, str]]:
    """symbol library file -> (tier, "<repository>/<library>") for ``search.search_local``."""
    found: dict[Path, tuple[str, str]] = {}
    for repo in listing(cfg):
        if repo.present:
            for path in _walk(repo.path, "*.kicad_sym"):
                found[path] = (TIER, f"{repo.name}/{path.stem}")
    return found


def bundle(repo_name: str, library: str, symbol_name: str) -> Path:
    """A folder for ``intake.look`` holding one symbol (with the parents it derives from), the
    footprint it names and that footprint's STEP model - each found anywhere in the clone."""
    repo = next((r for r in listing() if r.name == repo_name and r.present), None)
    if repo is None:
        raise RepoError(f"repository '{repo_name}' is not there (any more)")
    source = next((p for p in _walk(repo.path, "*.kicad_sym") if p.stem == library), None)
    if source is None:
        raise RepoError(f"'{library}' is no longer in {repo_name}")
    doc = sexpr.load(source)
    by_name = {s.arg(0): s for s in doc.root.find_all("symbol")}
    wanted, name = [], symbol_name
    while name in by_name and by_name[name] not in wanted:
        wanted.insert(0, by_name[name])
        parent = by_name[name].find("extends")
        name = parent.arg(0) if parent is not None else None
    if not wanted:
        raise RepoError(f"symbol '{symbol_name}' is no longer in {library}")

    folder = cache_dir().parent / "sources" / "picked" / _slug(f"{repo_name}-{symbol_name}")
    _delete_picked(folder)
    folder.mkdir(parents=True)
    for other in [s for s in doc.root.find_all("symbol") if s not in wanted]:
        doc.root.remove(other)
    sexpr.save(doc, folder / f"{_slug(symbol_name)}.kicad_sym")

    notes = []
    fp_name = (wanted[-1].prop("Footprint") or wanted[0].prop("Footprint") or "").split(":")[-1]
    footprint = next((p for p in _walk(repo.path, "*.kicad_mod") if p.stem == fp_name), None)
    if fp_name and footprint is None:
        notes.append(f"the symbol names footprint '{fp_name}', which is not in the repository "
                     "(a KiCad stock footprint, probably)")  # fmt: skip
    if footprint is not None:
        shutil.copy2(footprint, folder / footprint.name)
        refs = [m.arg(0) or "" for m in sexpr.load(footprint).root.find_all("model")]
        stems = {Path(r.replace("\\", "/")).stem.lower() for r in refs}
        model = next((p for p in _walk(repo.path, "*") if p.suffix.lower() in (".step", ".stp")
                      and p.stem.lower() in stems), None)  # fmt: skip
        if model is not None:
            shutil.copy2(model, folder / model.name)
        elif refs:
            notes.append("the footprint's 3D model is not in the repository as a STEP file")
    (folder / SOURCE_FILE).write_text(
        json.dumps({
            "vendor": f"repository {repo.name}",
            "origin": f"{repo.url} @ {repo.commit}",
            "licence": repo.licence or "no licence file in the repository",
            "meta": {},
            "notes": notes,
        }),
        encoding="utf-8",
    )  # fmt: skip
    return folder


def _delete_picked(folder: Path) -> None:
    if folder.is_dir() and (cache_dir().parent / "sources" / "picked") in folder.resolve().parents:
        shutil.rmtree(folder)
