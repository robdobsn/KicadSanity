"""Two different parts under one name: what differs, which copy is better, and what to do.

When a step brings a symbol into a library that already has a DIFFERENT one of that name (a
legacy .lib being folded in, a sub-library being moved), there are three ways on:

* ``keep``    - the library's copy stays; the incoming one is dropped
* ``replace`` - the incoming copy takes its place
* ``both``    - the incoming copy is added under a new name

Seen for real (2026-10-01): four 'conflicts' from an old SamacSys .lib were the SAME parts -
the library's copies had their pin types set, the old ones had every pin 'unspecified'; one
library copy had lost its footprint that the old one still named. So a conflict is first
*understood*: same pins with one copy more complete -> keep the better one and fill its blanks
from the other; really different parts -> keep both. That is the choice made unless the person
changes it, and it is shown before anything is written. Nothing is lost: what is dropped is in
git.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import sexpr, signatures

KEEP, REPLACE, BOTH = "keep", "replace", "both"
CHOICES = {
    KEEP: "Keep the library's copy",
    REPLACE: "Use the incoming copy instead",
    BOTH: "Keep both - the incoming one under a new name",
}
_NOT_FILLED = {"Reference", "Value"}


@dataclass
class Conflict:
    name: str
    source: str  # where the incoming copy comes from, e.g. "Samsys/SamacSys_Parts.lib"
    target: str  # the library it would go into, e.g. "Shared.kicad_symdir"
    differences: list[str]  # in words: "pin 1: GND unspecified there, power_in here"
    advice: str  # which is better and why, one sentence
    choice: str = KEEP
    new_name: str = ""  # for BOTH
    # (field, value): blanks in the library's copy the incoming one fills, and the reverse
    fills_there: list[tuple[str, str]] = field(default_factory=list)
    fills_incoming: list[tuple[str, str]] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.source}|{self.name}"

    @property
    def fills(self) -> list[tuple[str, str]]:
        """What the kept copy gets from the other one, as chosen."""
        return {KEEP: self.fills_there, REPLACE: self.fills_incoming}.get(self.choice, [])


def _norm(name: str) -> str:
    return re.sub(r"[~{}]", "", name or "").lower()


def _pins(node: sexpr.SList) -> dict[str, tuple[str, str]]:
    return {
        p.find("number").arg(0) or "": (p.get("name") or "", p.arg(0) or "")
        for p in signatures._pins(node)
    }


def _bare(footprint: str) -> str:
    return footprint.partition(":")[2] or footprint


def understand(incoming: sexpr.SList, there: sexpr.SList) -> tuple[int, list[str]]:
    """(which is better: +1 the incoming copy, -1 the library's, 0 equal; real differences).
    No real differences: the same part, one copy (perhaps) more complete. A pin's electrical
    type is no real difference - it changes what ERC checks, never the board: a typed pin
    beats 'unspecified', and a type the pin's name calls for (GND: power input) beats one it
    does not."""
    from .pintypes import classify

    a, b = _pins(incoming), _pins(there)
    real: list[str] = []
    if set(a) != set(b):
        only_a, only_b = sorted(set(a) - set(b)), sorted(set(b) - set(a))
        if only_a:
            real.append(f"pins {', '.join(only_a[:6])} only in the incoming copy")
        if only_b:
            real.append(f"pins {', '.join(only_b[:6])} only in the library's copy")
    score = 0
    for number in sorted(set(a) & set(b)):
        (na, ta), (nb, tb) = a[number], b[number]
        if _norm(na) != _norm(nb):
            real.append(f"pin {number}: '{na}' incoming, '{nb}' in the library")
        if ta != tb:
            expected = (classify(na) or ("", ""))[0]
            if ta == "unspecified" or (tb == expected and tb != "unspecified"):
                score -= 1
            elif tb == "unspecified" or ta == expected:
                score += 1
    fa, fb = incoming.prop("Footprint") or "", there.prop("Footprint") or ""
    if fa and fb and _bare(fa) != _bare(fb):
        real.append(f"footprint '{fa}' incoming, '{fb}' in the library")
    return (1 if score > 0 else -1 if score < 0 else 0), real


def _empty_fields(kept: sexpr.SList, other: sexpr.SList) -> list[tuple[str, str]]:
    """Fields the kept copy has but leaves empty, which the other copy fills."""
    found = []
    for prop in kept.find_all("property"):
        name = prop.arg(0) or ""
        if name in _NOT_FILLED or (prop.arg(1) or "").strip():
            continue
        value = (other.prop(name) or "").strip()
        if value:
            found.append((name, value))
    return found


def describe(
    name: str, source: str, target: str, incoming: sexpr.SList, there: sexpr.SList,
    footprint_id=lambda fp: fp,
) -> Conflict:  # fmt: skip
    """The conflict, understood, with the choice to make unless the person says otherwise.
    ``footprint_id``: a bare footprint name -> the id it has in the target's library."""
    better, real = understand(incoming, there)
    stem = re.sub(r"\W+", "_", source.rsplit("/", 1)[-1].rsplit(".", 1)[0]).strip("_")
    c = Conflict(name, source, target, real, "", new_name=f"{name}_{stem}")

    def fills(kept: sexpr.SList, other: sexpr.SList) -> list[tuple[str, str]]:
        found = [(f, footprint_id(v) if f == "Footprint" and ":" not in v else v)
                 for f, v in _empty_fields(kept, other)]  # fmt: skip
        fp = kept.prop("Footprint") or ""
        if fp and ":" not in fp and footprint_id(fp) != fp:  # a bare name the library has
            found.append(("Footprint", footprint_id(fp)))
        return found

    c.fills_there, c.fills_incoming = fills(there, incoming), fills(incoming, there)
    pins_typed = ("its pins' electrical types are more complete, or fit the pin names better "
                  "(a GND pin a power input, say) - which is what ERC checks")  # fmt: skip
    if real:
        c.choice = BOTH
        c.advice = ("They are different - different pins or a different footprint, so a board "
                    "would change if one took the other's place. Keeping both loses nothing; "
                    "the incoming one gets a new name and the boards using it follow.")  # fmt: skip
        return c
    # (compare says "here" for the first copy and "there" for the second)
    c.differences = [
        re.sub(r"\bthere\b", "in the library", re.sub(r"\bhere\b", "incoming", d))
        for d in signatures.compare("symbol", incoming, there)[1]
    ] or ["only the drawing or the text"]
    if better > 0:
        c.choice = REPLACE
        c.advice = f"The same part; the incoming copy is the better one: {pins_typed}."
    else:
        c.choice = KEEP
        same = "The same part and the same pins - only the drawing or the text differs."
        better_there = f"The same part; the library's copy is the better one: {pins_typed}."
        c.advice = better_there if better < 0 else same
    return c


def chosen(c: Conflict, choices: dict | None) -> Conflict:
    """``c`` with the person's choice, if they made one: {key or part name: (choice, new
    name)} - the dashboard uses the key, the command line the part's name."""
    made = (choices or {}).get(c.key) or (choices or {}).get(c.name)
    if made:
        c.choice, new_name = made
        c.new_name = new_name or c.new_name
    return c


def parse_choices(values: list[str]) -> dict:
    """``NAME=keep|replace|both[:NEW_NAME]`` (the command line) -> choices."""
    found = {}
    for value in values or []:
        name, _, rest = value.partition("=")
        choice, _, new_name = rest.partition(":")
        if choice not in CHOICES:
            raise ValueError(f"{value}: say keep, replace or both[:new name]")
        found[name] = (choice, new_name)
    return found


def report(conflicts: list[Conflict]) -> list[str]:
    """The conflicts in lines for the command line."""
    lines = []
    for c in conflicts:
        lines.append(f"  {c.name}: {c.advice}")
        lines += [f"      {d}" for d in c.differences[:4]]
        lines.append(f"      -> {CHOICES[c.choice]}"
                     + (f" ({c.new_name})" if c.choice == BOTH else ""))  # fmt: skip
    if lines:
        lines.append("  (choose otherwise with --choose NAME=keep|replace|both[:NEW_NAME])")
    return lines


def filled(node: sexpr.SList, fills: list[tuple[str, str]]) -> sexpr.SList:
    out = node.clone()
    for name, value in fills:
        out.set_prop(name, value)
    return out


def renamed(node: sexpr.SList, new_name: str) -> sexpr.SList:
    """A copy of a symbol under another name (its units and Value follow)."""
    old = node.arg(0) or ""
    out = node.clone()
    out.set_arg(0, new_name, quoted=True)
    for unit in out.find_all("symbol"):
        unit.set_arg(0, re.sub(rf"^{re.escape(old)}(_\d+_\d+)$", rf"{new_name}\1",
                               unit.arg(0) or ""), quoted=True)  # fmt: skip
    if out.prop("Value") == old:
        out.set_prop("Value", new_name)
    return out


def summary(c: Conflict) -> str:
    """One line for the plan's list of changes."""
    what = {
        KEEP: "the library's copy kept, the incoming one dropped",
        REPLACE: "the incoming copy takes the library's place",
        BOTH: f"both kept - the incoming one as {c.new_name}",
    }[c.choice]
    fill = "; " + ", ".join(f"its {f} set to {v}" for f, v in c.fills) if c.fills else ""
    return f"{c.source}: same name in {c.target} - {what}{fill}"
