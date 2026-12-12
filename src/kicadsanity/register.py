"""Register a library in KiCad's global configuration (PLAN D5, D13, D15).

This edits files KiCad owns (``sym-lib-table``, ``fp-lib-table``, ``kicad_common.json``), so:

  * it only ever ADDS rows and variables - nothing is removed or changed; existing rows that
    look broken are reported so the user can see them, never deleted;
  * it refuses while KiCad is running (KiCad rewrites its configuration when it exits);
  * every file is backed up next to itself before it is written;
  * the caller must obtain an explicit yes from the user first (CLI prompt / UI dialog).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import sexpr
from .kicadenv import KiCadEnv, load_lib_table
from .promote import Destination

VAR_PREFIX = "KICAD_LIB_"
KICAD_PROGRAMS = ("kicad", "eeschema", "pcbnew", "pl_editor", "gerbview", "bitmap2component")


@dataclass
class RegistrationPlan:
    variable: str = ""  # e.g. KICAD_LIB_1
    variable_is_new: bool = False
    library_root: Path | None = None
    rows: list[tuple[str, str, str]] = field(default_factory=list)  # (table file name, nick, uri)
    problems: list[str] = field(default_factory=list)  # reasons this cannot be done
    broken_rows: list[str] = field(default_factory=list)  # existing rows that do not resolve
    edits: dict[Path, tuple[str, str]] = field(default_factory=dict)

    @property
    def needed(self) -> bool:
        return bool(self.edits) and not self.problems


def kicad_running() -> list[str]:
    """Names of KiCad programs currently running (their settings must not be edited).

    With KICAD_CONFIG_HOME set, the configuration being edited is not the one a normally
    started KiCad uses (tests and trials do this), so a running KiCad is not a conflict.
    """
    if os.environ.get("KICAD_CONFIG_HOME"):
        return []
    try:
        if sys.platform == "win32":
            out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                                 timeout=20).stdout  # fmt: skip
            names = {line.split('","')[0].strip('"').lower() for line in out.splitlines()}
            return sorted(p for p in KICAD_PROGRAMS if f"{p}.exe" in names)
        out = subprocess.run(["ps", "-A", "-o", "comm="], capture_output=True, text=True,
                             timeout=20).stdout  # fmt: skip
        names = {Path(line.strip()).name.lower() for line in out.splitlines()}
        return sorted(p for p in KICAD_PROGRAMS if p in names)
    except (OSError, subprocess.TimeoutExpired):
        return []


def _pick_variable(env: KiCadEnv, root: Path) -> tuple[str, bool]:
    """The library's own variable when its manifest names one (the same name on every computer:
    boards store 3D model paths through it); else an existing variable that already points at
    ``root``; else the next free KICAD_LIB_n."""
    from . import manifest

    m = manifest.read(root)
    if m is not None and m.variable:
        value = env.variables.values.get(m.variable)
        return m.variable, value is None or not _same_dir(value, root)
    for name, value in env.variables.values.items():
        if env.variables.sources.get(name) == "user" and _same_dir(value, root):
            return name, False
    used = {int(m.group(1)) for n in env.variables.values
            if (m := re.fullmatch(VAR_PREFIX + r"(\d+)", n))}  # fmt: skip
    return f"{VAR_PREFIX}{next(i for i in range(1, 1000) if i not in used)}", True


def _same_dir(value: str, root: Path) -> bool:
    try:
        return Path(value).resolve() == root.resolve()
    except OSError:
        return False


def _variable_problem(env: KiCadEnv, name: str, root: Path) -> str:
    """Why ``name`` cannot be pointed at ``root`` here: it is set elsewhere, outside KiCad's
    own settings (an OS environment variable wins over them)."""
    value = env.variables.values.get(name)
    if env.variables.sources.get(name) == "env" and not _same_dir(value, root):
        return (f"{name} is set in this computer's environment to {value}, which KiCad takes "
                "before its own settings - change it there")  # fmt: skip
    return ""


def _set_variable(env: KiCadEnv, plan: RegistrationPlan, root: Path) -> None:
    common = env.config_dir / "kicad_common.json"
    before = (
        plan.edits[common][1] if common in plan.edits
        else common.read_text(encoding="utf-8") if common.is_file() else "{}"
    )  # fmt: skip
    original = plan.edits[common][0] if common in plan.edits else before
    data = json.loads(before)
    data.setdefault("environment", {}).setdefault("vars", {})
    if data["environment"]["vars"] is None:
        data["environment"]["vars"] = {}
    data["environment"]["vars"][plan.variable] = str(root)
    plan.edits[common] = (original, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def plan_variable(env: KiCadEnv, root: Path) -> RegistrationPlan:
    """Define the library's own path variable (its manifest's ``variable``) in KiCad, pointing
    at ``root``. Nothing to do when it already does; library table rows are not touched."""
    from . import manifest

    plan = RegistrationPlan(library_root=root)
    m = manifest.read(root)
    if m is None or not m.variable:
        plan.problems.append("the library's manifest names no path variable (variable = ...)")
        return plan
    plan.variable, plan.variable_is_new = _pick_variable(env, root)
    if problem := _variable_problem(env, plan.variable, root):
        plan.problems.append(problem)
    elif plan.variable_is_new:
        _set_variable(env, plan, root)
    return plan


def _add_row(table_text: str, kind: str, nickname: str, uri: str) -> str:
    if not table_text.strip():
        table_text = f"({kind}\n\t(version 7)\n)\n"
    doc = sexpr.parse(table_text)
    row = sexpr.parse(
        f'(lib (name {sexpr.quote(nickname)}) (type "KiCad") (uri {sexpr.quote(uri)}) '
        f'(options "") (descr "added by KiCadSanity"))'
    ).root
    doc.root.insert_after(row)
    return doc.dumps()


def plan_registration(env: KiCadEnv, dest: Destination) -> RegistrationPlan:
    plan = RegistrationPlan(library_root=dest.library_root)
    plan.variable, plan.variable_is_new = _pick_variable(env, dest.library_root)
    tables = env.global_tables()
    wanted = [
        ("sym-lib-table", "sym_lib_table", tables.symbols, dest.nickname, dest.symbol_file),
        ("fp-lib-table", "fp_lib_table", tables.footprints, dest.footprint_nickname,
         dest.footprint_dir),
    ]  # fmt: skip
    for file_name, kind, rows, nickname, target in wanted:
        uri = f"${{{plan.variable}}}/{target.name}"
        existing = rows.get(nickname)
        if existing is not None:
            same = existing.path is not None and existing.path.resolve() == target.resolve()
            if not same:
                plan.problems.append(
                    f"{file_name}: nickname '{nickname}' is already used for {existing.uri}"
                )
            continue  # already registered (or a conflict): nothing to add
        table = env.config_dir / file_name
        before = table.read_text(encoding="utf-8") if table.is_file() else ""
        plan.edits[table] = (before, _add_row(before, kind, nickname, uri))
        plan.rows.append((file_name, nickname, uri))
    if problem := _variable_problem(env, plan.variable, dest.library_root):
        plan.problems.append(problem)
    elif plan.rows and plan.variable_is_new:
        _set_variable(env, plan, dest.library_root)
    # tell the user about rows that are already broken - never touch them
    for file_name in ("sym-lib-table", "fp-lib-table"):
        for row in load_lib_table(env.config_dir / file_name, env.variables, "global"):
            if not row.is_stock and not row.exists:
                plan.broken_rows.append(f"{file_name}: '{row.nickname}' -> {row.uri} (not found)")
    return plan


def plan_rows(
    env: KiCadEnv, library_root: Path, rows: list[tuple[str, str, Path]]
) -> RegistrationPlan:
    """Register ``(kind, nickname, path)`` rows - kind 'symbol' or 'footprint' - under the
    library's path variable. A nickname already used for another path is a problem; one
    already pointing at that path is nothing to do."""
    plan = RegistrationPlan(library_root=library_root)
    plan.variable, plan.variable_is_new = _pick_variable(env, library_root)
    tables = env.global_tables()
    for kind, nickname, target in rows:
        file_name, head, existing_rows = (
            ("sym-lib-table", "sym_lib_table", tables.symbols) if kind == "symbol"
            else ("fp-lib-table", "fp_lib_table", tables.footprints)
        )  # fmt: skip
        rel = target.resolve().relative_to(library_root.resolve()).as_posix()
        uri = f"${{{plan.variable}}}/{rel}"
        existing = existing_rows.get(nickname)
        if existing is not None:
            same = existing.path is not None and existing.path.resolve() == target.resolve()
            if not same:
                plan.problems.append(
                    f"{file_name}: nickname '{nickname}' is already used for {existing.uri}"
                )
            continue
        table = env.config_dir / file_name
        before = (
            plan.edits[table][1]
            if table in plan.edits
            else (table.read_text(encoding="utf-8") if table.is_file() else "")
        )
        original = plan.edits[table][0] if table in plan.edits else before
        plan.edits[table] = (original, _add_row(before, head, nickname, uri))
        plan.rows.append((file_name, nickname, uri))
    if problem := _variable_problem(env, plan.variable, library_root):
        plan.problems.append(problem)
    elif plan.rows and plan.variable_is_new:
        _set_variable(env, plan, library_root)
    return plan


def apply_registration(plan: RegistrationPlan) -> list[Path]:
    """Write the plan. The caller has already asked the user. Returns the backups made."""
    running = kicad_running()
    if running:
        raise RuntimeError(
            f"KiCad is running ({', '.join(running)}): close it first - it rewrites its "
            "configuration when it exits and would undo this change"
        )
    if plan.problems:
        raise RuntimeError("; ".join(plan.problems))
    for path, (before, _) in plan.edits.items():
        now = (
            path.read_text(encoding="utf-8") if path.is_file() else ("{}" if before == "{}" else "")
        )
        if now != before:
            raise RuntimeError(f"{path.name} changed since the plan was made - plan again")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backups = []
    for path, (_, after) in plan.edits.items():
        if path.is_file():
            backup = path.with_name(f"{path.name}.kcs-backup-{stamp}")
            shutil.copy2(path, backup)
            backups.append(backup)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(after, encoding="utf-8")
    return backups
