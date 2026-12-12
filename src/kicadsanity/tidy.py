"""Tidy a library folder, one reviewable step at a time (PLAN D10, 3.8).

Each step returns an ordinary ``FixPlan`` - previewed, git-gated, applied as a batch - and is
meant to become ONE commit, so that a shared library can be reviewed step by step. KiCad's own
tools do the format conversions (on temporary copies); nothing is written while planning.

  upgrade-footprints       old-format footprints (KiCad 5 ``(module ...)`` and older versions)
                           -> current format, checked pad-for-pad against the original

The two symbol steps this module used to have (rescuing legacy ``.lib`` files and folding
stray one-file ``.kicad_sym`` libraries into a main one) wrote into a one-file symbol library.
Since every library is kept in the canonical form (one symbol per file in a ``.kicad_symdir``)
they are the restructure's ``legacy`` and ``consolidate`` steps (``libops``), and the one-file
code paths are gone (PLAN-LIBRARIES R5, 2026-10-17).
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from . import sexpr
from .fixes import Action, FixPlan
from .kicadenv import KiCadEnv

SKIP_DIRS = {".git", ".history", ".venv"}
STEPS = {
    "upgrade-footprints": "Upgrade old-format footprints to the current KiCad format",
}


def _walk(root: Path, pattern: str) -> list[Path]:
    return sorted(p for p in root.rglob(pattern) if not (SKIP_DIRS & set(p.parts)))


def _read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def _kicad_cli(env: KiCadEnv, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(env.install.cli), *args], capture_output=True, text=True, timeout=900
    )


def _number_or_text(value: str) -> float | str:
    try:
        return round(float(value), 4) + 0.0
    except ValueError:
        return value


def _pads(root: sexpr.SList) -> list[tuple]:
    """Number, type, shape, position, size, drill and layers of every pad - what must survive
    a format upgrade unchanged."""
    out = []
    for pad in root.find_all("pad"):
        at = pad.find("at")
        size = pad.find("size")
        drill = pad.find("drill")
        layers = pad.find("layers")
        out.append(
            (
                pad.arg(0) or "",
                pad.arg(1) or "",
                pad.arg(2) or "",
                tuple(round(float(v), 4) + 0.0 for v in (at.atoms()[:2] if at else [])),
                tuple(round(float(v), 4) + 0.0 for v in (size.atoms()[:2] if size else [])),
                tuple(_number_or_text(v) for v in drill.atoms()) if drill else (),
                tuple(sorted(layers.atoms())) if layers else (),
            )
        )
    return sorted(out, key=repr)


# -- step: upgrade-footprints ---------------------------------------------------------


def _needs_upgrade(text: str, current: int) -> bool:
    head = text.lstrip()[:40]
    if head.startswith("(module"):
        return True
    try:
        root = sexpr.parse(text).root
        return int(root.get("version") or 0) < current
    except (sexpr.SexprError, ValueError):
        return False


def _current_footprint_version(env: KiCadEnv) -> int:
    stock = env.install.share / "footprints" / "Resistor_SMD.pretty" / "R_0603_1608Metric.kicad_mod"
    try:
        return int(sexpr.load(stock).root.get("version") or 0)
    except (OSError, sexpr.SexprError, ValueError):
        return 0


def plan_upgrade_footprints(library_root: Path, env: KiCadEnv) -> FixPlan:
    plan = FixPlan(project=library_root.name)
    current = _current_footprint_version(env)
    for pretty in [p for p in _walk(library_root, "*.pretty") if p.is_dir()]:
        old = [m for m in sorted(pretty.glob("*.kicad_mod")) if _needs_upgrade(_read(m), current)]
        if not old:
            continue
        with tempfile.TemporaryDirectory(prefix="kcs-fpup-") as tmp:
            out_dir = Path(tmp) / pretty.name
            run = _kicad_cli(env, "fp", "upgrade", "-o", str(out_dir), str(pretty))
            done = 0
            for mod in old:
                result = out_dir / mod.name
                if not result.is_file():
                    detail = (run.stderr or run.stdout).strip().splitlines()[-1:] or ["no output"]
                    plan.skipped.append(
                        Action(
                            "upgrade-footprints",
                            f"{pretty.name}/{mod.stem}",
                            f"KiCad did not convert it ({detail[0]})",
                        )  # fmt: skip
                    )
                    continue
                before, after = _read(mod), _read(result)
                try:
                    same = _pads(sexpr.parse(before).root) == _pads(sexpr.parse(after).root)
                except (sexpr.SexprError, ValueError):
                    same = False
                if not same:
                    plan.skipped.append(
                        Action(
                            "upgrade-footprints",
                            f"{pretty.name}/{mod.stem}",
                            "pads differ after conversion - left as it is",
                        )  # fmt: skip
                    )
                    continue
                if after != before:
                    plan.edits[mod] = (before, after)
                    done += 1
            if done:
                plan.actions.append(
                    Action(
                        "upgrade-footprints",
                        pretty.name,
                        f"{done} footprint(s) converted to the current format; every pad "
                        "(number, position, size) verified unchanged",
                    )  # fmt: skip
                )
    return plan


PLANNERS = {
    "upgrade-footprints": plan_upgrade_footprints,
}
