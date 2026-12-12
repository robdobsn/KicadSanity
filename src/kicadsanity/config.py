"""Machine-local configuration: where this user's libraries and projects are (PLAN 3.7).

``kicadsanity.local.toml`` holds paths and is never shared. Nothing in it is specific to any
person or organisation: libraries are simply an ordered list.
"""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

LOCAL_FILE = "kicadsanity.local.toml"
SKIP_DIRS = {".git", ".history", ".venv", "node_modules", "__pycache__"}
# a folder called "archive" (any case) holds retired revisions: kept findable on disk, kept
# off the dashboard - add such a project by hand (Settings) if it is wanted after all
ARCHIVE_DIRS = {"archive", "archived", "old"}


def config_dir() -> Path:
    override = os.environ.get("KCS_CONFIG_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        return Path(os.environ["APPDATA"]) / "KiCadSanity"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kicadsanity"


@dataclass
class LocalConfig:
    path: Path
    libraries: list[Path] = field(default_factory=list)  # ordered: search priority
    roots: list[Path] = field(default_factory=list)  # folders scanned for *.kicad_pro
    projects: list[Path] = field(default_factory=list)  # individually added projects
    hidden: list[Path] = field(default_factory=list)  # projects kept off the dashboard
    # folder -> home library: where unique parts of the projects under that folder get
    # promoted to (PLAN D6). The longest matching folder wins.
    homes: dict[Path, Path] = field(default_factory=dict)
    # name -> git URL: part repositories (a vendor's KiCad library on GitHub ...) that are
    # cloned into the cache and searched like a library (PLAN-PARTS PP4)
    sources: dict[str, str] = field(default_factory=dict)
    outputs_keep: int = 20  # recordings of fabrication outputs kept per project (+ pinned)
    # RoHS: is "listed as RoHS" enough, or must the distributor hold a certificate as well
    rohs_certificate_required: bool = True
    # the pick-and-place machine: how many feeders it holds at once - the budget for the
    # standard parts left loaded on it (PLAN-STANDARDS). 0: not said
    pnp_machine: str = ""
    feeder_slots: int = 0
    # the KiCad install to use ('' : the newest found) - its folder, KiCad.app or kicad-cli
    kicad_install: str = ""

    def home_for(self, project_dir: Path) -> Path | None:
        project_dir = project_dir.resolve()
        matches = [f for f in self.homes if f == project_dir or f in project_dir.parents]
        return self.homes[max(matches, key=lambda f: len(f.parts))] if matches else None

    def add(self, kind: str, value: Path) -> bool:
        target: list[Path] = getattr(self, kind)
        value = value.resolve()
        if value in target:
            return False
        target.append(value)
        return True

    def remove(self, kind: str, value: Path) -> bool:
        """Stop looking at a folder or project; nothing on disk is touched."""
        target: list[Path] = getattr(self, kind)
        value = value.resolve()
        before = len(target)
        target[:] = [p for p in target if p.resolve() != value]
        return len(target) != before


SECRETS_FILE = "config.local.toml"  # beside the tool (git-ignored), or in the config folder
_MOUSER_KEY_NAMES = ("mouser-search-api-key", "mouser_search_api_key", "mouser-api-key",
                     "mouser_api_key", "api_key")  # fmt: skip


def _loose_value(text: str, names: tuple[str, ...]) -> str:
    """``name = "value"`` or ``name: value`` - people write such files by hand."""
    for line in text.splitlines():
        name, sep, value = line.partition("=") if "=" in line else line.partition(":")
        if sep and name.strip().strip('"').lower() in names:
            value = value.strip().strip('"').strip("'").strip()
            if value:
                return value
    return ""


def mouser_api_key() -> tuple[str, str]:
    """(the key, where it was found) - ("", "") when there is none. The key is a secret: it
    is handed to the code that asks Mouser and appears nowhere else."""
    env = os.environ.get("KCS_MOUSER_API_KEY", "").strip()
    if env:
        return env, "the environment variable KCS_MOUSER_API_KEY"
    local = config_dir() / LOCAL_FILE
    places = [local, config_dir() / SECRETS_FILE]
    only = os.environ.get("KCS_SECRETS_FILE")  # tests: look here and nowhere else
    places.append(Path(only) if only else Path(__file__).resolve().parents[2] / SECRETS_FILE)
    for place in places:
        try:
            text = place.read_text(encoding="utf-8")
        except OSError:
            continue
        if place == local:  # real TOML: only its [mouser] table counts
            try:
                found = str(tomllib.loads(text).get("mouser", {}).get("api_key", "")).strip()
            except tomllib.TOMLDecodeError:
                found = ""
        else:
            found = _loose_value(text, _MOUSER_KEY_NAMES)
        if found:
            return found, str(place)
    return "", ""


def load(path: Path | None = None) -> LocalConfig:
    path = path or config_dir() / LOCAL_FILE
    return load_text(path.read_text(encoding="utf-8") if path.is_file() else "", path)


def load_text(text: str, path: Path) -> LocalConfig:
    """A configuration from its text (``path``: where it lives or will live)."""
    cfg = LocalConfig(path=path)
    if text.strip():
        data = tomllib.loads(text)
        for kind in ("libraries", "roots", "projects", "hidden"):
            setattr(cfg, kind, [Path(p) for p in data.get(kind, [])])
        cfg.homes = {Path(k).resolve(): Path(v) for k, v in data.get("home", {}).items()}
        cfg.sources = {str(k): str(v) for k, v in data.get("sources", {}).items()}
        cfg.outputs_keep = int(data.get("outputs", {}).get("keep", cfg.outputs_keep))
        cfg.rohs_certificate_required = bool(
            data.get("rohs", {}).get("certificate_required", cfg.rohs_certificate_required)
        )
        pnp = data.get("pnp", {})
        cfg.pnp_machine = str(pnp.get("machine", ""))
        cfg.feeder_slots = max(0, int(pnp.get("feeders", 0) or 0))
        cfg.kicad_install = str(data.get("kicad", {}).get("install", ""))
    return cfg


def save(cfg: LocalConfig) -> None:
    cfg.path.parent.mkdir(parents=True, exist_ok=True)
    cfg.path.write_text(text(cfg), encoding="utf-8")


def text(cfg: LocalConfig) -> str:
    """The configuration file's text (what ``save`` writes)."""

    def quoted(text: str) -> str:  # a TOML basic string
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'

    def block(name: str, items: list[Path], comment: str) -> str:
        lines = "".join(f'    "{p.as_posix()}",\n' for p in items)
        return f"# {comment}\n{name} = [\n{lines}]\n\n"

    return (
        "# KiCadSanity - machine-local configuration. Do not share or commit.\n\n"
        + block("libraries", cfg.libraries, "library folders, in search-priority order")
        + block("roots", cfg.roots, "folders scanned (recursively) for KiCad projects")
        + block("projects", cfg.projects, "individual projects outside the roots")
        + block("hidden", cfg.hidden, "projects kept off the dashboard")
        + "# home library for the projects under a folder: unique parts get promoted there\n"
        + "[home]\n"
        + "".join(f'"{k.as_posix()}" = "{v.as_posix()}"\n' for k, v in cfg.homes.items())
        + "\n# part repositories (git): cloned into the cache and searched like a library\n"
        + "[sources]\n"
        + "".join(f"{quoted(name)} = {quoted(url)}\n" for name, url in cfg.sources.items())
        + "\n# recordings of fabrication outputs kept per project (pinned ones are always kept)\n"
        + f"[outputs]\nkeep = {cfg.outputs_keep}\n"
        + "\n# RoHS: must the distributor hold a certificate, or is 'listed as RoHS' enough\n"
        + f"[rohs]\ncertificate_required = {str(cfg.rohs_certificate_required).lower()}\n"
        + "\n# the pick-and-place machine, and how many feeders it holds at once (0: not said)\n"
        + f"[pnp]\nmachine = {quoted(cfg.pnp_machine)}\nfeeders = {cfg.feeder_slots}\n"
        + "\n# the KiCad to use: its folder, KiCad.app or kicad-cli ('': the newest found)\n"
        + f"[kicad]\ninstall = {quoted(cfg.kicad_install)}\n"
    )


def discover_projects(cfg: LocalConfig) -> list[Path]:
    """Every .kicad_pro under the roots (skipping history/backup folders) plus manual ones."""
    found: dict[Path, None] = {}
    for root in cfg.roots:
        stack = [root]
        while stack:
            folder = stack.pop()
            try:
                entries = sorted(folder.iterdir())
            except OSError:
                continue
            for entry in entries:
                try:
                    is_dir = entry.is_dir()
                except OSError:  # a link Windows cannot follow (a WSL symlink in a build folder)
                    continue
                if is_dir:
                    name = entry.name
                    if (name not in SKIP_DIRS and name.lower() not in ARCHIVE_DIRS
                            and not name.endswith("-backups")):  # fmt: skip
                        stack.append(entry)
                elif entry.suffix == ".kicad_pro":
                    found[entry.resolve()] = None
    for pro in cfg.projects:
        found[pro.resolve()] = None
    hidden = {h.resolve() for h in cfg.hidden}
    return sorted(p for p in found if p not in hidden)
