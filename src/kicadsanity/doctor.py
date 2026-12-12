"""Is this computer set up so KiCadSanity (and KiCad) give the results they give elsewhere?

``kcs doctor`` looks at the KiCad install, its path variables and library tables, the folders
KiCadSanity is told about, and the fonts the boards use - read-only. Each finding says what to
do about it. The *fingerprint* sums up what a result depends on (the exact KiCad release, the
variables and library rows that reach the configured libraries, missing fonts) with every
machine-specific path left out: two computers with the same fingerprint are set up alike, and
a difference between their results is in the files, not the setup.

``kcs setup`` (``proposals``) is the first run: the library folders and project folders KiCad
itself already knows, offered for the configuration.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import __version__, config, kicadenv, manifest

OK, INFO, WARN, FAIL = "ok", "info", "warn", "fail"
_RANK = {OK: 0, INFO: 1, WARN: 2, FAIL: 3}
_FACE = re.compile(rb'\(face "([^"]+)"\)')
BUILTIN_FACES = {"KiCad Font"}  # KiCad's own stroke font: drawn by KiCad, never installed


@dataclass
class Finding:
    check: str  # D-KICAD-01 ...
    status: str  # ok | info | warn | fail
    title: str
    detail: str = ""
    fix: str = ""  # what to do: a command, or where in KiCad


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    fingerprint_items: list[str] = field(default_factory=list)

    def add(self, *args, **kwargs) -> None:
        self.findings.append(Finding(*args, **kwargs))

    @property
    def fingerprint(self) -> str:
        text = "\n".join(sorted(self.fingerprint_items))
        return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]

    @property
    def worst(self) -> str:
        return max((f.status for f in self.findings), key=_RANK.__getitem__, default=OK)

    def count(self, status: str) -> int:
        return sum(f.status == status for f in self.findings)

    def to_dict(self) -> dict:
        return {
            "worst": self.worst,
            "fingerprint": self.fingerprint,
            "fingerprint_items": sorted(self.fingerprint_items),
            "findings": [asdict(f) for f in self.findings],
        }


def _same_dir(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def _within(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except (OSError, ValueError):
        return False


def _owner(path: Path, libraries: list[Path]) -> tuple[Path, str] | None:
    """(the configured library holding ``path``, the path inside it), or None."""
    for lib in libraries:
        if _within(path, lib):
            rel = path.resolve().relative_to(lib.resolve()).as_posix()
            return lib, rel
    return None


# -- KiCad ---------------------------------------------------------------------------


def _check_kicad(report: Report, deep: bool) -> kicadenv.KiCadEnv | None:
    install, why = kicadenv.chosen_install()
    if install is None:
        report.add("D-KICAD-01", FAIL, "No KiCad found", why,
                   f"Install KiCad {kicadenv.MIN_MAJOR} or later, or name its folder: "
                   "kcs setup --kicad <folder>")  # fmt: skip
        return None
    others = [i for i in kicadenv.find_installs() if i.root != install.root]
    build = kicadenv.build_version(install)  # in the fingerprint: asked even when quick
    shown = build or install.version
    report.add("D-KICAD-01", OK if install.cli.is_file() else FAIL,
               f"KiCad {shown} at {install.root}", why,
               "" if install.cli.is_file() else f"kicad-cli is not at {install.cli}")  # fmt: skip
    report.fingerprint_items.append(f"kicad {shown}")
    if others and "named" not in why:
        listed = ", ".join(f"{i.version} ({i.root})" for i in others)
        report.add("D-KICAD-02", INFO, "Several KiCad installs", f"Also found: {listed}.",
                   "Name the one to use, so a new install does not change results: "
                   f'kcs setup --kicad "{install.root}"')  # fmt: skip
    if install.cli.is_file() and not build:
        report.add("D-KICAD-03", FAIL, "kicad-cli does not run",
                   f"'{install.cli} version' gave no version.",
                   "Reinstall KiCad, or name another install with kcs setup --kicad")  # fmt: skip
    if deep:
        _check_pcbnew(report, install)
    env = kicadenv.discover(install.root if "named" in why else None)
    if not env.config_dir.is_dir():
        report.add("D-KICAD-05", FAIL, "KiCad has never been started",
                   f"There is no settings folder {env.config_dir}.",
                   "Start KiCad once and accept its first-run questions")  # fmt: skip
    elif not (env.config_dir / "sym-lib-table").is_file():
        report.add("D-KICAD-05", WARN, "KiCad has no global library tables",
                   f"No sym-lib-table / fp-lib-table in {env.config_dir}.",
                   "Start KiCad's Symbol Editor once and let it set up the default tables")
    if os.environ.get("KICAD_CONFIG_HOME"):
        report.add("D-KICAD-06", INFO, "KICAD_CONFIG_HOME is set",
                   f"KiCad's settings are read from {env.config_dir}, not the usual place.")
    return env


def _check_pcbnew(report: Report, install: kicadenv.KiCadInstall) -> None:
    """KiCad's Python with pcbnew does footprint swaps, zone refills and board exports."""
    if not install.python.is_file():
        report.add("D-KICAD-04", WARN, "KiCad's Python was not found",
                   f"Expected {install.python}. Footprint swaps and other board edits need it.",
                   "Install KiCad with its scripting support")  # fmt: skip
        return
    try:
        done = subprocess.run([str(install.python), "-c", "import pcbnew; print(pcbnew.Version())"],
                              capture_output=True, text=True, timeout=120)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as e:
        done, err = None, str(e)
    else:
        lines = (done.stderr or done.stdout or "").strip().splitlines()
        err = lines[-1] if lines else f"exit {done.returncode}"
    if done is None or done.returncode:
        report.add("D-KICAD-04", WARN, "KiCad's Python cannot load pcbnew",
                   f"{install.python}: {err}", "Install KiCad with its scripting support")
    else:
        report.add("D-KICAD-04", OK, "KiCad's Python loads pcbnew",
                   f"{install.python} (pcbnew {done.stdout.strip()})")


# -- path variables and library tables --------------------------------------------------


def _check_variables(report: Report, env: kicadenv.KiCadEnv, libraries: list[Path]) -> None:
    variables = env.variables
    user = {n: v for n, v in variables.values.items() if variables.sources.get(n) in ("user",
                                                                                       "env")}
    by_dir: dict[str, list[str]] = {}
    for name, value in sorted(user.items()):
        if not value.strip():
            report.add("D-VAR-01", WARN, f"${{{name}}} is empty", "",
                       "Preferences > Configure Paths: give it a folder or remove it")
            continue
        path = Path(value)
        if not path.exists():
            report.add("D-VAR-01", WARN, f"${{{name}}} points at a missing folder", value,
                       "Preferences > Configure Paths: correct or remove it")  # fmt: skip
            continue
        if value != value.rstrip("/\\"):
            report.add("D-VAR-02", INFO, f"${{{name}}} ends in a path separator", value,
                       "Preferences > Configure Paths: drop the trailing separator, so "
                       f"${{{name}}}/x does not become a double separator")  # fmt: skip
        try:
            by_dir.setdefault(str(path.resolve()).lower(), []).append(name)
        except OSError:
            pass
        if variables.sources.get(name) == "env":
            report.add("D-VAR-04", INFO, f"${{{name}}} is set in the environment",
                       f"{value} - an environment variable wins over KiCad's own settings, and "
                       "another computer may not have it.")  # fmt: skip
        if re.match(r"^KICAD\d+_", name) and not name.startswith(f"KICAD{env.install.major}_"):
            report.add("D-VAR-05", INFO, f"${{{name}}} is defined by hand",
                       f"{value} - KiCad {env.install.major} already reads older KICADn_ names "
                       "as its own; a hand-made one can point at the wrong version's files.",
                       "Preferences > Configure Paths: remove it unless something needs it")
    for names in by_dir.values():
        if len(names) > 1:
            report.add("D-VAR-03", WARN, "Several variables for one folder: " +
                       ", ".join(f"${{{n}}}" for n in names),
                       f"{user[names[0]]} - boards and tables may store any of these names, and "
                       "a computer that defines only one of them cannot open the others' paths.",
                       "Keep one (a library's manifest names its own: kcs libvar), point every "
                       "library table row at it (kcs table repoint), then remove the rest")
    for lib in libraries:
        _check_library_variable(report, env, lib)


def _check_library_variable(report: Report, env: kicadenv.KiCadEnv, lib: Path) -> None:
    m = manifest.read(lib)
    if m is None or not m.variable:
        return
    value = env.variables.values.get(m.variable)
    if value is None:
        report.add("D-LIB-02", FAIL, f"${{{m.variable}}} is not defined",
                   f"{lib.name}'s manifest links its 3D models through ${{{m.variable}}}; "
                   "without it KiCad shows no 3D models from it.",
                   f'kcs libvar "{lib}" --apply')  # fmt: skip
        report.fingerprint_items.append(f"var {m.variable} -> (undefined)")
    elif not _same_dir(Path(value), lib):
        report.add("D-LIB-02", FAIL, f"${{{m.variable}}} points elsewhere",
                   f"It is {value}; {lib.name}'s manifest wants it at {lib}.",
                   f'kcs libvar "{lib}" --apply')  # fmt: skip
        report.fingerprint_items.append(f"var {m.variable} -> (elsewhere)")
    else:
        report.add("D-LIB-02", OK, f"${{{m.variable}}} -> {lib.name}", value)
        report.fingerprint_items.append(f"var {m.variable} -> lib:{lib.name}")


def _check_tables(report: Report, env: kicadenv.KiCadEnv, libraries: list[Path]) -> None:
    tables = env.global_tables()
    for kind, rows in (("symbol", tables.symbols), ("footprint", tables.footprints)):
        broken = 0
        for row in rows.values():
            if row.disabled:
                continue
            if not row.exists:
                broken += 1
                why = (f"undefined {', '.join('$' + '{' + v + '}' for v in row.missing_vars)}"
                       if row.missing_vars else f"{row.path} does not exist")  # fmt: skip
                report.add("D-TAB-01", WARN, f"{kind} library '{row.nickname}' cannot be found",
                           f"{row.uri}: {why}.",
                           "Preferences > Manage Libraries: correct the path, or "
                           f"kcs table remove {kind} \"{row.nickname}\"")  # fmt: skip
                continue
            if row.is_stock:
                continue
            owner = _owner(row.path, libraries) if row.path else None
            where = f"lib:{owner[0].name}/{owner[1]}" if owner else "(outside the libraries)"
            # a full path differs between computers by nature: its form counts, not its text
            uri = row.uri if row.uri.startswith("${") else "(full path)"
            report.fingerprint_items.append(f"{kind} {row.nickname} = {uri} -> {where}")
            if owner and not row.uri.startswith("${"):
                lib = owner[0]
                m = manifest.read(lib)
                var = m.variable if m and m.variable else manifest.variable_name(lib)
                report.add("D-TAB-02", WARN,
                           f"{kind} library '{row.nickname}' is registered by its full path",
                           f"{row.uri} works on this computer only.",
                           f'kcs table repoint {kind} "{row.nickname}" '
                           f'--to "${{{var}}}/{owner[1]}" --yes (KiCad closed)')
            elif owner:
                m = manifest.read(owner[0])
                lead = re.match(r"^\$\{([^}]+)\}", row.uri)
                if m and m.variable and lead and lead.group(1) != m.variable:
                    report.add("D-TAB-03", WARN,
                               f"{kind} library '{row.nickname}' is reached through "
                               f"${{{lead.group(1)}}}",
                               f"{owner[0].name}'s manifest names ${{{m.variable}}} for it.",
                               f'kcs table repoint {kind} "{row.nickname}" '
                               f'--to "${{{m.variable}}}/{owner[1]}" --yes (KiCad closed)')
        if not broken:
            report.add("D-TAB-01", OK, f"every {kind} library in KiCad's list is found",
                       f"{len(rows)} libraries.")


# -- KiCadSanity's own settings -----------------------------------------------------------


def _check_config(report: Report, cfg: config.LocalConfig) -> list[Path]:
    configured = cfg.path.is_file() or bool(cfg.libraries or cfg.roots or cfg.projects)
    if not configured:
        report.add("D-CFG-01", WARN, "KiCadSanity is not set up yet",
                   f"No settings file at {cfg.path}.", "kcs setup")
    for kind, label in (("libraries", "library folder"), ("roots", "project folder"),
                        ("projects", "project")):  # fmt: skip
        for path in getattr(cfg, kind):
            if not path.exists():
                report.add("D-CFG-02", WARN, f"The {label} {path} is missing",
                           "It is listed in KiCadSanity's settings.",
                           "Correct it in Settings, or remove it")
    for lib in cfg.libraries:
        if lib.is_dir() and not any(lib.rglob("*.kicad_sym")) and not any(lib.rglob("*.pretty")):
            report.add("D-CFG-03", WARN, f"{lib} holds no KiCad libraries",
                       "No .kicad_sym, .kicad_symdir or .pretty in it.",
                       "Check the folder in Settings")
    projects = config.discover_projects(cfg)
    if configured:
        report.add("D-CFG-04", OK if projects else WARN,
                   f"{len(cfg.libraries)} library folders, {len(projects)} projects",
                   str(cfg.path),
                   "" if projects else "kcs config add-root <folder holding projects>")
    if not cfg.libraries and configured:
        report.add("D-CFG-05", INFO, "No library folders",
                   "Only KiCad's own libraries are known: parts from your own are not checked.",
                   "kcs config add-library <folder>")
    report.fingerprint_items += [f"kcs {__version__.rsplit('.', 1)[0]}"]
    report.fingerprint_items += [f"library {lib.name}" for lib in cfg.libraries]
    return projects


def _check_git(report: Report) -> None:
    if shutil.which("git") is None:
        report.add("D-TOOL-01", WARN, "git is not on the PATH",
                   "Git state, branches and output recordings from a commit need it.",
                   "Install git")  # fmt: skip


# -- fonts ----------------------------------------------------------------------------


def faces_used(files: list[Path]) -> dict[str, list[str]]:
    """Font face -> the files (names) that use it, from ``(face "...")`` in board, schematic
    and symbol files."""
    found: dict[str, list[str]] = {}
    for file in files:
        try:
            data = file.read_bytes()
        except OSError:
            continue
        for face in sorted(set(_FACE.findall(data))):
            found.setdefault(face.decode("utf-8", "replace"), []).append(file.name)
    return found


def installed_font_names() -> list[str] | None:
    """Lower-case names of the fonts installed here (None: cannot tell)."""
    if sys.platform == "win32":
        import winreg

        names: list[str] = []
        key = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, key) as k:
                    for i in range(winreg.QueryInfoKey(k)[1]):
                        names.append(winreg.EnumValue(k, i)[0].lower())
            except OSError:
                continue
        return names
    if shutil.which("fc-list") is None:
        return None
    try:
        out = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True,
                             timeout=60).stdout  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    return [n.strip().lower() for line in out.splitlines() for n in line.split(",")]


def font_installed(face: str, names: list[str]) -> bool:
    face = face.lower()
    return any(n == face or n.startswith(face + " ") or n.startswith(face + "-") for n in names)


def _check_fonts(report: Report, projects: list[Path]) -> None:
    files = [f for pro in projects for f in pro.parent.glob("*")
             if f.suffix in (".kicad_pcb", ".kicad_sch")]  # fmt: skip
    used = {f: n for f, n in faces_used(files).items() if f not in BUILTIN_FACES}
    if not used:
        return
    names = installed_font_names()
    if names is None:
        report.add("D-FONT-01", INFO, "Could not list the installed fonts",
                   "Boards use: " + ", ".join(sorted(used)))
        return
    missing = sorted(f for f in used if not font_installed(f, names))
    for face in missing:
        report.add("D-FONT-01", WARN, f"Font '{face}' is not installed",
                   "Used by " + ", ".join(sorted(set(used[face]))[:6]) + ". KiCad draws "
                   "another font in its place, and a board saved here keeps that font's shapes.",
                   f"Install the '{face}' font, then restart KiCad")  # fmt: skip
        report.fingerprint_items.append(f"font missing {face}")
    if not missing:
        report.add("D-FONT-01", OK, "Every font the boards use is installed",
                   ", ".join(sorted(used)))


# -- KiCad's editor settings that change what a board looks like --------------------------------


def _check_editor(report: Report, env: kicadenv.KiCadEnv) -> None:
    try:
        pcbnew = json.loads((env.config_dir / "pcbnew.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if (pcbnew.get("editing") or {}).get("auto_fill_zones") is False:
        report.add("D-EDIT-01", INFO, "Zones are not refilled after edits",
                   "The PCB Editor's automatic zone refill is off (auto_fill_zones in "
                   "pcbnew.json). A board saved without a refill can show missing pours, and DRC "
                   "unconnected items that are not there after a refill.",
                   "Press B (Fill All Zones) before saving, or turn the automatic refill on in "
                   "the PCB Editor's preferences")  # fmt: skip


def _recent_projects(env: kicadenv.KiCadEnv) -> list[Path]:
    try:
        data = json.loads((env.config_dir / "kicad.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    system = data.get("system") or {}
    found = [Path(p) for p in (system.get("open_projects") or []) + (system.get("file_history")
                                                                       or [])]  # fmt: skip
    return list(dict.fromkeys(p for p in found if p.suffix == ".kicad_pro" and p.is_file()))


def _check_recent(report: Report, env: kicadenv.KiCadEnv, projects: list[Path]) -> None:
    known = {p.resolve() for p in projects}
    unknown = [pro for pro in _recent_projects(env) if pro.resolve() not in known]
    if unknown:
        report.add("D-CFG-06", INFO,
                   f"KiCad opened {len(unknown)} project{'s' if len(unknown) > 1 else ''} lately "
                   "that KiCadSanity does not know", "; ".join(str(p) for p in unknown),
                   "kcs setup (offers their folders), or kcs config add-root / add-project")


def check(deep: bool = True, cfg: config.LocalConfig | None = None) -> Report:
    """Everything; ``deep`` also runs kicad-cli and KiCad's Python and lists the fonts."""
    report = Report()
    cfg = cfg or config.load()
    env = _check_kicad(report, deep)
    projects = _check_config(report, cfg)
    _check_git(report)
    if env is not None:
        _check_variables(report, env, cfg.libraries)
        _check_tables(report, env, cfg.libraries)
        _check_editor(report, env)
        _check_recent(report, env, projects)
    if deep:
        _check_fonts(report, projects)
    report.findings.sort(key=lambda f: (-_RANK[f.status], f.check))
    return report


# -- first run: what KiCad already knows -------------------------------------------------------


def _repo_root(path: Path) -> Path | None:
    for d in (path, *path.parents):
        if (d / ".git").exists():
            return d
    return None


def _library_root(path: Path) -> Path:
    """The folder that holds a registered library: the nearest one with a library manifest,
    else its git repository, else the folder the library is in."""
    for d in (path.parent, *path.parent.parents):
        if (d / manifest.FILE).is_file():
            return d
    return _repo_root(path.parent) or path.parent


@dataclass
class Proposal:
    libraries: list[Path] = field(default_factory=list)
    roots: list[Path] = field(default_factory=list)
    homes: dict[Path, Path] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.libraries or self.roots or self.homes)


def proposals(env: kicadenv.KiCadEnv, cfg: config.LocalConfig) -> Proposal:
    """Library folders: where the libraries in KiCad's own list live (not KiCad's stock ones,
    nor those its Plugin and Content Manager installs). Project folders: the git repositories
    (else folders) of the projects KiCad opened lately. Nothing already configured."""
    out = Proposal()
    tables = env.global_tables()
    managed = [env.install.share, env.install.root]
    third = env.variables.values.get(f"KICAD{env.install.major}_3RD_PARTY")
    if third:
        managed.append(Path(third))
    have = [p.resolve() for p in cfg.libraries]
    for row in [*tables.symbols.values(), *tables.footprints.values()]:
        if row.is_stock or not row.exists or row.path is None:
            continue
        if any(_within(row.path, m) for m in managed):
            continue
        root = _library_root(row.path).resolve()
        if any(_within(root, h) or _within(h, root) for h in have + out.libraries):
            continue
        out.libraries.append(root)
    have_roots = [p.resolve() for p in cfg.roots]
    for pro in _recent_projects(env):
        if any(_within(pro, r) for r in have_roots + out.roots) or pro in cfg.projects:
            continue
        if any(_within(pro, lib) for lib in out.libraries + have):
            continue
        root = (_repo_root(pro.parent) or pro.parent).resolve()
        out.roots = [r for r in out.roots if not _within(r, root)]
        out.roots.append(root)
    libraries = [*have, *out.libraries]
    if len(libraries) == 1:  # with several, which projects belong to which is a person's call
        for root in out.roots:
            if cfg.home_for(root) is None:
                out.homes[root] = libraries[0]
    elif out.roots and libraries:
        out.notes.append("Each project folder can have a home library (where its own parts are "
                         "moved): kcs config set-home <projects folder> <library folder>")
    return out


def apply_proposal(cfg: config.LocalConfig, prop: Proposal, save: bool = True) -> None:
    for lib in prop.libraries:
        cfg.add("libraries", lib)
    for root in prop.roots:
        cfg.add("roots", root)
    for folder, lib in prop.homes.items():
        cfg.homes[folder.resolve()] = lib.resolve()
    if save:
        config.save(cfg)
