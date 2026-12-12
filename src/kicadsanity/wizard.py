"""The import wizard: every fix plus promotion to the home library as ONE plan.

Done by hand this is: fix -> commit -> promote -> commit, because each step needs a clean
working tree. Here the fixes are staged in a temporary copy of the project, the promotion is
planned against that copy, and the two are merged into a single plan against the real files:
one preview, one safety gate, one apply. Nothing real is written while planning.
"""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import cascade, fixes, gitops, promote, register, state
from .fixes import Action, FixPlan
from .kicadenv import KiCadEnv
from .project import read_project

_SKIP = shutil.ignore_patterns(".history", ".git", "*-backups", "~*.lck", "*.kcs-tmp")


@dataclass
class ImportPlan:
    plan: FixPlan
    destination: promote.Destination | None = None
    registration: register.RegistrationPlan | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return self.plan.empty and not (self.registration and self.registration.edits)

    def problems(self, force: bool = False, on_default_branch: bool = False) -> list[str]:
        """Everything that would stop ``apply_import`` - checked before anything is written."""
        found = fixes.gate_problems(list(self.plan.edits), force)
        found += library_branch_problems(self, on_default_branch)
        if self.registration and self.registration.edits:
            found += self.registration.problems
            running = register.kicad_running()
            if running:
                found.append(f"KiCad is running ({', '.join(running)}): close it to register the "
                             "library (it rewrites its configuration when it exits)")  # fmt: skip
        return found


def library_branch_problems(import_plan: ImportPlan, allowed: bool = False) -> list[str]:
    """A shared library must not be changed on its default branch (review comes first)."""
    dest = import_plan.destination
    if allowed or dest is None:
        return []
    touches_library = any(dest.library_root in p.parents for p in import_plan.plan.edits)
    branch = gitops.shared_default_branch(dest.library_root) if touches_library else None
    if branch is None:
        return []
    return [
        f"the library {dest.library_root.name} is shared (it has a remote) and is on its "
        f"default branch '{branch}': make a branch for these parts first "
        f'(git -C "{dest.library_root}" switch -c <name>), or pass --on-default-branch'
    ]


def plan_import(
    project_path: Path,
    env: KiCadEnv,
    library_root: Path | None,
    fixers: list[str] | None = None,
    allow_drc: frozenset[str] = frozenset(),
    retry_swaps: bool = False,
    fetch=None,
    swap_targets: dict[str, str] | None = None,
    promote_parts: bool = True,
    warnings_too: bool = False,
) -> ImportPlan:
    """``swap_targets`` (reference -> footprint id): a person's own choice of footprint swaps,
    see ``fixes.plan_project``; such a plan is about those parts only and promotes nothing.

    ``promote_parts=False``: the caller chose not to move parts into a library (so the missing
    library is not worth a note)."""
    project = read_project(project_path)
    stamp = project.board.layout_stamp if project.board else ""
    remembered = None if (retry_swaps or allow_drc) else state.refused_swaps(project.pro, stamp)
    kwargs = {"fetch": fetch} if fetch is not None else {}
    fix_plan = cascade.plan(
        project.pro,
        env,
        fixers,
        follow_ups=None if fixers is None else set(fixers),
        allow_drc=allow_drc,
        remembered_refusals=remembered,
        swap_targets=swap_targets,
        warnings_too=warnings_too,
        **kwargs,
    )
    state.remember_refused_swaps(project.pro, fix_plan.new_refusals, stamp, fix_plan.fitted)
    result = ImportPlan(plan=fix_plan)
    if swap_targets is not None or not promote_parts:
        return result
    if library_root is None:
        result.notes.append(
            "no home library is set for this project, so its parts were not promoted "
            "(kcs config set-home <projects folder> <library folder>)"
        )
        return result
    if project.needs_upgrade:
        return result

    dest = promote.default_destination(library_root, env)
    with tempfile.TemporaryDirectory(prefix="kcs-import-") as tmp:
        staged_dir = Path(tmp) / project.dir.name
        shutil.copytree(project.dir, staged_dir, ignore=_SKIP)

        def staged(path: Path) -> Path:
            return staged_dir / path.relative_to(project.dir)

        def real(path: Path) -> Path:
            return project.dir / path.relative_to(staged_dir)

        for path, (_, after) in fix_plan.edits.items():
            if not path.is_relative_to(project.dir):
                # a library file (a model linked into a footprint there, its type set): the
                # promotion reads only the project (liquid-sensor 2026-11-15)
                continue
            with open(staged(path), "w", encoding="utf-8", newline="") as f:
                f.write(after)
        promo = promote.plan_promotion(staged(project.pro), env, dest)

        merged: dict[Path, tuple[str, str]] = dict(fix_plan.edits)
        for path, (before, after) in promo.edits.items():
            if staged_dir in path.parents:  # a project file: map back, keep the REAL original
                target = real(path)
                original = merged[target][0] if target in merged else before
                merged[target] = (original, after)
            else:  # a library file
                merged[path] = (before, after)

    # everything the fixes planned is kept - the 3D model files they downloaded (``files``) were
    # once dropped here, leaving footprints linked to models never written (liquid-sensor
    # 2026-11-15) - and the promotion's own additions put beside it
    combined = replace(
        fix_plan,
        actions=fix_plan.actions + promo.actions,
        skipped=fix_plan.skipped + promo.skipped,
        edits=merged,
        files={**fix_plan.files, **promo.files},
        deletes=fix_plan.deletes + promo.deletes,
    )
    result.plan = combined
    result.destination = dest
    if promo.actions:  # KiCad need only know the library when a part is linked to it
        result.registration = register.plan_registration(env, dest)
    return result


def apply_import(
    import_plan: ImportPlan,
    registration_confirmed: bool,
    force: bool = False,
    on_default_branch: bool = False,
):
    """Write everything, or nothing. Returns (files written, config backups made).

    ``registration_confirmed`` must be True if KiCad's configuration is to be edited - the
    caller asks the user (PLAN: explicit yes, never silently).
    """
    problems = import_plan.problems(force, on_default_branch)
    needs_registration = bool(
        import_plan.registration
        and import_plan.registration.edits
        and any(a.fixer.startswith(("F-PROMOTE", "F-RELINK")) for a in import_plan.plan.actions)
    )
    if needs_registration and not registration_confirmed:
        problems.append("registering the library in KiCad was not confirmed")
    if problems:
        raise fixes.GateError(problems)
    backups = register.apply_registration(import_plan.registration) if needs_registration else []
    written = fixes.apply(import_plan.plan, force)
    return written, backups


def describe_registration(reg: register.RegistrationPlan | None, nickname: str) -> list[str]:
    """Human-readable lines about what will happen to KiCad's configuration."""
    if reg is None:
        return []
    lines = []
    if reg.problems:
        lines += [f"PROBLEM: {p}" for p in reg.problems]
    elif not reg.edits:
        lines.append(f"KiCad already knows the library '{nickname}' - nothing to change")
    else:
        if reg.variable_is_new:
            lines.append(f"add path variable  ${{{reg.variable}}} = {reg.library_root}")
        lines += [f"add to {table}: '{nick}' -> {uri}" for table, nick, uri in reg.rows]
        lines.append("nothing is removed or changed; each file is backed up first")
    lines += [
        "for your information, unrelated to this project: KiCad's own library list has an entry "
        f"that points at a file which is not there - {row}. KiCadSanity never removes entries; "
        "you can delete it in KiCad (Preferences → Manage Symbol / Footprint Libraries)"
        for row in reg.broken_rows
    ]
    return lines


__all__ = ["Action", "ImportPlan", "apply_import", "describe_registration", "plan_import"]
