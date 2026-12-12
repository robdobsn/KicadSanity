"""Move KiCadSanity's settings to another computer: ``kcs settings export`` / ``import``.

What KiCadSanity keeps outside the repositories, all of it by absolute path:

- ``kicadsanity.local.toml`` - the libraries, project folders, home libraries, RoHS choice;
- ``state.json`` - the decisions you made (swaps refused, layout answers), per project file;
- the RoHS answers (per part number) and the last RoHS check of each board;
- optionally the recorded fabrication outputs (``--with-records``; kept by project name, so
  they need no path change).

The bundle is one zip. On import every path that began with the old machine's common folder
(e.g. ``C:/work``) is given the new one (``--to``); the RoHS reports, kept
under a hash of the project's path, are filed under the new path. With ``--kicad`` the KiCad
library rows and path variables that pointed into those folders are added to the new
machine's KiCad configuration - only added, never changed, refused while KiCad runs, every
file backed up (the rules of ``register.py``).

Left out on purpose: the Mouser API key (a secret - copy ``config.local.toml`` by hand), the
undo history (it is about files on the old machine) and the caches that rebuild themselves.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import config, outputs, rohs, state
from .register import RegistrationPlan, _add_row, apply_registration

VERSION = 1
MANIFEST = "manifest.json"
CONFIG_MEMBER = "kicadsanity.local.toml"
STATE_MEMBER = "state.json"


# -- paths ---------------------------------------------------------------------------------------


def _norm(p: str | Path) -> str:
    return str(p).replace("\\", "/").rstrip("/")


def common_folder(paths: list[Path]) -> str:
    """The deepest folder every configured path lies in ('' when they share only a drive)."""
    strings = [_norm(Path(p).resolve()) for p in paths if str(p)]
    if not strings:
        return ""
    try:
        found = _norm(os.path.commonpath(strings))
    except ValueError:  # different drives
        return ""
    return "" if re.fullmatch(r"[A-Za-z]:|/?", found) else found


def remap_text(text: str, old: str, new: str) -> str:
    """Every path in ``text`` that starts with folder ``old`` moved to ``new`` - written with
    forward slashes, backslashes, or JSON-escaped backslashes, as each file has it."""
    if not old or not new or _norm(old).lower() == _norm(new).lower():
        return text
    old_f, new_f = _norm(old), _norm(new)
    forms = [
        (old_f.replace("/", "\\\\"), new_f.replace("/", "\\\\")),  # JSON: C:\\Users\\...
        (old_f.replace("/", "\\"), new_f.replace("/", "\\")),  # C:\Users\...
        (old_f, new_f),  # C:/Users/...
    ]
    for a, b in forms:
        # the folder itself, or followed by a separator / the end of a string - never a
        # longer name that merely starts the same (rdev vs rdev2)
        pattern = re.escape(a) + r"(?=[\\/\"']|$)"
        text = re.sub(pattern, lambda _m, b=b: b, text, flags=re.IGNORECASE | re.MULTILINE)
    return text


def remap_path(path: str, old: str, new: str) -> str:
    return remap_text(_norm(path), old, new)


def _without_secrets(text: str) -> str:
    """The configuration without a [mouser] table (the API key stays on the old machine)."""
    out, skipping = [], False
    for line in text.splitlines(keepends=True):
        header = re.match(r"\s*\[([^\]]+)\]", line)
        if header:
            skipping = header.group(1).strip().lower() == "mouser"
        if not skipping:
            out.append(line)
    return "".join(out)


def _mouser_block(text: str) -> str:
    keep, out = False, []
    for line in text.splitlines(keepends=True):
        header = re.match(r"\s*\[([^\]]+)\]", line)
        if header:
            keep = header.group(1).strip().lower() == "mouser"
        if keep:
            out.append(line)
    return "".join(out)


# -- export --------------------------------------------------------------------------------------


@dataclass
class ExportResult:
    file: Path
    base: str
    members: int
    notes: list[str] = field(default_factory=list)


def _configured_paths(cfg: config.LocalConfig) -> list[Path]:
    return [*cfg.libraries, *cfg.roots, *cfg.projects, *cfg.hidden, *cfg.homes, *cfg.homes.values()]


def _kicad_entries(base: str, cfg: config.LocalConfig) -> dict:
    """KiCad's global library rows and user path variables that point into ``base``."""
    from . import kicadenv

    try:
        env = kicadenv.discover()
    except Exception as e:  # no KiCad here: the bundle simply carries none
        return {"rows": [], "vars": {}, "note": f"KiCad not read: {e}"}
    inside = [_norm(base).lower()] if base else []
    inside += [_norm(p.resolve()).lower() for p in cfg.libraries]

    def under(path) -> bool:
        p = _norm(path).lower()
        return any(p == root or p.startswith(root + "/") for root in inside if root)

    tables = env.global_tables()
    rows = []
    for kind, found in (("symbol", tables.symbols), ("footprint", tables.footprints)):
        for nick, row in sorted(found.items()):
            if row.is_stock or row.scope != "global" or row.path is None or not under(row.path):
                continue
            rows.append({"kind": kind, "nickname": nick, "uri": row.uri, "path": _norm(row.path)})
    variables = {name: value for name, value in env.variables.values.items()
                 if env.variables.sources.get(name) == "user" and under(value)}  # fmt: skip
    return {"rows": rows, "vars": variables}


def export(file: Path, with_records: bool = False) -> ExportResult:
    cfg = config.load()
    base = common_folder(_configured_paths(cfg))
    manifest: dict = {
        "version": VERSION,
        "exported": datetime.now().isoformat(timespec="seconds"),
        "machine": platform.node(),
        "base": base,
        "rohs_reports": {},
        "with_records": with_records,
    }
    notes: list[str] = []
    file = file.with_suffix(".zip") if file.suffix.lower() != ".zip" else file
    file.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as z:
        if cfg.path.is_file():
            text = cfg.path.read_text(encoding="utf-8")
            if _mouser_block(text):
                notes.append("the Mouser API key in the configuration was left out (a secret)")
            z.writestr(CONFIG_MEMBER, _without_secrets(text))
            count += 1
        state_file = state._path()
        if state_file.is_file():
            z.write(state_file, STATE_MEMBER)
            count += 1
        rohs_home = rohs.cache_home()
        if rohs_home.is_dir():
            for f in sorted(rohs_home.rglob("*")):
                if f.is_file():
                    z.write(f, "cache/rohs/" + f.relative_to(rohs_home).as_posix())
                    count += 1
        for pro in config.discover_projects(cfg):
            report = rohs._report_file(pro)
            if report.is_file():
                manifest["rohs_reports"][report.name] = _norm(pro.resolve())
        if with_records:
            home = outputs.outputs_home()
            if home.is_dir():
                for f in sorted(home.rglob("*")):
                    if f.is_file():
                        z.write(f, "cache/outputs/" + f.relative_to(home).as_posix())
                        count += 1
        manifest["kicad"] = _kicad_entries(base, cfg)
        z.writestr(MANIFEST, json.dumps(manifest, indent=2))
    secrets = Path(__file__).resolve().parents[2] / config.SECRETS_FILE
    if secrets.is_file() or (config.config_dir() / config.SECRETS_FILE).is_file():
        notes.append(f"{config.SECRETS_FILE} (the Mouser API key) is not in the bundle: copy it "
                     "by hand if the new machine should ask Mouser")  # fmt: skip
    return ExportResult(file, base, count, notes)


# -- import --------------------------------------------------------------------------------------


@dataclass
class ImportPlan:
    bundle: Path
    old_base: str
    new_base: str
    edits: dict[Path, tuple[str, str]] = field(default_factory=dict)
    copies: list[tuple[str, Path]] = field(default_factory=list)  # (zip member, destination)
    skipped_copies: int = 0  # already there (a recording kept on this machine too)
    changes: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # configured folders not here yet
    notes: list[str] = field(default_factory=list)
    kicad: RegistrationPlan | None = None


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def plan_import(bundle: Path, new_base: str | None = None, kicad: bool = False) -> ImportPlan:
    with zipfile.ZipFile(bundle) as z:
        names = set(z.namelist())
        manifest = json.loads(z.read(MANIFEST).decode("utf-8"))
        old = manifest.get("base", "")
        new = _norm(new_base) if new_base else old
        plan = ImportPlan(bundle, old, new)
        if manifest.get("version", 0) > VERSION:
            plan.notes.append("the bundle was made by a newer KiCadSanity - update this one first")
            return plan

        if CONFIG_MEMBER in names:
            target = config.config_dir() / config.LOCAL_FILE
            before = _read(target)
            after = remap_text(z.read(CONFIG_MEMBER).decode("utf-8"), old, new)
            # the KiCad to use belongs to this machine, as its Mouser key does
            mine = config.load_text(before, target).kicad_install if before.strip() else ""
            theirs = config.load_text(after, target)
            if theirs.kicad_install != mine:
                theirs.kicad_install = mine
                after = config.text(theirs)
            secret = _mouser_block(before)
            if secret:  # this machine's own key stays
                after = after.rstrip("\n") + "\n\n" + secret
            if after != before:
                plan.edits[target] = (before, after)
                plan.changes.append(f"configuration: {target}")
            cfg = config.load_text(after, target)
            for p in _configured_paths(cfg):
                if not p.exists():
                    plan.missing.append(_norm(p))
        if STATE_MEMBER in names:
            target = state._path()
            before = _read(target)
            after = remap_text(z.read(STATE_MEMBER).decode("utf-8"), old, new)
            if before.strip() and before != after:
                plan.notes.append("this machine's own decisions (state.json) are replaced by the "
                                  "bundle's - the old file is backed up")  # fmt: skip
            if after != before:
                plan.edits[target] = (before, after)
                plan.changes.append("your decisions (swaps refused, layout answers)")

        reports = manifest.get("rohs_reports", {})
        rohs_home = rohs.cache_home()
        n_rohs = n_out = 0
        for member in sorted(names):
            if member.startswith("cache/rohs/") and not member.endswith("/"):
                rel = member[len("cache/rohs/"):]
                name = rel.rsplit("/", 1)[-1]
                if rel.startswith("reports/") and name in reports:
                    dest = rohs._report_file(Path(remap_path(reports[name], old, new)))
                else:
                    dest = rohs_home / rel
                plan.copies.append((member, dest))
                n_rohs += 1
            elif member.startswith("cache/outputs/") and not member.endswith("/"):
                dest = outputs.outputs_home() / member[len("cache/outputs/"):]
                if dest.exists():
                    plan.skipped_copies += 1
                    continue
                plan.copies.append((member, dest))
                n_out += 1
        if n_rohs:
            plan.changes.append(f"RoHS answers and board reports: {n_rohs} file(s)")
        if n_out:
            plan.changes.append(f"recorded outputs: {n_out} file(s)")

    if kicad:
        plan.kicad = _plan_kicad(manifest.get("kicad", {}), old, new, plan.notes)
        for file_name, nick, uri in plan.kicad.rows:
            plan.changes.append(f"KiCad {file_name}: '{nick}' -> {uri}")
        if plan.kicad.variable:
            plan.changes.append(f"KiCad path variables: {plan.kicad.variable}")
    return plan


def _plan_kicad(entries: dict, old: str, new: str, notes: list[str]) -> RegistrationPlan:
    from . import kicadenv

    plan = RegistrationPlan()
    env = kicadenv.discover()
    current = dict(env.variables.values)
    wanted_vars: dict[str, str] = {}
    for name, value in (entries.get("vars") or {}).items():
        moved = remap_path(value, old, new).replace("/", os.sep)
        have = current.get(name)
        if have is None:
            wanted_vars[name] = moved
        elif _norm(have).lower() != _norm(moved).lower():
            notes.append(f"KiCad variable {name} is already {have} here - kept (the bundle says "
                         f"{moved})")  # fmt: skip
    tables = env.global_tables()
    for row in entries.get("rows") or []:
        kind = row["kind"]
        file_name, head, existing = (
            ("sym-lib-table", "sym_lib_table", tables.symbols) if kind == "symbol"
            else ("fp-lib-table", "fp_lib_table", tables.footprints)
        )  # fmt: skip
        uri = row["uri"]
        variables = re.findall(r"\$\{([^}]+)\}", uri)
        if not variables or not all(v in wanted_vars or v in current for v in variables):
            uri = remap_path(row["path"], old, new)  # absolute, on the new machine
        have = existing.get(row["nickname"])
        moved_path = remap_path(row["path"], old, new).lower()
        if have is not None:
            if have.path is None or _norm(have.path).lower() != moved_path:
                notes.append(f"KiCad {file_name}: '{row['nickname']}' is already {have.uri} here "
                             "- kept")  # fmt: skip
            continue
        table = env.config_dir / file_name
        before = plan.edits[table][1] if table in plan.edits else _read(table)
        original = plan.edits[table][0] if table in plan.edits else before
        plan.edits[table] = (original, _add_row(before, head, row["nickname"], uri))
        plan.rows.append((file_name, row["nickname"], uri))
    if wanted_vars:
        common = env.config_dir / "kicad_common.json"
        before = _read(common) or "{}"
        data = json.loads(before)
        data.setdefault("environment", {})
        if not isinstance(data["environment"].get("vars"), dict):
            data["environment"]["vars"] = {}
        data["environment"]["vars"].update(wanted_vars)
        plan.edits[common] = (before, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        plan.variable = ", ".join(sorted(wanted_vars))
        plan.variable_is_new = True
    return plan


def apply_import(plan: ImportPlan) -> Path:
    """Write it. KiCad's files first (that is the step that can be refused, while KiCad
    runs); then KiCadSanity's, each old file copied to a backup folder, which is returned."""
    if plan.kicad is not None and plan.kicad.edits:
        apply_registration(plan.kicad)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = config.config_dir() / f"before-import-{stamp}"
    for path in plan.edits:
        if path.is_file():
            backup.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup / path.name)
    for path, (_, after) in plan.edits.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(after, encoding="utf-8")
    with zipfile.ZipFile(plan.bundle) as z:
        for member, dest in plan.copies:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(member) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
    return backup
