"""The KiCad environment on this machine: installs, config, path variables, library tables.

Read-only. Mirrors how KiCad itself resolves ``Nickname:Item`` references and 3D model
paths so KiCadSanity can say whether each one would resolve inside KiCad.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import sexpr

MIN_MAJOR = 10
_VAR = re.compile(r"\$\{([^}]+)\}|\$\(([^)]+)\)")
_VERSIONED_VAR = re.compile(r"^KICAD\d+_(.+)$")
EMBED_SCHEME = "kicad-embed://"
LEGACY_VARS = {
    "KISYS3DMOD": "3DMODEL_DIR",
    "KISYSMOD": "FOOTPRINT_DIR",
    "KICAD_SYMBOL_DIR": "SYMBOL_DIR",
    "KICAD_PTEMPLATES": "TEMPLATE_DIR",
}
_STOCK_MODEL_REF = re.compile(r"^\$[{(](KICAD\d+_3DMODEL_DIR|KISYS3DMOD)[})]")
MODEL_FALLBACK_SUFFIXES = (".step", ".stp", ".STEP", ".STP", ".stpz", ".wrl")


# -- installs -----------------------------------------------------------------------


@dataclass(frozen=True)
class KiCadInstall:
    version: str  # "10.0" - the major.minor KiCad keeps its settings under
    root: Path
    # where the programs and the shared data are, when not root/bin and root/share/kicad
    # (macOS keeps them inside KiCad.app, a Linux package under /usr)
    bin_dir: Path | None = None
    share_dir: Path | None = None
    python_exe: Path | None = None

    @property
    def major(self) -> int:
        return int(self.version.split(".")[0])

    @property
    def bin(self) -> Path:
        return self.bin_dir or self.root / "bin"

    @property
    def share(self) -> Path:
        return self.share_dir or self.root / "share" / "kicad"

    def exe(self, name: str) -> Path:
        return self.bin / (name + (".exe" if sys.platform == "win32" else ""))

    @property
    def cli(self) -> Path:
        return self.exe("kicad-cli")

    @property
    def python(self) -> Path:
        """KiCad's bundled Python (has ``pcbnew``); used by the pcbnew worker."""
        return self.python_exe or self.exe("python")


def _install_parents() -> list[Path]:
    if sys.platform == "win32":
        roots = [os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432")]
        return [Path(r) / "KiCad" for r in dict.fromkeys(roots) if r]
    if sys.platform == "darwin":
        return [Path("/Applications/KiCad")]
    return []


_BUILD_VERSIONS: dict[tuple[str, int], str] = {}


def build_version(install: KiCadInstall) -> str:
    """The exact KiCad release, "10.0.8" ('' when kicad-cli cannot say). The install folder
    only says "10.0", and an in-place update from 10.0.7 to 10.0.8 keeps that folder - while
    ERC, DRC and the exported files can differ between the two. Asked once per kicad-cli."""
    import subprocess

    try:
        key = (str(install.cli), install.cli.stat().st_mtime_ns)
    except OSError:
        return ""
    if key not in _BUILD_VERSIONS:
        try:
            done = subprocess.run([str(install.cli), "version"], capture_output=True,
                                  text=True, timeout=60)  # fmt: skip
            m = re.search(r"\d+\.\d+(\.\d+)?", done.stdout or "")
            _BUILD_VERSIONS[key] = m.group(0) if m else ""
        except (OSError, subprocess.TimeoutExpired):
            _BUILD_VERSIONS[key] = ""
    return _BUILD_VERSIONS[key]


def install_at(path: Path) -> KiCadInstall | None:
    """The KiCad install at ``path``: its folder (``C:/Program Files/KiCad/10.0``), its
    ``bin`` folder, ``KiCad.app`` on macOS, ``/usr`` for a Linux package, or kicad-cli itself.
    None when there is no kicad-cli there."""
    exe = "kicad-cli" + (".exe" if sys.platform == "win32" else "")
    path = Path(path).expanduser()
    if path.is_file():
        path = path.parent
    if (path / exe).is_file() and path.name in ("bin", "MacOS"):
        path = path.parent
    bin_dir = share_dir = python_exe = None
    if (path / "Contents" / "MacOS" / exe).is_file():  # KiCad.app
        bin_dir, share_dir = path / "Contents" / "MacOS", path / "Contents" / "SharedSupport"
        python_exe = (path / "Contents" / "Frameworks" / "Python.framework" / "Versions"
                      / "Current" / "bin" / "python3")  # fmt: skip
    elif (path / "KiCad.app").is_dir():
        return install_at(path / "KiCad.app")
    elif (path / "bin" / exe).is_file():
        if not (path / "share" / "kicad").is_dir() and Path("/usr/share/kicad").is_dir():
            share_dir = Path("/usr/share/kicad")
        if not (path / "bin" / ("python.exe" if sys.platform == "win32" else "python")).is_file():
            python_exe = path / "bin" / "python3"  # a Linux package uses the system Python
    else:
        return None
    version = path.name if re.fullmatch(r"\d+\.\d+", path.name) else ""
    install = KiCadInstall(version or f"{MIN_MAJOR}.0", path, bin_dir, share_dir, python_exe)
    if not version:  # the folder does not say: ask kicad-cli
        found = re.match(r"\d+\.\d+", build_version(install))
        if found:
            install = KiCadInstall(found.group(0), path, bin_dir, share_dir, python_exe)
    return install


def find_installs() -> list[KiCadInstall]:
    """KiCad installs found on this machine, newest first."""
    found: list[KiCadInstall] = []
    for parent in _install_parents():
        if not parent.is_dir():
            continue
        if sys.platform == "darwin":
            if (install := install_at(parent)) is not None:
                found.append(install)
            continue
        for d in parent.iterdir():
            if re.fullmatch(r"\d+\.\d+", d.name) and (d / "bin").is_dir():
                found.append(KiCadInstall(d.name, d))
    if not found and sys.platform.startswith("linux"):
        if (install := install_at(Path("/usr"))) is not None:
            found.append(install)
    return sorted(found, key=lambda i: [int(x) for x in i.version.split(".")], reverse=True)


def chosen_install() -> tuple[KiCadInstall | None, str]:
    """The KiCad KiCadSanity uses, and why that one: the environment variable ``KCS_KICAD``,
    else ``[kicad] install`` in the settings, else the newest KiCad 10+ found. With several
    installs, naming one keeps results the same when another is added."""
    from . import config

    named, where = os.environ.get("KCS_KICAD", "").strip(), "the environment variable KCS_KICAD"
    if not named:
        try:
            named, where = config.load().kicad_install, "[kicad] install in the settings"
        except (OSError, ValueError):
            named = ""
    if named:
        install = install_at(Path(named))
        if install is None:
            return None, f"{where} names {named}, which holds no kicad-cli"
        return install, f"named by {where}"
    candidates = [i for i in find_installs() if i.major >= MIN_MAJOR]
    if not candidates:
        return None, f"no KiCad {MIN_MAJOR}+ installation found"
    many = f" (of {len(candidates)} found)" if len(candidates) > 1 else ""
    return candidates[0], f"the newest KiCad {MIN_MAJOR}+ found{many}"


def user_config_dir(version: str) -> Path:
    override = os.environ.get("KICAD_CONFIG_HOME")
    if override:
        return Path(override) / version
    if sys.platform == "win32":
        base = Path(os.environ["APPDATA"]) / "kicad"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Preferences" / "kicad"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kicad"
    return base / version


# -- path variables -----------------------------------------------------------------


def builtin_vars(install: KiCadInstall) -> dict[str, str]:
    n = install.major
    share = install.share
    docs = Path.home() / "Documents" / "KiCad" / install.version
    return {
        f"KICAD{n}_SYMBOL_DIR": str(share / "symbols"),
        f"KICAD{n}_FOOTPRINT_DIR": str(share / "footprints"),
        f"KICAD{n}_3DMODEL_DIR": str(share / "3dmodels"),
        f"KICAD{n}_TEMPLATE_DIR": str(share / "template"),
        f"KICAD{n}_DESIGN_BLOCK_DIR": str(share / "blocks"),
        f"KICAD{n}_3RD_PARTY": str(docs / "3rdparty"),
    }


def user_vars(config_dir: Path) -> dict[str, str]:
    common = config_dir / "kicad_common.json"
    try:
        data = json.loads(common.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    found = (data.get("environment") or {}).get("vars") or {}
    return {str(k): str(v) for k, v in found.items()}


@dataclass
class PathVars:
    """Variables in KiCad's precedence: OS environment > user config > built-in defaults."""

    values: dict[str, str]
    sources: dict[str, str] = field(
        default_factory=dict
    )  # name -> "builtin"|"user"|"env"|"project"

    def lookup(self, name: str) -> str | None:
        if name in self.values:
            return self.values[name]
        if name in LEGACY_VARS:  # KiCad 5-era names, still honoured by KiCad as aliases
            name = "KICAD0_" + LEGACY_VARS[name]
        # KiCad accepts older versioned names (KICAD6_3DMODEL_DIR ...) as aliases
        m = _VERSIONED_VAR.match(name)
        if m:
            for key, value in self.values.items():
                km = _VERSIONED_VAR.match(key)
                if km and km.group(1) == m.group(1) and self.sources.get(key) == "builtin":
                    return value
        return None

    def expand(self, text: str) -> tuple[str, list[str]]:
        """Expand ``${VAR}`` / ``$(VAR)``. Returns the text and any undefined variable names."""
        missing: list[str] = []

        def repl(m: re.Match[str]) -> str:
            name = m.group(1) or m.group(2)
            value = self.lookup(name)
            if value is None:
                missing.append(name)
                return m.group(0)
            return value

        for _ in range(5):  # variables may reference other variables
            new = _VAR.sub(repl, text)
            if new == text:
                break
            text = new
        return text, missing

    def with_project(self, project_dir: Path) -> PathVars:
        values = dict(self.values)
        sources = dict(self.sources)
        values["KIPRJMOD"] = str(project_dir)
        sources["KIPRJMOD"] = "project"
        return PathVars(values, sources)


def load_path_vars(install: KiCadInstall, config_dir: Path) -> PathVars:
    values: dict[str, str] = {}
    sources: dict[str, str] = {}
    for layer, found in (("builtin", builtin_vars(install)), ("user", user_vars(config_dir))):
        for k, v in found.items():
            values[k] = v
            sources[k] = layer
    for k in list(values):
        if k in os.environ:
            values[k] = os.environ[k]
            sources[k] = "env"
    return PathVars(values, sources)


# -- library tables -----------------------------------------------------------------


@dataclass(frozen=True)
class LibRow:
    nickname: str
    type: str
    uri: str
    path: Path | None  # resolved location; None if a variable was undefined
    table: Path  # the table file this row came from
    scope: str  # "global" | "project"
    disabled: bool = False
    missing_vars: tuple[str, ...] = ()

    @property
    def exists(self) -> bool:
        return self.path is not None and self.path.exists()

    @property
    def is_stock(self) -> bool:
        return (
            "KICAD" in self.uri
            and re.search(r"\$\{KICAD\d+_(SYMBOL|FOOTPRINT)_DIR\}", self.uri) is not None
        )


def load_lib_table(
    path: Path, variables: PathVars, scope: str, _seen: set[Path] | None = None
) -> list[LibRow]:
    """Rows of a sym-lib-table / fp-lib-table, following chained ``(type "Table")`` rows."""
    seen = _seen if _seen is not None else set()
    try:
        real = path.resolve()
    except OSError:
        return []
    if real in seen or not path.is_file():
        return []
    seen.add(real)
    try:
        root = sexpr.load(path).root
    except (sexpr.SexprError, OSError, UnicodeDecodeError):
        return []
    rows: list[LibRow] = []
    for lib in root.find_all("lib"):
        name = lib.get("name") or ""
        kind = lib.get("type") or ""
        uri = lib.get("uri") or ""
        expanded, missing = variables.expand(uri)
        resolved = None if missing else Path(expanded)
        if kind == "Table":
            if resolved is not None:
                rows.extend(load_lib_table(resolved, variables, scope, seen))
            continue
        rows.append(
            LibRow(
                nickname=name,
                type=kind,
                uri=uri,
                path=resolved,
                table=path,
                scope=scope,
                disabled=lib.find("disabled") is not None,
                missing_vars=tuple(missing),
            )
        )
    return rows


@dataclass
class LibTables:
    symbols: dict[str, LibRow]
    footprints: dict[str, LibRow]
    shadowed: list[LibRow] = field(default_factory=list)  # global rows hidden by a project row


def load_lib_tables(
    config_dir: Path, variables: PathVars, project_dir: Path | None = None
) -> LibTables:
    """Global tables, overlaid by the project's own tables (project rows win, as in KiCad)."""
    tables = LibTables({}, {})
    for filename, target in (
        ("sym-lib-table", tables.symbols),
        ("fp-lib-table", tables.footprints),
    ):
        for row in load_lib_table(config_dir / filename, variables, "global"):
            target.setdefault(row.nickname, row)
        if project_dir is not None:
            for row in load_lib_table(project_dir / filename, variables, "project"):
                if row.nickname in target:
                    tables.shadowed.append(target[row.nickname])
                target[row.nickname] = row
    return tables


# -- 3D models ----------------------------------------------------------------------


@dataclass(frozen=True)
class ModelRef:
    ref: str
    kind: str  # "library" | "stock" | "embedded" | "external" | "missing"
    path: Path | None = None
    detail: str = ""

    @property
    def variable(self) -> str:
        """The path variable the reference starts with ('' for none)."""
        m = _LEADING_VAR.match(self.ref)
        return (m.group(1) or m.group(2)) if m else ""


_LEADING_VAR = re.compile(r"^\$\{([^}]+)\}|^\$\(([^)]+)\)")


def resolve_model(
    ref: str, variables: PathVars, project_dir: Path | None, embedded_names: set[str]
) -> ModelRef:
    """Classify a footprint ``(model "...")`` reference (PLAN 3.4).

    ``library``: a file reached through a path variable of this machine (a shared library's
    ``${SHARED_LIB}/Shared.3dshapes/X.step``) - the form models should take (GUIDELINES
    section 2). ``stock``: KiCad's own models. ``embedded``: data inside the file - works, but
    makes every file that carries it big and slow to save. ``external``: a file reached any
    other way (``${KIPRJMOD}``, an absolute or relative path) - works on this machine only."""
    if ref.startswith(EMBED_SCHEME):
        name = ref[len(EMBED_SCHEME) :]
        if name in embedded_names:
            return ModelRef(ref, "embedded")
        return ModelRef(ref, "missing", detail=f"no embedded file named {name!r}")
    expanded, missing = variables.expand(ref)
    if missing:
        return ModelRef(ref, "missing", detail="undefined variable " + ", ".join(missing))
    path = Path(expanded)
    if not path.is_absolute() and project_dir is not None:
        path = project_dir / path
    detail = ""
    if not path.is_file():
        # KiCad no longer ships .wrl models and falls back to the same-named STEP file
        for suffix in MODEL_FALLBACK_SUFFIXES:
            alt = path.with_suffix(suffix)
            if alt != path and alt.is_file():
                path, detail = alt, f"found as {suffix}"
                break
        else:
            return ModelRef(ref, "missing", path, "file not found")
    if _STOCK_MODEL_REF.match(ref) is not None:
        return ModelRef(ref, "stock", path, detail)
    lead = _LEADING_VAR.match(ref)
    name = (lead.group(1) or lead.group(2)) if lead else ""
    if name and variables.sources.get(name) in ("user", "env", "builtin"):
        return ModelRef(ref, "library", path, detail)
    return ModelRef(ref, "external", path, detail)


# -- bundle -------------------------------------------------------------------------


@dataclass
class KiCadEnv:
    install: KiCadInstall
    config_dir: Path
    variables: PathVars
    _global_tables: LibTables | None = field(default=None, repr=False)

    def for_project(self, project_dir: Path) -> tuple[PathVars, LibTables]:
        variables = self.variables.with_project(project_dir)
        return variables, load_lib_tables(self.config_dir, variables, project_dir)

    def global_tables(self) -> LibTables:
        if self._global_tables is None:
            self._global_tables = load_lib_tables(self.config_dir, self.variables)
        return self._global_tables


def discover(install_root: Path | None = None) -> KiCadEnv:
    """The KiCad this machine uses (``chosen_install``), or the one at ``install_root``."""
    if install_root is not None:
        install = install_at(install_root) or KiCadInstall(install_root.name, install_root)
    else:
        install, why = chosen_install()
        if install is None:
            raise RuntimeError(why)
    config_dir = user_config_dir(install.version)
    return KiCadEnv(install, config_dir, load_path_vars(install, config_dir))
