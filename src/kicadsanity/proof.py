"""Prove a change before it is made: on a throwaway copy of the project, apply it, and let
KiCad judge - ERC, DRC with schematic parity, and every fabrication output compared with the
project as it is now (PLAN-OUTPUTS G4/G6: the same recorder and comparison).

The real project is only read. The copy, and the two recordings made for the comparison, live
in a temp folder and are gone afterwards; the project's own recording history is not touched.

What the proof says, in plain sentences (``lines``), and what stands in the way of making the
change (``problems``): a new ERC or DRC *error*, the board and schematic no longer agreeing,
or - for a change that must not alter the manufactured board - a gerber, drill or placement
file that differs.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import kicadcli, outputs, project
from .fixes import FixPlan
from .kicadenv import KiCadEnv

FABRICATION = ("gerber", "drill", "position", "ipcd356")  # what the fab and the assembler get
SKIP = shutil.ignore_patterns(".git", ".history", "*-backups", "~*.lck", "*.kicad_prl")


@dataclass
class Proof:
    lines: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)  # output files that differ
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.problems


def _rules(name: str, before: kicadcli.RuleReport, after: kicadcli.RuleReport, proof: Proof):
    if not before.ok or not after.ok:
        proof.lines.append(
            f"{name}: could not be run ({(after.error or before.error)[:120]}) - not compared"
        )
        return
    more = {t: (before.by_type.get(t, 0), n) for t, n in after.by_type.items()
            if n > before.by_type.get(t, 0)}  # fmt: skip
    fewer = {t: (n, after.by_type.get(t, 0)) for t, n in before.by_type.items()
             if after.by_type.get(t, 0) < n}  # fmt: skip
    errors_before = before.by_severity.get("error", 0)
    errors_after = after.by_severity.get("error", 0)
    if not more and not fewer:
        proof.lines.append(f"{name}: {before.total} finding(s) before, the same after")
    else:
        bits = [f"{t} {b} -> {a}" for t, (b, a) in sorted({**more, **fewer}.items())]
        proof.lines.append(
            f"{name}: {before.total} finding(s) before, {after.total} after ({'; '.join(bits)})"
        )
    if errors_after > errors_before:
        kinds = ", ".join(sorted(more)) or "see the list"
        proof.problems.append(
            f"{name} would report {errors_after - errors_before} more error(s): {kinds}"
        )
    if name == "DRC":
        parity_before = sum(before.parity_by_type.values())
        parity_after = sum(after.parity_by_type.values())
        if parity_after > parity_before:
            proof.problems.append(
                f"the board and the schematic would no longer agree ({parity_after - parity_before}"
                " more schematic-parity finding(s))"
            )
        else:
            proof.lines.append(
                f"Board and schematic: {parity_after} difference(s), "
                + ("the same as before" if parity_after == parity_before else
                   f"{parity_before - parity_after} fewer than before")
            )  # fmt: skip


def prove(pro: Path, env: KiCadEnv, plan: FixPlan, fabrication_must_not_change: bool = True,
          rules: bool = True) -> Proof:  # fmt: skip
    """Apply ``plan`` to a copy of the project and compare the copy with the project."""
    started = time.perf_counter()
    proof = Proof()
    real = project.read_project(pro)
    with tempfile.TemporaryDirectory(prefix="kcs-proof-") as tmp:
        copy_dir = Path(tmp) / "as-it-would-be" / real.dir.name
        shutil.copytree(real.dir, copy_dir, ignore=SKIP)
        outside = []
        for path, (_before, after) in plan.edits.items():
            try:
                rel = path.resolve().relative_to(real.dir.resolve())
            except ValueError:
                outside.append(path.name)  # a library file: not part of this project's proof
                continue
            target = copy_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "w", encoding="utf-8", newline="") as f:
                f.write(after)
        for path in plan.deletes:
            try:
                (copy_dir / path.resolve().relative_to(real.dir.resolve())).unlink(missing_ok=True)
            except ValueError:
                outside.append(path.name)
        if outside:
            proof.lines.append(
                f"{len(outside)} file(s) outside the project are changed too and are not part "
                "of this proof (the copy's DRC sees the libraries as they are now): "
                + ", ".join(sorted(set(outside))[:5])
            )
        copy = project.read_project(copy_dir / real.pro.name)
        if rules:
            if real.schematic and copy.schematic:
                _rules("ERC", kicadcli.run_erc(env, real.schematic.root_file),
                       kicadcli.run_erc(env, copy.schematic.root_file), proof)  # fmt: skip
            if real.board and copy.board:
                _rules("DRC", kicadcli.run_drc(env, real.board.file),
                       kicadcli.run_drc(env, copy.board.file), proof)  # fmt: skip
        now = outputs.record(real.pro, env, "as it is", "proof", home=Path(tmp) / "out-now")
        then = outputs.record(copy.pro, env, "as it would be", "proof",
                              home=Path(tmp) / "out-then")  # fmt: skip
        report = outputs.compare(now, then)
        made = [f for f in report.outputs if f.kind in FABRICATION]
        touched = [f for f in made if f.status != "same"]
        proof.changed = [f.path for f in report.changed]
        if not touched:
            proof.lines.append(
                f"What is manufactured: all {len(made)} gerber, drill, placement and board "
                "netlist files are the same"
            )
        else:
            names = ", ".join(outputs._short(f.path) for f in touched[:8])
            text = f"what is manufactured would change: {names}"
            (proof.problems if fabrication_must_not_change else proof.lines).append(text)
        for f in report.changed:
            if f in touched and fabrication_must_not_change:
                for d in f.details[:4]:
                    proof.problems.append(f"   {outputs._short(f.path)}: {d}")
                continue
            proof.lines.append(f"Changes in {Path(f.path).name}:")
            proof.lines += [f"   {d}" for d in f.details[:8]]
        for p in now.problems + then.problems:
            proof.lines.append(f"an output could not be made: {p}")
    proof.seconds = round(time.perf_counter() - started, 1)
    proof.lines.append(f"Proved on a copy in {proof.seconds:.0f} s; the copy is gone again.")
    return proof
