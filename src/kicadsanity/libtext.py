"""What a library part says about itself: its Value and its Description.

2026-10-21: "many of the records in shared-kicad-library have no value ... I have no
idea of, for instance, the resistance of a resistor". They had one - the part number, the
importers' habit of one symbol per part with Value = its name - and the resistance was in the
Description where there was one ("[STD] 10kΩ"), and 76 parts had none.

- **Value**: for a resistor, capacitor, inductor or ferrite bead (``standards.VALUE_KINDS``)
  the value, as the standards list spells it and as F-STD writes it on the boards ("10kΩ",
  "100nF", "1uH"); any other part keeps its part number (KiCad's way for ICs). A board keeps
  its own Value: KiCad's Update Symbols from Library does not touch it, and the sync record
  does not count field text. The Description it does copy to the boards' parts (text only:
  the removed sound-mic's U1, seen in its KiCad updates).
- **Description**: one line, value first - "10kΩ ±1% 100mW 0603 Thick Film Resistor",
  "100nF 50V X7R ±10% 0603 ceramic capacitor" - built from the distributor's listing; other
  parts get the listing's own line. Hand-written descriptions stay; only a missing one, or one
  that says no more than "[STD] <value>", is filled in. No separate fields for tolerance or
  voltage: KiCad's symbol chooser searches the Description.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from . import partfields, sexpr, standards
from .fixes import Action, FixPlan
from .standards import MARK_PREFIX, Merged, Standard

# the listing's parameter that holds the value, by kind
_VALUE_PARAMS = {"R": ("Resistance",), "C": ("Capacitance",),
                 "L": ("Inductance", "Impedance @ Frequency"),
                 "FB": ("Impedance @ Frequency",)}  # fmt: skip
_FAMILIES = {"R": ("R",), "C": ("C",), "L": ("L", "R"), "FB": ("R",)}  # what a value may be
_VALUE_IN_TEXT = re.compile(r"(\d+(?:\.\d+)?\s*[pnuµμmkKM]?)\s*(Ω|Ω|ohms?|F|H)(?![a-zA-Z])")
_STEPS = {"R": [(1e6, "M"), (1e3, "k"), (1.0, "R"), (1e-3, "m")],
          "C": [(1e-6, "uF"), (1e-9, "nF"), (1e-12, "pF")],
          "L": [(1e-3, "mH"), (1e-6, "uH"), (1e-9, "nH")]}  # fmt: skip


def kind(fields: dict[str, str]) -> str:
    return standards.kind_of(fields.get("Reference", ""))


def is_passive(fields: dict[str, str]) -> bool:
    return kind(fields) in standards.VALUE_KINDS


def value_wanted(name: str, fields: dict[str, str]) -> bool:
    """Its Value says nothing: empty, or - for a passive - not a value (the part number)."""
    value = (fields.get("Value") or "").strip()
    if not value:
        return True
    return is_passive(fields) and standards.parse_value(value) is None


def description_wanted(fields: dict[str, str]) -> bool:
    """No description, or one that says no more than "[STD] 10kΩ"."""
    text = (fields.get("Description") or "").strip()
    if not text:
        return True
    rest = text.removeprefix(MARK_PREFIX.strip()).strip()
    return text.startswith(MARK_PREFIX.strip()) and (not rest or standards.parse_value(rest)
                                                      is not None)  # fmt: skip


def _number(x: float) -> str:
    return f"{x:.3g}".rstrip("0").rstrip(".") if "." in f"{x:.3g}" else f"{x:.3g}"


def spell(number: float, part_kind: str) -> str:
    """A value as the list spells it: 4700 R -> '4.7k', 1e-7 C -> '100nF', 0 R -> '0R'."""
    family = "R" if part_kind in ("R", "FB") else part_kind
    steps = _STEPS.get(family)
    if not steps:
        return ""
    if number == 0:
        return "0" + steps[-2][1] if family == "R" else "0" + steps[-1][1]
    for size, unit in steps:
        if abs(number) >= size * 0.9995:
            return _number(number / size) + unit
    size, unit = steps[-1]
    return _number(number / size) + unit


def _display(value: str, part_kind: str, merged: Merged | None) -> str:
    """The list's own spelling where it has this value, shown as F-STD writes it on boards."""
    for s in (merged.standards if merged else []):
        alike = standards.same_value(s.value, value, merged.same)
        if s.kind == part_kind and s.is_value_kind and alike:
            value = s.value
            break
    return standards.display_value(Standard(mpn="", kind=part_kind, value=value))


def value_for(name: str, fields: dict[str, str], merged: Merged | None, info=None) -> str:
    """What a passive's Value should be ('' when nothing says): the standard's value, else the
    distributor's, else the one its description gives."""
    part_kind = kind(fields)
    if merged is not None:
        found = (merged.find_mpn(name) or merged.find_mpn(partfields.mpn(fields))
                 or merged.find_lcsc(partfields.lcsc(fields)))  # fmt: skip
        if found is not None and found.is_value_kind:
            return standards.display_value(found)
    texts = [info.params.get(p, "") for p in _VALUE_PARAMS.get(part_kind, ())] if info else []
    texts.append(fields.get("Description") or "")
    for text in texts:
        for match in _VALUE_IN_TEXT.finditer(text):
            parsed = standards.parse_value(match.group(1).replace(" ", "") + match.group(2))
            if parsed is None:
                continue
            number, unit = parsed
            family = {"R": "R", "F": "C", "H": "L"}.get(unit, "")
            if family not in _FAMILIES.get(part_kind, ()):
                continue  # an inductor's DC resistance, a capacitor's 'ohm' ESR ...
            # a bead's (or a choke's) value is its impedance, shown with the ohm sign
            shown_as = "FB" if part_kind in ("L", "FB") and family == "R" else part_kind
            return _display(spell(number, family), shown_as, merged)
    return ""


def _package(info) -> str:
    return re.sub(r"^(SMD|SMT|THT)\s*,\s*", "", info.package or "").strip()


def _join(*bits: str) -> str:
    return " ".join(b.strip() for b in bits if b and b.strip() and b.strip() != "-")


def description_for(fields: dict[str, str], value: str, info) -> str:
    """One line, value first, from the distributor's listing ('' without one)."""
    if info is None:
        return ""
    p, part_kind = info.params, kind(fields)
    value = value or ""
    if part_kind == "R" and p.get("Resistance"):
        return _join(value or p["Resistance"], p.get("Tolerance", ""), p.get("Power(Watts)", ""),
                     _package(info), p.get("Type", "") or "resistor")  # fmt: skip
    if part_kind == "C" and p.get("Capacitance"):
        what = ("ceramic capacitor" if "ceramic" in info.category.lower()
                else info.category.rstrip("s").lower() or "capacitor")  # fmt: skip
        return _join(value or p["Capacitance"], p.get("Voltage Rating", ""),
                     p.get("Temperature Coefficient", ""), p.get("Tolerance", ""), _package(info),
                     what)  # fmt: skip
    if part_kind == "L" and p.get("Inductance"):
        what = (p.get("Type", "").split(";")[0] or "inductor").strip()
        what = what if "inductor" in what.lower() else _join(what, "inductor")
        isat = p.get("Current - Saturation(Isat)", "")
        dcr = p.get("DC Resistance(DCR)", "")
        return _join(value or p["Inductance"], p.get("Tolerance", ""), p.get("Current Rating", ""),
                     f"(Isat {isat})" if isat and isat != "-" else "",
                     f"{dcr} DCR" if dcr and dcr != "-" else "", _package(info),
                     what[:1].lower() + what[1:])  # fmt: skip
    if part_kind in ("FB", "L") and p.get("Impedance @ Frequency"):
        dcr = p.get("DC Resistance(DCR)", "")
        return _join(p["Impedance @ Frequency"], p.get("Current Rating", ""),
                     f"{dcr} DCR" if dcr and dcr != "-" else "", _package(info),
                     "ferrite bead" if part_kind == "FB" or "bead" in info.category.lower()
                     else info.category.rstrip("s").lower())  # fmt: skip
    if p.get("Current - Rectified") and p.get("Voltage - DC Reverse (Vr) (Max)"):
        return _diode(info, fields)
    if p.get("Drain to Source Voltage") and p.get("Current - Continuous Drain(Id)"):
        return _mosfet(info)
    return _other(info)


def _diode(info, fields: dict[str, str] | None = None) -> str:
    """'Schottky diode 40V 3A, Vf 550mV@3A, leakage 500uA@40V, SOD-123FL' - what a diode is
    chosen by (2026-10-21: a logic OR that must not leak is not a power OR's diode)."""
    p = info.params
    said = " ".join([info.intro or "", *(fields or {}).values()]).lower()  # (Value D_Schottky)
    what = "Schottky diode" if "schottky" in said else "diode"
    return _join(what, p["Voltage - DC Reverse (Vr) (Max)"], p["Current - Rectified"]) + ", " + (
        ", ".join(b for b in (f"Vf {p['Voltage - Forward(Vf@If)']}"
                              if p.get("Voltage - Forward(Vf@If)") else "",
                              f"leakage {p['Reverse Leakage Current (Ir)']}"
                              if p.get("Reverse Leakage Current (Ir)") else "",
                              _package(info)) if b))  # fmt: skip


def _mosfet(info) -> str:
    """'Dual P-channel MOSFET 30V 9A, 18mΩ@10V, Vth 2.8V, SOIC-8'."""
    p = info.params
    number = (p.get("Number") or p.get("Type") or "").strip()
    dual = number.startswith("2")
    channel = "P-channel" if "p-ch" in number.lower() else "N-channel" if "n-ch" in (
        number.lower()) else ""  # fmt: skip
    head = _join("Dual" if dual else "", channel, "MOSFET", p["Drain to Source Voltage"],
                 p["Current - Continuous Drain(Id)"])  # fmt: skip
    rest = [p.get("RDS(on)", "").replace(";", ", "),
            f"Vth {p['Gate Threshold Voltage (Vgs(th))']}"
            if p.get("Gate Threshold Voltage (Vgs(th))") else "", _package(info)]  # fmt: skip
    return head + ", " + ", ".join(b for b in rest if b)


# what a listing's category says when it says nothing about the part
_NO_CATEGORY = {"", "-", "smt", "new arrivals", "others"}
# parameters that say most about a part that is not a passive, in this order (at most three)
_TELLING = ("The Chip Type", "Type", "Interface", "Type of Battery", "Number of I/O",
            "Voltage - Supply", "Operating Voltage", "Input Voltage (Vin)", "Voltage Rating",
            "Output Voltage")  # fmt: skip


def _singular(category: str) -> str:
    """'I/O Expanders' -> 'I/O expander'; 'OR Controllers, Ideal Diodes' -> 'OR controller,
    ideal diode'."""
    def one(part: str) -> str:
        words = part.split()
        last = words[-1] if words else ""
        if last.endswith(("ches", "shes", "sses", "xes")):
            words[-1] = last[:-2]
        elif last.endswith("s") and not last.endswith("ss"):
            words[-1] = last[:-1]
        return " ".join(w if w.isupper() or "/" in w or i == 0 else w.lower()
                        for i, w in enumerate(words))  # fmt: skip

    return ", ".join(one(p.strip()) for p in category.split(",") if p.strip())


def _other(info) -> str:
    """An IC, connector, module ...: the listing's own line where it says enough, else one
    made of its category, what it is, and its package."""
    category = (info.category or "").strip()
    if category.lower() in _NO_CATEGORY:
        category = ""
    package = _package(info)
    intro = re.sub(r"\s+", " ", info.intro or "").strip()
    intro = re.sub(r"\s+RoHS$", "", intro, flags=re.I)
    intro = re.sub(r"(?<!\S)\d+(?!\S)\s*", "", intro).strip()  # bare counts: "1 2 UDFN-8"
    intro = re.sub(r"^-\s+", "", intro)  # "- WiFi Modules" (but "-97dBm" keeps its sign)
    rest = intro
    for known in (category, package, "SMT"):
        if known:
            rest = rest.replace(known, " ")
    if len(re.findall(r"[^\s,;-]+", rest)) >= 3 and category:  # it says enough on its own
        return intro
    bits = []
    for name in _TELLING:
        value = (info.params.get(name) or "").replace(";", "/").strip()
        if value and value != "-" and value not in bits:
            bits.append(f"{value} I/O" if name == "Number of I/O" else value)
        if len(bits) == 3:
            break
    if not category and not bits:
        return ""
    return ", ".join(b for b in (_singular(category), *bits, package if package != "-" else "")
                     if b)  # fmt: skip


def _looks_like_part_number(name: str) -> bool:
    """A symbol's name worth asking a distributor about: letters and digits, no spaces, five or
    more characters ('555' found a copper-clad board at Mouser)."""
    return (len(name) >= 5 and " " not in name and bool(re.search(r"[A-Za-z]", name))
            and bool(re.search(r"\d", name)))  # fmt: skip


def placeholder(info) -> bool:
    """JLCPCB's entry for stock of its own (C99000...): a package and 'SMT', nothing more."""
    return (info.manufacturer or "").lower() == "jlcpcb assembly"


def same_part(info, name: str, fields: dict[str, str]) -> bool:
    """The listing is of this part: its part number is the symbol's (or the symbol names none
    to compare with), and it is a real listing, not JLCPCB's placeholder for its own stock."""
    if placeholder(info):
        return False
    wanted = {standards._key(n) for n in (partfields.mpn(fields), name) if n}
    listed = standards._key(info.mpn)
    return not listed or not wanted or listed in wanted or any(
        w and (w.startswith(listed) or listed.startswith(w)) for w in wanted)


def listing(name: str, fields: dict[str, str], mouser: Callable | None = None):
    """The distributor's listing for a library part (rohs.PartInfo), or None: by its LCSC
    number, its Mouser number, else its maker's number - as the RoHS check asks.
    Raises ``lcsc.SourceError`` when the distributors cannot be reached."""
    from . import rohs

    code = partfields.lcsc(fields)
    info = rohs.lookup(code) if code else None
    if info is not None and not info.intro:  # kept from before the listing's line was kept
        info = rohs.lookup(code, refresh=True) or info
    if info is None and mouser and partfields.mouser(fields):
        info = mouser(partfields.mouser(fields))
    maker = partfields.mpn(fields) or (name if _looks_like_part_number(name) else "")
    if info is None and maker:
        found = rohs.find_by_mpn(maker)
        info = rohs.lookup(found) if found else None
        if info is not None and not info.intro:
            info = rohs.lookup(found, refresh=True) or info
        if info is None and mouser:
            info = mouser(maker)
    return info


def _mouser():
    from . import config, rohs

    key, _where = config.mouser_api_key()
    return (lambda number: rohs.lookup_mouser(number, key)) if key else None


def fill(symbol: sexpr.SList, merged: Merged | None, info=None) -> list[str]:
    """Value and Description set where they say nothing; what changed, in words."""
    name = symbol.arg(0) or ""
    fields = {p.arg(0) or "": p.arg(1) or "" for p in symbol.find_all("property")}
    done = []
    if value_wanted(name, fields):
        value = value_for(name, fields, merged, info) if is_passive(fields) else name
        if value and symbol.set_prop("Value", value):
            done.append(f"Value '{fields.get('Value', '')}' -> '{value}'")
            fields["Value"] = value
    if description_wanted(fields):
        old = (fields.get("Description") or "").strip()
        value = fields.get("Value", "") if is_passive(fields) else ""
        text = description_for(fields, value if standards.parse_value(value) else "", info)
        if text:
            new = MARK_PREFIX + text if old.startswith(MARK_PREFIX.strip()) else text
            if new != old and (symbol.set_prop("Description", new) or _add(symbol, new)):
                done.append(f"Description '{new}'")
    return done


def _add(symbol: sexpr.SList, text: str) -> bool:
    standards._add_prop(symbol, "Description", text)
    return True


def plan(files: list[Path], merged: Merged | None, look: Callable | None = None) -> FixPlan:
    """F-LIBTEXT: the Value and Description of every library symbol in these files that says
    nothing in them (L-SYM-07, L-SYM-08). ``look`` (name, fields -> listing or None): how the
    distributors are asked; asked only for a part that needs it. Writes nothing."""
    from . import fieldnames
    from .parts import lcsc as lcsc_source

    if look is None:
        mouser = _mouser()

        def look(name, fields):
            return listing(name, fields, mouser)

    result = FixPlan(project="library symbols")
    for file in fieldnames.symbol_files(files):
        with open(file, encoding="utf-8", newline="") as f:
            before = f.read()
        doc = sexpr.parse(before)
        for symbol in doc.root.find_all("symbol"):
            if symbol.find("power") is not None or symbol.find("extends") is not None:
                continue
            name = symbol.arg(0) or ""
            fields = {p.arg(0) or "": p.arg(1) or "" for p in symbol.find_all("property")}
            needs_value = value_wanted(name, fields)
            if not needs_value and not description_wanted(fields):
                continue
            info, noted = None, False
            known = (needs_value and is_passive(fields) and value_for(name, fields, merged)
                     and not description_wanted(fields))  # fmt: skip
            if not known and (is_passive(fields) or description_wanted(fields)):
                try:
                    info = look(name, fields)
                except lcsc_source.SourceError as e:
                    result.skipped.append(Action("F-LIBTEXT", name, f"the distributors could "
                                                 f"not be reached ({e})"))  # fmt: skip
                    continue
            if info is not None and not same_part(info, name, fields):
                why = (f"JLCPCB lists it only as its own assembly stock ({info.code}), which says "
                       "nothing about the part" if placeholder(info) else
                       f"the listing found ({info.code}) is of {info.mpn or 'another part'} "
                       f"({info.manufacturer}), not this part")  # fmt: skip
                result.skipped.append(Action("F-LIBTEXT", name, why + ": write the description "
                                             "in the symbol editor"))  # fmt: skip
                info, noted = None, True
            done = fill(symbol, merged, info)
            if done:
                result.actions.append(Action("F-LIBTEXT", name, "; ".join(done)))
            left = {p.arg(0) or "": p.arg(1) or "" for p in symbol.find_all("property")}
            if value_wanted(name, left):
                result.skipped.append(Action("F-LIBTEXT", name, "its value is in neither the "
                                             "standards list, a distributor's listing nor its "
                                             "description: set it in the symbol "
                                             "editor"))  # fmt: skip
            elif description_wanted(left) and not noted:
                result.skipped.append(Action("F-LIBTEXT", name, "no distributor lists it "
                                             "(by its LCSC, Mouser or maker's number): write "
                                             "the description in the symbol editor"))  # fmt: skip
        after = doc.dumps()
        if after != before:
            result.edits[file] = (before, after)
    return result


def filler(merged: Merged | None,
           look: Callable | None = None) -> Callable[[sexpr.SList], list[str]]:  # fmt: skip
    """``fill`` for parts on their way into a library (the parts intake): the distributors are
    asked when a symbol needs it; unreachable, it is filled from what the symbol says."""
    from .parts import lcsc as lcsc_source

    if look is None:
        mouser = _mouser()

        def look(name, fields):
            return listing(name, fields, mouser)

    def run(symbol: sexpr.SList) -> list[str]:
        name = symbol.arg(0) or ""
        fields = {p.arg(0) or "": p.arg(1) or "" for p in symbol.find_all("property")}
        if not value_wanted(name, fields) and not description_wanted(fields):
            return []
        try:
            info = look(name, fields)
        except lcsc_source.SourceError:
            info = None
        if info is not None and not same_part(info, name, fields):
            info = None
        return fill(symbol, merged, info)

    return run
