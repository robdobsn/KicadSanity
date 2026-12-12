"""Library checks and completeness scores (read-only). Ids: devdocs/CHECKS-AND-FIXES.md."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import fieldnames, libtext, modellink
from .checks import ERROR, INFO, WARNING, Issue
from .gitops import GitStatus
from .kicadenv import KiCadEnv
from .library import LibFootprint, Library, LibSymbol, footprint_homes, resolve_symbol_footprint
from .project import split_lib_id

# footprints that legitimately have no 3D model (PLAN D11)
_NO_MODEL = re.compile(
    r"test.?point|\btp\b|mounting.?hole|fiducial|logo|graphic|net.?tie|solder.?jumper"
    r"|^pad\b|probe|symbol|silk|art\b",
    re.IGNORECASE,
)


def symbol_needs_footprint(sym: LibSymbol) -> bool:
    """Power, graphic-only and deliberately generic symbols are exempt (PLAN D11)."""
    if sym.is_power or sym.pin_count == 0:
        return False
    return not (sym.has_footprint_filters and not sym.footprint)


def footprint_needs_model(fp: LibFootprint, lib_name: str) -> bool:
    if "board_only" in fp.attrs or fp.pad_count == 0:
        return False
    return not (_NO_MODEL.search(fp.name) or _NO_MODEL.search(lib_name))


@dataclass
class Completeness:
    symbols_total: int = 0
    symbols_with_footprint: int = 0
    footprints_total: int = 0
    footprints_with_model: int = 0

    @staticmethod
    def _pct(part: int, whole: int) -> int | None:
        return None if whole == 0 else round(100 * part / whole)

    @property
    def symbols_pct(self) -> int | None:
        return self._pct(self.symbols_with_footprint, self.symbols_total)

    @property
    def footprints_pct(self) -> int | None:
        return self._pct(self.footprints_with_model, self.footprints_total)

    def to_dict(self) -> dict:
        return {
            "symbols_total": self.symbols_total,
            "symbols_with_footprint": self.symbols_with_footprint,
            "symbols_pct": self.symbols_pct,
            "footprints_total": self.footprints_total,
            "footprints_with_model": self.footprints_with_model,
            "footprints_pct": self.footprints_pct,
        }


def linked_here(m, home: modellink.Home) -> bool:
    """Is model reference ``m`` (a ModelRef) the way this library's models should be: KiCad's
    own, or a file in the library's model folder reached through its own path variable?"""
    if m.kind == "stock":
        return True
    return (m.kind == "library" and bool(home.variable) and m.variable == home.variable
            and home.owns(m.path))  # fmt: skip


def how_reached(m) -> str:
    """How a model reference that is not linked properly reaches its model, in plain words."""
    if m.kind == "embedded":
        return "is embedded in the footprint"
    if m.kind == "library":
        return f"is a file reached through ${{{m.variable}}}"
    return "is a file reached by a path that works on this computer only"


def check_library(lib: Library, env: KiCadEnv, git: GitStatus) -> tuple[list[Issue], Completeness]:
    issues: list[Issue] = []
    add = issues.append
    score = Completeness()

    if not lib.present:
        add(Issue("L-PRES-01", ERROR, lib.name, "library folder is missing or empty", ["F-CLONE"]))
        return issues, score

    # -- git ---------------------------------------------------------------------------
    if not git.is_repo:
        add(
            Issue(
                "L-GIT-03",
                WARNING,
                lib.name,
                "not a git repository: fixes are unavailable here (git gate)",
            )
        )
    elif not git.has_commits:
        add(
            Issue(
                "L-GIT-03",
                WARNING,
                lib.name,
                "git repository has no baseline commit yet: fixes are unavailable (git gate)",
                ["F-COMMIT"],
            )
        )
    else:
        if git.behind:
            add(
                Issue(
                    "L-GIT-01",
                    WARNING,
                    lib.name,
                    f"behind upstream by {git.behind} commit(s)",
                    ["F-PULL"],
                )
            )
        if git.modified or git.untracked or git.ahead:
            add(Issue("L-GIT-02", INFO, lib.name, git.summary, ["F-COMMIT", "F-PUSH"]))

    if not lib.has_manifest:
        add(Issue("L-MAN-01", INFO, lib.name, "no kicad-library.toml manifest", ["F-MANIFEST"]))

    # -- registration ------------------------------------------------------------------
    for sub in [*lib.symbol_libs, *lib.footprint_libs]:
        kind = "symbol" if sub in lib.symbol_libs else "footprint"
        for error in sub.errors:
            add(Issue("P-PARSE-01", ERROR, sub.path.name, f"does not parse: {error}"))
        if not sub.nicknames:
            add(
                Issue(
                    "L-REG-01",
                    WARNING,
                    sub.path.name,
                    f"{kind} library is not registered in KiCad's global table",
                    ["F-REGISTER"],
                )
            )
        elif "${" not in sub.registered_uri and "$(" not in sub.registered_uri:
            add(
                Issue(
                    "L-REG-02",
                    INFO,
                    sub.path.name,
                    f"registered as '{sub.nicknames[0]}' with an absolute path, "
                    "not a path variable",
                    ["F-REGISTER"],
                )
            )
        for nick in sub.nicknames:
            if " " in nick:
                add(
                    Issue(
                        "L-REG-05",
                        INFO,
                        sub.path.name,
                        f"nickname '{nick}' contains spaces (allowed, but awkward in lib ids)",
                    )
                )

    # -- symbols -----------------------------------------------------------------------
    referenced: set[str] = set()  # footprint names used by this library's symbols
    pad_numbers_seen: dict[Path, set[str]] = {}  # this scan only: each footprint read once
    for sym_lib, sym in lib.symbols:
        target = f"{sym_lib.default_nickname}:{sym.name}"
        state, detail = resolve_symbol_footprint(sym.footprint, lib, env)
        if sym.footprint:
            referenced.add(sym.footprint.split(":")[-1])
        for number, names in sym.clashing_pin_numbers().items():
            add(
                Issue(
                    "L-SYM-04",
                    ERROR,
                    target,
                    f"pin number {number} is used by pins with different names "
                    f"({', '.join(n or '(unnamed)' for n in names)}): on a board they are one "
                    "pad, so these signals would be shorted",
                    evidence={"number": number, "names": names},
                )
            )
        field_ops = fieldnames.plan(sym.fields)
        if not field_ops.empty:
            add(Issue("L-FIELD-01", WARNING, target, fieldnames.issue_text(field_ops),
                      ["F-FIELDNAMES"]))  # fmt: skip
        if sym.untyped:
            add(
                Issue(
                    "L-SYM-05",
                    WARNING,
                    target,
                    f"{sym.untyped}: on every board that uses it, ERC warns about each connection",
                    ["F-PINTYPES"],
                )
            )
        if not sym.is_power and not sym.extends:  # what a person reading the library sees
            value = sym.fields.get("Value", "")
            if libtext.value_wanted(sym.name, sym.fields):
                add(Issue("L-SYM-07", WARNING, target,
                          (f"Value is the part number '{value}', not the value: "
                           "the library shows no resistance / capacitance / inductance, and a "
                           "part placed from it starts on the part number")
                          if value else "Value is empty", ["F-LIBTEXT"]))  # fmt: skip
            if libtext.description_wanted(sym.fields):
                desc = sym.fields.get("Description", "").strip()
                add(Issue("L-SYM-08", INFO, target,
                          (f"Description says no more than '{desc}'" if desc else "no Description")
                          + ": tolerance, rating, package and type are not shown",
                          ["F-LIBTEXT"]))  # fmt: skip
        if not symbol_needs_footprint(sym) or sym.extends:
            continue  # derived symbols inherit their parent's footprint
        if state in ("ok", "stock"):
            pads = _pad_numbers(sym.footprint, env, pad_numbers_seen)
            missing = sorted({n for n, _ in sym.pins if n} - pads) if pads else []
            if missing:
                named = {n: name for n, name in sym.pins}
                said = ", ".join(f"{n}" + (f" ({named[n]})" if named.get(n) not in (None, "", n,
                                 "~") else "") for n in missing[:6])  # fmt: skip
                more = f" and {len(missing) - 6} more" if len(missing) > 6 else ""
                # Seen for real (robot-proto-a, 2026-11-15): EasyEDA's TF PUSH numbered its
                # card-detect pin 9 where the footprint's pad is "CD", MAX98357's SD_MODE 1
                # where the ball is A1 - Update PCB left both pads with no net
                pins = "pin" if len(missing) == 1 else "pins"
                have = "has" if len(missing) == 1 else "have"
                add(Issue("L-SYM-09", ERROR, target,
                          f"{pins} {said}{more} {have} no pad of that number on {sym.footprint}: "
                          "KiCad's Update PCB from Schematic leaves the pad unconnected "
                          "(renumber the pin to the pad's number)",
                          evidence={"pins": missing}))  # fmt: skip
        score.symbols_total += 1
        if state in ("ok", "stock"):
            score.symbols_with_footprint += 1
        if state == "ok":  # an imported copy of a stock footprint: the boards swap it, and
            # KiCad's Update Symbols from Library puts it back (2026-10-08)
            from .fixes import stock_footprint_for_symbol

            found = stock_footprint_for_symbol(sym.footprint, sym.fields.get("Reference", ""),
                                               env.global_tables())  # fmt: skip
            if found is not None:
                stock, why_not = found
                add(Issue("L-SYM-06", WARNING if not why_not else INFO, target,
                          f"footprint '{sym.footprint}' is an imported copy of KiCad's "
                          f"{stock}" + (f" ({why_not})" if why_not else ": every board placed "
                          "from this symbol starts on the copy, and KiCad's Update Symbols "
                          "from Library puts the copy back on boards already swapped"),
                          [] if why_not else ["F-SWAP"]))  # fmt: skip
        if state == "empty":
            # a footprint of the symbol's own name in this library is the one meant (Kicad-Libs
            # SK6812Side, 2026-10-17: the field was never filled in)
            homes = footprint_homes(sym.name, lib)
            add(Issue("L-SYM-02", WARNING, target,
                      "symbol has no footprint" + (f" - '{homes[0].nicknames[0]}:{sym.name}' "
                      "is in this library under the same name" if len(homes) == 1 else ""),
                      ["F-FPFIELD"] if len(homes) == 1 else []))  # fmt: skip
        elif state not in ("ok", "stock"):  # (a stock footprint resolves: KiCad's own)
            fixers = {"unregistered": ["F-REGISTER"], "bare": ["F-FPFIELD"],
                      "renamed": ["F-FPFIELD"]}.get(state, [])  # fmt: skip
            add(
                Issue(
                    "L-SYM-01",
                    WARNING,
                    target,
                    f"footprint '{sym.footprint}' does not resolve: {detail}",
                    fixers,
                    {"state": state},
                )
            )

    # -- footprints --------------------------------------------------------------------
    model_files_used: set[str] = set()
    home = modellink.home_for(lib.root, env)
    for fp_lib, fp in lib.footprints:
        target = f"{fp_lib.default_nickname}:{fp.name}"
        good = [m for m in fp.models if m.kind in ("library", "stock", "embedded", "external")]
        for m in fp.models:
            if m.path is not None:
                model_files_used.add(m.path.name.lower())
            if m.kind == "missing":
                add(
                    Issue(
                        "L-FP-01",
                        WARNING,
                        target,
                        f"3D model does not resolve: {m.ref} ({m.detail})",
                        ["F-MODEL-FETCH", "F-MODEL-LINK"],
                    )
                )
            elif not linked_here(m, home):
                add(
                    Issue(
                        "L-FP-02",
                        WARNING,
                        target,
                        f"3D model {how_reached(m)}, not a file in "
                        f"{home.folder.name if home.folder else '<Nick>.3dshapes'} linked through "
                        f"${{{home.variable or 'LIBRARY_VARIABLE'}}}: {m.ref}",
                        ["F-MODEL-LINK"],
                        {"kind": m.kind},
                    )
                )
        if fp.courtyard_problem:
            add(
                Issue(
                    "L-FP-04",
                    WARNING,
                    target,
                    f"{fp.courtyard_problem}: KiCad cannot tell when this part sits on top "
                    "of another",
                    ["F-COURTYARD"],
                )
            )
        # KiCad's DRC holds every board copy to its library copy, type included: a board
        # copy given a type (F-ATTR) no longer matched its library (2026-10-08)
        unlisted = {"exclude_from_pos_files", "exclude_from_bom"} <= set(fp.attrs)
        if fp.pad_count and not {"smd", "through_hole"} & set(fp.attrs) and not unlisted:
            add(
                Issue(
                    "L-FP-05",
                    WARNING,
                    target,
                    "footprint type (SMD / through-hole) not set: every board copy KiCad "
                    "places from it has none either, and one given a type on the board no "
                    "longer matches its library",
                    ["F-ATTR"],
                )
            )
        if not footprint_needs_model(fp, fp_lib.path.stem):
            continue
        score.footprints_total += 1
        if good:
            score.footprints_with_model += 1
        elif not fp.models:
            add(
                Issue(
                    "L-FP-03",
                    WARNING,
                    target,
                    "footprint has no 3D model",
                    ["F-MODEL-FETCH", "F-MODEL-BORROW"],
                )
            )
        if fp.name not in referenced:
            add(
                Issue(
                    "L-ORPH-01",
                    INFO,
                    target,
                    "footprint is not referenced by any symbol in this library",
                )
            )

    # -- loose files -------------------------------------------------------------------
    for model in lib.model_files:
        if model.name.lower() not in model_files_used:
            add(
                Issue(
                    "L-ORPH-02",
                    INFO,
                    model.relative_to(lib.root).as_posix(),  # the same on every system
                    "3D model file is not referenced by any footprint in this library",
                    ["F-MODEL-PRUNE"],
                )
            )
    converted = {s.path.stem.lower() for s in lib.symbol_libs if not s.folder_style}
    for legacy in lib.legacy_files:
        redundant = legacy.suffix.lower() in (".lib", ".dcm") and legacy.stem.lower() in converted
        add(
            Issue(
                "L-LEG-01",
                WARNING,
                str(legacy.relative_to(lib.root)),
                "legacy KiCad library file"
                + (" (redundant: a converted .kicad_sym of the same name exists)" * redundant),
                ["F-CONSOLIDATE"] if redundant else ["F-UPGRADE-LIB", "F-CONSOLIDATE"],
            )
        )
    return issues, score


def _pad_numbers(footprint: str, env, seen: dict) -> set[str]:
    """The pad numbers of the footprint a Footprint field names (KiCad's tables), or an empty
    set when it cannot be read. ``seen`` holds what this scan has read already."""
    nick, name = split_lib_id(footprint)
    row = env.global_tables().footprints.get(nick) if nick else None
    if row is None or row.path is None:
        return set()
    path = row.path / f"{name}.kicad_mod"
    if path not in seen:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            text = ""
        seen[path] = {n for n in re.findall(r'\(pad "([^"]*)"', text) if n}
    return seen[path]
