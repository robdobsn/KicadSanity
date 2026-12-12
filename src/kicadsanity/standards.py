"""Standard parts (PLAN-STANDARDS S1): the list, read from every library and merged, and the
matching of a placed part against it.

A library may hold ``standard-parts.toml`` beside ``kicad-library.toml``: one ``[[standard]]``
per part to use for a kind, package and value (passives) or for a role, by part number
(everything else); ``[[retired]]`` for former standards; ``[values].same`` for spellings that
mean one value. The lists of all libraries are merged; a value two libraries give different
parts is a conflict, reported and never resolved here.

A placed part is in exactly one state against the merged list: ``standard`` (the standard
part, on the standard footprint), ``special`` (a ``Special`` field says why it is not),
``non-standard`` (a standard exists and this is not it), ``retired`` (a former standard with
a reason to move off it), or ``other`` (nothing to say). Nothing here writes anything.
"""

from __future__ import annotations

import math
import re
import tomllib
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import replace, sexpr
from .checks import INFO, WARNING, Issue
from .fixes import Action, FixPlan, _Docs
from .project import Project, instance_reference

FILE = "standard-parts.toml"
STANDARD, SPECIAL, NON_STANDARD, RETIRED, OTHER = (
    "standard", "special", "non-standard", "retired", "other",
)  # fmt: skip
SPECIAL_FIELD = "Special"
STANDARD_FIELD = "Standard"

CORE, KIT = "core", "kit"  # a standard's tier: always on the feeders, or loaded for a run

# value kinds by reference prefix: these match on package + value; everything else on MPN
VALUE_KINDS = ("R", "C", "L", "FB")

# footprint names that mean a package: KiCad's metric-named stock footprints and the usual
# imperial names (R0603, C_0603_1608Metric, L_0805_2012Metric ...)
_PACKAGES = {
    "0201": ("0201", "0603Metric"), "0402": ("0402", "1005Metric"), "0603": ("0603", "1608Metric"),
    "0805": ("0805", "2012Metric"), "1206": ("1206", "3216Metric"), "1210": ("1210", "3225Metric"),
    "2010": ("2010", "5025Metric"), "2512": ("2512", "6332Metric"),
}  # fmt: skip
_METRIC_FIRST = {m: p for p, (_, m) in _PACKAGES.items()}

_MULT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3,
         "M": 1e6, "G": 1e9, "R": 1.0, "": 1.0}  # fmt: skip
_UNIT_WORDS = ("ohms", "ohm", "farad", "henry", "Ω", "Ω", "F", "H", "f", "h")
_UNIT_OF = {"ohms": "R", "ohm": "R", "Ω": "R", "Ω": "R", "farad": "F", "henry": "H",
            "F": "F", "H": "H", "f": "F", "h": "H"}  # fmt: skip


@dataclass
class Standard:
    mpn: str
    lcsc: str = ""
    kind: str = ""  # reference prefix: R, C, L, D, Q, U, J, SW, FB, Y ...
    package: str = ""  # 0603 ... for value kinds
    value: str = ""  # canonical spelling, for value kinds
    role: str = ""  # a few words, for the others ("LDO 3.3V 600mA")
    footprint: str = ""  # Library:Footprint the part should be on
    aliases: list[str] = field(default_factory=list)  # spellings that mean this part
    note: str = ""
    since: str = ""
    previous: list[dict] = field(default_factory=list)  # [{mpn, lcsc, until}]
    source: str = ""  # the library folder whose file names it
    # core: always loaded on the pick-and-place machine's feeders; kit: loaded for a run of
    # the boards that need it (2026-10-21: the standards are the parts left on feeders)
    tier: str = "core"

    @property
    def is_value_kind(self) -> bool:
        # an R, C, L or FB given a role and no value is matched by part number, like an IC
        # (a power inductor: its value says little, its footprint's name no package)
        return self.kind in VALUE_KINDS and bool(self.value)

    @property
    def label(self) -> str:
        if self.is_value_kind:
            return f"{self.kind} {self.value} {self.package}"
        return self.role or self.mpn

    def names(self) -> set[str]:
        return {_key(self.mpn), *(_key(a) for a in self.aliases)}


@dataclass
class Retired:
    mpn: str
    lcsc: str = ""
    kind: str = ""
    package: str = ""
    value: str = ""
    retired: str = ""
    reason: str = ""  # set: boards still on it are told (P-STD-06)
    successor: str = ""
    source: str = ""


@dataclass
class Merged:
    standards: list[Standard] = field(default_factory=list)
    retired: list[Retired] = field(default_factory=list)
    same: list[list[str]] = field(default_factory=list)  # spellings that mean one value
    conflicts: list[str] = field(default_factory=list)
    sources: list[Path] = field(default_factory=list)  # the files read
    problems: list[str] = field(default_factory=list)  # files that could not be read

    def find(self, kind: str, package: str, value: str) -> Standard | None:
        """The standard for a value kind (R, C ...), package and value, spelt anyhow."""
        for s in self.standards:
            if (
                s.is_value_kind
                and s.kind == kind
                and s.package == package
                and same_value(s.value, value, self.same)
            ):
                return s
        return None

    def find_mpn(self, mpn: str) -> Standard | None:
        key = _key(mpn)
        if not key:
            return None
        for s in self.standards:
            if key in s.names():
                return s
        return None

    def find_lcsc(self, lcsc: str) -> Standard | None:
        code = lcsc.strip().upper()
        if not code:
            return None
        for s in self.standards:
            if s.lcsc and s.lcsc.upper() == code:
                return s
        return None

    def find_retired(self, mpn: str, lcsc: str) -> Retired | None:
        key, code = _key(mpn), lcsc.strip().upper()
        for r in self.retired:
            if (key and _key(r.mpn) == key) or (code and r.lcsc.upper() == code):
                return r
        return None


# -- values ------------------------------------------------------------------------------


def _key(text: str) -> str:
    """Part numbers compared without case, spaces or punctuation."""
    return re.sub(r"[\s_\-/().,]", "", text or "").upper()


def _vkey(text: str) -> str:
    """Value texts compared without case or spaces - the dot stays (2.2k is not 22k)."""
    return (text or "").replace(" ", "").upper()


def _spellkey(text: str) -> str:
    """A spelling, ignoring what is only display: case, spaces, a trailing ohm sign or R
    (``100k`` = ``100kΩ`` = ``100K``; ``0R`` = ``0Ω`` = ``0``). 2026-10-07: the ohm sign is
    hard to type, so the file spells values without it and the tool shows it."""
    k = _vkey(text).rstrip("ΩΩ")
    return k[:-1] if len(k) > 1 and k.endswith("R") and k[-2].isdigit() else k


def display_value(standard: Standard) -> str:
    """The value as shown to a person: resistors and beads get their ohm sign."""
    v = standard.value
    if standard.kind in ("R", "FB") and v and not v.endswith(("Ω", "Ω")):
        v = v[:-1] if v.endswith("R") and len(v) > 1 and v[-2].isdigit() else v
        return v + "Ω"
    return v


def parse_value(text: str) -> tuple[float, str] | None:
    """A value's number and unit family: '4.7uF' -> (4.7e-6, 'F'), '3k3' -> (3300, 'R'),
    '0R1' -> (0.1, 'R'), '10nF' -> (1e-8, 'F'), '100' -> (100, ''). None when it is not a
    value ('DNP', 'RP2354A')."""
    t = (text or "").strip().replace(" ", "")
    if not t:
        return None
    unit = ""
    for word in _UNIT_WORDS:
        if t.endswith(word):
            t = t[: -len(word)]
            unit = _UNIT_OF[word]
            break
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([pnuµμmkKMGR]?)", t)
    if m:
        number, mult = m.groups()
        if mult == "R":
            unit = unit or "R"
        return float(number) * _MULT[mult], unit
    m = re.fullmatch(r"(\d+)([pnuµμmkKMGR])(\d+)", t)  # 3k3, 4u7, 0R1
    if m:
        whole, mult, frac = m.groups()
        if mult == "R":
            unit = unit or "R"
        return float(f"{whole}.{frac}") * _MULT[mult], unit
    return None


def same_value(a: str, b: str, same: list[list[str]] | None = None) -> bool:
    """Do two value texts mean one value? By number and unit family (a bare number and an
    ohm value agree, as do 0.01uF and 10nF), or because a ``same`` group lists both."""
    ka, kb = _vkey(a), _vkey(b)
    if ka == kb:
        return True
    for group in same or []:
        keys = {_vkey(g) for g in group}
        if ka in keys and kb in keys:
            return True
    pa, pb = parse_value(a), parse_value(b)
    if pa is None or pb is None:
        return False
    (na, ua), (nb, ub) = pa, pb
    if ua and ub and ua != ub:
        return False
    return math.isclose(na, nb, rel_tol=1e-6)


def canonical(value: str, merged: Merged) -> str:
    """The spelling the list uses for this value (the standard's, else the first of its
    ``same`` group), or the value as given."""
    for s in merged.standards:
        if s.is_value_kind and same_value(s.value, value, merged.same):
            return s.value
    for group in merged.same:
        if any(same_value(g, value) for g in group):
            return group[0]
    return value


def package_of(footprint: str) -> str:
    """The package a footprint name says: 'Capacitor_SMD:C_0603_1608Metric' -> '0603',
    'Shared:R0603' -> '0603'; '' when it says none."""
    name = (footprint or "").split(":")[-1]
    for metric, package in _METRIC_FIRST.items():
        if metric in name:
            return package
    for package in _PACKAGES:
        if re.search(rf"(?<!\d){package}(?!\d)", name):
            return package
    return ""


def kind_of(ref: str) -> str:
    m = re.match(r"[A-Za-z]+", ref or "")
    return m.group(0).upper() if m else ""


# -- the list ------------------------------------------------------------------------------


def read(root: Path) -> tuple[list[Standard], list[Retired], list[list[str]]] | None:
    """One library's file; None when it has none (or it cannot be read - see ``merge``)."""
    path = Path(root) / FILE
    if not path.is_file():
        return None
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    src = str(root)
    standards = [
        Standard(
            mpn=str(e.get("mpn", "")),
            lcsc=str(e.get("lcsc", "")),
            kind=str(e.get("kind", "")).upper(),
            package=str(e.get("package", "")),
            value=str(e.get("value", "")),
            role=str(e.get("role", "")),
            footprint=str(e.get("footprint", "")),
            aliases=[str(a) for a in e.get("aliases", [])],
            note=str(e.get("note", "")),
            since=str(e.get("since", "")),
            previous=[dict(p) for p in e.get("previous", [])],
            source=src,
            tier=KIT if str(e.get("tier", "")).lower() == KIT else CORE,
        )
        for e in data.get("standard", [])
    ]
    retired = [
        Retired(
            mpn=str(e.get("mpn", "")),
            lcsc=str(e.get("lcsc", "")),
            kind=str(e.get("kind", "")).upper(),
            package=str(e.get("package", "")),
            value=str(e.get("value", "")),
            retired=str(e.get("retired", "")),
            reason=str(e.get("retired_reason", "")),
            successor=str(e.get("successor", "")),
            source=src,
        )
        for e in data.get("retired", [])
    ]
    same = [[str(v) for v in group] for group in data.get("values", {}).get("same", [])]
    return standards, retired, same


def merge(roots: list[Path]) -> Merged:
    """Every library's list as one. The first library (the configured order) wins nothing:
    a value two files give different parts is a conflict, kept in ``conflicts`` with both
    parts listed; the first one read stands in the merged list so matching still works."""
    merged = Merged()
    for root in roots:
        try:
            found = read(root)
        except (OSError, ValueError) as e:
            merged.problems.append(f"{Path(root) / FILE}: {e}")
            continue
        if found is None:
            continue
        merged.sources.append(Path(root) / FILE)
        standards, retired, same = found
        for s in standards:
            if not s.mpn:
                merged.problems.append(f"{Path(root) / FILE}: a [[standard]] without an mpn")
                continue
            by_number = s.role and not s.value  # an inductor by its part number, say
            if s.kind in VALUE_KINDS and not by_number and not (s.package and s.value):
                merged.problems.append(
                    f"{Path(root) / FILE}: {s.kind} {s.mpn} needs a package and a value "
                    "(or a role, to be matched by part number)"
                )
                continue
            twin = (
                merged.find(s.kind, s.package, s.value)
                if s.is_value_kind
                else next((t for t in merged.standards if t.names() & s.names()), None)
            )
            if twin is not None:
                if _key(twin.mpn) != _key(s.mpn):
                    merged.conflicts.append(
                        f"{s.label}: {twin.mpn} ({twin.source}) and {s.mpn} ({s.source})"
                    )
                continue
            merged.standards.append(s)
        merged.retired.extend(r for r in retired if r.mpn or r.lcsc)
        for group in same:
            if group not in merged.same:
                merged.same.append(group)
    return merged


# -- a placed part against the list ----------------------------------------------------------


@dataclass
class Verdict:
    state: str  # STANDARD | SPECIAL | NON_STANDARD | RETIRED | OTHER
    standard: Standard | None = None
    retired: Retired | None = None
    footprint_differs: bool = False  # the part is standard but sits on another footprint
    spelling_differs: bool = False  # the value text is not the canonical spelling
    why: str = ""

    @property
    def message(self) -> str:
        if self.state == NON_STANDARD and self.standard:
            s = self.standard
            was = ""
            for p in s.previous:
                if _key(p.get("mpn", "")) and p.get("until"):
                    was = f"; {p['mpn']} was used until {p['until']}"
            return f"the standard is {s.mpn} ({s.lcsc}){was}"
        if self.state == RETIRED and self.retired:
            r = self.retired
            to = f"; move to {r.successor}" if r.successor else ""
            return f"{r.mpn} was retired {r.retired}: {r.reason}{to}"
        return self.why


def judge(
    merged: Merged, ref: str, value: str, mpn: str, lcsc: str, footprint: str, special: str = ""
) -> Verdict:
    """Where a placed part stands against the merged list."""
    kind = kind_of(ref)
    retired = merged.find_retired(mpn, lcsc)
    if retired is not None and retired.reason:
        return Verdict(RETIRED, retired=retired)
    standard = None
    if kind in VALUE_KINDS:
        standard = merged.find(kind, package_of(footprint), value)
    if standard is None:
        standard = merged.find_mpn(mpn)
    if standard is None:  # known only by its LCSC number, its value spelt past matching
        standard = merged.find_lcsc(lcsc)
    if standard is None:
        return Verdict(OTHER, why="no standard exists for this part")
    is_it = (_key(mpn) in standard.names()) or (
        bool(lcsc) and bool(standard.lcsc) and lcsc.strip().upper() == standard.lcsc.upper()
    )
    if is_it:
        fp_differs = bool(standard.footprint) and _key(footprint) != _key(standard.footprint)
        sp_differs = standard.is_value_kind and _spellkey(value) != _spellkey(standard.value)
        return Verdict(STANDARD, standard, footprint_differs=fp_differs,
                       spelling_differs=sp_differs)  # fmt: skip
    if special.strip():
        return Verdict(SPECIAL, standard, why=f"special: {special.strip()}")
    return Verdict(NON_STANDARD, standard)


def symbol_file(merged_or_standard, roots: list[Path]) -> Path | None:
    """Where the standard's symbol lives: ``<mpn>.kicad_sym`` in a ``.kicad_symdir`` of one of
    the library roots (the library's one-symbol-per-file layout); None when no library has
    it."""
    names = (
        merged_or_standard.names()
        if isinstance(merged_or_standard, Standard)
        else {_key(merged_or_standard)}
    )
    for root in roots:
        for symdir in Path(root).glob("*.kicad_symdir"):
            for p in symdir.glob("*.kicad_sym"):
                if _key(p.stem) in names:
                    return p
    return None


# -- the mark on library symbols (S2) -------------------------------------------------------

MARK_PREFIX = "[STD] "
MARK_KEYWORD = "standard"


def _add_prop(symbol: sexpr.SList, name: str, value: str, hidden: bool = True) -> None:
    """A new property laid out like the symbol's Datasheet field."""
    template = (
        symbol.prop_node("Datasheet")
        or symbol.prop_node("Description")
        or symbol.prop_node("Value")
    )
    if template is None:
        return
    new = template.clone()
    new.set_arg(0, name, quoted=True)
    new.set_arg(1, value, quoted=True)
    for child in new.walk():
        if child.head == "uuid" and child.arg(0):
            child.set_arg(0, str(uuid.uuid4()), quoted=True)
    if hidden and not any(c.head == "hide" for c in new.walk()):
        holder = new.find("effects") or new
        holder.insert_after(sexpr.build("hide", "yes", quoted=False))
    symbol.insert_after(new, template)
    new.ws = template.ws


def standard_for_symbol(merged: Merged, symbol: sexpr.SList) -> Standard | None:
    """The standard a library symbol is, by its name or its Manufacturer Part / Value."""
    for text in (symbol.arg(0) or "", symbol.prop("Manufacturer Part") or "",
                 symbol.prop("MPN") or "", symbol.prop("Value") or ""):  # fmt: skip
        found = merged.find_mpn(text)
        if found is not None:
            return found
    return None


def mark(symbol: sexpr.SList, standard: Standard | None) -> list[str]:
    """Put the mark on a standard's symbol, or take it off a symbol that is not one. Returns
    what changed, in words; nothing when the symbol already stands right."""
    changes: list[str] = []
    has = symbol.prop(STANDARD_FIELD)
    desc = symbol.prop("Description") or ""
    words = (symbol.prop("ki_keywords") or "").split()
    lowered = [w.lower() for w in words]
    if standard is not None:
        if has != "yes":
            if symbol.set_prop(STANDARD_FIELD, "yes"):
                changes.append(f"{STANDARD_FIELD} = yes")
            else:
                _add_prop(symbol, STANDARD_FIELD, "yes")
                changes.append(f"{STANDARD_FIELD} field added")
        if MARK_KEYWORD not in lowered:
            new_kw = " ".join([*words, MARK_KEYWORD]).strip()
            if not symbol.set_prop("ki_keywords", new_kw):
                _add_prop(symbol, "ki_keywords", new_kw)
            changes.append(f"keyword '{MARK_KEYWORD}'")
        if not desc.startswith(MARK_PREFIX):
            body = desc or " ".join(
                x for x in (display_value(standard), standard.note or standard.role) if x
            )
            if symbol.set_prop("Description", MARK_PREFIX + body):
                changes.append(f"Description '{MARK_PREFIX + body}'")
        # the list names the footprint: a symbol that says another one would put it on
        # every board placed from it, and KiCad's Update Symbols from Library would put it
        # back on boards already swapped to the right one (2026-10-08)
        fp = symbol.prop("Footprint") or ""
        if standard.footprint and _key(fp) != _key(standard.footprint):
            if symbol.set_prop("Footprint", standard.footprint):
                changes.append(f"Footprint {fp or '(empty)'} -> {standard.footprint}")
            else:
                _add_prop(symbol, "Footprint", standard.footprint)
                changes.append(f"Footprint field added: {standard.footprint}")
    else:
        if has is not None:
            node = symbol.prop_node(STANDARD_FIELD)
            if node is not None:
                symbol.remove(node)
                changes.append(f"{STANDARD_FIELD} field removed")
        if MARK_KEYWORD in lowered:
            symbol.set_prop("ki_keywords", " ".join(w for w in words if w.lower() != MARK_KEYWORD))
            changes.append(f"keyword '{MARK_KEYWORD}' removed")
        if desc.startswith(MARK_PREFIX):
            symbol.set_prop("Description", desc[len(MARK_PREFIX) :])
            changes.append("Description prefix removed")
    return changes


def plan_mark(files: list[Path], merged: Merged) -> FixPlan:
    """F-STDMARK: the mark on every listed symbol in these library files, off every other.
    Writes nothing."""
    plan = FixPlan(project="library symbols")
    for file in files:
        with open(file, encoding="utf-8", newline="") as f:
            before = f.read()
        doc = sexpr.parse(before)
        for symbol in doc.root.find_all("symbol"):
            if symbol.find("power") is not None:
                continue
            changes = mark(symbol, standard_for_symbol(merged, symbol))
            if changes:
                plan.actions.append(Action("F-STDMARK", symbol.arg(0) or "", "; ".join(changes)))
        after = doc.dumps()
        if after != before:
            plan.edits[file] = (before, after)
    return plan


# -- symbols for standards that have none (S2) ------------------------------------------------


def _rename_symbol(symbol: sexpr.SList, old: str, new: str) -> None:
    symbol.set_arg(0, new, quoted=True)
    for unit in symbol.find_all("symbol"):
        name = unit.arg(0) or ""
        if name.startswith(old + "_"):
            unit.set_arg(0, new + name[len(old) :], quoted=True)


def predecessors(standard: Standard, merged: Merged | None = None) -> set[str]:
    """Keys of the parts the standard replaced: its ``previous`` entries, and retired parts
    naming it as successor."""
    found = {_key(p.get("mpn", "")) for p in standard.previous if p.get("mpn")}
    for r in merged.retired if merged is not None else []:
        if _key(r.successor) == _key(standard.mpn):
            found.add(_key(r.mpn))
    return found


def template_for(standard: Standard, symdir: Path, merged: Merged | None = None) -> Path | None:
    """A library symbol of the same kind to clone for a standard that has none: first the
    symbol of the part it replaced (same drawing: on the boards that move to the standard the
    wires still reach the pins - 2026-10-11), else one on the standard's footprint, else
    one of the same package, else any of the kind."""
    best: tuple[int, Path] | None = None
    before = predecessors(standard, merged)
    for file in sorted(symdir.glob("*.kicad_sym")):
        try:
            doc = sexpr.load(file)
        except (OSError, ValueError):
            continue
        for symbol in doc.root.find_all("symbol"):
            if symbol.find("power") is not None or symbol.get("extends"):
                continue
            if kind_of(symbol.prop("Reference") or "") != standard.kind:
                continue
            fp = symbol.prop("Footprint") or ""
            names = {_key(symbol.arg(0) or ""), _key(symbol.prop("Manufacturer Part") or "")}
            if names & before:
                score = 3
            elif _key(fp) == _key(standard.footprint):
                score = 2
            elif package_of(fp) == standard.package:
                score = 1
            else:
                score = 0
            if best is None or score > best[0]:
                best = (score, file)
            break
    return best[1] if best else None


def make_symbol(
    standard: Standard, template: Path, manufacturer: str = "", description: str = ""
) -> str:
    """The text of a new one-symbol library file for a standard, cloned from a template symbol
    of the same kind: the name is the part number; the Value is the value for a resistor,
    capacitor, inductor or bead ('10kΩ', as F-STD writes it on boards; 2026-10-21: the
    library showed no resistances), else the part number; Footprint is the standard's, the
    part-number fields are set, and the mark is on."""
    doc = sexpr.load(template)
    symbols = doc.root.find_all("symbol")
    symbol = symbols[0]
    for extra in symbols[1:]:
        doc.root.remove(extra)
    old = symbol.arg(0) or ""
    _rename_symbol(symbol, old, standard.mpn)
    symbol.set_prop("Value", display_value(standard) if standard.is_value_kind else standard.mpn)
    if not symbol.set_prop("Footprint", standard.footprint or symbol.prop("Footprint") or ""):
        _add_prop(symbol, "Footprint", standard.footprint)
    for name, value in (("Manufacturer Part", standard.mpn), ("Manufacturer", manufacturer),
                        ("LCSC Part #", standard.lcsc)):  # fmt: skip
        if not symbol.set_prop(name, value):
            _add_prop(symbol, name, value)
    for stale in ("Supplier Part", "Supplier", "Mouser #", "Farnell #"):
        node = symbol.prop_node(stale)
        if node is not None:
            symbol.remove(node)
    symbol.set_prop("Datasheet", "")
    body = description or " ".join(
        x for x in (display_value(standard), standard.note or standard.role) if x
    )
    if not symbol.set_prop("Description", body):
        _add_prop(symbol, "Description", body)
    mark(symbol, standard)
    return doc.dumps()


def plan_symbols(merged: Merged, root: Path, symdir: Path, lookup=None) -> FixPlan:
    """F-STDSYM: new library symbols for the value-kind standards that have none, each cloned
    from a sibling of the same kind in ``symdir``. ``lookup(lcsc) -> (manufacturer,
    description)`` may fill the maker's name. Writes nothing."""
    plan = FixPlan(project="library symbols")
    for s in merged.standards:
        if symbol_file(s, [root]) is not None:
            continue
        if not s.is_value_kind:
            plan.skipped.append(Action("F-STDSYM", s.mpn,
                                       f"{s.label}: no symbol in the library; add it with "
                                       f"'kcs part add <library> {s.lcsc or s.mpn}'"))  # fmt: skip
            continue
        template = template_for(s, symdir, merged)
        if template is None:
            why = f"no {s.kind} symbol in {symdir.name} to clone"
            plan.skipped.append(Action("F-STDSYM", s.mpn, why))
            continue
        maker, desc = "", ""
        if lookup is not None:
            try:
                maker, desc = lookup(s.lcsc)
            except Exception:  # noqa: BLE001 - the network is optional here
                maker, desc = "", ""
        text = make_symbol(s, template, maker, desc)
        target = symdir / f"{s.mpn.replace('/', '_')}.kicad_sym"
        plan.edits[target] = ("", text)
        what = (f"{s.label}: new symbol cloned from {template.stem}, on {s.footprint}, "
                f"LCSC Part # {s.lcsc}, marked standard")  # fmt: skip
        plan.actions.append(Action("F-STDSYM", s.mpn, what))
    return plan


def plan_redraw(merged: Merged, root: Path, symdir: Path) -> FixPlan:
    """F-STDSYM: a standard's symbol redrawn from the symbol of the part it replaced, when the
    two are drawn differently - so the boards that move to the standard keep their wires on
    the pins. Name, part-number fields, maker, description and the mark are kept; only the
    drawing and pins come from the predecessor. Writes nothing."""
    plan = FixPlan(project="library symbols")
    for s in merged.standards:
        file = symbol_file(s, [root])
        if file is None or file.parent.resolve() != symdir.resolve():
            continue
        before_names = predecessors(s, merged)
        template = next((f for f in sorted(symdir.glob("*.kicad_sym"))
                         if _key(f.stem) in before_names and f != file), None)  # fmt: skip
        if template is None:
            continue
        with open(file, encoding="utf-8", newline="") as f:
            before = f.read()
        current = sexpr.parse(before).root.find("symbol")
        model = sexpr.load(template).root.find("symbol")
        if current is None or model is None:
            continue
        if same_drawing(current, model) and same_drawing(model, current):
            continue
        desc = (current.prop("Description") or "").removeprefix(MARK_PREFIX)
        text = make_symbol(s, template, current.prop("Manufacturer") or "", desc)
        plan.edits[file] = (before, text)
        plan.actions.append(Action("F-STDSYM", s.mpn, f"redrawn like {template.stem}, the part "
                                   "it replaced (pins where that symbol has them); name, "
                                   "numbers, maker and mark kept"))  # fmt: skip
    return plan


# -- checks on a library: the list and its symbols (S6) -------------------------------------


def _marked(symbol: sexpr.SList) -> bool:
    words = (symbol.prop("ki_keywords") or "").lower().split()
    return (
        symbol.prop(STANDARD_FIELD) == "yes"
        or MARK_KEYWORD in words
        or (symbol.prop("Description") or "").startswith(MARK_PREFIX)
    )


def _symbol_in(file: Path) -> sexpr.SList | None:
    try:
        return sexpr.load(file).root.find("symbol")
    except (OSError, ValueError):
        return None


def library_issues(root: Path, merged: Merged, roots: list[Path], tables=None) -> list[Issue]:
    """L-STD-01..07 for one library: every standard its list names is a sound library part,
    and every symbol that wears the mark is on a list. Run on every library scan, so a
    standard that cannot be placed, or would lose a board its wires, is seen before any
    board is moved to it (2026-10-17: libraries first, then one board at a time).

    * L-STD-01  the standard has no symbol in any library
    * L-STD-02  its symbol is not marked, or its fields disagree with the list (F-STDMARK)
    * L-STD-03  its symbol's footprint does not resolve in KiCad (``tables`` given)
    * L-STD-04  its symbol is drawn differently from the symbol of the part it replaced
    * L-STD-05  a symbol wears the mark but is on no list
    * L-STD-06  its footprint (one of this library's, not KiCad's) has no 3D model
    * L-STD-07  the list conflicts with another library's, or could not be read
    """
    from .project import split_lib_id

    root = Path(root)
    issues: list[Issue] = []
    for s in merged.standards:
        if Path(s.source) != root:
            continue
        file = symbol_file(s, roots)
        node = _symbol_in(file) if file is not None else None
        if node is None:
            where = f"{file.name} holds no symbol" if file is not None else "no library has one"
            issues.append(
                Issue(
                    "L-STD-01",
                    WARNING,
                    s.mpn,
                    f"the standard {s.label} has no symbol ({where}): nothing can place it",
                    ["F-STDSYM"],
                )
            )
            continue
        target = f"{file.parent.name}:{node.arg(0)}"
        changes = mark(node.clone(), s)
        if changes:
            issues.append(
                Issue(
                    "L-STD-02",
                    WARNING,
                    target,
                    "the standard's symbol is not marked as such, or its fields disagree with "
                    "the list: " + "; ".join(changes),
                    ["F-STDMARK"],
                )
            )
        fp = node.prop("Footprint") or ""
        if not fp:
            issues.append(
                Issue(
                    "L-STD-03",
                    WARNING,
                    target,
                    "the standard's symbol names no footprint: boards placed from it get none",
                )
            )
        elif tables is not None:
            nick, name = split_lib_id(fp)
            row = tables.footprints.get(nick)
            mod = row.path / f"{name}.kicad_mod" if row is not None and row.path else None
            if mod is None or not mod.is_file():
                issues.append(
                    Issue(
                        "L-STD-03",
                        WARNING,
                        target,
                        f"the standard's footprint '{fp}' does not resolve in KiCad: boards "
                        "placed from this symbol get no footprint",
                    )
                )
            elif not row.is_stock:
                try:
                    fp_node = sexpr.load(mod).root
                except (OSError, ValueError):
                    fp_node = None
                if fp_node is not None and fp_node.find("model") is None:
                    issues.append(
                        Issue(
                            "L-STD-06",
                            WARNING,
                            target,
                            f"the standard's footprint '{fp}' has no 3D model",
                            ["F-MODEL-ADD"],
                        )
                    )
        for key in sorted(predecessors(s, merged)):
            pfile = symbol_file(key, roots)
            if pfile is None or pfile == file:
                continue
            pnode = _symbol_in(pfile)
            if pnode is not None and not same_drawing(pnode, node):
                issues.append(
                    Issue(
                        "L-STD-04",
                        WARNING,
                        target,
                        f"drawn differently from {pfile.stem}, the part it replaced: a board "
                        "moved to the standard would lose its wires on the pins that moved "
                        "(redraw it, or the boards keep the old symbol's fields only)",
                        ["F-STDSYM"],
                    )
                )
    for symdir in sorted(root.glob("*.kicad_symdir")):
        for p in sorted(symdir.glob("*.kicad_sym")):
            node = _symbol_in(p)
            if node is None or not _marked(node):
                continue
            if standard_for_symbol(merged, node) is None:
                issues.append(
                    Issue(
                        "L-STD-05",
                        INFO,
                        f"{symdir.name}:{node.arg(0)}",
                        "wears the standard mark but is on no library's list (retired, or the "
                        "list changed): the mark comes off",
                        ["F-STDMARK"],
                    )
                )
    for text in [*merged.conflicts, *merged.problems]:
        if str(root) in text:
            issues.append(Issue("L-STD-07", WARNING, root.name, f"standard-parts list: {text}"))
    return issues


# -- checks on a board (S3) ------------------------------------------------------------------


def _judge_record(merged: Merged, c: dict) -> tuple[Verdict, str]:
    """A component record (``components.Component.to_dict``) judged; with the footprint id."""
    f = c.get("fields") or {}
    fp = (c.get("footprint") or {}).get("link", {}).get("lib_id") or f.get("footprint_field", "")
    v = judge(merged, c["ref"], c.get("value", ""), f.get("mpn", ""), f.get("lcsc", ""), fp,
              f.get("special", ""))  # fmt: skip
    return v, fp


def _placed(c: dict) -> bool:
    f = c.get("fields") or {}
    return f.get("in_bom") != "False" and f.get("dnp") != "True" and not c["ref"].startswith("#")


def private_symbol(lib_id: str, nicknames: dict[Path, str] | None) -> bool:
    """A symbol that is the board's own: embedded only (no library named), or under a nickname
    KiCad does not have (a rescue library, an old sub-library). One of KiCad's own (Device:C)
    or a registered library's is not - a standard part on Device:C is accepted (PLAN.md,
    stage 3: the standards' symbols are drawn unlike KiCad's)."""
    nick = lib_id.rpartition(":")[0]
    if not nick:
        return True
    return nicknames is not None and nick not in set(nicknames.values())


def off_list_symbol(lib_id: str, standard: Standard, roots: list[Path] | None,
                    nicknames: dict[Path, str] | None) -> bool:  # fmt: skip
    """A standard part on a symbol that is not the list's: the board's own (``private_symbol``),
    or one of the configured libraries' symbols named for another part. KiCad's own (Device:R)
    is accepted (PLAN.md, stage 3). Seen for real (robot-proto-a, 2026-11-15): imported 10k
    resistors stayed on Shared:0603WAF1002T5E_1 - the import's own symbol, adopted into the
    library - although the standard RC0603FR-0710KL is in the same library."""
    if private_symbol(lib_id, nicknames):
        return True
    nick, _, name = lib_id.rpartition(":")
    if not roots or not nicknames:
        return False
    homes = [path for path, n in nicknames.items() if n == nick]
    mine = any(home.is_relative_to(root.resolve()) for home in homes for root in roots)
    base = re.sub(r"_\d+$", "", name)  # (a numbered copy: 0603WAF1002T5E_1)
    return mine and _key(base) not in standard.names() and _key(name) not in standard.names()


def issues_for(records: list[dict], merged: Merged, roots: list[Path] | None = None,
               nicknames: dict[Path, str] | None = None) -> tuple[list[Issue], dict]:  # fmt: skip
    """P-STD-01..07 for a board's component records, and the board's standards block:
    counts per state and the distinct part numbers (feeder slots). Nothing when no library
    has a list. With ``roots`` (the library folders) a standard part placed from its own copy
    of a symbol, rather than the list's library symbol, is reported too (P-STD-07)."""
    block: dict = {"listed": bool(merged.sources), "states": {}, "feeders": 0, "numbers": [],
                   "placed": 0, "on_loaded": 0, "extra": 0, "extra_numbers": []}  # fmt: skip
    if not merged.sources:
        return [], block
    by_standard: dict[str, list[tuple[str, Verdict]]] = {}
    retired: list[tuple[str, Verdict]] = []
    on_other_fp: dict[str, list[str]] = {}
    off_symbol: dict[str, list[tuple[str, str]]] = {}  # library symbol -> (ref, own lib_id)
    libraries: dict[str, _LibrarySymbol | None] = {}
    misspelt: dict[str, list[str]] = {}
    mismatched: list[tuple[str, str, str]] = []
    states: dict[str, int] = {}
    numbers: set[str] = set()
    extra: set[str] = set()  # feeders this board needs beyond the always-loaded set
    placed = on_loaded = 0
    for c in records:
        if not _placed(c):
            continue
        v, fp = _judge_record(merged, c)
        states[v.state] = states.get(v.state, 0) + 1
        f = c.get("fields") or {}
        # one feeder per part, however a board names it (a standard by its MPN alone too)
        same_part = v.standard.lcsc if v.state == STANDARD and v.standard else ""
        number = same_part or f.get("lcsc") or f.get("mpn") or f"{c['ref']}?"
        numbers.add(number)
        placed += 1
        if v.state == STANDARD and v.standard.tier == CORE:
            on_loaded += 1
        else:
            extra.add(number)
        named = v.standard.mpn if v.standard else (v.retired.successor if v.retired else "")
        c["standard"] = {  # the record remembers its state, for the dashboard
            "state": v.state, "standard": named,
            "lcsc": v.standard.lcsc if v.standard else "", "message": v.message,
            "footprint_differs": v.footprint_differs, "spelling_differs": v.spelling_differs,
        }  # fmt: skip
        if v.state == NON_STANDARD:
            by_standard.setdefault(v.standard.mpn, []).append((c["ref"], v))
        elif v.state == RETIRED:
            retired.append((c["ref"], v))
        elif v.state == STANDARD:
            if v.footprint_differs:
                on_other_fp.setdefault(f"{fp} instead of {v.standard.footprint}", []).append(
                    c["ref"]
                )
            if v.spelling_differs:
                misspelt.setdefault(display_value(v.standard), []).append(c["ref"])
            lib_id = ((c.get("symbol") or {}).get("link") or {}).get("lib_id", "")
            if roots is not None and lib_id and off_list_symbol(lib_id, v.standard, roots,
                                                                nicknames):  # fmt: skip
                if v.standard.mpn not in libraries:
                    libraries[v.standard.mpn] = _LibrarySymbol.find(v.standard, roots,
                                                                    nicknames or {})  # fmt: skip
                library = libraries[v.standard.mpn]
                if library is not None and lib_id != library.lib_id:
                    off_symbol.setdefault(library.lib_id, []).append((c["ref"], lib_id))
        mpn, lcsc = f.get("mpn", ""), f.get("lcsc", "")
        if mpn and lcsc and v.standard is not None:
            s = v.standard
            if (_key(mpn) in s.names()) != (lcsc.strip().upper() == s.lcsc.upper()) and s.lcsc:
                mismatched.append((c["ref"], mpn, lcsc))
    issues: list[Issue] = []
    for found in by_standard.values():
        s = found[0][1].standard
        refs = ", ".join(sorted((r for r, _ in found), key=_ref_sort))
        was = ""
        if s.previous:
            was = "; " + ", ".join(
                f"{p.get('mpn', '')} was used until {p.get('until', '')}"
                for p in s.previous
                if p.get("mpn")
            )
        issues.append(Issue(
            "P-STD-01", WARNING, refs,
            f"{len(found)} part(s) are not the standard {s.label}: {s.mpn} ({s.lcsc}){was}. "
            "A `Special` field on the instance says why one is deliberately different",
            ["F-STD"], {"standard": s.mpn, "lcsc": s.lcsc, "count": len(found)},
        ))  # fmt: skip
    for where, refs in on_other_fp.items():
        issues.append(Issue(
            "P-STD-02", INFO, ", ".join(sorted(refs, key=_ref_sort)),
            f"standard part on another footprint: {where}", ["F-SWAP"],
        ))  # fmt: skip
    for ref, mpn, lcsc in mismatched:
        issues.append(Issue(
            "P-STD-03", WARNING, ref,
            f"the part number ({mpn}) and the LCSC number ({lcsc}) name different parts: "
            "one of them is the standard, the other is not - decide which is meant",
        ))  # fmt: skip
    for spelling, refs in misspelt.items():
        issues.append(Issue(
            "P-STD-04", INFO, ", ".join(sorted(refs, key=_ref_sort)),
            f"the value is spelt differently from the list's '{spelling}'", ["F-STD"],
        ))  # fmt: skip
    for ref, v in retired:
        issues.append(Issue("P-STD-06", WARNING, ref, v.message, ["F-STD"]))
    for lib_id, found in off_symbol.items():
        # photogate 2026-10-17: R2 and R10 were the standard 100R, on an embedded-only
        # symbol named after a 0402 part; KiCad's Update Symbols from Library had nothing to
        # go back to, and the symbol's name said the wrong package
        own = sorted({own for _, own in found})
        issues.append(Issue(
            "P-STD-07", WARNING, ", ".join(sorted((r for r, _ in found), key=_ref_sort)),
            f"the standard part, but on its own copy of the symbol ({', '.join(own)}) - the "
            f"list's symbol is {lib_id}; linked to it, the symbol is the library's and KiCad's "
            "Update Symbols from Library has nothing to put back", ["F-STD"],
        ))  # fmt: skip
    block["states"] = states
    block["feeders"] = len(numbers)
    block["numbers"] = sorted(numbers)
    block["placed"], block["on_loaded"] = placed, on_loaded
    block["extra"], block["extra_numbers"] = len(extra), sorted(extra)
    return issues, block


def coverage_words(block: dict) -> str:
    """'87% on the loaded feeders, 7 more to load' - a board against the always-loaded set."""
    if not block.get("placed"):
        return ""
    share = round(100 * block["on_loaded"] / block["placed"])
    more = block.get("extra", 0)
    return (f"{share}% of its {block['placed']} placed parts are on the loaded feeders; "
            + (f"{more} more part(s) to load" if more else "nothing more to load"))


def budget(merged: Merged, slots: int) -> dict:
    """The always-loaded set against the machine's feeders: core and kit standards (one
    feeder per part number), the machine's slots and what is left for boards' own parts."""
    core = {s.lcsc or s.mpn for s in merged.standards if s.tier == CORE}
    kit = {s.lcsc or s.mpn for s in merged.standards if s.tier == KIT} - core
    return {"core": len(core), "kit": len(kit), "slots": slots,
            "free": (slots - len(core)) if slots else None}  # fmt: skip


STATE_WORDS = {STANDARD: "standard", SPECIAL: "special", NON_STANDARD: "non-standard",
               RETIRED: "retired part", OTHER: "no standard exists"}  # fmt: skip
STATE_ORDER = [NON_STANDARD, RETIRED, SPECIAL, STANDARD, OTHER]


def feeders_together(blocks: list[dict]) -> dict:
    """Several boards built in one run: the distinct part numbers they need between them, and
    what each adds beyond what the others share."""
    sets = {name: set(b.get("numbers", [])) for name, b in blocks}
    union: set[str] = set().union(*sets.values()) if sets else set()
    shared = set.intersection(*sets.values()) if sets else set()
    only = {name: sorted(s - set().union(*(o for n, o in sets.items() if n != name)))
            for name, s in sets.items()}  # fmt: skip
    extra = set().union(*(set(b.get("extra_numbers", [])) for _, b in blocks)) if blocks else set()
    return {"feeders": len(union), "shared": len(shared), "only": only,
            "beyond_loaded": len(extra)}  # fmt: skip


def _ref_sort(ref: str) -> tuple[str, int, str]:
    head = ref.rstrip("0123456789")
    tail = ref[len(head) :]
    return head, int(tail) if tail.isdigit() else 0, ref


# -- the improvement: put the standard part in (S4) --------------------------------------


def _manufacturer_of(standard: Standard, roots: list[Path]) -> str:
    """The maker's name as the library symbol has it (no network)."""
    file = symbol_file(standard, roots)
    if file is None:
        return ""
    try:
        doc = sexpr.load(file)
    except (OSError, ValueError):
        return ""
    for symbol in doc.root.find_all("symbol"):
        return symbol.prop("Manufacturer") or symbol.prop("Manufacturer_Name") or ""
    return ""


# fields KiCad keeps for itself on a library symbol: never copied onto an instance
_LIBRARY_ONLY_FIELDS = ("Reference", "Value", "ki_keywords", "ki_description", "ki_fp_filters",
                        "ki_locked")  # fmt: skip


def pin_geometry(symbol: sexpr.SList) -> dict[str, tuple[float, float, float]]:
    """Where each pin number's connection point is, and which way the pin points, in the
    symbol's own frame: what the wires on a schematic reach for."""
    out: dict[str, tuple[float, float, float]] = {}
    for p in symbol.walk():
        if p.head != "pin" or p.find("number") is None or p.find("at") is None:
            continue
        at = [float(x) for x in p.find("at").atoms()[:3]] + [0.0, 0.0, 0.0]
        out[p.find("number").arg(0) or ""] = (round(at[0], 3), round(at[1], 3), round(at[2]) % 360)
    return out


def same_drawing(a: sexpr.SList | None, b: sexpr.SList) -> bool:
    """True when every pin of ``a`` is at the same place, pointing the same way, in ``b`` -
    so a schematic's wires still reach them after the symbol is changed. Seen for real (the user,
    2026-10-11): the standards' new symbols had pins 10.16 mm apart where the old ones had
    7.62, or lay the other way, or had pins 1 and 2 the other way round; relinked, 39 pins
    came off their wires and two 0R links swapped their nets."""
    if a is None:
        return True
    mine, theirs = pin_geometry(a), pin_geometry(b)
    return all(theirs.get(number) == where for number, where in mine.items())


def turn_to_fit(a: sexpr.SList | None, b: sexpr.SList) -> int | None:
    """The quarter turn (90, 180 or 270 degrees) that, added to an instance's rotation, puts
    every pin of ``b`` where ``a`` has it - so relinked from ``a`` to ``b`` and turned, the
    wires still reach the same pin numbers. None when no turn does (or none is needed).

    KiCad turns a symbol counter-clockwise in its own frame (y up). Seen for real
    (photogate R2/R10, 2026-10-17): the standard 100R has pin 1 on the right, the board's
    own copy on the left - half a turn; (robot-proto-a, 2026-11-15) EasyEDA's 0603 resistors
    lie upright where the standards lie flat, pins as far apart - a quarter turn."""
    if a is None:
        return None
    mine, theirs = pin_geometry(a), pin_geometry(b)
    if not mine:
        return None
    for q in (90, 180, 270):
        c, s = round(math.cos(math.radians(q))), round(math.sin(math.radians(q)))
        turned = {number: (round(x * c - y * s, 3) + 0.0, round(x * s + y * c, 3) + 0.0,
                           (angle + q) % 360)
                  for number, (x, y, angle) in theirs.items()}  # fmt: skip
        if all(turned.get(number) == where for number, where in mine.items()):
            return q
    return None


def same_drawing_turned(a: sexpr.SList | None, b: sexpr.SList) -> bool:
    """True when ``b`` turned half round has every pin of ``a`` where ``a`` has it (a half
    turn commutes with a mirror, so a mirrored instance is as safe as a plain one)."""
    return turn_to_fit(a, b) == 180


_FLIPPED = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}


def turn_by(node: sexpr.SList, quarter: int) -> None:
    """Add ``quarter`` degrees to a placed symbol's rotation, its fields reading as before.

    A field's angle and justification are the symbol's: turned, its text would turn too.
    Measured in KiCad 10 (2026-11-15, kicad-cli PDF of each case): the field's angle less the
    turn keeps the text as it was; KiCad writes only 0 and 90, so 180 / 270 are written as
    0 / 90 with the justification mirrored. (The half turn used to leave the fields alone,
    and their text then hung off the other side of its anchor.)"""
    at = node.find("at")
    x, y, *rest = at.atoms()
    angle = ((float(rest[0]) if rest else 0.0) + quarter) % 360
    text = f"{angle:g}"
    if rest:
        at.set_arg(2, text, quoted=False)
    else:
        at.items.append(sexpr.Atom(text))
    for prop in node.find_all("property"):
        field_at = prop.find("at")
        atoms = field_at.atoms() if field_at is not None else []
        if len(atoms) < 2:
            continue
        old = float(atoms[2]) if len(atoms) > 2 else 0.0
        new = (old - quarter) % 360
        if new >= 180:
            new -= 180
            effects = prop.find("effects")
            justify = effects.find("justify") if effects is not None else None
            for index, word in enumerate(justify.atoms() if justify is not None else []):
                if word in _FLIPPED:  # (centred text has nothing to mirror)
                    justify.set_arg(index, _FLIPPED[word], quoted=False)
        if len(atoms) > 2:
            field_at.set_arg(2, f"{new:g}", quoted=False)
        elif new:
            field_at.items.append(sexpr.Atom(f"{new:g}"))


def turn_half(node: sexpr.SList) -> None:
    """Add 180 degrees to a placed symbol's rotation (see ``turn_by``)."""
    turn_by(node, 180)


class _LibrarySymbol:
    """The standard's symbol as its library file has it, and the id a schematic links it by."""

    def __init__(self, file: Path, nickname: str, node: sexpr.SList):
        self.file, self.nickname, self.node = file, nickname, node
        self.lib_id = f"{nickname}:{node.arg(0)}"
        self.pins = {p.get("number") for p in node.walk() if p.head == "pin"}

    @classmethod
    def find(cls, standard: Standard, roots: list[Path], nicknames: dict[Path, str]):
        file = symbol_file(standard, roots)
        if file is None:
            return None
        try:
            node = sexpr.load(file).root.find("symbol")
        except (OSError, ValueError):
            return None
        if node is None:
            return None
        symdir = file.parent.resolve()
        return cls(file, nicknames.get(symdir, symdir.name.removesuffix(".kicad_symdir")), node)


def relink_instance(
    node: sexpr.SList, lib_symbols: sexpr.SList | None, library: _LibrarySymbol, newline: str
) -> list[str]:
    """Point a schematic symbol instance at the standard's library symbol - the link, the
    schematic's embedded copy of the symbol, and the fields the library symbol carries
    (Footprint, part numbers, maker, Standard) - exactly as KiCad's own 'Update Symbols from
    Library' leaves it, so that command then changes nothing. Reference and Value (the
    board's spelling of the value) stay the instance's own. Returns what changed, in words.

    Why (2026-10-08): F-STD used to set the part-number fields only, with the link still
    on the old part's symbol; 'Update Symbols from Library' then put the old part's numbers
    and footprint back on every instance."""
    done: list[str] = []
    link = node.find("lib_id")
    old_id = link.arg(0) or ""
    if old_id != library.lib_id:
        link.set_arg(0, library.lib_id, quoted=True)
        done.append(f"symbol {old_id} -> {library.lib_id}")
    lib_name = node.find("lib_name")  # (the embedded copy stored under another name)
    if lib_name is not None:
        node.remove(lib_name)
    if lib_symbols is not None:
        copy = library.node.clone().relayout(2, newline)
        copy.set_arg(0, library.lib_id, quoted=True)
        have = next((s for s in lib_symbols.find_all("symbol") if s.arg(0) == library.lib_id),
                    None)  # fmt: skip
        if have is None:
            lib_symbols.insert_after(copy)
        elif have.dumps() != copy.dumps() and same_drawing(have, copy):
            copy.ws = have.ws  # the embedded copy is brought up to date, as KiCad would
            lib_symbols.items[lib_symbols.items.index(have)] = copy
    for prop in library.node.find_all("property"):
        name, value = prop.arg(0) or "", prop.arg(1) or ""
        if name in _LIBRARY_ONLY_FIELDS or name.startswith("ki_"):
            continue
        mine = node.prop_node(name)
        if mine is None:  # the same number under the board's own name: renamed, not doubled
            mine = _same_kind_field(node, name, value)  # (mini-board 2026-10-21: 'LCSC Part #'
            if mine is not None:  # was added beside 'LCSC #')
                done.append(f"'{mine.arg(0)}' named '{name}', as the library has it")
                mine.set_arg(0, name, quoted=True)
        if mine is None:
            if value:
                replace._add(node, name, value)
                done.append(f"{name} {value} (new field)")
        elif (mine.arg(1) or "") != value:
            done.append(f"{name} {mine.arg(1) or '(empty)'} -> {value or '(empty)'}")
            mine.set_arg(1, value, quoted=True)
    return done


def _same_kind_field(node: sexpr.SList, name: str, value: str) -> sexpr.SList | None:
    """The instance's field holding what the library's field ``name`` holds - a distributor's
    number, the maker's number, the maker - under another name; None when it has none."""
    from . import partfields

    fields = {p.arg(0) or "": p.arg(1) or "" for p in node.find_all("property")}
    groups = (partfields.LCSC_NAMES, partfields.MOUSER_NAMES, partfields.FARNELL_NAMES,
              partfields.MPN_NAMES, partfields.MANUFACTURER_NAMES)  # fmt: skip
    group = next((g for g in groups if partfields._norm(name) in g), None)
    if group is None:
        return None
    for other, held in fields.items():
        if other != name and held.strip() and partfields._norm(other) in group:
            return node.prop_node(other)
    return None


def prune_embedded(root: sexpr.SList, old_ids: set[str]) -> None:
    """Drop the schematic's embedded copies of symbols no instance links any more (KiCad
    would do the same on its next save)."""
    lib_symbols = root.find("lib_symbols")
    if lib_symbols is None:
        return
    in_use = {s.get("lib_id") for s in root.find_all("symbol")}
    in_use |= {s.get("lib_name") for s in root.find_all("symbol")}
    for s in list(lib_symbols.find_all("symbol")):
        if s.arg(0) in old_ids and s.arg(0) not in in_use:
            lib_symbols.remove(s)


def plan_in_project(
    plan: FixPlan,
    project: Project,
    docs: _Docs,
    merged: Merged,
    roots: list[Path],
    refs: set[str] | None = None,
    nicknames: dict[Path, str] | None = None,
) -> None:
    """F-STD inside ``fixes.plan_project``: every placed part that is not its standard (and not
    marked special) becomes the standard: linked to the standard's library symbol (so KiCad's
    'Update Symbols from Library' agrees), with the standard's part numbers and maker in the
    schematic and on the board, and its value spelt as the list spells it. The wiring stays
    as it is; the footprint on the board, where it differs, is F-SWAP's. ``nicknames``: each
    library folder's name in KiCad's tables (the folder's own name when not given)."""
    if not merged.sources or project.schematic is None:
        return
    board_fpid = {fp.ref: fp.fpid for fp in project.board.footprints} if project.board else {}
    sch = project.schematic
    makers: dict[str, str] = {}
    said: dict[str, list[str]] = {}
    spelt: dict[str, list[str]] = {}
    done: dict[str, Standard] = {}
    values: dict[str, str] = {}  # ref -> its Value in the schematic, which the board copies
    libraries: dict[str, _LibrarySymbol | None] = {}
    unlinked: dict[str, list[str]] = {}  # standard -> refs left on their old symbol
    drawn_differently: dict[str, list[str]] = {}  # ... because the pins would leave the wires
    relinked: dict[str, dict[str, str]] = {}  # ref -> the fields the symbol now carries
    kept_footprint: dict[str, str] = {}  # ref -> the board's footprint, kept in its symbol
    renamed: dict[str, list[str]] = {}  # "old value -> part number" -> refs
    units_done: set[tuple[str, str, str]] = set()  # (ref, unit, sheet) worked on
    for sheet in sch.sheets:
        root = docs.get(sheet).root
        newline = "\r\n" if "\r\n" in docs.before[sheet] else "\n"
        old_ids: set[str] = set()
        for node in root.find_all("symbol"):
            ref = instance_reference(node, project.name)
            # every unit of a part: a dual MOSFET is two symbols, Q2A and Q2B (mini-board
            # 2026-10-21: only the first became AO4805, and Update PCB from Schematic would have
            # put the IRF7324 back from the second)
            unit = (ref, node.get("unit") or "1", str(sheet))
            if node.find("lib_id") is None or ref.startswith("#") or unit in units_done:
                continue
            units_done.add(unit)
            if refs is not None and ref not in refs:
                continue
            props = {p.arg(0) or "": p.arg(1) or "" for p in node.find_all("property")}
            if node.get("in_bom") == "no" or node.get("dnp") == "yes":
                continue
            from . import partfields

            special = next((v for k, v in props.items() if k.strip().lower() == "special"), "")
            fp = board_fpid.get(ref) or props.get("Footprint", "")
            v = judge(merged, ref, props.get("Value", ""), partfields.mpn(props),
                      partfields.lcsc(props), fp, special)  # fmt: skip
            if v.state not in (NON_STANDARD, RETIRED, STANDARD):
                continue
            s = v.standard if v.state != RETIRED else merged.find_mpn(v.retired.successor or "")
            if s is None:
                continue
            if s.mpn not in makers:
                makers[s.mpn] = _manufacturer_of(s, roots)
                libraries[s.mpn] = _LibrarySymbol.find(s, roots, nicknames or {})
            new = replace.NewPart(s.lcsc, s.mpn, makers[s.mpn])
            changed = replace.apply(node, new) if v.state != STANDARD else []
            library = libraries[s.mpn]
            instance_pins = {p.arg(0) for p in node.find_all("pin")}
            lib_symbols = root.find("lib_symbols")
            own_id = node.get("lib_name") or node.get("lib_id") or ""
            own = None
            if lib_symbols is not None:
                own = next((x for x in lib_symbols.find_all("symbol") if x.arg(0) == own_id), None)
            fits = library is not None and instance_pins <= library.pins
            lib_id = node.get("lib_id") or ""
            on_symbol = (library is None or lib_id == library.lib_id
                         or not off_list_symbol(lib_id, s, roots, nicknames))  # fmt: skip
            # the LCSC number - what is ordered and fitted - names the standard, the maker's
            # number another part ('2N7002K-SOT23-3' on C15310, the maker's name on C41029):
            # the maker's number follows (2026-10-21)
            mpn_now = partfields.mpn(props)
            wrong_mpn = (v.state == STANDARD and bool(mpn_now) and _key(mpn_now) not in s.names()
                         and partfields.lcsc(props).upper() == s.lcsc.upper())  # fmt: skip
            # a Value that names the symbol, not the part ('PMEG4030ER' on a DSK34, KiCad's
            # 'Q_NMOS_GSD'): the schematic and the BOM say the part that is fitted
            lib_name = _key((node.get("lib_id") or "").split(":")[-1])
            stale_value = (s.kind not in VALUE_KINDS and _key(props.get("Value", "")) == lib_name
                           and lib_name != _key(s.mpn) and lib_name not in s.names())  # fmt: skip
            if (v.state == STANDARD and on_symbol and not v.spelling_differs and not wrong_mpn
                    and not stale_value):  # fmt: skip
                continue  # the standard, on the list's symbol, spelt as the list spells it
            if v.state == STANDARD:  # known by one number only: the others filled in, as on
                changed = replace.apply(node, new)  # the board below, so the two agree
            turn = (turn_to_fit(own, library.node)
                    if fits and not same_drawing(own, library.node) else None)  # fmt: skip
            if turn in (90, 270) and node.find("mirror") is not None:
                turn = None  # a quarter turn and a mirror do not commute: not worked out
            if (v.state != STANDARD or not on_symbol) and fits and (
                turn or same_drawing(own, library.node)
            ):
                old_ids.add(node.get("lib_id") or "")
                changed += relink_instance(node, lib_symbols, library, newline)
                on_board = board_fpid.get(ref)
                if on_board and (node.prop("Footprint") or "") != on_board:
                    # the library symbol names its stock footprint; the board has another.
                    # Changing the board is F-SWAP's, after a copper check: left in the
                    # schematic, Update PCB from Schematic would make the swap unchecked (the user,
                    # robot-proto-a R8/R47, 2026-11-15: two swaps DRC had refused)
                    node.set_prop("Footprint", on_board)
                    kept_footprint[ref] = on_board
                if turn:
                    turn_by(node, turn)
                    changed.append(f"turned {turn} degrees: the library symbol is drawn "
                                   "turned, the wires still reach the same pins")  # fmt: skip
                relinked[ref] = {
                    p.arg(0) or "": p.arg(1) or "" for p in library.node.find_all("property")
                    if (p.arg(0) or "") not in (*_LIBRARY_ONLY_FIELDS, "Footprint")
                    and not (p.arg(0) or "").startswith("ki_")
                }
            elif v.state != STANDARD or not on_symbol:
                unlinked.setdefault(s.mpn, []).append(ref)
                if fits:  # the wires would not reach the pins any more
                    drawn_differently.setdefault(s.mpn, []).append(ref)
            value = display_value(s) if s.is_value_kind else props.get("Value", "")
            if s.is_value_kind and _spellkey(props.get("Value", "")) != _spellkey(s.value):
                node.set_prop("Value", value)
                spelt.setdefault(value, []).append(ref)
            old_value = props.get("Value", "")
            old_names = {_key(partfields.mpn(props)), _key(lib_id.split(":")[-1]), ""}
            named_old = _key(old_value) in old_names
            touched = bool(changed) or ref in relinked or stale_value
            if (s.kind not in VALUE_KINDS and touched and named_old
                    and _key(old_value) != _key(s.mpn)):  # fmt: skip
                # its Value named the old part ('2N7002K', or 'D_Schottky' on a silicon diode):
                # the schematic and the BOM say the part that is fitted (2026-10-21)
                node.set_prop("Value", s.mpn)
                renamed.setdefault(f"{old_value or '(empty)'} -> {s.mpn}", []).append(ref)
            values[ref] = node.prop("Value") or ""
            if changed:
                said.setdefault(s.mpn, []).append(ref)
            done[ref] = s
        prune_embedded(root, old_ids)
    if project.board:
        for fp in docs.get(project.board.file).root.find_all("footprint"):
            ref = fp.prop("Reference") or ""
            s = done.get(ref)
            if s is None:
                continue
            replace.apply(fp, replace.NewPart(s.lcsc, s.mpn, makers.get(s.mpn, "")))
            if values.get(ref) and (s.is_value_kind or (fp.prop("Value") or "") != values[ref]):
                fp.set_prop("Value", values[ref])  # as the schematic has it, spelling and all
            if ref in relinked:
                # the symbol now carries the library symbol's fields (Standard, Description,
                # ...): the footprint gets the same, as KiCad's Update PCB from Schematic
                # would copy them - or its schematic parity reports every one as differing
                for name, value in relinked[ref].items():
                    if not fp.set_prop(name, value):
                        replace._add(fp, name, value)
    for found in (said, unlinked, drawn_differently, spelt, renamed):  # a part, not its units
        for key in found:
            found[key] = list(dict.fromkeys(found[key]))
    for mpn, who in said.items():
        s = done[who[0]]
        maker = f", {makers[mpn]}" if makers.get(mpn) else ""
        library = libraries.get(mpn)
        linked = [r for r in who if r in relinked]
        if library is not None and len(linked) == len(who):
            how = (f"linked to its library symbol {library.lib_id} (footprint field and part "
                   "numbers as the library has them, so KiCad's Update Symbols from Library "
                   "changes nothing), numbers and maker on the board too; wiring "
                   "unchanged")  # fmt: skip
            kept = sorted({kept_footprint[r] for r in who if r in kept_footprint})
            if kept:
                stock = library.node.prop("Footprint") or "footprint"
                how = (f"linked to its library symbol {library.lib_id}, numbers and maker on "
                       f"the board too; wiring unchanged. Footprint stays {', '.join(kept)}, "
                       f"the board's: the library's {stock} is F-SWAP's to make, after a "
                       "copper check (KiCad's Update Symbols from Library would bring it, "
                       "and Update PCB then swap it unchecked)")  # fmt: skip
        elif library is not None and not linked and not unlinked.get(mpn):
            how = ("part numbers and maker set in the schematic and on the board; it stays on "
                   "KiCad's own symbol, which carries no part numbers, so KiCad's Update "
                   "Symbols from Library keeps them")  # fmt: skip
        elif library is not None:
            how = (f"part numbers and maker set in the schematic and on the board; "
                   f"{len(linked)} of {len(who)} linked to {library.lib_id}, the others keep "
                   "their own symbol (said below)")  # fmt: skip
        else:
            how = ("part numbers and maker set in the schematic and on the board; the symbol "
                   "link is unchanged - no library symbol for the standard yet ('kcs standards "
                   "symbols' makes one), so KiCad's Update Symbols from Library would put the "
                   "old numbers back")  # fmt: skip
        what = f"now the standard {s.label}: {s.mpn} ({s.lcsc}{maker}) - {how}"
        plan.actions.append(Action("F-STD", ", ".join(sorted(who, key=_ref_sort)), what))
    for mpn, who in unlinked.items():
        if mpn in drawn_differently:
            plan.skipped.append(Action("F-STD", ", ".join(sorted(who, key=_ref_sort)),
                                       f"left linked to its own symbol: the symbol for {mpn} is "
                                       "drawn differently (pins elsewhere, or the other way "
                                       "round), so relinking would take the pins off the wires. "
                                       "'kcs standards redraw <library>' draws a standard's "
                                       "symbol like the part it replaced"))  # fmt: skip
        elif libraries.get(mpn) is not None:  # the symbol exists but its pins are not these
            plan.skipped.append(Action("F-STD", ", ".join(sorted(who, key=_ref_sort)),
                                       f"left on its own symbol: the library symbol for {mpn} "
                                       "has other pin numbers"))  # fmt: skip
    for value, who in spelt.items():
        plan.actions.append(Action("F-STD", ", ".join(sorted(who, key=_ref_sort)),
                                   f"value spelt '{value}', as the list spells it"))  # fmt: skip
    for change, who in renamed.items():
        plan.actions.append(Action("F-STD", ", ".join(sorted(who, key=_ref_sort)),
                                   f"value {change}: it named the old part"))  # fmt: skip


def plan_special(pro: Path, refs: list[str], reason: str) -> FixPlan:
    """A `Special` field, with the reason, on the given parts' schematic symbols."""
    from .project import read_project

    p = read_project(pro)
    plan = FixPlan(project=p.name)
    docs = _Docs()
    wanted, seen = set(refs), set()
    for sheet in p.schematic.sheets if p.schematic else []:
        for node in docs.get(sheet).root.find_all("symbol"):
            ref = instance_reference(node, p.name)
            if node.find("lib_id") is None or ref not in wanted or ref in seen:
                continue
            seen.add(ref)
            if not node.set_prop(SPECIAL_FIELD, reason):
                _add_prop(node, SPECIAL_FIELD, reason)
            plan.actions.append(Action("F-SPECIAL", ref, f"{SPECIAL_FIELD} = '{reason}'"))
    for ref in sorted(wanted - seen, key=_ref_sort):
        plan.skipped.append(Action("F-SPECIAL", ref, "no such part in the schematic"))
    plan.edits = docs.edits()
    return plan


# -- candidates for standardisation (S6) ------------------------------------------------------


@dataclass
class Candidate:
    why: str  # "shared" (several boards, no standard), "quantity", "disagree" (boards on
    #           another part than the list's standard), "aliases" (one part, several spellings)
    kind: str
    package: str
    value: str  # for value kinds; else the part family's name
    boards: list[str]
    pieces: int
    parts: list[dict]  # [{mpn, lcsc, boards, pieces}], most used first
    standard: str = ""  # the standard the boards disagree with ("disagree")

    @property
    def label(self) -> str:
        return f"{self.kind} {self.value} {self.package}".strip()

    @property
    def proposed(self) -> dict | None:
        return self.parts[0] if self.parts else None

    def to_dict(self) -> dict:
        return {"why": self.why, "kind": self.kind, "package": self.package, "value": self.value,
                "label": self.label, "boards": self.boards, "pieces": self.pieces,
                "parts": self.parts, "standard": self.standard}  # fmt: skip


def _value_group_key(kind: str, package: str, value: str, same: list[list[str]]) -> str:
    """One key for every spelling of a value: the canonical member of its `same` group when
    there is one, else the parsed number and unit, else the text."""
    for group in same:
        if any(same_value(g, value) for g in group):
            return f"{kind}|{package}|{_spellkey(group[0])}"
    parsed = parse_value(value)
    if parsed is not None:
        number, unit = parsed
        return f"{kind}|{package}|{number:.6g}{unit}"
    return f"{kind}|{package}|{_spellkey(value)}"


def candidates(
    boards: dict[str, list[dict]], merged: Merged, min_boards: int = 2, min_pieces: int = 10
) -> list[Candidate]:
    """What should be standardised, from every board's component records: a kind/package/value
    with no standard that several boards use (or one board in quantity); a part several
    boards use for a value whose standard is a different part; a part number spelt several
    ways. Ranked by boards then pieces. Reads nothing; the records are the scan's."""
    groups: dict[str, dict] = {}
    disagree: dict[str, dict] = {}
    families: dict[str, dict] = {}
    for board, records in boards.items():
        for c in records:
            if not _placed(c):
                continue
            f = c.get("fields") or {}
            kind = kind_of(c["ref"])
            fp = (c.get("footprint") or {}).get("link", {}).get("lib_id") or f.get(
                "footprint_field", ""
            )
            package = package_of(fp)
            mpn, lcsc = f.get("mpn", ""), f.get("lcsc", "")
            number = lcsc or mpn
            v, _ = _judge_record(merged, c)
            if v.state == NON_STANDARD and v.standard is not None:
                d = disagree.setdefault(v.standard.mpn, {"standard": v.standard, "parts": {}})
                part = d["parts"].setdefault(number, {"mpn": mpn, "lcsc": lcsc, "boards": set(),
                                                      "pieces": 0})  # fmt: skip
                part["boards"].add(board)
                part["pieces"] += 1
            if kind in VALUE_KINDS and package and (c.get("value") or "").strip():
                if v.state in (STANDARD, NON_STANDARD, SPECIAL):
                    continue  # a standard exists for it
                key = _value_group_key(kind, package, c["value"], merged.same)
                g = groups.setdefault(key, {"kind": kind, "package": package,
                                            "value": canonical(c["value"], merged),
                                            "boards": set(), "pieces": 0, "parts": {}})  # fmt: skip
                g["boards"].add(board)
                g["pieces"] += 1
                blank = {"mpn": mpn, "lcsc": lcsc, "boards": set(), "pieces": 0}
                part = g["parts"].setdefault(number or f"?{c['value']}", blank)
                part["boards"].add(board)
                part["pieces"] += 1
            elif kind not in VALUE_KINDS and mpn and v.state == OTHER:
                blank = {"kind": kind, "spellings": {}, "boards": set(), "pieces": 0, "lcsc": lcsc}
                fam = families.setdefault(lcsc.upper() or _key(mpn), blank)  # one part, by number
                fam["spellings"].setdefault(mpn, set()).add(board)
                fam["boards"].add(board)
                fam["pieces"] += 1
    out: list[Candidate] = []

    def parts_of(parts: dict) -> list[dict]:
        rows = [{"mpn": p["mpn"], "lcsc": p["lcsc"], "boards": sorted(p["boards"]),
                 "pieces": p["pieces"]} for p in parts.values()]  # fmt: skip
        return sorted(rows, key=lambda r: (-len(r["boards"]), -r["pieces"], r["mpn"]))

    for g in groups.values():
        if len(g["boards"]) >= min_boards or g["pieces"] >= min_pieces:
            out.append(Candidate("shared" if len(g["boards"]) >= min_boards else "quantity",
                                 g["kind"], g["package"], g["value"], sorted(g["boards"]),
                                 g["pieces"], parts_of(g["parts"])))  # fmt: skip
    for d in disagree.values():
        s = d["standard"]
        parts = parts_of(d["parts"])
        boards = sorted({b for p in parts for b in p["boards"]})
        if len(boards) >= min_boards:
            pieces = sum(p["pieces"] for p in parts)
            out.append(Candidate("disagree", s.kind, s.package, s.value, boards, pieces, parts,
                                 standard=s.mpn))  # fmt: skip
    for fam in families.values():
        if len(fam["spellings"]) > 1:
            parts = [{"mpn": m, "lcsc": fam["lcsc"], "boards": sorted(b), "pieces": 0}
                     for m, b in fam["spellings"].items()]  # fmt: skip
            out.append(Candidate("aliases", fam["kind"], "", sorted(fam["spellings"])[0],
                                 sorted(fam["boards"]), fam["pieces"], parts))  # fmt: skip
    return sorted(out, key=lambda c: (-len(c.boards), -c.pieces, c.label))


CANDIDATE_WORDS = {
    "shared": "used on several boards, no standard yet",
    "quantity": "used in quantity on one board, no standard yet",
    "disagree": "boards use another part than the list's standard",
    "aliases": "one part, several spellings - aliases for the list",
}


# -- a board that is not part of the standardisation (S6) ------------------------------------

PROJECT_FILE = "kicadsanity.toml"  # the project's own notes to KiCadSanity, kept with it in git


def project_notes(project_dir: Path) -> dict:
    path = Path(project_dir) / PROJECT_FILE
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def exemption(project_dir: Path) -> str | None:
    """Why this board is left out of the standard-parts checks, or None when it is in. The user,
    2026-10-08: Robot-main is made in larger volumes, so pick-and-place feeder sharing does not
    apply to it."""
    std = project_notes(project_dir).get("standards", {})
    if std.get("exempt"):
        return str(std.get("reason") or "exempt from the standard-parts checks")
    return None


def notes_text(notes: dict) -> str:
    """The project's notes file as text: flat tables of strings and booleans, keys quoted
    where TOML needs it ("L-SYM-02 Shared:X" - the waivers)."""
    lines = ["# This project's notes to KiCadSanity (kept with the project).", ""]
    for table, values in notes.items():
        lines.append(f"[{table}]")
        for k, v in values.items():
            name = k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else '"' + k.replace('"', "'") + '"'
            if isinstance(v, bool):
                lines.append(f"{name} = {'true' if v else 'false'}")
            else:
                lines.append(f'{name} = "{str(v).replace(chr(34), chr(39))}"')
        lines.append("")
    return "\n".join(lines)


def plan_exemption(project_dir: Path, exempt: bool, reason: str = "") -> FixPlan:
    """Write (or lift) the exemption in the project's kicadsanity.toml."""
    path = Path(project_dir) / PROJECT_FILE
    before = path.read_text(encoding="utf-8") if path.is_file() else ""
    notes = project_notes(project_dir)
    if exempt:
        notes["standards"] = {"exempt": True, "reason": reason or "not part of the standard "
                              "parts effort"}  # fmt: skip
    else:
        notes.pop("standards", None)
    after = notes_text(notes) if notes else ""
    plan = FixPlan(project=Path(project_dir).name)
    if after == before:
        return plan
    if not after:
        plan.deletes.append(path)
        plan.actions.append(Action("F-EXEMPT", path.name, "exemption lifted: the board is back "
                                   "in the standard-parts checks"))  # fmt: skip
    else:
        plan.edits[path] = (before, after)
        plan.actions.append(Action("F-EXEMPT", path.name, f"standards.exempt = true: {reason}"
                                   if exempt else "exemption lifted"))  # fmt: skip
    return plan
