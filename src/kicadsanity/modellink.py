"""3D models as files in a shared library, linked through the library's path variable.

A library keeps its models in ``<Nick>.3dshapes`` beside ``<Nick>.pretty`` (the footprint
target's name) and its footprints point at them as ``${<VAR>}/<Nick>.3dshapes/<file>``, where
``<VAR>`` is the variable its manifest declares - the same name on every computer, since a board
stores the path as written. Never embedded: an embedded model is copied into every board that
uses the footprint, and makes each of those files big and slow to save (GUIDELINES section 2,
measured 2026-10-27: the plant-growth board was 13.8 MB, 88% of it model data).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import manifest as manifest_mod
from .kicadenv import KiCadEnv

DEFINE_HINT = "kcs libvar <library> --apply defines it"


def safe_name(name: str) -> str:
    return re.sub(r"[^\w.\-+]", "_", name)


@dataclass
class Home:
    """Where a library's model files go, and how footprints name them."""

    root: Path
    variable: str = ""
    folder: Path | None = None
    problem: str = ""  # why models cannot be linked here yet ('' = they can)

    def ref(self, name: str) -> str:
        return f"${{{self.variable}}}/{self.folder.name}/{name}"

    def owns(self, path: Path | None) -> bool:
        """Is ``path`` a model file in this library's model folder?"""
        if path is None or self.folder is None:
            return False
        try:
            return path.resolve().parent == self.folder.resolve()
        except OSError:
            return False


def library_root_of(path: Path) -> Path | None:
    """The library a file is in: the nearest folder above it with a kicad-library.toml."""
    for folder in path.parents:
        if (folder / manifest_mod.FILE).is_file():
            return folder
    return None


def home_for(root: Path, env: KiCadEnv | None, footprint_dir: Path | None = None) -> Home:
    """The model folder and variable of the library at ``root``. ``footprint_dir``: the .pretty
    a footprint is in, for a library whose manifest names no footprint target. Without ``env``
    whether the variable is defined on this computer is not checked."""
    m = manifest_mod.read(root)
    home = Home(root)
    folder = m.model_folder if m is not None else ""
    if not folder and footprint_dir is not None:
        folder = f"{footprint_dir.name.removesuffix('.pretty')}.3dshapes"
    home.folder = root / folder if folder else None
    if m is None or not m.variable:
        home.problem = (f"{root.name}'s manifest (kicad-library.toml) names no path variable "
                        '(variable = "..."): footprints link their models through it')  # fmt: skip
        return home
    home.variable = m.variable
    if home.folder is None:
        home.problem = f"{root.name}'s manifest names no footprint library ([layout] footprints)"
        return home
    if env is None:
        return home
    value = env.variables.values.get(m.variable)
    try:
        here = value is not None and Path(value).resolve() == root.resolve()
    except OSError:
        here = False
    if not here:
        home.problem = (f"KiCad's path variable {m.variable} is "
                        + ("not defined" if value is None else f"set to {value}")
                        + f" on this computer, not to {root} ({DEFINE_HINT})")  # fmt: skip
    return home


@dataclass
class Placer:
    """Puts model files into a library's model folder through a plan's ``files``: the same
    bytes are stored once (under the name they first got, or a file already there), and a
    different model of a name already taken gets ``_2``, ``_3``..."""

    home: Home
    files: dict[Path, bytes]
    _by_hash: dict[str, str] | None = field(default=None, repr=False)

    def _index(self) -> dict[str, str]:
        if self._by_hash is None:
            self._by_hash = {}
            folder = self.home.folder
            for p in sorted(folder.iterdir()) if folder is not None and folder.is_dir() else []:
                if p.is_file():
                    self._by_hash.setdefault(hashlib.sha256(p.read_bytes()).hexdigest(), p.name)
        return self._by_hash

    def put(self, name: str, data: bytes) -> str:
        """The reference to use for ``data`` (wanted under ``name``)."""
        digest = hashlib.sha256(data).hexdigest()
        name = safe_name(name)
        mine = self.home.folder / name
        pending = self.files.get(mine)
        if pending == data or (pending is None and mine.is_file() and mine.read_bytes() == data):
            return self.home.ref(name)  # its own name first, though a copy has another name
        known = self._index().get(digest)
        if known is not None:
            return self.home.ref(known)
        stem, suffix = Path(name).stem, Path(name).suffix
        candidate, n = name, 2
        while True:
            path = self.home.folder / candidate
            taken = path in self.files or path.exists()
            if not taken:
                break
            candidate, n = f"{stem}_{n}{suffix}", n + 1
        self.files[path] = data
        self._index()[digest] = candidate
        return self.home.ref(candidate)
