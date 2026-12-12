"""A library part's Value and Description (2026-10-21: "I have no idea of, for instance,
the resistance of a resistor" - the Value was the part number, the resistance in a thin
"[STD] 10kΩ" description where there was one)."""

from kicadsanity import libtext, sexpr, standards
from kicadsanity.parts import lcsc
from kicadsanity.rohs import PartInfo

RESISTOR = PartInfo(code="C25804", mpn="0603WAF1002T5E", manufacturer="UNI-ROYAL",
                    category="Chip Resistor - Surface Mount", package="0603",
                    params={"Resistance": "10kΩ", "Tolerance": "±1%", "Power(Watts)": "100mW",
                            "Type": "Thick Film Resistor", "Voltage Rating": "75V"})  # fmt: skip
CAPACITOR = PartInfo(code="C14663", mpn="CC0603KRX7R9BB104", category="Ceramic Capacitors",
                     package="0603", params={"Capacitance": "100nF", "Voltage Rating": "50V",
                                             "Temperature Coefficient": "X7R",
                                             "Tolerance": "±10%"})  # fmt: skip
INDUCTOR = PartInfo(code="C167219", mpn="FXL0630-3R3-M", category="Fixed Inductors",
                    package="SMD,7x6.6mm", params={"Inductance": "3.3uH", "Tolerance": "±20%",
                                                   "Current Rating": "8.5A",
                                                   "Current - Saturation(Isat)": "9.5A",
                                                   "DC Resistance(DCR)": "22mΩ",
                                                   "Type": "Molded inductor"})  # fmt: skip
EXPANDER = PartInfo(code="C2652292", mpn="PCA9535CPW,118", manufacturer="NXP",
                    category="I/O Expanders", package="TSSOP-24",
                    intro="16 TSSOP-24 I/O Expanders RoHS",
                    params={"Interface": "I2C;SMBus", "Voltage - Supply": "2.3V~5.5V",
                            "Number of I/O": "16"})  # fmt: skip


def test_values_are_spelt_as_the_list_spells_them():
    cases = [(4700, "R", "4.7k"), (0, "R", "0R"), (100, "R", "100R"), (2.2e6, "R", "2.2M"),
             (1e-7, "C", "100nF"), (4.7e-6, "C", "4.7uF"), (1.5e-11, "C", "15pF"),
             (7.5e-7, "L", "750nH"), (3.3e-6, "L", "3.3uH"), (600, "FB", "600R")]  # fmt: skip
    assert [libtext.spell(n, k) for n, k, _ in cases] == [want for _, _, want in cases]


def test_a_passive_whose_value_is_its_part_number_wants_one():
    assert libtext.value_wanted("RC0603FR-0710KL", {"Reference": "R", "Value": "RC0603FR-0710KL"})
    assert not libtext.value_wanted("RC0603FR-0710KL", {"Reference": "R", "Value": "10kΩ"})
    assert not libtext.value_wanted("TPS61023DRLR", {"Reference": "U", "Value": "TPS61023DRLR"})
    assert libtext.value_wanted("TX5817", {"Reference": "U", "Value": ""})


def test_a_description_that_only_names_the_value_is_thin():
    assert libtext.description_wanted({"Description": ""})
    assert libtext.description_wanted({"Description": "[STD] 10kΩ"})
    assert not libtext.description_wanted({"Description": "[STD] 4.7uF 16V X5R (16V, not 10V)"})
    assert not libtext.description_wanted({"Description": "Fixed Inductors 1.5uH +/-20%"})


def test_the_value_comes_from_the_list_then_the_listing_then_the_description(tmp_path):
    root = tmp_path / "Lib"
    root.mkdir()
    (root / standards.FILE).write_text(
        '[[standard]]\nmpn = "RC0603FR-0710KL"\nkind = "R"\npackage = "0603"\nvalue = "10k"\n',
        encoding="utf-8")  # fmt: skip
    merged = standards.merge([root])
    r = {"Reference": "R", "Value": "RC0603FR-0710KL"}
    assert libtext.value_for("RC0603FR-0710KL", r, merged) == "10kΩ"
    assert libtext.value_for("0603WAF1002T5E", r, None, RESISTOR) == "10kΩ"
    l = {"Reference": "L", "Description": "Inductor 3.3uH 2.1A 115mR 0806"}  # noqa: E741
    assert libtext.value_for("AOTA", l, None) == "3.3uH"
    bead = {"Reference": "FB", "Description": "[STD] 600Ω at 100MHz"}
    assert libtext.value_for("MPZ2012S601AT000", bead, None) == "600Ω"
    assert libtext.value_for("X", {"Reference": "C", "Description": "ESR 10mΩ"}, None) == ""


def test_descriptions_lead_with_the_value():
    assert (libtext.description_for({"Reference": "R"}, "10kΩ", RESISTOR)
            == "10kΩ ±1% 100mW 0603 Thick Film Resistor")  # fmt: skip
    assert (libtext.description_for({"Reference": "C"}, "100nF", CAPACITOR)
            == "100nF 50V X7R ±10% 0603 ceramic capacitor")  # fmt: skip
    assert (libtext.description_for({"Reference": "L"}, "3.3uH", INDUCTOR)
            == "3.3uH ±20% 8.5A (Isat 9.5A) 22mΩ DCR 7x6.6mm molded inductor")  # fmt: skip


def test_an_ic_whose_listing_says_little_is_described_by_what_it_is():
    assert (libtext.description_for({"Reference": "U"}, "", EXPANDER)
            == "I/O expander, I2C/SMBus, 16 I/O, 2.3V~5.5V, TSSOP-24")  # fmt: skip
    told = PartInfo(code="C1", category="Voltage Reference", package="SOP-8",
                    intro="4.096V ±0.05% 4.396V~40V 20mA Fixed SOP-8 Voltage Reference")
    assert libtext.description_for({"Reference": "U"}, "", told) == told.intro


def test_a_listing_of_another_part_or_a_placeholder_is_not_used():
    assert libtext.same_part(RESISTOR, "0603WAF1002T5E", {})
    assert not libtext.same_part(RESISTOR, "RC0603FR-0710KL", {"MPN": "RC0603FR-0710KL"})
    stock = PartInfo(code="C9900015322", mpn="CP2104", manufacturer="JLCPCB Assembly")
    assert not libtext.same_part(stock, "CP2104", {})
    assert not libtext._looks_like_part_number("555")  # a copper-clad board at Mouser


def _symbol(name: str, ref: str, value: str, description: str, extra: str = "") -> str:
    return (f'(kicad_symbol_lib (version 20241209) (generator "x")\n\t(symbol "{name}"\n'
            f'\t\t(property "Reference" "{ref}" (at 0 0 0))\n'
            f'\t\t(property "Value" "{value}" (at 0 0 0))\n'
            f'\t\t(property "Description" "{description}" (at 0 0 0))\n'
            f'{extra}\t)\n)\n')  # fmt: skip


def test_the_fixer_fills_in_what_says_nothing_and_keeps_what_people_wrote(tmp_path):
    symdir = tmp_path / "Lib.kicad_symdir"
    symdir.mkdir()
    files = {
        "0603WAF1002T5E": _symbol("0603WAF1002T5E", "R", "0603WAF1002T5E", "",
                                  '\t\t(property "LCSC Part #" "C25804" (at 0 0 0))\n'),
        "RC0603FR-0710KL": _symbol("RC0603FR-0710KL", "R", "RC0603FR-0710KL", "[STD] 10kΩ"),
        "CL10A475KO8NNNC": _symbol("CL10A475KO8NNNC", "C", "CL10A475KO8NNNC",
                                   "[STD] 4.7uF 16V X5R (the user: 16V rather than the 10V part)"),
        "TX5817": _symbol("TX5817", "U", "", ""),
        "MAX4466": _symbol("MAX4466", "U", "MAX4466", ""),
    }  # fmt: skip
    for name, text in files.items():
        (symdir / f"{name}.kicad_sym").write_text(text, encoding="utf-8")
    asked = []

    def look(name, fields):
        asked.append(name)
        if name == "MAX4466":
            raise lcsc.SourceError("offline")
        return {"0603WAF1002T5E": RESISTOR, "RC0603FR-0710KL": PartInfo(
            code="C98220", mpn="RC0603FR-0710KL", category="Chip Resistor - Surface Mount",
            package="0603", params={"Resistance": "10kΩ", "Tolerance": "±1%",
                                    "Power(Watts)": "100mW", "Type": "Thick Film Resistor"})}.get(name)  # fmt: skip  # noqa: E501

    plan = libtext.plan([symdir], None, look=look)
    done = {a.target: a.description for a in plan.actions}
    assert done["0603WAF1002T5E"] == ("Value '0603WAF1002T5E' -> '10kΩ'; Description '10kΩ ±1% "
                                      "100mW 0603 Thick Film Resistor'")  # fmt: skip
    assert "Description '[STD] 10kΩ ±1% 100mW 0603 Thick Film Resistor'" in done["RC0603FR-0710KL"]
    assert done["CL10A475KO8NNNC"] == "Value 'CL10A475KO8NNNC' -> '4.7uF'"  # The user's words stay
    assert done["TX5817"] == "Value '' -> 'TX5817'"  # an IC: its part number
    assert "CL10A475KO8NNNC" not in asked  # its value is in its description: nobody asked
    not_done = {a.target: a.description for a in plan.skipped}
    assert "could not be reached" in not_done["MAX4466"]
    assert "write the description" in not_done["TX5817"]
    after = sexpr.parse(plan.edits[symdir / "CL10A475KO8NNNC.kicad_sym"][1]).root
    assert after.find_all("symbol")[0].prop("Description").endswith("rather than the 10V part)")
