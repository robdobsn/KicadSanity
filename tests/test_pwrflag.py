"""Power flags: reading which nets KiCad's ERC says have no source."""
# ruff: noqa: E501


from kicadsanity import pwrflag, sexpr


def test_erc_item_wording_of_kicad_10_is_understood():
    # KiCad 10: "Hidden pin" for a power symbol's pin; earlier wording kept working
    assert pwrflag.undriven_nets_item("Symbol #PWR01 Hidden pin 1 [+3V3, Power input, Line]") == (
        "#PWR01", "1",
    )  # fmt: skip
    assert pwrflag.undriven_nets_item("Symbol U1 Pin 7 [VCC, Power input, Line]") == ("U1", "7")
    assert pwrflag.undriven_nets_item("something else") is None


def test_undriven_nets_come_from_power_symbols_and_ordinary_pins():
    violations = [
        {"type": "power_pin_not_driven", "items": [
            {"description": "Symbol #PWR01 Hidden pin 1 [+3V3, Power input, Line]"},
            {"description": "Symbol U1 Pin 7 [VCC, Power input, Line]"},
        ]},
        {"type": "endpoint_off_grid", "items": [{"description": "Symbol R1 Pin 1"}]},
    ]  # fmt: skip
    nets = {"+3V3": [("C1", "1", "passive")], "VIN": [("U1", "7", "power_in")]}
    powers = {"#PWR01": "+3V3"}
    assert pwrflag.undriven_nets(violations, nets, powers) == ["+3V3", "VIN"]


def test_a_ground_pin_off_the_ground_net_is_held_back_not_flagged():
    # force: HX717 pin 5 (AGND) on /E- alone - ERC says both things about the one pin
    violations = [
        {"type": "power_pin_not_driven", "items": [
            {"description": "Symbol U4 Pin 5 [AGND, Power input, Line]"},
            {"description": "Symbol #PWR01 Pin 1 [Power input, Line]"},
        ]},
        {"type": "ground_pin_not_ground", "items": [
            {"description": "Symbol U4 Pin 5 [AGND, Power input, Line]"},
        ]},
    ]  # fmt: skip
    nets = {"/E-": [("U4", "5", "power_in"), ("J2", "3", "passive")], "GND": [("U4", "2", "power_in")]}
    powers = {"#PWR01": "GND"}
    assert pwrflag.undriven_nets(violations, nets, powers) == ["/E-", "GND"]
    held = pwrflag.held_back(violations, nets)
    assert list(held) == ["/E-"]
    assert "U4 pin 5 (AGND)" in held["/E-"]


def test_a_net_with_an_output_pin_is_held_back_not_flagged():
    # mini-board: the LDO's VOUT typed 'output' - a flag there is a pin_to_pin warning instead
    nets = {"+3V3": [("U3", "5", "output"), ("C2", "2", "passive")],
            "BUS_5V": [("Q2", "5", "passive"), ("U4", "1", "input")]}  # fmt: skip
    held = pwrflag.held_back([], nets)
    assert list(held) == ["+3V3"] and "U3 pin 5 is typed 'output'" in held["+3V3"]


SHEET = """(kicad_sch (version 20260306) (generator "x") (uuid "root")
  (lib_symbols
    (symbol "Lib:IC" (property "Reference" "U")
      (symbol "IC_1_1"
        (pin power_in line (at -7.62 2.54 0) (length 2.54) (name "VDDA") (number "5"))
        (pin input line (at 7.62 -2.54 180) (length 2.54) (name "PA0") (number "6")))))
  (symbol (lib_id "Lib:IC") (at 100 50 0) (unit 1) (uuid "u1") (property "Reference" "U1"))
  (symbol (lib_id "Lib:IC") (at 200 50 90) (unit 1) (uuid "u2") (property "Reference" "U2"))
  (symbol (lib_id "Lib:IC") (at 300 50 0) (mirror x) (unit 1) (uuid "u3") (property "Reference" "U3"))
)"""


def test_a_pin_end_is_found_in_the_sheet_frame():
    root = sexpr.parse(SHEET).root
    assert pwrflag.pin_point(root, "U1", "5", "p") == (92.38, 47.46)  # library y is up
    assert pwrflag.pin_point(root, "U2", "5", "p") == (197.46, 57.62)  # turned 90 degrees
    assert pwrflag.pin_point(root, "U3", "5", "p") == (292.38, 52.54)  # mirrored about x
    assert pwrflag.pin_point(root, "U9", "5", "p") is None


def test_a_net_with_no_power_symbol_gets_its_flag_on_a_power_pin(tmp_path):
    """photogate 2026-10-17: Net-(U1-VDDA) is fed through a ferrite bead and has no
    power symbol; the flag goes on the end of U1's VDDA pin."""
    flag_lib = ('(kicad_symbol_lib (version 20251024) (symbol "PWR_FLAG" (power)'
                ' (property "Reference" "#FLG" (at 0 1.905 0))'
                ' (property "Value" "PWR_FLAG" (at 0 3.81 0))'
                ' (symbol "PWR_FLAG_0_0" (pin power_out line (at 0 0 90) (length 0)'
                ' (name "~" (effects (font (size 1.27 1.27)))) (number "1"'
                ' (effects (font (size 1.27 1.27))))))))\n')
    one_file = tmp_path / "power.kicad_sym"
    one_file.write_text(flag_lib, encoding="utf-8")
    folder = tmp_path / "power.kicad_symdir"  # KiCad 10's own libraries: one file per symbol
    folder.mkdir()
    (folder / "PWR_FLAG.kicad_sym").write_text(flag_lib, encoding="utf-8")
    nodes = {"Net-(U1-VDDA)": [("C9", "1", "passive"), ("U1", "5", "power_in")]}
    for power in (one_file, folder):
        root = sexpr.parse(SHEET).root
        done, skipped = pwrflag.add_flags(root, SHEET, ["Net-(U1-VDDA)"], power, "p", nodes)
        assert not skipped and "on the end of U1 pin 5" in done[0][1]
        flag = next(s for s in root.find_all("symbol") if s.get("lib_id") == "power:PWR_FLAG")
        assert flag.find("at").atoms()[:2] == ["92.38", "47.46"]
    power = folder
    # without the netlist nothing is guessed
    root = sexpr.parse(SHEET).root
    assert pwrflag.add_flags(root, SHEET, ["Net-(U1-VDDA)"], power, "p")[1]


SHEET_UNANNOTATED = """(kicad_sch (version 20250114) (generator "eeschema")
  (lib_symbols
    (symbol "power:GND" (power) (pin power_in line (at 0 0 270) (length 0) (name "GND") (number "1")))
    (symbol "Shared:VBAT" (power) (pin power_in line (at 0 0 90) (length 0) (name "VBAT") (number "1")))
  )
  (symbol (lib_id "Shared:VBAT") (at 191.77 132.08 0) (property "Reference" "#PWR?") (property "Value" "VBAT"))
  (symbol (lib_id "power:GND") (at 420.37 104.14 0) (property "Reference" "#PWR?") (property "Value" "GND"))
  (symbol (lib_id "power:GND") (at 219.71 204.47 0) (property "Reference" "#PWR?") (property "Value" "GND"))
  (symbol (lib_id "power:GND") (at 10 10 0) (property "Reference" "#PWR01") (property "Value" "GND"))
)"""


def test_power_symbols_never_annotated_are_found_by_place_not_by_reference():
    # robot-proto-a (2026-11-15): 222 power symbols all '#PWR?' - by reference the last one
    # (VBAT) stood for all of them, and GND's missing source put two PWR_FLAGs on VBAT
    placed = pwrflag.power_symbols(sexpr.parse(SHEET_UNANNOTATED).root)
    assert len(placed) == 4
    assert sorted(v[0] for v in placed.values()) == ["GND", "GND", "GND", "VBAT"]
    powers = {ref: net for ref, (net, _, _) in placed.items()}
    violations = [{"type": "power_pin_not_driven", "items": [
        {"description": "Symbol #PWR? Pin 1 [GND, Power input, Line]", "pos": {"x": 420.37, "y": 104.14}},
    ]}]  # fmt: skip
    assert pwrflag.undriven_nets(violations, {}, powers, placed) == ["GND"]
    # without the places nothing is guessed: no flag beats a flag on the wrong net
    assert pwrflag.undriven_nets(violations, {}, powers) == []
