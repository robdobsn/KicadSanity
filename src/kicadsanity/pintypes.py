"""Electrical pin types for symbols that came in without any.

EasyEDA has no electrical pin types, so every pin of an imported symbol arrives in KiCad as
"Unspecified" (the odd one as "Input"), and ERC then warns about every connection ("Pins of
type Unspecified and Power input are connected") - fifteen warnings on a seven-part board, none
of them about the circuit.

``plan()`` works out sensible types for such a symbol, from what kind of part it is and from
its pin names, and says which pins it could not place, so a person can set those in KiCad's
symbol editor. It never touches a symbol somebody has already typed: only one whose pins are
ALL untyped is changed. Passive parts (a resistor, a connector) get passive pins whatever the
import called them - unless the part has a supply pin by name (an addressable LED under D, a
digital pot under R): that is an active device, and its pins are typed from their names.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import sexpr

# reference prefixes of parts whose every pin is passive (KiCad's own symbols do the same)
PASSIVE_PREFIXES = {
    "R", "RN", "RV", "C", "L", "D", "Q", "Y", "X", "XTAL", "J", "CN", "CON", "P", "TP", "H",
    "MH", "F", "FB", "SW", "S", "BT", "LED", "T", "K", "JP", "Z", "ZD", "TH", "NTC", "PTC",
    "FID", "LOGO", "G",
}  # fmt: skip
UNTYPED = ("unspecified", "input")  # what an import leaves; "input" only for passive parts

_POWER_IN = [
    r"(A|D|P|S|IO|USB|C|E|HV|LV)?V(CC|DD|BAT|IN|SYS|BUS|PP|EE|SS|DDA|DDD|DDIO|CORE)\d*[A-Z]?",
    r"V[+-]", r"\+?\d+V\d*", r"\+?\d+\.\d+V", r"VBAT+", r"BAT\+?", r"(A|D|P|S|E|C|IO)?GND\d*[A-Z]?",
    r"GROUND", r"VSS\d*", r"VEE", r"V\d+", r"VREG", r"VDDA",
]  # fmt: skip
_POWER_OUT = [r"V?OUT\d*", r"VO\d*", r"LDO", r"REG_?OUT"]
_PASSIVE = [r"EP", r"E-?PAD", r"PAD", r"THERMAL(_?PAD)?", r"TAB", r"SHIELD", r"SHLD", r"MP",
            r"MH", r"NC_PAD", r"CASE", r"BODY", r"SW", r"LX", r"BOOT", r"BST"]  # fmt: skip
_INPUT = [
    r"CLK", r"CLOCK", r"SCK", r"SCLK", r"SCL", r"CS", r"SS", r"EN", r"ENABLE", r"RST", r"RESET",
    r"MR", r"SEL", r"SELECT", r"MOSI", r"SDI", r"DIN", r"DI", r"RX", r"RXD", r"WS", r"LRCLK",
    r"LRCK", r"BCLK", r"MCLK", r"IN", r"INPUT", r"SHDN", r"SHUTDOWN", r"PD", r"MODE", r"ADDR",
    r"ADR", r"A\d+", r"FB", r"CE", r"OE", r"WE", r"RE", r"LE", r"STB", r"STROBE", r"TRIG",
    r"TRIGGER", r"LATCH", r"DIR", r"STEP", r"PWM\d*", r"VREF", r"REF", r"SET", r"ADJ", r"CTRL",
    r"CTL", r"SLEEP", r"STANDBY", r"STBY", r"WAKE", r"HOLD", r"WP", r"SYNC", r"SWCLK", r"TCK",
    r"TMS", r"TDI", r"NRST", r"AIN\d*", r"IN[+-]", r"CIN", r"S\d+",
]  # fmt: skip
_OUTPUT = [
    r"MISO", r"SDO", r"DOUT", r"DO", r"DATA", r"TX", r"TXD", r"OUT", r"OUTPUT", r"Q\d*", r"INT\d*",
    r"IRQ", r"ALERT", r"ALRT", r"RDY", r"READY", r"BUSY", r"PG", r"PGOOD", r"DRDY", r"OK",
    r"FAULT", r"FLT", r"DONE", r"ERR", r"ERROR", r"STAT", r"STATUS", r"TDO", r"AOUT\d*",
    r"OUT[+-]", r"COUT",
]  # fmt: skip
_BIDIRECTIONAL = [
    r"SDA", r"IO\d*", r"GPIO\d*", r"SIO\d*", r"D\+", r"D-", r"DP", r"DM", r"DN", r"USB_?D[PMN+-]?",
    r"P[A-Z]\d+", r"DQ\d*", r"D\d+", r"AD\d+", r"SWDIO", r"SDIO", r"CC\d*", r"SBU\d*", r"RTS",
    r"CTS", r"DTR", r"GP\d+",
]  # fmt: skip
_NO_CONNECT = [r"NC", r"N\.?C\.?", r"DNC", r"NO_?CONNECT", r"UNUSED"]

RULES: list[tuple[str, list[str], str]] = [
    ("no_connect", _NO_CONNECT, "the name says it is not connected"),
    ("power_in", _POWER_IN, "a supply or ground pin"),
    ("power_out", _POWER_OUT, "a regulator output"),
    ("passive", _PASSIVE, "a pad that carries no signal"),
    ("input", _INPUT, "from its name"),
    ("output", _OUTPUT, "from its name"),
    ("bidirectional", _BIDIRECTIONAL, "from its name"),
]
_COMPILED = [(kind, re.compile("^(?:" + "|".join(p) + ")$"), why) for kind, p, why in RULES]
# a microcontroller port pin, with what else it can be after it: PC15-OSCX_OUT, PA14-BOOT0,
# PA11[PA9] (liquid-sensor's STM32C011, 2026-11-15) - an I/O whatever its other use
_PORT_PIN = re.compile(r"^P[A-Z]\d+(?:[-_/\[(].*)?$")


def _whole_forms(name: str) -> list[str]:
    """The forms of the name that are the whole name (not its last word)."""
    n = name.strip().upper().replace("{", "").replace("}", "")
    n = re.sub(r"_\d+$", "", n)
    return [n, re.sub(r"^[~/#!+-]+|[#~]$", "", n)]


def _forms(name: str) -> list[str]:
    """The name itself, then without an active-low mark, then its last word (SPI_CLK -> CLK)."""
    n = name.strip().upper().replace("{", "").replace("}", "")
    n = re.sub(r"_\d+$", "", n)  # an import's stacked-pin suffix: SW_1, AGND_1
    forms = [n]
    bare = re.sub(r"^[~/#!]+|[#~]$", "", n)
    if bare[:1] in "+-" and bare[1:2].isalpha():  # +Vin, -Vout: the sign is the polarity
        forms.append(bare[1:])
    if bare.endswith("_N") and len(bare) > 3:
        bare = bare[:-2]
    elif bare.startswith("N") and len(bare) > 3 and bare[1:] not in ("C",):
        forms.append(bare[1:])
    elif bare.endswith("N") and len(bare) > 3 and bare not in ("IN", "EN", "DIN", "CIN", "AIN"):
        forms.append(bare[:-1])
    forms.append(bare)
    for sep in ("_", "/", "-"):
        if sep in bare:
            forms.append(bare.rsplit(sep, 1)[-1])
    return list(dict.fromkeys(f for f in forms if f))


def classify(name: str) -> tuple[str, str] | None:
    """(electrical type, why) for a pin name, or None when the name says nothing."""
    whole = _whole_forms(name)
    if any(_PORT_PIN.match(f) for f in whole):
        return "bidirectional", "a microcontroller port pin"
    for form in _forms(name):
        for kind, pattern, why in _COMPILED:
            # 'OUT' at the end of OSC_OUT or AUDIO_OUT is a signal, not a regulator's output
            if kind == "power_out" and form not in whole and form[:1] != "V":
                continue
            if pattern.match(form):
                return kind, why
    return None


@dataclass
class Change:
    number: str
    name: str
    old: str
    new: str
    why: str


@dataclass
class Plan:
    changes: list[Change] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)  # "number name" left untyped
    kind: str = ""  # "passive part" | "from the pin names"

    @property
    def empty(self) -> bool:
        return not self.changes


def pins_of(symbol: sexpr.SList) -> list[sexpr.SList]:
    return [p for unit in symbol.find_all("symbol") for p in unit.find_all("pin")]


def reference_prefix(symbol: sexpr.SList) -> str:
    ref = symbol.prop("Reference") or ""
    return re.sub(r"[\d?]+$", "", ref).upper()


def plan(symbol: sexpr.SList) -> Plan:
    """What to set on a library symbol (in a library file, or embedded in a schematic)."""
    out = Plan()
    if symbol.find("power") is not None or symbol.get("extends"):
        return out
    pins = pins_of(symbol)
    if not pins:
        return out
    prefix = reference_prefix(symbol)
    current = [(p.arg(0) or "unspecified") for p in pins]
    names = [pin.get("name") or "" for pin in pins]
    passive_part = prefix in PASSIVE_PREFIXES and not active_in_disguise(prefix, names)
    if passive_part:
        # KiCad's own Q_NMOS has an input gate beside passive pins: typed by a person, kept.
        # An import leaves every pin alike (all unspecified, or all input).
        if all(t in UNTYPED for t in current):
            out.kind = "passive part"
            for pin, old in zip(pins, current, strict=True):
                out.changes.append(
                    Change(
                        pin.get("number") or "",
                        pin.get("name") or "",
                        old,
                        "passive",
                        f"{prefix} parts are passive",
                    )  # fmt: skip
                )
        return out
    if prefix in PASSIVE_PREFIXES:
        # an active part under a passive reference: all passive is what the passive rule (or
        # an import) left, not a person's typing
        untyped = all(t in UNTYPED or t == "passive" for t in current)
    else:
        untyped = all(t == "unspecified" for t in current)
    if not untyped:
        return out  # somebody has typed it: not ours to second-guess
    out.kind = "from the pin names"
    for pin, old in zip(pins, current, strict=True):
        name, number = pin.get("name") or "", pin.get("number") or ""
        found = classify(name)
        if found is None and prefix in PASSIVE_PREFIXES:
            found = ("passive", f"{prefix} part: a pin whose name says nothing is passive")
        if found is None:
            out.unknown.append(f"{number} {name}".strip())
        else:
            out.changes.append(Change(number, name, old, found[0], found[1]))
    return out


# passive-prefix parts whose pins KiCad's own library types as passive even when they are
# called VCC or SDA: a connector carries whatever is wired to it
CONNECTOR_PREFIXES = {"J", "CN", "CON", "P", "JP", "TP", "H", "MH", "FID", "LOGO", "G", "SW",
                      "S", "BT", "X", "K"}  # fmt: skip


def active_in_disguise(prefix: str, names: list[str]) -> bool:
    """A part under a passive reference (D, R, LED) with a supply pin AND a signal pin by
    name - an addressable LED (VDD, DIN, DOUT), a digital potentiometer, a sensor drawn as a
    diode. Not a connector; not a crystal with GND pads or a TVS array with IO pins, which
    KiCad's own library draws passive throughout."""
    if prefix in CONNECTOR_PREFIXES or len(names) < 3:
        return False
    kinds = {(classify(n) or ("",))[0] for n in names}
    return "power_in" in kinds and bool(kinds & {"input", "output"})


def keep_wired(found: Plan, wired: set[str]) -> None:
    """A pin named NC that is wired (``wired``: pin numbers on a net with something else) is
    made passive, not 'not connected': KiCad leaves a no-connect pin out of the netlist, and
    Update PCB would take its pad off the net. robot-main, 2026-11-11: the AZ1045-04F's NC pins
    carry the I/O lines across for a flow-through layout."""
    for c in found.changes:
        if c.new == "no_connect" and c.number in wired:
            c.new, c.why = "passive", "named NC, but wired on the board"


def apply(symbol: sexpr.SList, found: Plan) -> None:
    # one pin number can be drawn more than once: a De Morgan body style (pi-hat's J2,
    # 2026-11-11, pins 1-2 in both _1_1 and _1_2 - only the last copy was typed)
    by_number: dict[tuple[str, str], list[sexpr.SList]] = {}
    for p in pins_of(symbol):
        by_number.setdefault((p.get("number") or "", p.get("name") or ""), []).append(p)
    for change in found.changes:
        for pin in by_number.get((change.number, change.name), []):
            pin.set_arg(0, change.new, quoted=False)


LABELS = {
    "power_in": "power input", "power_out": "power output", "bidirectional": "bidirectional",
    "no_connect": "not connected", "passive": "passive", "input": "input", "output": "output",
}  # fmt: skip


def describe(found: Plan) -> str:
    """One line a person can check: what each pin becomes, and what was left."""
    if found.kind == "passive part":
        text = f"all {len(found.changes)} pins set to passive (it is a passive part)"
    else:
        groups: dict[str, list[str]] = {}
        for c in found.changes:
            groups.setdefault(c.new, []).append(c.name or c.number)
        text = "; ".join(
            f"{LABELS.get(kind, kind)}: {', '.join(names)}" for kind, names in groups.items()
        )
        text += " (from the pin names - check them)"
    if found.unknown:
        text += (
            f". Left Unspecified, the name says nothing: {', '.join(found.unknown)} - set "
            "these in KiCad's symbol editor"
        )
    return text


def summary(symbol: sexpr.SList) -> str:
    """'' when nothing is wrong; else a short finding for the checks."""
    found = plan(symbol)
    if found.empty:
        return ""
    pins = len(pins_of(symbol))
    if found.kind == "passive part":
        return f"pins are not passive ({len(found.changes)} of {pins})"
    return f"none of its {pins} pins has an electrical type (as imported)"
