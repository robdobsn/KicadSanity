"""Two different parts under one name: understood, advised, and settled as chosen.

2026-10-01, on 'a DIFFERENT BD49K32G-TL is already in Shared.kicad_symdir - yours to
settle': 'I don't see how to resolve this in KiCad - there needs to be a clear procedure'."""

from pathlib import Path

from kicadsanity import libops, settle, sexpr
from kicadsanity.fixes import FixPlan


def symbol(name: str, pins: list[tuple[str, str, str]], footprint: str = "") -> sexpr.SList:
    body = "".join(
        f'(pin {kind} line (at 0 {i * 2.54} 0) (length 2.54) (name "{pin}") (number "{num}"))'
        for i, (num, pin, kind) in enumerate(pins)
    )
    return sexpr.parse(
        f'(symbol "{name}" (property "Reference" "U") (property "Value" "{name}") '
        f'(property "Footprint" "{footprint}") (property "Datasheet" "") '
        f'(symbol "{name}_1_1" {body}))'
    ).root


OLD = [("1", "GND", "power_in"), ("2", "VOUT", "output"), ("3", "VDD", "power_in")]
LIB = [("1", "GND", "input"), ("2", "Vout", "output"), ("3", "Vdd", "input")]


def test_same_part_the_better_copy_is_advised_and_its_blanks_filled():
    # the real BD49K32G-TL: names differ in case only, GND/VDD power inputs in the old copy
    c = settle.describe("BD49K32G-TL", "Samsys/SamacSys_Parts.lib", "Shared.kicad_symdir",
                        symbol("BD49K32G-TL", OLD, "SOT95P280X125-3N"), symbol("BD49K32G-TL", LIB),
                        lambda fp: f"Shared:{fp}")  # fmt: skip
    assert c.choice == settle.REPLACE and "incoming copy is the better one" in c.advice
    assert c.fills == [("Footprint", "Shared:SOT95P280X125-3N")]  # qualified, so it resolves
    assert c.new_name == "BD49K32G-TL_SamacSys_Parts"
    # the other way round: every pin 'unspecified' coming in, typed in the library
    untyped = [(n, p, "unspecified") for n, p, _ in OLD]
    c = settle.describe("X", "a.lib", "L.kicad_symdir", symbol("X", untyped, "FP"),
                        symbol("X", OLD), lambda fp: f"L:{fp}")  # fmt: skip
    assert c.choice == settle.KEEP and c.fills == [("Footprint", "L:FP")]
    assert any("unspecified incoming" in d and "in the library" in d for d in c.differences)


def test_really_different_parts_are_both_kept():
    c = settle.describe("X", "a.lib", "L.kicad_symdir", symbol("X", OLD + [("4", "EN", "input")]),
                        symbol("X", OLD))  # fmt: skip
    assert c.choice == settle.BOTH and c.differences == ["pins 4 only in the incoming copy"]
    c = settle.describe("X", "a.lib", "L.kicad_symdir", symbol("X", OLD, "SOT-23"),
                        symbol("X", OLD, "L:SOT-23-5"))  # fmt: skip
    assert c.choice == settle.BOTH and "footprint" in c.differences[0]
    # the person's choice wins, by key (dashboard) or by name (command line)
    assert settle.chosen(c, {"X": (settle.KEEP, "")}).choice == settle.KEEP
    assert settle.parse_choices(["X=both:X_old"]) == {"X": (settle.BOTH, "X_old")}


def _library(tmp_path: Path) -> Path:
    folder = tmp_path / "L.kicad_symdir"
    folder.mkdir()
    (folder / "X.kicad_sym").write_text(libops.one_symbol_file(symbol("X", LIB)), encoding="utf-8")
    (tmp_path / "L.pretty").mkdir()
    (tmp_path / "L.pretty" / "SOT-23.kicad_mod").write_text("(footprint)", encoding="utf-8")
    return folder / "X.kicad_sym"


def test_each_way_is_written_to_the_library(tmp_path):
    there = _library(tmp_path)
    incoming = symbol("X", OLD, "SOT-23")

    plan = FixPlan(project="p")
    name, kept = libops._settle("F", incoming, there, "a.lib", plan, None)  # advised: replace
    written = sexpr.parse(plan.edits[there][1]).root.find("symbol")
    assert name == "X" and written.prop("Footprint") == "L:SOT-23"
    assert {p.get("name") for p in written.walk() if p.head == "pin"} == {"GND", "VOUT", "VDD"}

    plan = FixPlan(project="p")
    libops._settle("F", incoming, there, "a.lib", plan, {"X": (settle.KEEP, "")})
    written = sexpr.parse(plan.edits[there][1]).root.find("symbol")
    assert written.prop("Footprint") == "L:SOT-23"  # the library's copy, its blank filled
    assert {p.get("name") for p in written.walk() if p.head == "pin"} == {"GND", "Vout", "Vdd"}

    plan = FixPlan(project="p")
    name, kept = libops._settle("F", incoming, there, "a.lib", plan, {"X": (settle.BOTH, "X_a")})
    assert name == "X_a" and there not in plan.edits
    new = sexpr.parse(plan.edits[there.with_name("X_a.kicad_sym")][1]).root.find("symbol")
    assert new.arg(0) == "X_a" and new.prop("Value") == "X_a"
    assert [u.arg(0) for u in new.find_all("symbol")] == ["X_a_1_1"]
    assert "both kept - the incoming one as X_a" in plan.actions[0].description

    plan = FixPlan(project="p")  # a new name that is taken is said, not overwritten
    assert libops._settle("F", incoming, there, "a.lib", plan, {"X": (settle.BOTH, "X")}) is None
    assert "is taken" in plan.skipped[0].description and not plan.edits
