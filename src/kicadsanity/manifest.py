"""The library manifest: ``kicad-library.toml`` in a library's root - the policy the checks
read and the operations aim at.

A library declares its *role* (base: shared and authoritative; personal), its *target
layout* (the few sub-libraries everything should end up in), where each present sub-library
belongs (``[homes]``: a target, ``keep`` for one that stays as it is, ``later`` for one that
is left until every board is known - decision 0), and *deprecations* (an old lib id and the
one to use instead). ``propose()`` writes a first draft from what is found, for a person to
edit; nothing moves until they ask.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import gitops
from .catalogue import FOOTPRINT, MODEL, SYMBOL, Catalogue

FILE = "kicad-library.toml"
KEEP, LATER = "keep", "later"


@dataclass
class Manifest:
    role: str = "personal"  # "base" | "personal"
    symbol_target: str = ""  # sub-library file name every symbol should live in
    footprint_target: str = ""  # .pretty folder every footprint should live in
    homes: dict[str, str] = field(default_factory=dict)  # sub-library -> target | keep | later
    deprecated: dict[str, str] = field(default_factory=dict)  # old lib id -> replacement
    waived: dict[str, str] = field(default_factory=dict)  # "CHECK target" -> why (waivers)
    notes: str = ""
    # False: changes go straight onto the default branch, though the library has a remote -
    # one person's library, nobody to review them (2026-10-21); see gitops
    review_branches: bool = True
    # the KiCad path variable for the library's root, the same on every computer: footprints
    # link their 3D models through it (${SHARED_LIB}/Shared.3dshapes/X.step), and a
    # board stores that path as written (GUIDELINES section 2, 2026-10-27)
    variable: str = ""

    @property
    def model_folder(self) -> str:
        """The folder the footprint target's 3D models live in: ``<Nick>.3dshapes``."""
        stem = self.footprint_target.removesuffix(".pretty")
        return f"{stem}.3dshapes" if stem else ""

    def home_of(self, sub_library: str, kind: str) -> str:
        """Where a sub-library's entities belong: a target, KEEP, LATER, or '' (no policy)."""
        if sub_library in self.homes:
            return self.homes[sub_library]
        target = self.symbol_target if kind == SYMBOL else self.footprint_target
        return target if target and sub_library != target else ""


def read(root: Path) -> Manifest | None:
    path = root / FILE
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    layout = data.get("layout", {})
    return Manifest(
        role=data.get("role", "personal"),
        symbol_target=layout.get("symbols", ""),
        footprint_target=layout.get("footprints", ""),
        homes=dict(data.get("homes", {})),
        deprecated=dict(data.get("deprecated", {})),
        waived={str(k): str(v) for k, v in data.get("waived", {}).items()},
        notes=data.get("notes", ""),
        review_branches=data.get("review_branches", True) is not False,
        variable=str(data.get("variable", "")),
    )


def variable_name(root: Path) -> str:
    """A path variable name for a library folder: shared-kicad-library -> SHARED_LIB."""
    words = [w for w in re.split(r"[^A-Za-z0-9]+", root.name.upper()) if w]
    words = [w for w in words if w not in ("KICAD", "LIBRARY", "LIBRARIES", "LIB", "LIBS")]
    return "_".join(words or ["MY"]) + "_LIB"


def _q(text: str) -> str:
    return json.dumps(text)


def text(m: Manifest) -> str:
    out = [
        "# KiCadSanity library manifest. Edit freely; the dashboard reads it on every scan.",
        "#   role:        base (shared, authoritative) or personal",
        "#   [layout]:    the few sub-libraries everything should end up in",
        "#   [homes]:     where each present sub-library belongs - a target, keep (stays as",
        "#                it is) or later (left until every board is known)",
        "#   [deprecated]: an old lib id and the one to use instead",
        "#   review_branches: false - KiCadSanity writes changes straight onto the default",
        "#                branch (no branch for review first)",
        "#   variable:    the KiCad path variable for this library's folder, the same name on",
        "#                every computer; footprints link 3D models through it",
        "",
        f"role = {_q(m.role)}",
    ]
    if m.variable:
        out.append(f"variable = {_q(m.variable)}")
    if not m.review_branches:
        out.append("review_branches = false")
    if m.notes:
        out.append(f"notes = {_q(m.notes)}")
    out += [
        "",
        "[layout]",
        f"symbols = {_q(m.symbol_target)}",
        f"footprints = {_q(m.footprint_target)}",
        "",
    ]
    out.append("[homes]")
    for sub, home in sorted(m.homes.items()):
        out.append(f"{_q(sub)} = {_q(home)}")
    out += ["", "[deprecated]"]
    for old, new in sorted(m.deprecated.items()):
        out.append(f"{_q(old)} = {_q(new)}")
    if m.waived:
        out += ["", "# findings judged acceptable, with why: \"CHECK target\" (* = every target)",
                "[waived]"]  # fmt: skip
        for k, why in sorted(m.waived.items()):
            out.append(f"{_q(k)} = {_q(why)}")
    out.append("")
    return "\n".join(out)


def propose(root: Path, cat: Catalogue, stock_copies: set[str] = frozenset()) -> Manifest:
    """A first draft from what is there: the biggest registered symbol file and .pretty as
    the targets; graphics folders kept; old stock copies and unregistered single-part files
    left for later; everything else bound for the target."""
    mine = [e for e in cat.entities if e.root == str(root)]
    git = gitops.status(root)
    m = Manifest(role="base" if git.remote_url else "personal")
    by_sub: dict[str, list] = {}
    for e in mine:
        by_sub.setdefault(e.sub_library, []).append(e)

    def kind_of(es) -> str:
        kinds = {e.kind for e in es}
        return FOOTPRINT if FOOTPRINT in kinds else SYMBOL if SYMBOL in kinds else MODEL

    def biggest(kind: str) -> str:
        candidates = [(len([e for e in es if e.kind == kind]), bool(es[0].nicknames), sub)
                      for sub, es in by_sub.items() if es and kind_of(es) == kind
                      and "/" not in sub]  # fmt: skip
        registered = [c for c in candidates if c[1]]
        pool = registered or candidates
        best = max(pool)[2] if pool else ""
        if kind == SYMBOL and best:  # the canonical form is a .kicad_symdir: prefer, else name one
            dirs = [c for c in candidates if c[2].endswith(".kicad_symdir")]
            return max(dirs)[2] if dirs else best.removesuffix(".kicad_sym") + ".kicad_symdir"
        return best

    def stem(sub: str) -> str:
        for suffix in (".kicad_symdir", ".kicad_sym", ".pretty"):
            sub = sub.removesuffix(suffix)
        return sub

    m.symbol_target = biggest(SYMBOL)
    # the footprint target is the .pretty of the same name as the symbol target when there is
    # one (one nickname for both, as KiCad users expect), else the biggest
    same = f"{stem(m.symbol_target)}.pretty" if m.symbol_target else ""
    m.footprint_target = same if same in by_sub else biggest(FOOTPRINT)
    m.variable = variable_name(root)
    for sub, es in sorted(by_sub.items()):
        kind = kind_of(es)
        if kind == MODEL:
            # the footprint target's own .3dshapes is where models live; other folders wait
            m.homes[sub] = KEEP if sub == m.model_folder else LATER
        elif sub in (m.symbol_target, m.footprint_target):
            continue
        elif sub in stock_copies:
            m.homes[sub] = LATER
        elif re.search(r"(^|[_\-])(graphics?|logos?|art|silk)([_\-]|$)", stem(sub).lower()):
            m.homes[sub] = KEEP
        else:
            m.homes[sub] = m.symbol_target if kind == SYMBOL else m.footprint_target
    return m
