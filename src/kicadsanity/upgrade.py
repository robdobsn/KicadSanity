"""Bring a project's files up to the current KiCad format (an Improvement, F-UPGRADE).

KiCadSanity reads KiCad 10 era files only; older boards and schematics are shown as
"needs KiCad upgrade" and not analysed. KiCad's own converter does the work:
``kicad-cli pcb upgrade`` and ``kicad-cli sch upgrade`` - in place, so they are run on a copy
of the project in a temp folder, and what they wrote becomes an ordinary plan: one edit per
file that changed, written by ``fixes.apply`` with the usual git gate and an undo copy.
Every schematic sheet in the project folder is upgraded, not only the root.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from . import project
from .fixes import Action, FixPlan
from .kicadenv import KiCadEnv

IMPROVEMENT = (
    "Upgrade the files to the current KiCad format",
    "KiCad's own converter rewrites the board and every schematic sheet in the current "
    "format - the same as opening each one in KiCad 10 and saving it. Nothing in the design "
    "changes; KiCadSanity can analyse the project afterwards.",
)
SKIP_DIRS = {".git", ".history"}


def _run(env: KiCadEnv, *args: str, timeout: int = 300) -> tuple[int, str]:
    try:
        done = subprocess.run(
            [str(env.install.cli), *args], capture_output=True, text=True, timeout=timeout
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return done.returncode, (done.stderr or done.stdout or "").strip()[-400:]


def plan_upgrade(pro: Path, env: KiCadEnv) -> FixPlan:
    """What ``kicad-cli ... upgrade`` would write, as edits (before, after) per file."""
    pro = project.read_project(pro).pro
    plan = FixPlan(project=pro.stem)
    with tempfile.TemporaryDirectory(prefix="kcs-upgrade-") as tmp:
        copy_dir = Path(tmp) / pro.parent.name
        shutil.copytree(
            pro.parent, copy_dir, ignore=shutil.ignore_patterns(*SKIP_DIRS, "*-backups")
        )
        targets: list[tuple[str, Path]] = []
        board = copy_dir / pro.with_suffix(".kicad_pcb").name
        if board.is_file():
            targets.append(("pcb", board))
        targets += [("sch", p) for p in sorted(copy_dir.glob("*.kicad_sch"))]
        for kind, path in targets:
            real = pro.parent / path.name
            before = real.read_text(encoding="utf-8")
            code, note = _run(env, kind, "upgrade", str(path))
            if code != 0:
                plan.skipped.append(
                    Action("F-UPGRADE", path.name, f"kicad-cli could not upgrade it: {note}")
                )  # noqa: E501
                continue
            after = path.read_text(encoding="utf-8")
            if after == before:
                plan.skipped.append(Action("F-UPGRADE", path.name, "already in the current format"))
                continue
            plan.edits[real] = (before, after)
            plan.actions.append(
                Action("F-UPGRADE", path.name, f"rewritten in the current KiCad {kind} format")
            )
    return plan
