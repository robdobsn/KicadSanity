"""Audit a library against an earlier git revision: did anything that MATTERS change?

Deliberately independent of the code that makes changes (tidy / promote): it reads the library
as it was at a base revision and as it is now, and compares what is physically and
electrically significant -

  footprints  every pad (number, type, shape, position, angle, size, drill, layers), the
              number of graphic items per layer, the 3D model references
  symbols     every pin (number, name, electrical type, position, length) and the Footprint
              field; legacy ``.lib`` files at the base are read through KiCad's own converter

- by NAME, wherever the part lives, so moving parts between files is not a change, while a
moved pad or renumbered pin is. Parts that disappeared are listed for a human to approve.
"""

from __future__ import annotations

import subprocess
import tempfile
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import sexpr
from .kicadenv import KiCadEnv

SKIP_DIRS = {".git", ".history", ".venv"}
_GRAPHICS = ("fp_line", "fp_circle", "fp_arc", "fp_poly", "fp_rect", "fp_curve")


def _num(text: str) -> float:
    try:
        return round(float(text), 4) + 0.0
    except ValueError:
        return 0.0


def _files(root: Path, pattern: str) -> list[Path]:
    return sorted(p for p in root.rglob(pattern) if not (SKIP_DIRS & set(p.parts)))


def footprint_signature(root: sexpr.SList) -> dict:
    pads = []
    for pad in root.find_all("pad"):
        at = [_num(v) for v in (pad.find("at").atoms() if pad.find("at") else [])] + [0.0] * 3
        size = [_num(v) for v in (pad.find("size").atoms() if pad.find("size") else [])]
        drill = pad.find("drill")
        layers = pad.find("layers")
        pads.append(
            (
                pad.arg(0) or "",
                pad.arg(1) or "",
                pad.arg(2) or "",
                tuple(at[:3]),
                tuple(size[:2]),
                tuple(
                    _num(v) if v.replace(".", "").replace("-", "").isdigit() else v
                    for v in (drill.atoms() if drill else [])
                ),  # fmt: skip
                tuple(sorted(layers.atoms())) if layers else (),
            )
        )
    graphics = Counter()
    for item in root.lists():
        if item.head in _GRAPHICS:
            graphics[(item.head, item.get("layer") or "")] += 1
    models = sorted(m.arg(0) or "" for m in root.find_all("model"))
    return {"pads": sorted(pads, key=repr), "graphics": dict(graphics), "models": models}


def symbol_signature(node: sexpr.SList) -> dict:
    pins = []
    for n in node.walk():
        if n.head == "pin" and n.find("number") is not None:
            at = [_num(v) for v in (n.find("at").atoms() if n.find("at") else [])] + [0.0] * 3
            pins.append(
                (
                    n.find("number").arg(0) or "",
                    (n.get("name") or "").replace("~", ""),  # "~" is the legacy spelling of ""
                    n.arg(0) or "",
                    tuple(at[:3]),
                    _num(n.get("length") or "0"),
                )
            )
    return {"pins": sorted(pins, key=repr), "footprint": node.prop("Footprint") or ""}


def _read_state(root: Path, env: KiCadEnv) -> tuple[dict, dict, list[str]]:
    """({footprint name: [(where, signature)]}, {symbol name: [...]}, problems)"""
    footprints: dict[str, list] = defaultdict(list)
    symbols: dict[str, list] = defaultdict(list)
    problems: list[str] = []
    for mod in _files(root, "*.kicad_mod"):
        where = mod.parent.relative_to(root).as_posix()
        try:
            footprints[mod.stem].append((where, footprint_signature(sexpr.load(mod).root)))
        except (sexpr.SexprError, OSError, UnicodeDecodeError) as e:
            problems.append(f"{where}/{mod.name}: {e}")
    sources = [(p, p) for p in _files(root, "*.kicad_sym")]
    with tempfile.TemporaryDirectory(prefix="kcs-audit-") as tmp:
        for index, lib in enumerate(_files(root, "*.lib")):
            converted = Path(tmp) / f"{index}.kicad_sym"
            subprocess.run(
                [str(env.install.cli), "sym", "upgrade", "-o", str(converted), str(lib)],
                capture_output=True, timeout=300,
            )  # fmt: skip
            if converted.is_file():
                sources.append((converted, lib))
            else:
                problems.append(f"{lib.relative_to(root).as_posix()}: KiCad could not read it")
        for file, shown in sources:
            where = shown.relative_to(root).as_posix()
            try:
                for node in sexpr.load(file).root.find_all("symbol"):
                    symbols[node.arg(0) or ""].append((where, symbol_signature(node)))
            except (sexpr.SexprError, OSError, UnicodeDecodeError) as e:
                problems.append(f"{where}: {e}")
    return footprints, symbols, problems


@dataclass
class Audit:
    base: str
    unchanged: int = 0
    moved: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)  # something significant differs
    cosmetic: list[str] = field(default_factory=list)  # graphics count / model refs only
    removed: list[str] = field(default_factory=list)
    # the name survives, but there used to be a DIFFERENT part of the same name and it is gone
    variants_dropped: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.changed and not self.problems

    @property
    def needs_decision(self) -> bool:
        """Nothing was altered by accident, but parts are gone: a person has to agree."""
        return bool(self.removed or self.variants_dropped)


def _differences(kind: str, before: dict, after: dict) -> tuple[list[str], list[str]]:
    """(significant, cosmetic) differences between two signatures."""
    hard, soft = [], []
    if kind == "footprint":
        if before["pads"] != after["pads"]:
            gone = [p for p in before["pads"] if p not in after["pads"]]
            new = [p for p in after["pads"] if p not in before["pads"]]
            fields = ("number", "type", "shape", "position", "size", "drill", "layers")
            notes = []
            for old_pad in gone[:4]:
                twin = next((p for p in new if p[0] == old_pad[0]), None)
                if twin is None:
                    notes.append(f"pad {old_pad[0]} is gone")
                    continue
                notes += [
                    f"pad {old_pad[0]} {label}: {a} -> {b}"
                    for label, a, b in zip(fields, old_pad, twin, strict=True)
                    if a != b
                ]
            extra = len(new) - len(gone)
            if extra > 0:
                notes.append(f"{extra} pad(s) added")
            hard.append("PADS differ: " + "; ".join(notes))
        if before["graphics"] != after["graphics"]:
            soft.append("graphic item counts differ")
        if before["models"] != after["models"]:
            soft.append(f"3D model refs: {before['models']} -> {after['models']}")
    else:
        if before["pins"] != after["pins"]:
            # electrically: which (number, name, type) exist - apart from where they are drawn
            was = sorted({(p[0], p[1], p[2]) for p in before["pins"]})
            now = sorted({(p[0], p[1], p[2]) for p in after["pins"]})
            if was == now:
                hard.append("same pin numbers, names and types, but the pins are DRAWN in "
                            "different places")  # fmt: skip
            else:
                gone = ["/".join(p) for p in was if p not in now]
                new = ["/".join(p) for p in now if p not in was]
                more = " ..." if len(gone) > 6 or len(new) > 6 else ""
                hard.append(f"PINS differ (number/name/type): was {gone[:6]} now {new[:6]}{more}")
        if before["footprint"] != after["footprint"]:
            soft.append(f"Footprint field: '{before['footprint']}' -> '{after['footprint']}'")
    return hard, soft


def default_base(library_root: Path) -> str:
    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(library_root), *args], capture_output=True,
                              text=True).stdout.strip()  # fmt: skip

    head = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    for candidate in (head, "origin/master", "origin/main", "master", "main"):
        if candidate and git("rev-parse", "--verify", "-q", candidate):
            return candidate
    return "HEAD"


def audit_library(library_root: Path, env: KiCadEnv, base: str | None = None) -> Audit:
    base = base or default_base(library_root)
    result = Audit(base=base)
    with tempfile.TemporaryDirectory(prefix="kcs-audit-base-") as tmp:
        archive = Path(tmp) / "base.zip"
        made = subprocess.run(
            ["git", "-C", str(library_root), "archive", "--format=zip", "-o", str(archive), base],
            capture_output=True, text=True,
        )  # fmt: skip
        if made.returncode != 0:
            result.problems.append(f"cannot read revision '{base}': {made.stderr.strip()}")
            return result
        old_root = Path(tmp) / "base"
        with zipfile.ZipFile(archive) as z:
            z.extractall(old_root)
        old_fp, old_sym, old_problems = _read_state(old_root, env)
    new_fp, new_sym, new_problems = _read_state(library_root, env)
    result.problems += [f"now: {p}" for p in new_problems]
    # (files unreadable at the base are not this change's fault, but are worth knowing)
    result.problems += [f"at {base}: {p}" for p in old_problems if p not in new_problems]

    for kind, old, new in (("footprint", old_fp, new_fp), ("symbol", old_sym, new_sym)):
        for name, occurrences in sorted(old.items()):
            current = new.get(name)
            if not current:
                where = ", ".join(sorted({w for w, _ in occurrences}))
                result.removed.append(f"{kind} {name}  (was in {where})")
                continue
            for where, signature in occurrences:
                exact = [w for w, s in current if s == signature]
                if exact:
                    if where in exact:
                        result.unchanged += 1
                    else:
                        result.moved.append(f"{kind} {name}: {where} -> {exact[0]}")
                    continue
                # compare with the closest surviving copy
                best = min(current, key=lambda c: len(_differences(kind, signature, c[1])[0]))
                hard, soft = _differences(kind, signature, best[1])
                label = f"{kind} {name} ({where} -> {best[0]})"
                survivor_is_old = any(s == best[1] for _, s in occurrences)
                if hard and survivor_is_old:
                    # there were several DIFFERENT parts with this name; this one is gone
                    result.variants_dropped.append(f"{label}: " + "; ".join(hard + soft))
                elif hard:
                    result.changed.append(f"{label}: " + "; ".join(hard + soft))
                else:
                    result.cosmetic.append(f"{label}: " + "; ".join(soft))
        for name in sorted(set(new) - set(old)):
            result.added.append(f"{kind} {name}  (in {new[name][0][0]})")
    return result
