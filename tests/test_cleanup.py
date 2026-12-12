"""Cleaning up what an EasyEDA import leaves in a schematic: pin types, and PWR_FLAGs."""

import pytest

from kicadsanity import fixes, kicadcli, kicadenv, pintypes, sexpr
from kicadsanity.scan import scan_project


def _symbol(ref: str, pins: list[tuple[str, str, str]]) -> sexpr.SList:
    body = "".join(
        f'(pin {kind} line (at 0 0 0) (length 2.54) (name "{name}") (number "{number}"))'
        for number, name, kind in pins
    )
    return sexpr.parse(
        f'(symbol "Lib:X" (property "Reference" "{ref}") (symbol "X_0_0" {body}))'
    ).root


def test_pin_names_say_what_most_pins_are():
    assert pintypes.classify("Vdd") == ("power_in", "a supply or ground pin")
    assert pintypes.classify("GROUND")[0] == "power_in"
    assert pintypes.classify("+3V3")[0] == "power_in"
    assert pintypes.classify("VOUT")[0] == "power_out"
    assert pintypes.classify("CLOCK")[0] == "input"
    assert pintypes.classify("~RESET")[0] == "input"  # active-low mark ignored
    assert pintypes.classify("SPI_CLK")[0] == "input"  # last word counts
    assert pintypes.classify("DATA")[0] == "output"
    assert pintypes.classify("SDA")[0] == "bidirectional"
    assert pintypes.classify("NC")[0] == "no_connect"
    assert pintypes.classify("EP")[0] == "passive"
    assert pintypes.classify("XYZZY") is None
    assert pintypes.classify("7") is None


def test_port_pins_and_signed_supplies_are_read_as_what_they_are():
    # liquid-sensor 2026-11-15: the STM32C011's PC15-OSCX_OUT was made a power output
    for name in ("PC15-OSCX_OUT", "PA14-BOOT0", "PA11[PA9]", "PF2-NRST", "PA0"):
        assert pintypes.classify(name)[0] == "bidirectional", name
    assert pintypes.classify("OSC_OUT")[0] == "output"  # a signal, not a regulator's output
    assert pintypes.classify("LDO_VOUT")[0] == "power_out"
    # the B0505S converter: +Vin was left untyped beside -Vin
    assert pintypes.classify("+Vin")[0] == "power_in"
    assert pintypes.classify("-Vin")[0] == "power_in"
    assert pintypes.classify("+Vout")[0] == "power_out"


def test_an_untyped_ic_gets_types_from_its_names_and_says_what_it_could_not():
    sym = _symbol("U", [("1", "DATA", "unspecified"), ("2", "CLOCK", "unspecified"),
                        ("3", "SELECT", "unspecified"), ("4", "Vdd", "unspecified"),
                        ("5", "GROUND", "unspecified"), ("6", "FOO", "unspecified")])  # fmt: skip
    found = pintypes.plan(sym)
    assert {c.name: c.new for c in found.changes} == {
        "DATA": "output", "CLOCK": "input", "SELECT": "input", "Vdd": "power_in",
        "GROUND": "power_in",
    }  # fmt: skip
    assert found.unknown == ["6 FOO"]
    text = pintypes.describe(found)
    assert "power input: Vdd, GROUND" in text and "check them" in text
    assert "Left Unspecified, the name says nothing: 6 FOO" in text
    pintypes.apply(sym, found)
    assert [p.arg(0) for p in pintypes.pins_of(sym)] == [
        "output",
        "input",
        "input",
        "power_in",
        "power_in",
        "unspecified",
    ]
    assert pintypes.plan(sym).empty  # now typed: never touched again


def test_a_pin_drawn_in_two_body_styles_is_typed_in_both():
    # pi-hat 2026-11-11: J2 (PicoBlade) has pins 1-2 in _1_1 and in a De Morgan _1_2;
    # only the last copy was typed, and ERC reads the one in use
    sym = sexpr.parse(
        '(symbol "Lib:X" (property "Reference" "J")'
        ' (symbol "X_1_1" (pin unspecified line (at 0 0 0) (length 2.54) (name "1") (number "1"))'
        '  (pin unspecified line (at 0 0 0) (length 2.54) (name "SH") (number "SH1")))'
        ' (symbol "X_1_2" (pin unspecified line (at 0 0 0) (length 2.54) (name "1") (number "1"))))'
    ).root
    pintypes.apply(sym, pintypes.plan(sym))
    assert [p.arg(0) for p in pintypes.pins_of(sym)] == ["passive"] * 3


def test_a_wired_pin_named_nc_is_made_passive_not_no_connect():
    # robot-main 2026-11-11: AZ1045-04F's NC pins carry the I/O lines across (flow-through layout);
    # typed 'not connected', KiCad left them out of the netlist
    sym = _symbol("TVS", [("1", "IO", "unspecified"), ("6", "NC", "unspecified"),
                          ("8", "NC", "unspecified"), ("3", "GND", "unspecified")])  # fmt: skip
    found = pintypes.plan(sym)
    pintypes.keep_wired(found, {"1", "6", "3"})
    pintypes.apply(sym, found)
    assert [p.arg(0) for p in pintypes.pins_of(sym)] == [
        "bidirectional", "passive", "no_connect", "power_in"]  # fmt: skip
    assert "passive: NC" in pintypes.describe(found)


def test_an_addressable_led_under_d_is_typed_from_its_names_not_made_passive():
    # photogate 2026-10-17: SK6812-style LED, reference D, pins DIN VDD DOUT GND all
    # "input" from the import; "passive" would hide a VDD-to-GND short from ERC
    sym = _symbol("D", [("1", "DIN", "input"), ("2", "VDD", "input"), ("3", "DOUT", "input"),
                        ("4", "GND", "input")])  # fmt: skip
    found = pintypes.plan(sym)
    assert found.kind == "from the pin names"
    assert {c.name: c.new for c in found.changes} == {
        "DIN": "input", "VDD": "power_in", "DOUT": "output", "GND": "power_in"
    }  # fmt: skip
    assert found.unknown == []
    # the same LED left all-passive by an earlier pass is typed too (Kicad-Libs SK6812Side)
    passive = _symbol("D", [("1", "DIN", "passive"), ("2", "VDD", "passive"),
                            ("3", "DOUT", "passive"), ("4", "GND", "passive")])  # fmt: skip
    assert {c.name: c.new for c in pintypes.plan(passive).changes} == {
        "DIN": "input", "VDD": "power_in", "DOUT": "output", "GND": "power_in"
    }  # fmt: skip
    # a crystal with GND pads and a TVS array with IO pins are passive, as KiCad draws them
    xtal = _symbol("Y", [("1", "1", "input"), ("2", "GND", "input"), ("3", "3", "input"), ("4", "GND", "input")])  # noqa: E501
    assert pintypes.plan(xtal).kind == "passive part"
    tvs = _symbol("D", [("1", "IO1", "input"), ("2", "GND", "input"), ("3", "IO2", "input")])
    assert pintypes.plan(tvs).kind == "passive part"
    # a two-pin LED under D stays passive, and a connector is passive whatever its pins say
    assert pintypes.plan(_symbol("D", [("1", "A", "input"), ("2", "K", "input")])).kind == "passive part"  # noqa: E501
    conn = _symbol("J", [("1", "VCC", "input"), ("2", "GND", "input"), ("3", "SDA", "input")])
    assert pintypes.plan(conn).kind == "passive part"


def test_a_stock_mosfet_with_an_input_gate_beside_passive_pins_is_already_typed():
    # KiCad's Transistor_FET:Q_NMOS_GSD: G input, S and D passive. Someone typed it; a passive
    # gate would differ from the library copy and Update Symbols would put it back
    sym = _symbol("Q", [("1", "G", "input"), ("2", "S", "passive"), ("3", "D", "passive")])
    assert pintypes.plan(sym).empty
    assert pintypes.summary(sym) == ""
    # whereas an import's all-input transistor is still made passive
    imported = _symbol("Q", [("1", "G", "input"), ("2", "S", "input"), ("3", "D", "input")])
    assert pintypes.plan(imported).kind == "passive part"


def test_a_symbol_somebody_typed_is_left_alone():
    sym = _symbol("U", [("1", "DATA", "unspecified"), ("2", "GND", "power_in")])
    assert pintypes.plan(sym).empty


def test_passive_parts_are_passive_whatever_the_import_said():
    cap = _symbol("C", [("1", "1", "input"), ("2", "2", "input")])  # seen for real: C2
    found = pintypes.plan(cap)
    assert found.kind == "passive part" and len(found.changes) == 2
    assert pintypes.describe(found) == "all 2 pins set to passive (it is a passive part)"
    conn = _symbol("CN", [("1", "1", "unspecified"), ("0", "0", "unspecified")])
    assert len(pintypes.plan(conn).changes) == 2
    assert pintypes.plan(_symbol("R", [("1", "~", "passive"), ("2", "~", "passive")])).empty


def test_power_symbols_and_derived_symbols_are_never_touched():
    power = sexpr.parse(
        '(symbol "P:GND" (power global) (property "Reference" "#PWR") '
        '(symbol "GND_0_0" (pin power_in line (at 0 0 0) (length 0) (name "GND") (number "1"))))'
    ).root
    assert pintypes.plan(power).empty
    derived = sexpr.parse('(symbol "L:B" (extends "A") (property "Reference" "U"))').root
    assert pintypes.plan(derived).empty


@pytest.fixture
def env():
    return kicadenv.discover()


def test_the_imported_main_board_ends_up_with_a_clean_erc(imported_boards, env):
    """The real thing: 3 power errors and 49 pin warnings from the import, none about the
    circuit."""
    project = imported_boards["main"]
    sch = next(project.glob("*.kicad_sch"))
    before = kicadcli.run_erc(env, sch).by_type
    assert before.get("power_pin_not_driven") == 3 and before.get("pin_to_pin") == 49
    issues = {i["check"] for i in scan_project(project, env)["issues"]}
    assert {"P-SYM-06", "P-ERC-02"} <= issues

    plan = fixes.plan_project(project, env, ["F-PINTYPES", "F-PWRFLAG"])
    assert plan.counts()["F-PWRFLAG"] == 3  # +3V3, VCC and GND, fed through the connectors
    typed = {a.target: a.description for a in plan.actions if a.fixer == "F-PINTYPES"}
    assert "power input: Vdd, GROUND, GROUND, GROUND, GROUND" in typed["U2"]  # the microphone
    assert "output: DATA" in typed["U2"] and "input: CLOCK, SELECT" in typed["U2"]
    assert "power input: 3V3, GND, VBUS" in typed["U1"]  # the XIAO module
    assert typed["C2"].startswith("all 2 pins set to passive")
    assert all(t.startswith("all") for r, t in typed.items() if r.startswith(("CN", "R", "C")))
    assert not plan.skipped, [a.__dict__ for a in plan.skipped]

    fixes.apply(plan)
    after = kicadcli.run_erc(env, sch).by_type
    assert "power_pin_not_driven" not in after
    # left: the ESD diodes U3-U5 and the mag connector U14, whose pins have only numbers, so
    # their type cannot be told from the name
    violations = kicadcli.erc_violations(env, sch) or []
    left = [{item["description"].split()[1] for item in v["items"]}
            for v in violations if v["type"] == "pin_to_pin"]  # fmt: skip
    assert len(left) == after.get("pin_to_pin") == 10
    assert all(refs & {"U3", "U4", "U5", "U14"} for refs in left), left
    assert "lib_symbol_mismatch" not in after  # the schematic still matches its library
    issues = {i["check"] for i in scan_project(project, env)["issues"]}
    assert not {"P-SYM-06", "P-ERC-02"} & issues
    assert fixes.plan_project(project, env, ["F-PINTYPES", "F-PWRFLAG"]).empty


def _untyped_chip(name: str) -> str:
    return (f'(symbol "{name}" (property "Reference" "U" (at 0 0 0)) (symbol "CHIP_0_1" '
            '(pin unspecified line (at -5.08 0 0) (length 2.54) (name "VDD") (number "1")) '
            '(pin unspecified line (at -5.08 -2.54 0) (length 2.54) (name "GND") (number "2")) '
            '(pin unspecified line (at 5.08 0 180) (length 2.54) (name "SDA") (number "3"))))')


def _schematic_only_project(tmp_path):
    """A project drawn before its board: a schematic, no .kicad_pcb, and its part from a
    library of one file per symbol (a .kicad_symdir), as the shared library's is."""
    lib = tmp_path / "Lib" / "Lib.kicad_symdir"
    lib.mkdir(parents=True)
    (lib / "CHIP.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20251024) (generator "x")\n\t' + _untyped_chip("CHIP")
        + "\n)\n", encoding="utf-8")  # fmt: skip
    board = tmp_path / "B"
    board.mkdir()
    (board / "sym-lib-table").write_text(
        '(sym_lib_table (version 7)\n  (lib (name "Lib")(type "KiCad")(uri "' + lib.as_posix()
        + '")(options "")(descr ""))\n)\n', encoding="utf-8")  # fmt: skip
    (board / "B.kicad_pro").write_text("{}", encoding="utf-8")
    (board / "B.kicad_sch").write_text(
        '(kicad_sch (version 20260306) (generator "x") (uuid "root")\n\t(lib_symbols\n\t\t'
        + _untyped_chip("Lib:CHIP") + ")\n"
        '\t(symbol (lib_id "Lib:CHIP") (at 10 10 0) (unit 1) (uuid "s1")\n'
        '\t\t(property "Reference" "U1" (at 0 0 0)) (property "Value" "CHIP" (at 0 0 0))\n'
        '\t\t(property "Supplier Part" "C123" (at 0 0 0))\n'
        '\t\t(property "Supplier" "LCSC" (at 0 0 0))))\n',
        encoding="utf-8")  # fmt: skip
    return board, lib / "CHIP.kicad_sym"


def test_a_schematic_without_a_board_still_gets_its_schematic_fixes(tmp_path, env):
    """2026-10-24: the Plant Growth schematic came from EasyEDA ahead of its board, and
    'kcs fix' planned nothing at all - every fixer waited for a .kicad_pcb."""
    board, _ = _schematic_only_project(tmp_path)
    plan = fixes.plan_project(board, env, ["F-PINTYPES", "F-FIELDNAMES", "F-LINK"])
    assert plan.counts() == {"F-PINTYPES": 1, "F-FIELDNAMES": 1}
    fieldnames = next(a for a in plan.actions if a.fixer == "F-FIELDNAMES")
    assert fieldnames.target == "U1"
    assert "'Supplier Part' -> 'LCSC Part #'" in fieldnames.description
    # a fixer asked for by name that needs the board says why it did nothing
    (link,) = plan.skipped
    assert link.fixer == "F-LINK" and "no board yet" in link.description
    # ... and one not asked for by name stays quiet
    assert not fixes.plan_project(board, env).skipped


def test_pin_types_reach_the_symbols_own_file_in_a_symdir_library(tmp_path, env):
    """F-PINTYPES types the library's copy too, so KiCad still sees the two as matching - but
    it looked only for one-file libraries, and the shared library's (one file per symbol) kept its
    untyped copies (Plant Growth, 2026-10-24)."""
    board, lib_file = _schematic_only_project(tmp_path)
    plan = fixes.plan_project(board, env, ["F-PINTYPES"])
    (typed,) = plan.actions
    assert typed.description.endswith("; the same in Lib.kicad_symdir/CHIP.kicad_sym")
    assert lib_file in plan.edits and "unspecified" in lib_file.read_text(encoding="utf-8")

    fixes.apply(plan)
    for text in (lib_file.read_text(encoding="utf-8"),
                 (board / "B.kicad_sch").read_text(encoding="utf-8")):  # fmt: skip
        assert "unspecified" not in text
        assert "(pin power_in line" in text and "(pin bidirectional line" in text
    assert fixes.plan_project(board, env, ["F-PINTYPES"]).empty


def test_kicads_own_symbols_keep_kicads_pin_types(tmp_path, env):
    """sound-main, 2026-11-13: H1-H4 (Mechanical:MountingHole_Pad, whose one pin KiCad
    types 'input') were offered 'passive' - which would only have made them differ from
    KiCad's library. ERC had nothing to say about them."""
    hole = ('(symbol "Mechanical:MountingHole_Pad" (property "Reference" "H" (at 0 0 0)) '
            '(symbol "MountingHole_Pad_0_1" (pin input line (at 0 -2.54 90) (length 2.54) '
            '(name "1") (number "1"))))')  # fmt: skip
    (tmp_path / "B.kicad_pro").write_text("{}", encoding="utf-8")
    (tmp_path / "B.kicad_sch").write_text(
        '(kicad_sch (version 20260306) (generator "x") (uuid "root")\n\t(lib_symbols\n\t\t'
        + hole + ")\n"
        '\t(symbol (lib_id "Mechanical:MountingHole_Pad") (at 10 10 0) (unit 1) (uuid "s1")\n'
        '\t\t(property "Reference" "H1" (at 0 0 0)) (property "Value" "MountingHole" '
        "(at 0 0 0))))\n",
        encoding="utf-8",
    )
    assert "P-SYM-06" not in {i["check"] for i in scan_project(tmp_path, env)["issues"]}
    assert fixes.plan_project(tmp_path, env, ["F-PINTYPES"]).empty


def test_a_value_shown_on_the_silkscreen_is_hidden():
    # liquid-sensor 2026-11-15: the import printed every part number (SK6805-EC20 ...)
    fp = sexpr.parse(
        '(footprint "Lib:LED"\n'
        '\t(property "Reference" "LED1" (at 0 0 0) (layer "F.SilkS"))\n'
        '\t(property "Value" "SK6805-EC20" (at 0 1 0) (layer "F.SilkS") (uuid "u")))'
    ).root
    assert fixes.silk_value(fp) is not None
    fixes.hide_silk_value(fp)
    assert fixes.silk_value(fp) is None
    assert '(layer "F.SilkS") (hide yes) (uuid "u")' in " ".join(fp.dumps().split())
    # KiCad's own: on the fab layer, which is not made - left as it is
    fab = sexpr.parse('(footprint "R" (property "Value" "10k" (at 0 0 0) (layer "F.Fab")))').root
    assert fixes.silk_value(fab) is None
